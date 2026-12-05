"""Tests for SDD-013: Home Assistant without MQTT, through the HMS Baby Remote integration.

The entity table in app/ha.py feeds both MQTT discovery and the watch route.
The golden file holds the discovery configs as published before SDD-013, so the
move to one table changes nothing for an MQTT user.
"""
import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app import ha
from app.config import Config
from app.main import create_app
from app.mqtt import MqttBridge

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "discovery_golden.json").read_text())

CASES = {
    "default": {},
    "everything_on": {"ollama_enabled": True, "summary_enabled": True},
    "contractions_hidden": {"hidden_modules": ["tab.contractions"]},
}


class FakeClient:
    def __init__(self):
        self.published = {}

    async def publish(self, topic, payload, qos=0, retain=False):
        self.published[topic] = [payload, retain, qos]


def _discovery(cfg, hub=None):
    bridge = MqttBridge(cfg, hub=hub)
    bridge._client = FakeClient()
    asyncio.run(bridge._publish_discovery())
    return bridge._client.published


def _parsed(published):
    """Topic -> parsed config (payload_press parsed too); key order is not a contract."""
    out = {}
    for topic, (payload, retain, qos) in published.items():
        cfg = json.loads(payload) if payload else ""
        if isinstance(cfg, dict) and "payload_press" in cfg:
            cfg["payload_press"] = json.loads(cfg["payload_press"])
        out[topic] = [cfg, retain, qos]
    return out


# -- MQTT discovery is unchanged ------------------------------------------------

def test_discovery_matches_the_pre_sdd013_configs():
    for name, kw in CASES.items():
        assert _parsed(_discovery(Config(**kw))) == _parsed(GOLDEN[name]), name


def test_an_owned_tracker_clears_every_config(tmp_path):
    cfg = Config(data_dir=tmp_path, ollama_enabled=True, summary_enabled=True)
    hub = ha.HaHub(cfg)
    assert hub.claim("ha-1", "Home") is None
    pub = _discovery(cfg, hub)
    assert len(pub) == len(ha.ENTITIES) == 30
    assert all(payload == "" and retain for payload, retain, _ in pub.values())


def test_release_brings_discovery_back(tmp_path):
    cfg = Config(data_dir=tmp_path)
    hub = ha.HaHub(cfg)
    hub.claim("ha-1", "Home")
    assert hub.release("ha-1")
    assert _parsed(_discovery(cfg, hub)) == _parsed(GOLDEN["default"])


# -- the owner ------------------------------------------------------------------

def test_a_second_home_assistant_cannot_claim(tmp_path):
    hub = ha.HaHub(Config(data_dir=tmp_path))
    assert hub.claim("ha-1", "Home") is None
    assert hub.claim("ha-1", "Home") is None  # the same one again is fine
    assert hub.claim("ha-2", "Other")["ha_id"] == "ha-1"
    assert not hub.release("ha-2")
    assert hub.owned


def test_the_owner_survives_a_restart(tmp_path):
    ha.HaHub(Config(data_dir=tmp_path)).claim("ha-1", "Home")
    assert ha.HaHub(Config(data_dir=tmp_path)).owner["ha_id"] == "ha-1"


def test_the_server_id_is_stable(tmp_path):
    first = ha.HaHub(Config(data_dir=tmp_path)).server_id
    assert first.startswith("baby_")
    assert ha.HaHub(Config(data_dir=tmp_path)).server_id == first


# -- entity values match their templates -----------------------------------------

STATS = {
    "last_feed_at": "2026-12-05T13:00:00+00:00", "last_diaper_at": None,
    "last_sleep_at": "", "feeds_today": 7, "diapers_today": 0,
    "sleep_total_today": "5h 10m", "contractions_today": 2,
    "checklist_done": 3, "checklist_total": 6, "supplies_low": 1, "is_sleeping": True,
}


def _by_uid(uid):
    return next(e for e in ha.ENTITIES if e.unique_id == uid)


def test_values_are_what_the_templates_render():
    assert _by_uid("baby_last_feed").value(STATS) == "2026-12-05T13:00:00+00:00"
    assert _by_uid("baby_last_diaper").value(STATS) is None   # {% if %} renders nothing
    assert _by_uid("baby_last_sleep").value(STATS) is None
    assert _by_uid("baby_feeds_today").value(STATS) == "7"
    assert _by_uid("baby_diapers_today").value(STATS) == "0"  # 0 is a value, not empty
    assert _by_uid("baby_sleep_today").value(STATS) == "5h 10m"
    assert _by_uid("baby_get_ready").value(STATS) == "3/6"
    assert _by_uid("baby_supplies_low").value(STATS) == "1"
    assert _by_uid("baby_sleeping").value(STATS) == "ON"
    assert _by_uid("baby_sleeping").value({**STATS, "is_sleeping": False}) == "OFF"


