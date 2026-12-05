"""Baby Tracker — FastAPI app (Ingress UI + REST API + MQTT bridge).

A single funnel, `ingest_and_broadcast`, is shared by the REST API and the MQTT
subscriber so every event path behaves identically: store -> (arm pump/feed) ->
publish MQTT state/alerts. Phone notifications are MQTT-based (HA automations
reacting to `baby/event`/`baby/alert`), not a built-in Supervisor-proxy push
(removed, see CHANGELOG - the Supervisor token this needed is unreliable).
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import logging
import time
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Body, FastAPI, WebSocket
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import assessment, display, ha, i18n, ingest, llm, summary, supplies
from .config import Config
from .db import Database, EXPORT_TABLES, default_checklist
from .mqtt import MqttBridge
from .scheduler import Reminders
from .stats import compute
from .timefmt import normalize as normalize_time_format

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("baby")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

# How long to wait before asking the Supervisor for the add-on slug again after
# it would not answer. Long enough that a permanently tokenless install is not
# hammering it on every 30s poll, short enough that a Supervisor which comes back
# is picked up without an add-on restart.
SLUG_RETRY_SECONDS = 300


class NoCacheStaticFiles(StaticFiles):
    """Serve the SPA with `Cache-Control: no-cache` so the browser revalidates
    every asset. Without this, an updated add-on keeps serving the old cached
    app.js/index.html until the browser cache expires — users see the stale UI
    after an update until they manually clear the cache. `no-cache` still allows
    efficient 304s via ETag, so it's cheap.
    """

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


class EventIn(BaseModel):
    event_type: str
    event_subtype: str | None = None
    note: str | None = None
    logged_at: str | None = None  # ISO8601; backfill a missed event. Omit for now().
    value: float | None = None    # numeric reading (temperature/weight/length/…)
    value_unit: str | None = None


class EventPatch(BaseModel):
    # Only the fields actually sent are applied (see model_fields_set). `logged_at`
    # is the headline use: fix the time of an event logged late.
    logged_at: str | None = None
    note: str | None = None
    event_subtype: str | None = None


class NoteIn(BaseModel):
    message: str
    special: bool = False


# Fields a client may set on a supply (create + patch); server-managed columns
# (low_notified/created_at/updated_at/last_refill_at) are excluded.
_SUPPLY_EDITABLE = (
    "category", "name", "brand", "type", "quantity", "unit", "low_threshold",
    "refill_days", "consume_event_type", "consume_event_subtype", "consume_amount",
)


class SupplyIn(BaseModel):
    category: str = "other"
    name: str
    brand: str | None = None
    type: str | None = None
    quantity: float = 0
    unit: str | None = None
    low_threshold: float | None = None
    refill_days: int | None = None
    consume_event_type: str | None = None
    consume_event_subtype: str | None = None
    consume_amount: float = 1


class SupplyPatch(BaseModel):
    category: str | None = None
    name: str | None = None
    brand: str | None = None
    type: str | None = None
    quantity: float | None = None
    unit: str | None = None
    low_threshold: float | None = None
    refill_days: int | None = None
    consume_event_type: str | None = None
    consume_event_subtype: str | None = None
    consume_amount: float | None = None


class AdjustIn(BaseModel):
    delta: float | None = None  # relative change (+/-)
    set: float | None = None    # absolute value


class RefillIn(BaseModel):
    quantity: float | None = None  # new stock level; omit to keep current


class ReminderIn(BaseModel):
    """A repeating reminder series ("Tylenol every 6h").

    `mode="interval"` uses `interval_min`; `mode="daily"` uses `at_time`
    ("HH:MM", in the add-on's timezone). `stop_at` (ISO8601) ends the series;
    omit it to keep going until it is stopped by hand. `event_type` /
    `event_subtype` record the journal row it was armed from (informational).
    """
    title: str
    mode: str = "interval"
    interval_min: int | None = None
    at_time: str | None = None
    stop_at: str | None = None
    event_type: str | None = None
    event_subtype: str | None = None


class ReminderPatch(BaseModel):
    title: str | None = None
    mode: str | None = None
    interval_min: int | None = None
    at_time: str | None = None
    stop_at: str | None = None
    enabled: bool | None = None


class OwnerIn(BaseModel):
    """The Home Assistant taking the tracker over from MQTT (SDD-013 D4)."""
    ha_id: str
    name: str | None = None


class ChecklistIn(BaseModel):
    label: str


class ChecklistPatch(BaseModel):
    label: str | None = None
    done: bool | None = None
    position: int | None = None


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or Config.load()
    db = Database(cfg.db_path, cfg.timezone, cfg.database_url, cfg.time_format)
    hub = ha.HaHub(cfg)
    mqtt = MqttBridge(cfg, db, hub)
    reminders = Reminders(cfg, mqtt=mqtt, db=db)

    async def state_stats() -> dict:
        """Event stats (baby/state) enriched with cross-tab roll-up counts so the
        new HA discovery sensors (contractions, get-ready, low supplies) work."""
        stats = compute(await db.recent(200), cfg.timezone)["stats"]
        items = await db.list_checklist()
        sups = supplies.annotate_list(await db.list_supplies())
        stats["checklist_done"] = sum(1 for i in items if i["done"])
        stats["checklist_total"] = len(items)
        stats["supplies_low"] = sum(1 for s in sups if s["is_low"])
        stats["supplies_due"] = sum(1 for s in sups if s["is_due"])
        return stats

    async def publish_state_now() -> None:
        await mqtt.publish_state(await state_stats())

    _token = {"v": None}

    def install_token() -> str:
        """Stable random per-install id (for hosted-summary rate-limiting). Not
        PII; minted once and cached in /data/install_token."""
        if _token["v"]:
            return _token["v"]
        tok = None
        p = cfg.data_dir / "install_token"
        try:
            cfg.data_dir.mkdir(parents=True, exist_ok=True)
            tok = p.read_text().strip() if p.exists() else None
        except OSError:
            pass
        if not tok:
            tok = uuid.uuid4().hex
            with contextlib.suppress(OSError):
                p.write_text(tok)
        _token["v"] = tok
        return tok

    # `host` is the add-on's hostname on Home Assistant's internal network, from
    # the same Supervisor answer; the integration is announced at it (SDD-013).
    _slug = {"v": "", "host": "", "next_try": 0.0, "warned": False}

    async def addon_slug() -> str:
        """This add-on's Supervisor slug, for links into its own pages.

        Empty when running standalone, and empty whenever the Supervisor will
        not answer — which happens on real installs even with `hassio_api: true`
        (an add-on is not always given a SUPERVISOR_TOKEN). Everything that uses
        this treats an empty slug as "no link", so the add-on never depends on
        the Supervisor being reachable.

        A failure is retried after a cooldown rather than cached for the life of
        the process, and it is LOGGED. The previous version cached the empty
        string forever behind a bare `suppress(Exception)`, so a token that went
        missing looked exactly like a token that was never there, and nothing
        said so: the Configuration link and the reminder deep link were both
        quietly dead with no way to tell why.
        """
        if _slug["v"]:
            return _slug["v"]
        now = time.monotonic()
        if now < _slug["next_try"]:
            return ""
        _slug["next_try"] = now + SLUG_RETRY_SECONDS

        def _miss(msg, *args):
            # Say it once at WARNING, then keep it out of the log every retry.
            log.log(logging.WARNING if not _slug["warned"] else logging.DEBUG,
                    "add-on slug unresolved (links into the add-on are omitted): " + msg,
                    *args)
            _slug["warned"] = True
            return ""

        if not cfg.supervisor_token:
            return _miss("no Supervisor token in the environment")
        import httpx
        try:
            async with httpx.AsyncClient(timeout=8) as c:
                r = await c.get("http://supervisor/addons/self/info",
                                headers={"Authorization": f"Bearer {cfg.supervisor_token}"})
        except Exception as e:
            return _miss("%s: %s", type(e).__name__, e)
        if r.status_code >= 400:
            return _miss("supervisor /addons/self/info returned HTTP %s", r.status_code)
        try:
            info = (r.json() or {}).get("data") or {}
        except ValueError as e:
            return _miss("supervisor /addons/self/info gave no JSON: %s", e)
        slug = info.get("slug") or ""
        if not slug:
            return _miss("supervisor /addons/self/info carried no slug")
        _slug["v"] = slug
        _slug["host"] = info.get("hostname") or ""
        _slug["warned"] = False
        log.info("add-on slug resolved: %s", slug)
        return slug

    async def reminder_deep_link(rid: int) -> str | None:
        """Where a reminder alert should take you (SDD-008).

        `/<slug>` is the add-on's Ingress panel. NOT `/hassio/ingress/<slug>`,
        which 404s. The fragment only helps outside Ingress: the panel iframes
        `/api/hassio_ingress/<session>/` and does not pass a fragment through, so
        the UI cannot rely on it — see `focusLinkedReminder` in web/app.js, which
        falls back to the series that just fired.
        """
        slug = await addon_slug()
        return f"/{slug}#reminder={int(rid)}" if slug else None

    reminders.deep_link = reminder_deep_link

    async def auto_summary() -> None:
        with contextlib.suppress(summary.CapReached):
            try:
                await summary.generate(db, cfg, mqtt, install_token(), source="auto")
            except Exception as e:  # never let a bad LLM call kill the scheduler
                log.warning("auto summary failed: %s", e)

    async def ingest_and_broadcast(event_type, event_subtype=None, note=None,
                                   source="api", logged_at=None,
                                   value=None, value_unit=None,
                                   reminder_id=None):
        row = await ingest.create_event(db, cfg, event_type, event_subtype, note,
                                        logged_at, value, value_unit, reminder_id)
        # The dose a series asked for was just given: restart its countdown from
        # now, so "every 6h" means six hours from this record (SDD-008). Only a
        # row carrying the series id counts, so two medicine series never reset
        # each other, and a backfilled past dose never moves a live countdown.
        if logged_at is None and reminder_id is not None:
            await reminders.reanchor_series(int(reminder_id))
        # Reminders are "X minutes from now" — only arm for live events, never for
        # a backfilled past event (logged_at set).
        if logged_at is None and event_type == "pump":
            reminders.arm_pump(row.get("event_subtype") or "?")
        elif logged_at is None and event_type == "feed":
            reminders.arm_feed(row.get("event_subtype") or "")
        # Auto-decrement supplies whose consume rule matches this LIVE event
        # (backfilled past events don't consume — SDD-002 §4.1). Fire a one-shot
        # low reminder for any item that just crossed its threshold.
        if logged_at is None and event_type != "supply":
            for s in await supplies.apply_consumption(db, event_type, row.get("event_subtype")):
                await reminders.fire_supply_reminder(s, ["low"])
        await publish_state_now()
        # Refresh the device OLED rows + alert flag immediately (don't wait for
        # the 60s poll) when a feed/pump just changed the "ago" math.
        if event_type in ("feed", "pump"):
            await reminders.refresh_display()
        # Fire the stored event on MQTT (`baby/event`) so HA automations can
        # trigger on it and notify phones — for every source (web UI, app REST,
        # or the remote).
        await mqtt.publish_event({**row, "source": source})
        # Server-side fever alert: a LIVE temperature at/above the threshold fires
        # on the unified baby/alert bus (mirrors the UI's fever badge).
        if logged_at is None and event_type == "temperature" and value is not None:
            c = (value - 32) * 5 / 9 if (value_unit and "F" in value_unit) else value
            if c >= cfg.fever_threshold_c:
                # SDD-010: in the alert's language, like every other alert
                lang = display.device_lang(cfg)
                ft = "🌡️ " + i18n.t("alert.feverTitle", lang, cfg.data_dir)
                fm = i18n.t("alert.feverMsg", lang, cfg.data_dir,
                            value=ingest._fmt_value(value, value_unit))
                await mqtt.publish_alert("fever", ft, fm, {"value": value, "unit": value_unit})
        # Contraction AI assessment (n8n "Contraction AI Assessment" webhook).
        # No-op unless ollama_enabled; runs after the event is stored so the
        # 2h window includes it. Fire-and-forget so a slow LLM never blocks the
        # event response.
        if event_type == "contraction" and cfg.ollama_enabled:
            asyncio.create_task(assessment.maybe_assess(cfg, db, mqtt))
        log.info("event[%s] %s/%s -> #%s", source, event_type,
                 row.get("event_subtype") or "", row["id"])
        return row

    async def rebroadcast():
        """Recompute + republish state and refresh the device OLED after an edit
        or delete. No `baby/event` fire / notify — those are for new events only."""
        await publish_state_now()
        await reminders.refresh_display()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        # The Get Ready seeds follow the `language` option (English under
        # "auto"): a Dutch household should not start with "Car seat installed".
        await db.init(seed=default_checklist(display.device_lang(cfg), cfg.data_dir))
        reminders.start()
        # Re-arm the stored reminder series (the jobs live in memory only, so an
        # add-on restart would otherwise silently drop every armed series).
        await reminders.load_series()
        # Daily AI summary cron (SDD-003) — only when enabled and scheduled.
        if cfg.summary_enabled and int(cfg.summary_hour) > 0:
            reminders.sched.add_job(
                auto_summary, "cron", hour=int(cfg.summary_hour), minute=0,
                timezone=cfg.timezone, id="summary_auto", replace_existing=True,
            )
        mqtt.on_event = ingest_and_broadcast

        async def on_reminder_action(action, rid, minutes=None):
            """Act on a reminder notification's buttons (SDD-008)."""
            if action == "snooze":
                reminders.snooze_series(rid, int(minutes or 15))
                return
            if await log_series_dose(rid) is None:
                log.warning("reminder action for unknown series #%s", rid)

        mqtt.on_reminder_action = on_reminder_action

        async def on_connect():
            # Re-publish retained state + device display on every (re)connect so a
            # broker restart doesn't leave the OLED / HA sensors stale.
            await publish_state_now()
            await reminders.refresh_display()

        mqtt.on_connect = on_connect
        task = asyncio.create_task(mqtt.run())
        # SDD-013: the integration's summary sensor starts from the last summary,
        # not empty until the next one is written.
        if cfg.summary_enabled:
            with contextlib.suppress(Exception):
                latest = await db.latest_summary()
                if latest:
                    await hub.update("summary", {"text": latest.get("text"),
                                                 "source": latest.get("source")})
        with contextlib.suppress(Exception):
            await publish_state_now()
            await reminders.refresh_display()
        async def announce_when_known():
            """Offer the integration in Home Assistant (add-on only; no-op
            standalone). Waits out a Supervisor that does not answer yet, on
            the slug lookup's own cooldown."""
            if not cfg.supervisor_token:
                return
            while not await addon_slug():
                await asyncio.sleep(SLUG_RETRY_SECONDS)
            await ha.announce(cfg, _slug["host"])

        announce = asyncio.create_task(announce_when_known())
        try:
            yield
        finally:
            reminders.shutdown()
            announce.cancel()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Baby Tracker", lifespan=lifespan)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/api/log")
    async def get_log():
        result = compute(await db.recent(200), cfg.timezone)
        # Cross-table extras for the summary dashboard (checklist progress +
        # supply alerts) — small tables, cheap to include on each poll.
        items = await db.list_checklist()
        sups = supplies.annotate_list(await db.list_supplies())
        result["summary_extras"] = {
            "checklist": {"done": sum(1 for i in items if i["done"]), "total": len(items)},
            "supplies": {
                "low": [s["name"] for s in sups if s["is_low"]],
                "due": [s["name"] for s in sups if s["is_due"]],
            },
        }
        return result

    @app.post("/api/event")
    async def post_event(ev: EventIn):
        row = await ingest_and_broadcast(
            ev.event_type, ev.event_subtype, ev.note, "api", ev.logged_at,
            ev.value, ev.value_unit,
        )
        return {"ok": True, "event": row}

    @app.patch("/api/event/{event_id}")
    async def patch_event(event_id: int, ev: EventPatch):
        if not await db.get_event(event_id):
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        fields = ev.model_fields_set
        kwargs = {}
        # logged_at is NOT NULL — only apply when a real timestamp is sent.
        if "logged_at" in fields and ev.logged_at:
            kwargs["logged_at"] = ev.logged_at
        if "note" in fields:
            kwargs["note"] = ev.note
        if "event_subtype" in fields:
            kwargs["event_subtype"] = ev.event_subtype
        row = await db.update_event(event_id, **kwargs)
        await rebroadcast()
        log.info("event edited -> #%s %s", event_id, sorted(kwargs))
        return {"ok": True, "event": row}

    @app.delete("/api/event/{event_id}")
    async def delete_event(event_id: int):
        if not await db.delete_event(event_id):
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        await rebroadcast()
        log.info("event deleted -> #%s", event_id)
        return {"ok": True}

    @app.post("/api/note")
    async def post_note(n: NoteIn):
        text = ("⭐ " + n.message) if n.special else n.message
        row = await ingest_and_broadcast("note", None, text, "api")
        return {"ok": True, "event": row}

    @app.post("/api/reset")
    async def post_reset():
        await db.reset()
        await publish_state_now()
        return {"ok": True}

    # --- backup / restore (issue #5) --------------------------------------
    @app.get("/api/export")
    async def get_export():
        data = await db.export_all()
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
        return JSONResponse(
            data,
            headers={"Content-Disposition":
                     f'attachment; filename="baby-tracker-backup-{stamp}.json"'},
        )

    @app.post("/api/import")
    async def post_import(payload: dict = Body(...)):
        tables = payload.get("tables")
        if not isinstance(tables, dict) or not (set(tables) & set(EXPORT_TABLES)):
            return JSONResponse({"ok": False, "error": "not a Baby Tracker backup file"},
                                status_code=400)
        counts = await db.import_all(tables, replace=True)
        # A restore replaces the reminder rows, so the armed jobs (which mirror
        # them) have to be rebuilt from the new set.
        reminders.clear_series()
        await reminders.load_series()
        await publish_state_now()
        return {"ok": True, "restored": counts}

    # --- UI config (which tab to open on, etc.) ----------------------------
    @app.get("/api/config")
    async def get_config():
        valid = {"get_ready", "baby", "contractions", "health", "growth", "supplies"}
        hidden = list(cfg.hidden_modules or [])
        tab = cfg.default_tab if cfg.default_tab in valid else "baby"
        # Landing on a hidden tab would open the app to a blank screen.
        if "tab." + tab in hidden:
            tab = "baby"
        system = cfg.measurement_system if cfg.measurement_system in ("imperial", "metric") else "imperial"
        return {"default_tab": tab, "fever_threshold_c": cfg.fever_threshold_c,
                "measurement_system": system, "summary_enabled": cfg.summary_enabled,
                "timezone": cfg.timezone, "language": cfg.language,
                # SDD-010: what alerts, the remote and summaries are written in
                "server_language": display.device_lang(cfg),
                "hidden_modules": hidden,
                "time_format": normalize_time_format(cfg.time_format),
                "addon_slug": await addon_slug(),
                # SDD-013: what the HMS Baby Remote integration checks at setup
                "server_id": hub.server_id, "version": hub.version,
                "features": ha.FEATURES}

    # --- Home Assistant integration (SDD-013) ------------------------------
    @app.websocket("/api/ha/watch")
    async def ha_watch(ws: WebSocket):
        await hub.serve(ws)

    @app.get("/api/ha/owner")
    async def get_ha_owner():
        return {"owner": hub.owner}

    @app.put("/api/ha/owner")
    async def put_ha_owner(body: OwnerIn):
        """The integration takes the tracker over: MQTT discovery is cleared.

        Refused while MQTT is set up but its broker is away, because the
        configs could not be cleared and Home Assistant would show each entity
        twice. The Baby Remote and the other baby/* topics are not touched.
        """
        if mqtt.enabled and not mqtt.connected:
            return JSONResponse({"error": "The MQTT broker is not reachable, so the MQTT "
                                 "entities cannot be removed yet. Try again shortly."},
                                status_code=503)
        other = hub.claim(body.ha_id, body.name or "")
        if other:
            return JSONResponse({"error": f"Already set up in {other.get('name')}",
                                 "owner": other.get("name")}, status_code=409)
        await mqtt.refresh_discovery()
        log.info("Home Assistant %s took over from MQTT discovery", hub.owner.get("name"))
        return {"owner": hub.owner}

    @app.delete("/api/ha/owner")
    async def delete_ha_owner(body: dict = Body(default={})):
        """The integration was removed: MQTT discovery comes back."""
        if not hub.release(body.get("ha_id")):
            return JSONResponse({"error": "owned by another Home Assistant"}, status_code=409)
        await mqtt.refresh_discovery()
        log.info("Home Assistant integration released the tracker; MQTT discovery is back")
        return {"owner": None}

    # --- AI daily summary (SDD-003) ---------------------------------------
    @app.get("/api/summary")
    async def get_summary():
        day = dt.datetime.now(dt.timezone.utc).astimezone(ZoneInfo(cfg.timezone)).strftime("%Y-%m-%d")
        used = await db.count_summaries_today(day)
        return {
            "enabled": cfg.summary_enabled,
            "latest": await db.latest_summary(),
            "used_today": used,
            "cap": cfg.summary_daily_cap,
            "can_generate": cfg.summary_enabled and used < cfg.summary_daily_cap,
        }

    @app.post("/api/summary")
    async def post_summary():
        if not cfg.summary_enabled:
            return JSONResponse({"ok": False, "error": "disabled"}, status_code=400)
        try:
            row = await summary.generate(db, cfg, mqtt, install_token(), source="manual")
        except (summary.CapReached, llm.CapError):
            return JSONResponse({"ok": False, "error": "cap"}, status_code=429)
        except llm.ProviderError as e:
            return JSONResponse({"ok": False, "error": "provider", "detail": str(e)[:200]},
                                status_code=502)
        return {"ok": True, "summary": row}

    # --- growth trends (weight / length / head circumference) --------------
    @app.get("/api/growth")
    async def get_growth():
        metrics = ("weight", "length", "head_circumference")
        return {m: await db.metric_series(m, 30) for m in metrics}

    # --- supplies ----------------------------------------------------------
    @app.get("/api/supplies")
    async def list_supplies():
        return {"supplies": supplies.annotate_list(await db.list_supplies())}

    @app.post("/api/supplies")
    async def create_supply(s: SupplyIn):
        row = await db.insert_supply(s.model_dump())
        return {"ok": True, "supply": supplies.annotate(row)}

    @app.patch("/api/supplies/{sid}")
    async def patch_supply(sid: int, s: SupplyPatch):
        if not await db.get_supply(sid):
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        fields = {k: getattr(s, k) for k in s.model_fields_set if k in _SUPPLY_EDITABLE}
        row = await db.update_supply(sid, **fields)
        if "quantity" in fields or "low_threshold" in fields:
            row = await supplies.reconcile_low_flag(db, sid)
        return {"ok": True, "supply": supplies.annotate(row)}

    @app.post("/api/supplies/{sid}/adjust")
    async def adjust_supply(sid: int, a: AdjustIn):
        cur = await db.get_supply(sid)
        if not cur:
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        if a.set is not None:
            new_qty = max(0.0, a.set)
        else:
            new_qty = max(0.0, (cur.get("quantity") or 0) + (a.delta or 0))
        await db.update_supply(sid, quantity=new_qty)
        row = await supplies.reconcile_low_flag(db, sid)
        return {"ok": True, "supply": supplies.annotate(row)}

    @app.post("/api/supplies/{sid}/refill")
    async def refill_supply(sid: int, r: RefillIn):
        cur = await db.get_supply(sid)
        if not cur:
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        import datetime as _dt
        kwargs = {"last_refill_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                  "low_notified": 0}
        if r.quantity is not None:
            kwargs["quantity"] = max(0.0, r.quantity)
        row = await db.update_supply(sid, **kwargs)
        # Log the refill to the shared journal (also fires baby/event).
        await ingest_and_broadcast("supply", cur.get("category"),
                                   f"Refilled {cur.get('name')}", "api")
        return {"ok": True, "supply": supplies.annotate(row)}

    @app.delete("/api/supplies/{sid}")
    async def remove_supply(sid: int):
        if not await db.delete_supply(sid):
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        return {"ok": True}

    # --- reminder series (SDD-007) ----------------------------------------
    # "Remind me every 6h" armed from a journal row. The DB row is the source of
    # truth and the APScheduler job mirrors it, so every write re-arms the job.
    def _decorate(row: dict) -> dict:
        out = dict(row)
        out["enabled"] = bool(row.get("enabled"))
        out["next_run"] = reminders.series_next_run(row["id"]) if out["enabled"] else None
        return out

    def _validate_series(mode: str, interval_min, at_time) -> str | None:
        if mode not in ("interval", "daily"):
            return "mode must be interval or daily"
        if mode == "interval":
            if not interval_min or int(interval_min) < 1:
                return "interval_min must be at least 1 minute"
        else:
            try:
                h, m = (int(x) for x in str(at_time or "").split(":")[:2])
            except (ValueError, TypeError):
                return "at_time must be HH:MM"
            if not (0 <= h <= 23 and 0 <= m <= 59):
                return "at_time must be HH:MM"
        return None

    @app.get("/api/reminders")
    async def list_reminders():
        return {"reminders": [_decorate(r) for r in await db.list_reminders()]}

    @app.post("/api/reminders")
    async def create_reminder(r: ReminderIn):
        if not (r.title or "").strip():
            return JSONResponse({"ok": False, "error": "title required"}, status_code=400)
        err = _validate_series(r.mode, r.interval_min, r.at_time)
        if err:
            return JSONResponse({"ok": False, "error": err}, status_code=400)
        row = await db.insert_reminder(r.model_dump())
        # Start the worker immediately — no restart, no waiting for a poll.
        reminders.schedule_series(row)
        log.info("reminder series #%s armed: %s", row["id"], row.get("title"))
        return {"ok": True, "reminder": _decorate(row)}

    @app.patch("/api/reminders/{rid}")
    async def patch_reminder(rid: int, r: ReminderPatch):
        cur = await db.get_reminder(rid)
        if not cur:
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        fields = r.model_fields_set
        kwargs = {}
        for name in ("title", "mode", "interval_min", "at_time", "stop_at"):
            if name in fields:
                kwargs[name] = getattr(r, name)
        if "enabled" in fields and r.enabled is not None:
            kwargs["enabled"] = 1 if r.enabled else 0
        merged = {**cur, **kwargs}
        err = _validate_series(merged.get("mode") or "interval",
                               merged.get("interval_min"), merged.get("at_time"))
        if err:
            return JSONResponse({"ok": False, "error": err}, status_code=400)
        # Restarting the clock on a schedule change is deliberate: switching
        # "every 6h" to "every 4h" means 4h from this moment, not from the dose
        # that started the series. Same for switching a paused series back on.
        if ({"mode", "interval_min", "at_time"} & set(kwargs)) or kwargs.get("enabled"):
            kwargs["start_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        row = await db.update_reminder(rid, **kwargs)
        reminders.schedule_series(row)
        return {"ok": True, "reminder": _decorate(row)}

    async def log_series_dose(rid: int) -> dict | None:
        """Log the record a series is asking for, tagged with the series id.

        Shared by the REST endpoint and the MQTT action topic (the phone's
        "Log it" button). The tag is what re-anchors the countdown, so this is
        the one path that both records the dose and resets the clock.
        Returns None when the series is gone.
        """
        row = await db.get_reminder(rid)
        if not row:
            return None
        return await ingest_and_broadcast(
            row.get("event_type") or "medicine",
            row.get("event_subtype"),
            row.get("title"),
            source="reminder",
            reminder_id=int(rid),
        )

    @app.post("/api/reminders/{rid}/log")
    async def log_reminder(rid: int):
        """Record the dose and restart the countdown (SDD-008)."""
        event = await log_series_dose(rid)
        if event is None:
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        return {"ok": True, "event": event,
                "next_run": reminders.series_next_run(rid)}

    @app.post("/api/reminders/{rid}/snooze")
    async def snooze_reminder(rid: int, minutes: int = 15):
        """Push the next alert out without logging anything (SDD-008)."""
        if not await db.get_reminder(rid):
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        return {"ok": True, "next_run": reminders.snooze_series(rid, minutes)}

    @app.delete("/api/reminders/{rid}")
    async def remove_reminder(rid: int):
        if not await db.delete_reminder(rid):
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        reminders.unschedule_series(rid)
        return {"ok": True}

    # --- Get Ready checklist ----------------------------------------------
    @app.get("/api/checklist")
    async def get_checklist():
        return {"items": await db.list_checklist()}

    @app.post("/api/checklist")
    async def add_checklist(c: ChecklistIn):
        row = await db.insert_checklist(c.label)
        return {"ok": True, "item": row}

    @app.patch("/api/checklist/{cid}")
    async def patch_checklist(cid: int, c: ChecklistPatch):
        if not await db.get_checklist_item(cid):
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        kwargs = {}
        fields = c.model_fields_set
        if "label" in fields and c.label is not None:
            kwargs["label"] = c.label
        if "done" in fields and c.done is not None:
            kwargs["done"] = c.done
        if "position" in fields and c.position is not None:
            kwargs["position"] = c.position
        row = await db.update_checklist(cid, **kwargs)
        return {"ok": True, "item": row}

    @app.delete("/api/checklist/{cid}")
    async def remove_checklist(cid: int):
        if not await db.delete_checklist(cid):
            return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
        return {"ok": True}

    @app.post("/api/checklist/reset")
    async def reset_checklist():
        await db.reset_checklist()
        return {"ok": True}

    # --- Translation editor (SDD-004 §3.9) --------------------------------
    # Overrides live in <data_dir>/i18n/, NOT in the image, so a contributor's
    # edits survive an add-on update. Both the SPA and the device path read the
    # merged catalog, so fixing an overlong OLED string here reaches the remote
    # on its next refresh with no rebuild.

    def _known_keys() -> set[str]:
        return {k for k in i18n.shipped("en") if not k.startswith("_")}

    def _validate(overrides: dict) -> tuple[dict, JSONResponse | None]:
        """Server-side gate. The browser's counter is a convenience; this is
        the guarantee."""
        known = _known_keys()
        clean = {}
        for key, val in (overrides or {}).items():
            if key not in known:
                return {}, JSONResponse(
                    {"ok": False, "error": "unknown_key", "key": key},
                    status_code=400)
            if not isinstance(val, str):
                return {}, JSONResponse(
                    {"ok": False, "error": "not_a_string", "key": key},
                    status_code=400)
            if key.startswith("device."):
                folded = i18n._tidy(i18n.ascii_fold(val))
                if not folded.isascii() or len(folded) > i18n.DEVICE_MAX:
                    return {}, JSONResponse(
                        {"ok": False, "error": "device_too_long", "key": key,
                         "length": len(folded), "max": i18n.DEVICE_MAX},
                        status_code=400)
            clean[key] = val
        return clean, None

    def _override_path(lang: str) -> Path:
        d = i18n.override_dir(cfg.data_dir)
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{lang}.json"

    # SDD-010: the language picked in the app's menu becomes the server's, for
    # alerts, the Baby Remote and summaries, unless the add-on option names one.
    @app.put("/api/language")
    async def put_language(body: dict = Body(...)):
        code = body.get("language")
        if code in (None, "", "auto"):
            i18n.set_app_language(cfg.data_dir, None)
        elif code in i18n.available():
            i18n.set_app_language(cfg.data_dir, code)
        else:
            return JSONResponse({"ok": False, "error": "unknown_language"}, status_code=400)
        with contextlib.suppress(Exception):
            await reminders.refresh_display()
        return {"ok": True, "server_language": display.device_lang(cfg)}

    @app.get("/api/i18n/catalog")
    async def i18n_catalog(lang: str = "en"):
        if lang not in i18n.available():
            return JSONResponse({"ok": False, "error": "unknown_language"}, status_code=400)
        en = i18n.shipped("en")
        ship = i18n.shipped(lang)
        over = i18n.overrides(lang, cfg.data_dir)
        rows = []
        for key in en:
            if key.startswith("_"):
                continue
            rows.append({
                "key": key,
                "en": en[key],
                "shipped": ship.get(key),
                "override": over.get(key),
                "effective": over.get(key, ship.get(key, en[key])),
                "is_device": key.startswith("device."),
                "limit": i18n.DEVICE_MAX if key.startswith("device.") else None,
            })
        # `_`-prefixed notes (the device 21-char warning) are not editable rows,
        # but the client re-emits them so an exported file matches the repo's
        # files exactly.
        ship_en = i18n.shipped("en")
        comments = {k: ship.get(k, ship_en.get(k))
                    for k in ship_en if k.startswith("_")}
        return {"lang": lang, "entry": i18n.entry(lang), "rows": rows,
                "comments": comments, "registry": i18n.registry()}

    @app.put("/api/i18n/{lang}")
    async def i18n_save(lang: str, body: dict = Body(...)):
        if lang not in i18n.available():
            return JSONResponse({"ok": False, "error": "unknown_language"}, status_code=400)
        clean, err = _validate(body.get("overrides") or {})
        if err is not None:
            return err
        path = _override_path(lang)
        if clean:
            path.write_text(json.dumps(clean, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        elif path.exists():
            path.unlink()
        i18n.invalidate()
        with contextlib.suppress(Exception):
            await reminders.refresh_display()
        return {"ok": True, "saved": len(clean)}

    @app.delete("/api/i18n/{lang}")
    async def i18n_revert(lang: str, key: str | None = None):
        if lang not in i18n.available():
            return JSONResponse({"ok": False, "error": "unknown_language"}, status_code=400)
        path = _override_path(lang)
        if key:
            current = i18n.overrides(lang, cfg.data_dir)
            current.pop(key, None)
            if current:
                path.write_text(json.dumps(current, ensure_ascii=False, indent=2),
                                encoding="utf-8")
            elif path.exists():
                path.unlink()
        elif path.exists():
            path.unlink()
        i18n.invalidate()
        with contextlib.suppress(Exception):
            await reminders.refresh_display()
        return {"ok": True}

    @app.get("/api/i18n/{lang}/export")
    async def i18n_export(lang: str):
        """A complete catalog, shaped exactly like the files in web/i18n/, so it
        can be dropped into the repo or attached to an issue as-is."""
        if lang not in i18n.available():
            return JSONResponse({"ok": False, "error": "unknown_language"}, status_code=400)
        data = dict(i18n.shipped(lang) or i18n.shipped("en"))
        data.update(i18n.overrides(lang, cfg.data_dir))
        return JSONResponse(
            data,
            headers={"Content-Disposition": f'attachment; filename="{lang}.json"'},
        )

    # The SPA fetches its catalogs as plain files ("i18n/nl.json"). They have to
    # come from the MERGED view: the file under web/i18n/ is the shipped
    # catalog and never carries the /data overrides, so an editor Save was
    # visible in the editor and nowhere else (issue #9). index.json has no
    # override layer and is answered from the registry.
    @app.get("/i18n/{lang}.json")
    async def i18n_catalog_file(lang: str):
        if lang == "index":
            return JSONResponse(i18n.registry(), headers={"Cache-Control": "no-cache"})
        if lang not in i18n.available():
            return JSONResponse({"ok": False, "error": "unknown_language"}, status_code=404)
        return JSONResponse(i18n.load(lang, cfg.data_dir),
                            headers={"Cache-Control": "no-cache"})

    if WEB_DIR.is_dir():
        app.mount("/", NoCacheStaticFiles(directory=str(WEB_DIR), html=True), name="web")
    else:  # dev convenience before the SPA exists
        @app.get("/")
        async def root():
            return JSONResponse({"app": "baby-tracker", "web": "missing"})

    return app


app = create_app()
