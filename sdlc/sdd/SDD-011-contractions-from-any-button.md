# SDD-011: Contractions from any button (amends SDD-002)

Status: IMPLEMENTED on branch sdd011-contraction-buttons, not released
Amends: SDD-002 (the Contractions tab)
Origin: issue #11 ("Add mild, medium, intense contraction reporting via mqtt ...
a WiFi or ZigBee remote to track the time and intensity")
Baseline: 2026.5.4 (`main` 689d006)

## 1. Problem

Most of this exists. The Contractions tab has Mild / Medium / Intense (SDD-002);
the event is `contraction` with the intensity as its subtype; the assessment
reads mild / moderate (medium) / strong / intense. And the MQTT inbound topic
`baby/remote/event` already logs any event type with a subtype, so a remote that
publishes `{"event_type": "contraction", "event_subtype": "mild"}` works today.

What is missing is the part that makes a remote a two-minute job:

- the Home Assistant discovery buttons (`BUTTONS` in `mqtt.py`) have feeds,
  pumps, diapers, sleep, bath, medicine and tummy time, but **no contraction
  buttons**, so a Zigbee or WiFi button needs a hand-written automation;
- the payload is not documented anywhere a user would look.

## 2. Non-goals

- No change to the contraction model or the assessment.
- No device firmware: any remote that can trigger a Home Assistant button or
  publish MQTT works.

## 3. Design

- Three discovery buttons: "Contraction Mild", "Contraction Medium",
  "Contraction Intense" (`contraction` / `mild`, `medium`, `intense`), shown
  only when the Contractions tab is enabled, like the tab itself.
- The README documents the MQTT payload, with the optional `logged_at` (log it
  now, correct the time later) and `note`, and a Zigbee button automation
  example that presses the HA button.
- Retroactive notes, as asked, already work: a contraction row in the journal
  opens for editing.

## 4. Surface

- `BUTTONS` gains the three; their discovery configs are removed when the tab is
  disabled.
- README section "Logging contractions from a remote".

## 5. Tests

- The three discovery configs publish with the right `payload_press`, and are
  cleared when the tab is off.
- A press logs a `contraction` with its intensity, and the assessment counts it.
