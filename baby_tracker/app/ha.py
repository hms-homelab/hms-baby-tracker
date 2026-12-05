"""Home Assistant without MQTT: the entity table and the push route (SDD-013).

ENTITIES is the one list of what this add-on shows in Home Assistant. MQTT
discovery (`mqtt.py`) and the websocket `/api/ha/watch` both read it, so the two
can never disagree. Each entry carries its MQTT `value_template` and the same
value computed here, for the watch route.

HaHub serves the watch route for the HMS Baby Remote integration:

  client -> {"t":"hello","ha_id","version"}   once, on connect
  client -> {"t":"ping","seq"}                every 30 s
  server -> {"t":"snapshot", server, devices, entities, actions}   on connect
  server -> {"t":"state","uid","state"}       when an entity's value changes
  server -> {"t":"event","data"}              a logged event (as `baby/event`)
  server -> {"t":"alert","data"}              an alert (as `baby/alert`)
  server -> {"t":"pong","seq"}

Same frames as the CpapDash integration's watch route. Nothing is sent on a
clock: a frame goes out when the state it carries changes.

The owner (`/api/ha/owner`) is the Home Assistant whose integration has taken
the tracker over from MQTT (SDD-013 D4). While one is set, MQTT discovery is
cleared and stays cleared; every other `baby/*` topic and the Baby Remote's
topics carry on as before.
"""
from __future__ import annotations

import contextlib
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("baby.ha")

FEATURES = ["ha_watch"]
DEVICE_ID = "baby_tracker"

# The integration's domain: the Supervisor discovery service name, which Home
# Assistant hands to the integration of the same domain (SDD-013 D5).
DISCOVERY_SERVICE = "hms_baby_remote"
PORT = 8099

DEVICE = {
    "identifiers": [DEVICE_ID],
    "name": "Baby Tracker",
    "manufacturer": "Smart Home Maestro",
    "model": "Baby Tracker App",
}


def _always(cfg) -> bool:
    return True


def _ollama(cfg) -> bool:
    return bool(getattr(cfg, "ollama_enabled", False))


def _summary(cfg) -> bool:
    return bool(getattr(cfg, "summary_enabled", False))


def _contractions_shown(cfg) -> bool:
    return "tab.contractions" not in (getattr(cfg, "hidden_modules", None) or [])


def _text(value) -> str | None:
    """What `{{ value_json.x }}` renders: the value as text, nothing for null."""
    if value is None or value == "":
        return None
    return str(value)


@dataclass(frozen=True)
class HaEntity:
    oid: str                   # MQTT object id: homeassistant/<component>/baby_tracker/<oid>/config
    component: str             # sensor | binary_sensor | button
    name: str
    unique_id: str
    source: str = "state"      # the payload it reads: state (baby/state) | assessment | summary
    template: str | None = None
    value: Callable[[dict], Any] | None = None   # the template's result, computed here
    device_class: str | None = None
    unit: str | None = None
    icon: str | None = None
    press: dict | None = None  # a button's /api/event body (also its MQTT payload_press)
    when: Callable[[Any], bool] = _always
    # When `when` is false: True publishes an empty config (removes the entity
    # from Home Assistant), False publishes nothing (as before SDD-013).
    clear_when_off: bool = False

    @property
    def topic(self) -> str:
        return f"homeassistant/{self.component}/baby_tracker/{self.oid}/config"


def _sensor(oid, name, key, device_class=None, unit=None):
    """A sensor reading one key of baby/state."""
    return HaEntity(
        oid=oid, component="sensor", name=name, unique_id=f"baby_{oid}",
        template="{{ value_json.%s }}" % key, value=lambda s, k=key: _text(s.get(k)),
        device_class=device_class, unit=unit,
    )


def _stamp(oid, name, key):
    """A timestamp sensor; empty while there is no such event yet.

    Timestamps, not a minute count: a count frozen in retained state reads 0
    right after a log and its last-changed moves on unrelated edits (issue #6).
    """
    return HaEntity(
        oid=oid, component="sensor", name=name, unique_id=f"baby_{oid}",
        template="{%% if value_json.%s %%}{{ value_json.%s }}{%% endif %%}" % (key, key),
        value=lambda s, k=key: s.get(k) or None, device_class="timestamp",
    )


