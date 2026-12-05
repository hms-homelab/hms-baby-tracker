"""Tests for SDD-010: Home Assistant alerts speak the language picked in the app.

Covers the server language's precedence (add-on option, then the app's pick,
then English), PUT /api/language, and every alert that used to stay English:
the feed subtype, the pump side, fever and supply reminders.
"""
import asyncio

import pytest
from fastapi.testclient import TestClient

from app import display, i18n, supplies
from app.config import Config
from app.main import create_app
from app.scheduler import Reminders


class FakeMqtt:
    def __init__(self):
        self.alerts = []

    async def publish_alert(self, kind, title, message, extra=None):
        self.alerts.append({"kind": kind, "title": title, "message": message})

    async def publish_reminder(self, *args, **kwargs):   # the device banner
        pass


@pytest.fixture(autouse=True)
def fresh_cache():
    i18n.invalidate()
    yield
    i18n.invalidate()


# --- the server language ----------------------------------------------------

def test_auto_follows_the_app_language(tmp_path):
    cfg = Config(data_dir=tmp_path, language="auto")
    assert display.device_lang(cfg) == "en"          # nothing picked yet
    i18n.set_app_language(tmp_path, "nl")
    assert display.device_lang(cfg) == "nl"


def test_the_addon_option_wins_over_the_app(tmp_path):
    i18n.set_app_language(tmp_path, "nl")
    assert display.device_lang(Config(data_dir=tmp_path, language="es")) == "es"


def test_an_unknown_stored_language_is_ignored(tmp_path):
    (tmp_path / "i18n").mkdir()
    (tmp_path / "i18n" / i18n.APP_LANGUAGE_FILE).write_text("zz", encoding="utf-8")
    assert display.device_lang(Config(data_dir=tmp_path, language="auto")) == "en"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MQTT_HOST", "")
    cfg = Config.load()
    with TestClient(create_app(cfg)) as c:
        yield c


def test_put_language_sets_and_clears(client):
    r = client.put("/api/language", json={"language": "fr"})
    assert r.status_code == 200 and r.json()["server_language"] == "fr"
    assert client.get("/api/config").json()["server_language"] == "fr"
    r = client.put("/api/language", json={"language": "auto"})
    assert r.json()["server_language"] == "en"


def test_put_language_rejects_unknown(client):
    assert client.put("/api/language", json={"language": "zz"}).status_code == 400


def test_fever_alert_in_the_app_language(tmp_path, monkeypatch):
    sent = []

    async def capture(self, kind, title, message, extra=None):
        sent.append((kind, title, message))

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MQTT_HOST", "")
    monkeypatch.setattr("app.main.MqttBridge.publish_alert", capture)
    with TestClient(create_app(Config.load())) as c:
        c.put("/api/language", json={"language": "nl"})
        c.post("/api/event", json={"event_type": "temperature", "value": 39.2, "value_unit": "°C"})
    kind, title, message = [s for s in sent if s[0] == "fever"][-1]
    assert title == "🌡️ Koorts"
    assert message.startswith("Temperatuur ") and "koortsgrens" in message


# --- the alerts ---------------------------------------------------------------

def _reminders(tmp_path, lang):
    cfg = Config(data_dir=tmp_path, language=lang)
    mqtt = FakeMqtt()
    return Reminders(cfg, mqtt=mqtt), mqtt


def test_feed_alert_translates_the_subtype(tmp_path):
    rem, mqtt = _reminders(tmp_path, "nl")
    asyncio.run(rem._fire_feed("bottle", "10:00"))
    msg = mqtt.alerts[-1]["message"]
    assert "(fles)" in msg and "bottle" not in msg


def test_pump_alert_translates_the_side(tmp_path):
    rem, mqtt = _reminders(tmp_path, "es")
    asyncio.run(rem._fire_pump("left", "10:00"))
    msg = mqtt.alerts[-1]["message"]
    assert "(izquierdo)" in msg and "left" not in msg


def test_an_unknown_subtype_reads_as_itself(tmp_path):
    rem, mqtt = _reminders(tmp_path, "nl")
    asyncio.run(rem._fire_feed("formula", "10:00"))
    assert "(formula)" in mqtt.alerts[-1]["message"]


def test_supply_reminder_in_the_alert_language(tmp_path):
    rem, _ = _reminders(tmp_path, "nl")
    s = {"name": "Luiers", "quantity": 4, "unit": "pak", "low_threshold": 5, "refill_days": 30}
    title, message = supplies.reminder_text(s, ["low", "due"], t=rem._t)
    assert title == "🧴 Luiers: bijna op + bijvullen"
    assert message == "Luiers: nog 4 pak (bijvullen bij 5 pak); tijd om bij te vullen (elke 30 dagen)."


def test_supply_reminder_stays_english_by_default():
    s = {"name": "Diapers", "quantity": 4, "unit": "packs", "low_threshold": 5}
    title, message = supplies.reminder_text(s, ["low"])
    assert title == "🧴 Low supply: Diapers"
    assert message == "Diapers is 4 packs left (refill at 5 packs)."


def test_an_editor_override_reaches_the_alert(tmp_path):
    (tmp_path / "i18n").mkdir()
    (tmp_path / "i18n" / "nl.json").write_text('{"alert.sub.bottle": "flesje"}', encoding="utf-8")
    rem, mqtt = _reminders(tmp_path, "nl")
    asyncio.run(rem._fire_feed("bottle", "10:00"))
    assert "(flesje)" in mqtt.alerts[-1]["message"]


def test_every_new_key_is_in_every_shipped_language():
    new = ["alert.sub.breast", "alert.sub.bottle", "alert.sub.solid", "alert.side.left",
           "alert.side.right", "alert.feverTitle", "alert.feverMsg", "alert.supplyLowDueTitle",
           "alert.supplyLowTitle", "alert.supplyDueTitle", "alert.supplyLeft",
           "alert.supplyRefillAt", "alert.supplyDue", "alert.supplyMsg"]
    for lang in ("en", "es", "fr", "nl"):
        cat = i18n.shipped(lang)
        assert not [k for k in new if k not in cat], lang
