"""Tests for SDD-011: contraction buttons in Home Assistant discovery.

Three buttons (mild, medium, intense) publish while the Contractions tab is
shown and are cleared when it is hidden; a press logs a rated contraction that
the assessment counts.
"""
import asyncio
import json

from app.assessment import _intensity_of
from app.config import Config
from app.mqtt import CONTRACTION_BUTTONS, EVENT_TOPIC, MqttBridge


class FakeClient:
    def __init__(self):
        self.published = {}

    async def publish(self, topic, payload, qos=0, retain=False):
        self.published[topic] = (payload, retain)


def _discovery(hidden):
    bridge = MqttBridge(Config(hidden_modules=hidden))
    bridge._client = FakeClient()
    asyncio.run(bridge._publish_discovery())
    return bridge._client.published


def _topic(oid):
    return f"homeassistant/button/baby_tracker/{oid}/config"


def test_three_contraction_buttons_publish():
    pub = _discovery([])
    for oid, name, et, st in CONTRACTION_BUTTONS:
        payload, retain = pub[_topic(oid)]
        cfg = json.loads(payload)
        assert retain and cfg["name"] == name
        assert cfg["command_topic"] == EVENT_TOPIC
        assert json.loads(cfg["payload_press"]) == {"event_type": "contraction", "event_subtype": st}


def test_hiding_the_tab_clears_them():
    pub = _discovery(["tab.contractions"])
    for oid, *_ in CONTRACTION_BUTTONS:
        assert pub[_topic(oid)] == ("", True)
    # the other buttons are untouched
    assert json.loads(pub[_topic("breast")][0])["name"] == "Breast"


def test_a_press_is_a_rated_contraction():
    for _, _, et, st in CONTRACTION_BUTTONS:
        row = {"event_type": et, "event_subtype": st, "note": None}
        assert _intensity_of(row) is not None, st