# -- the hub: snapshot and frames -------------------------------------------------

class FakeWs:
    def __init__(self, incoming=()):
        self.sent = []
        self.incoming = list(incoming)
        self.accepted = False

    async def accept(self):
        self.accepted = True

    async def send_text(self, text):
        self.sent.append(json.loads(text))

    async def receive_text(self):
        if not self.incoming:
            raise RuntimeError("closed")
        return self.incoming.pop(0)


def test_snapshot_describes_entities_and_buttons(tmp_path):
    hub = ha.HaHub(Config(data_dir=tmp_path))
    asyncio.run(hub.update("state", STATS))
    snap = hub.snapshot()
    ents = {e["uid"]: e for e in snap["entities"]}
    assert len(ents) == 27  # default install: no assessment, no summary
    assert ents["baby_feeds_today"]["state"] == "7"
    assert ents["baby_last_feed"]["device_class"] == "timestamp"
    assert ents["baby_sleeping"]["state"] == "ON"
    assert ents["baby_btn_breast"]["press"] == {
        "method": "POST", "path": "/api/event",
        "body": {"event_type": "feed", "event_subtype": "breast"},
    }
    assert "state" not in ents["baby_btn_breast"]
    assert snap["devices"][0]["id"] == "baby_tracker"
    assert snap["server"]["id"] == hub.server_id


def test_hidden_contraction_tab_hides_its_buttons(tmp_path):
    hub = ha.HaHub(Config(data_dir=tmp_path, hidden_modules=["tab.contractions"]))
    uids = {e["uid"] for e in hub.snapshot()["entities"]}
    assert "baby_btn_contraction_mild" not in uids
    assert "baby_btn_breast" in uids


def test_watch_sends_snapshot_then_only_changes(tmp_path):
    async def run():
        hub = ha.HaHub(Config(data_dir=tmp_path))
        await hub.update("state", STATS)
        ws = FakeWs([json.dumps({"t": "hello", "ha_id": "ha-1", "version": "1.0.0"}),
                     json.dumps({"t": "ping", "seq": 4})])
        await hub.serve(ws)  # returns when the fake runs out of messages
        assert ws.accepted
        assert ws.sent[0]["t"] == "snapshot"
        assert ws.sent[1] == {"t": "pong", "seq": 4}
        assert hub.last_hello == {"ha_id": "ha-1", "version": "1.0.0"}

        # keep a client connected and push changes
        live = FakeWs()
        hub._clients.add(live)
        await hub.update("state", {**STATS, "feeds_today": 8})
        assert live.sent == [{"t": "state", "uid": "baby_feeds_today", "state": "8"}]
        live.sent.clear()
        await hub.update("state", {**STATS, "feeds_today": 8})  # nothing changed
        assert live.sent == []
        await hub.fire("alert", {"kind": "fever", "title": "t", "message": "m"})
        assert live.sent == [{"t": "alert", "data": {"kind": "fever", "title": "t", "message": "m"}}]

    asyncio.run(run())


def test_publishes_reach_the_hub_without_a_broker(tmp_path):
    async def run():
        cfg = Config(data_dir=tmp_path, summary_enabled=True, ollama_enabled=True)
        hub = ha.HaHub(cfg)
        live = FakeWs()
        hub._clients.add(live)
        bridge = MqttBridge(cfg, hub=hub)  # no _client: MQTT is off
        await bridge.publish_state(STATS)
        await bridge.publish_event({"id": 1, "event_type": "feed"})
        await bridge.publish_alert("fever", "t", "m", {"value": 38.5})
        await bridge.publish_summary("A calm day.", "08:00", "auto")
        await bridge.publish_assessment("Early labor", "09:00")
        kinds = [f["t"] for f in live.sent]
        assert kinds.count("state") >= 9
        assert {"t": "event", "data": {"id": 1, "event_type": "feed"}} in live.sent
        assert {"t": "alert", "data": {"kind": "fever", "title": "t", "message": "m",
                                       "value": 38.5}} in live.sent
        assert {"t": "state", "uid": "baby_summary", "state": "A calm day."} in live.sent
        assert {"t": "state", "uid": "baby_contraction_assessment",
                "state": "Early labor"} in live.sent

    asyncio.run(run())