def _button(oid, name, event_type, event_subtype, when=_always, clear_when_off=False):
    press = {"event_type": event_type}
    if event_subtype:
        press["event_subtype"] = event_subtype
    return HaEntity(
        oid=oid, component="button", name=name, unique_id=f"baby_btn_{oid}",
        press=press, when=when, clear_when_off=clear_when_off,
    )


def _get_ready(s: dict) -> str | None:
    if s.get("checklist_done") is None and s.get("checklist_total") is None:
        return None
    return f"{s.get('checklist_done')}/{s.get('checklist_total')}"


ENTITIES: list[HaEntity] = [
    _stamp("last_feed", "Last Feed", "last_feed_at"),
    _stamp("last_diaper", "Last Diaper", "last_diaper_at"),
    _stamp("last_sleep", "Last Sleep", "last_sleep_at"),
    _sensor("feeds_today", "Feeds Today", "feeds_today"),
    _sensor("diapers_today", "Diapers Today", "diapers_today"),
    _sensor("sleep_today", "Sleep Today", "sleep_total_today"),
    _sensor("contractions_today", "Contractions Today", "contractions_today"),
    HaEntity(
        oid="get_ready", component="sensor", name="Get Ready", unique_id="baby_get_ready",
        template="{{ value_json.checklist_done }}/{{ value_json.checklist_total }}",
        value=_get_ready,
    ),
    _sensor("supplies_low", "Low Supplies", "supplies_low"),
    HaEntity(
        oid="sleeping", component="binary_sensor", name="Sleeping", unique_id="baby_sleeping",
        template="{{ 'ON' if value_json.is_sleeping else 'OFF' }}",
        value=lambda s: None if "is_sleeping" not in s else ("ON" if s["is_sleeping"] else "OFF"),
        device_class="occupancy",
    ),
    # Contraction AI assessment: only while the LLM is on.
    HaEntity(
        oid="contraction_assessment", component="sensor", name="Contraction Assessment",
        unique_id="baby_contraction_assessment", source="assessment",
        template="{{ value_json.text }}", value=lambda a: _text(a.get("text")),
        icon="mdi:timer-sand", when=_ollama,
    ),
    HaEntity(
        oid="contraction_assessment_time", component="sensor",
        name="Contraction Assessment Time", unique_id="baby_contraction_assessment_time",
        source="assessment", template="{{ value_json.time }}",
        value=lambda a: _text(a.get("time")), icon="mdi:clock-outline", when=_ollama,
    ),
    # AI daily summary (SDD-003): only while it is on.
    HaEntity(
        oid="summary", component="sensor", name="Daily Summary", unique_id="baby_summary",
        source="summary", template="{{ value_json.text }}",
        value=lambda m: _text(m.get("text")), icon="mdi:robot-happy-outline", when=_summary,
    ),
    _button("breast", "Breast", "feed", "breast"),
    _button("bottle", "Bottle", "feed", "bottle"),
    _button("solid", "Solid", "feed", "solid"),
    _button("pump_left", "Pump L", "pump", "left"),
    _button("pump_right", "Pump R", "pump", "right"),
    _button("pee", "Pee", "diaper", "pee"),
    _button("poop", "Poop", "diaper", "poop"),
    _button("both", "Both", "diaper", "both"),
    _button("change", "Change", "diaper", "change"),
    _button("sleep_start", "Sleep Start", "sleep", "start"),
    _button("sleep_end", "Sleep End", "sleep", "end"),
    _button("bath", "Bath", "bath", ""),
    _button("medicine", "Medicine", "medicine", ""),
    _button("tummy", "Tummy", "tummy_time", ""),
    # SDD-011: a contraction per intensity, while the Contractions tab is shown.
    _button("contraction_mild", "Contraction Mild", "contraction", "mild",
            when=_contractions_shown, clear_when_off=True),
    _button("contraction_medium", "Contraction Medium", "contraction", "medium",
            when=_contractions_shown, clear_when_off=True),
    _button("contraction_intense", "Contraction Intense", "contraction", "intense",
            when=_contractions_shown, clear_when_off=True),
]


