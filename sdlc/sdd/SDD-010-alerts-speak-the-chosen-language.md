# SDD-010: Alerts speak the chosen language (amends SDD-004)

Status: IMPLEMENTED on branch sdd010-alert-language, not released
Amends: SDD-004 (multi-language): these are the parts of the app that SDD-004 did
not reach
Origin: issue #9, comments of 2026-09-21 ("The alerts are not translated and
always received in English. There was an alert feed reminder translation field
bit that was not used in the mqtt alert.")
Baseline: 2026.5.4 (`main` 689d006)

## 1. Problem

The notifications Home Assistant receives on `baby/alert` arrive in English for a
user who picked another language in the app. Five causes, all in the code today:

1. **The server does not know the language.** The language picker lives in the
   browser. The server's language is the add-on option `language`, `auto` by
   default, and `display.device_lang()` resolves `auto` to English ("has no
   browser to ask on the server side"). Every server-side text uses it.
2. **The feed alert puts the raw subtype in its message**:
   `what = f" ({subtype})"` gives "bottle". The device banner a few lines below
   translates it (`device.sub.<subtype>`); the alert does not.
3. **The pump alert puts the raw side in its message**: `side=side` gives "left" /
   "right".
4. **The fever alert is hard-coded English** in `main.py`: `"🌡️ Fever"`,
   `"Temperature ... at/above the fever threshold."`.
5. **Supply reminders are hard-coded English** in `supplies.reminder_text()`:
   "Low supply", "Refill due", "low + refill due".

## 2. Non-goals

- No new languages; no change to the translation editor.
- Alert `kind`s and payload keys stay as they are (automations match on them).

## 3. Design

### 3.1 One server language, set from the app

When the user picks a language in the app, the app also stores it on the server
(`PUT /api/config {"language": "nl"}`), which the server keeps in its data
directory. The order of precedence becomes: the add-on option when it is set to
a language; otherwise the language picked in the app; otherwise English. `auto`
keeps meaning "each browser follows itself" for the UI, and now also means "the
server follows the last language picked in the app" for alerts, the remote and
summaries.

### 3.2 Every alert text through `t()`

- Feed: the subtype through the same keys the device banner uses (`device.sub.*`,
  or `sub.*` in the UI's table).
- Pump: the side through a translated key.
- Fever: new keys `alert.feverTitle`, `alert.feverMsg`.
- Supply: new keys for the three titles and the message parts.

User overrides from the translation editor apply to all of them, as they do to
the existing `alert.*` keys.

## 4. Surface

- `PUT /api/config` accepts `language`; the app sends it when the picker changes.
- New i18n keys (alert.fever*, alert.supply*, the pump sides); filled for every
  shipped language (`en`, `es`, `fr`, `nl`).

## 5. Tests

- Language set to `nl` from the app with the add-on option on `auto`: feed, pump,
  reminder, fever and supply alerts are all Dutch, subtype and side included.
- Add-on option set to `es`: wins over the app's choice.
- An override from the editor reaches the alert text.