# -- Supervisor discovery -----------------------------------------------------------

def test_the_add_on_announces_itself_at_its_hostname(tmp_path, monkeypatch):
    calls = []

    class _Resp:
        status_code = 200

        def json(self):
            return {"data": {"slug": "5029f57b_baby_tracker", "hostname": "5029f57b-baby-tracker"}}

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **k):
            calls.append(("GET", url, None))
            return _Resp()

        async def post(self, url, json=None, **k):
            calls.append(("POST", url, json))
            return _Resp()

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    cfg = Config(data_dir=tmp_path, mqtt_host="", supervisor_token="tok")
    with TestClient(create_app(cfg)) as c:
        c.get("/healthz")
    assert ("POST", "http://supervisor/discovery",
            {"service": "hms_baby_remote",
             "config": {"host": "5029f57b-baby-tracker", "port": 8099}}) in calls


def test_standalone_announces_nothing():
    assert asyncio.run(ha.announce(Config(supervisor_token=None), "host")) is False


def test_run_sh_gets_the_container_environment():
    """s6-overlay resets the environment unless the script asks for it back, so
    with `#!/usr/bin/env bashio` the Supervisor token never arrived (found on a
    real install, 2026-12-05) and the add-on could not announce itself."""
    first = (Path(__file__).parent.parent / "run.sh").read_text().splitlines()[0]
    assert first == "#!/usr/bin/with-contenv bashio"


def test_config_yaml_declares_the_discovery_service():
    text = (Path(__file__).parent.parent / "config.yaml").read_text()
    assert "discovery:\n  - " + ha.DISCOVERY_SERVICE in text


# -- the routes -------------------------------------------------------------------

def _client(tmp_path, **kw):
    return TestClient(create_app(Config(data_dir=tmp_path, mqtt_host="", **kw)))


def test_uvicorn_can_serve_the_watch_route():
    """Without a websocket library uvicorn answers every upgrade with 404
    ("No supported WebSocket library detected"), so /api/ha/watch would be dead
    in the add-on while the TestClient tests, which skip uvicorn, still pass.
    Found running the integration's client against the add-on, 2026-12-05."""
    import importlib.util

    reqs = (Path(__file__).parent.parent / "requirements.txt").read_text()
    assert "websockets==" in reqs
    assert importlib.util.find_spec("websockets") is not None


def test_config_lists_the_watch_feature(tmp_path):
    with _client(tmp_path) as c:
        body = c.get("/api/config").json()
    assert "ha_watch" in body["features"]
    assert body["server_id"].startswith("baby_")


def test_owner_routes(tmp_path):
    with _client(tmp_path) as c:
        assert c.get("/api/ha/owner").json() == {"owner": None}
        r = c.put("/api/ha/owner", json={"ha_id": "ha-1", "name": "Home"})
        assert r.status_code == 200 and r.json()["owner"]["ha_id"] == "ha-1"
        r = c.put("/api/ha/owner", json={"ha_id": "ha-2", "name": "Other"})
        assert r.status_code == 409 and r.json()["owner"] == "Home"
        assert c.request("DELETE", "/api/ha/owner", json={"ha_id": "ha-2"}).status_code == 409
        assert c.request("DELETE", "/api/ha/owner", json={"ha_id": "ha-1"}).status_code == 200
        assert c.get("/api/ha/owner").json() == {"owner": None}


def test_watch_route_over_a_real_socket(tmp_path):
    with _client(tmp_path) as c:
        with c.websocket_connect("/api/ha/watch") as ws:
            snap = ws.receive_json()
            assert snap["t"] == "snapshot"
            assert any(e["uid"] == "baby_feeds_today" for e in snap["entities"])
            ws.send_json({"t": "ping", "seq": 1})
            assert ws.receive_json() == {"t": "pong", "seq": 1}
            # a logged event arrives as a state change and an event frame
            assert c.post("/api/event", json={"event_type": "feed",
                                              "event_subtype": "breast"}).status_code == 200
            frames = []
            while True:
                f = ws.receive_json()
                frames.append(f)
                if f["t"] == "event":
                    break
            assert {"t": "state", "uid": "baby_feeds_today", "state": "1"} in frames
            assert frames[-1]["data"]["event_type"] == "feed"