def discovery_config(ent: HaEntity, common: dict, state_topics: dict, event_topic: str) -> dict:
    """The MQTT discovery config for one entity, as published since 2026.1."""
    if ent.component == "button":
        return {
            "name": ent.name,
            "unique_id": ent.unique_id,
            "command_topic": event_topic,
            "payload_press": json.dumps(ent.press),
            **common,
        }
    cfg = {
        "name": ent.name,
        "unique_id": ent.unique_id,
        "state_topic": state_topics[ent.source],
        "value_template": ent.template,
    }
    if ent.icon:
        cfg["icon"] = ent.icon
    cfg.update(common)
    if ent.unit:
        cfg["unit_of_measurement"] = ent.unit
    if ent.device_class:
        cfg["device_class"] = ent.device_class
    return cfg


async def announce(cfg, host: str) -> bool:
    """Tell Home Assistant, through the Supervisor, where this add-on answers.

    Home Assistant then offers the HMS Baby Remote integration under
    Discovered, with the address filled in. Only the add-on can do this (it
    needs the Supervisor token, and `host` comes from the Supervisor's own
    /addons/self/info); standalone, the user types the address. A failure is
    logged and changes nothing else.
    """
    if not getattr(cfg, "supervisor_token", None) or not host:
        return False
    import httpx

    headers = {"Authorization": f"Bearer {cfg.supervisor_token}"}
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post("http://supervisor/discovery", headers=headers, json={
                "service": DISCOVERY_SERVICE, "config": {"host": host, "port": PORT}})
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}")
    except Exception as e:
        log.warning("Home Assistant discovery failed (%s: %s); the integration can still "
                    "be added by address", type(e).__name__, e)
        return False
    log.info("announced to Home Assistant as %s at http://%s:%s", DISCOVERY_SERVICE, host, PORT)
    return True


def _read_version() -> str:
    """The add-on's version, from the VERSION file the image carries."""
    here = Path(__file__).resolve().parent
    for p in (here.parent / "VERSION", here / "VERSION"):
        with contextlib.suppress(OSError):
            return p.read_text().strip()
    return ""


class HaHub:
    """Serves the watch route and keeps who owns the tracker in Home Assistant."""

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.version = _read_version()
        self._clients: set = set()
        self._payloads: dict[str, dict] = {"state": {}, "assessment": {}, "summary": {}}
        self._sent: dict[str, Any] = {}
        self._server_id: str | None = None
        self.owner: dict | None = self._load_owner()
        self.last_hello: dict | None = None

    # -- identity ------------------------------------------------------------

    @property
    def server_id(self) -> str:
        """A random id for this install, minted once in the data directory.

        Separate from the hosted-summary install token: this one goes to Home
        Assistant as the config entry's unique id, that one to a rate limiter.
        """
        if self._server_id:
            return self._server_id
        p = Path(self.cfg.data_dir) / "server_id"
        sid = None
        with contextlib.suppress(OSError):
            sid = p.read_text().strip() if p.exists() else None
        if not sid:
            sid = "baby_" + uuid.uuid4().hex[:12]
            with contextlib.suppress(OSError):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(sid)
        self._server_id = sid
        return sid

    # -- the entity set ------------------------------------------------------

    def shown(self) -> list[HaEntity]:
        return [e for e in ENTITIES if e.when(self.cfg)]

    def _state_of(self, ent: HaEntity) -> Any:
        if ent.value is None:
            return None
        payload = self._payloads.get(ent.source) or {}
        if not payload:
            return None
        return ent.value(payload)

    def snapshot(self) -> dict:
        entities = []
        for ent in self.shown():
            desc = {"uid": ent.unique_id, "component": ent.component, "name": ent.name,
                    "device": DEVICE_ID}
            if ent.device_class:
                desc["device_class"] = ent.device_class
            if ent.unit:
                desc["unit"] = ent.unit
            if ent.icon:
                desc["icon"] = ent.icon
            if ent.component == "binary_sensor":
                desc["on"], desc["off"] = "ON", "OFF"
            if ent.component == "button":
                desc["press"] = {"method": "POST", "path": "/api/event", "body": ent.press}
            else:
                desc["state"] = self._state_of(ent)
            entities.append(desc)
        return {
            "t": "snapshot",
            "server": {"id": self.server_id, "name": "Baby Tracker", "version": self.version},
            "devices": [{"id": DEVICE_ID, "name": DEVICE["name"],
                         "manufacturer": DEVICE["manufacturer"], "model": DEVICE["model"],
                         "sw_version": self.version}],
            "entities": entities,
            "actions": [],
        }

    # -- changes in --------------------------------------------------------

    async def update(self, source: str, payload: dict) -> None:
        """A new baby/state, assessment or summary: send what it changed."""
        self._payloads[source] = dict(payload or {})
        for ent in self.shown():
            if ent.source != source or ent.component == "button":
                continue
            state = self._state_of(ent)
            if self._sent.get(ent.unique_id, object()) == state:
                continue
            self._sent[ent.unique_id] = state
            await self._send({"t": "state", "uid": ent.unique_id, "state": state})

    async def fire(self, kind: str, data: dict) -> None:
        """A logged event (`event`) or an alert (`alert`), for Home Assistant events."""
        await self._send({"t": kind, "data": data})

    async def _send(self, frame: dict) -> None:
        if not self._clients:
            return
        text = json.dumps(frame)
        for ws in list(self._clients):
            try:
                await ws.send_text(text)
            except Exception as e:  # a dead socket is dropped, never fatal
                log.debug("watch client dropped: %s", e)
                self._clients.discard(ws)

    # -- the websocket -------------------------------------------------------

    async def serve(self, ws) -> None:
        """One watch connection: the snapshot, then frames until it closes."""
        await ws.accept()
        snap = self.snapshot()
        for ent in snap["entities"]:
            if "state" in ent:
                self._sent[ent["uid"]] = ent["state"]
        await ws.send_text(json.dumps(snap))
        self._clients.add(ws)
        log.info("Home Assistant watch connected (%d open)", len(self._clients))
        try:
            while True:
                text = await ws.receive_text()
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("t") == "hello":
                    self.last_hello = {k: msg.get(k) for k in ("ha_id", "version")}
                elif msg.get("t") == "ping":
                    await ws.send_text(json.dumps({"t": "pong", "seq": msg.get("seq")}))
        except Exception:  # WebSocketDisconnect and friends: the client went away
            pass
        finally:
            self._clients.discard(ws)
            log.info("Home Assistant watch closed (%d open)", len(self._clients))

    # -- the owner (SDD-013 D4) -----------------------------------------------

    @property
    def _owner_path(self) -> Path:
        return Path(self.cfg.data_dir) / "ha_owner.json"

    def _load_owner(self) -> dict | None:
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(self._owner_path.read_text())
            if isinstance(data, dict) and data.get("ha_id"):
                return data
        return None

    def _save_owner(self) -> None:
        with contextlib.suppress(OSError):
            if self.owner is None:
                self._owner_path.unlink(missing_ok=True)
            else:
                self._owner_path.parent.mkdir(parents=True, exist_ok=True)
                self._owner_path.write_text(json.dumps(self.owner))

    @property
    def owned(self) -> bool:
        return self.owner is not None

    def claim(self, ha_id: str, name: str) -> dict | None:
        """Take the tracker for this Home Assistant. Returns the other owner on a clash."""
        if self.owner and self.owner.get("ha_id") != ha_id:
            return self.owner
        self.owner = {"ha_id": ha_id, "name": name or "Home Assistant"}
        self._save_owner()
        return None

    def release(self, ha_id: str | None) -> bool:
        """Give the tracker back to MQTT. False when someone else owns it."""
        if self.owner is None:
            return True
        if ha_id and self.owner.get("ha_id") != ha_id:
            return False
        self.owner = None
        self._save_owner()
        return True
