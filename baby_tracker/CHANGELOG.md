# Changelog

## 2026.6.1 - 2026-12-05

- **fixed: the add-on gets its Supervisor token.** `run.sh` started with
  `#!/usr/bin/env bashio`, and the base image's s6-overlay resets the environment
  for what it starts, so the Supervisor's token never reached the add-on ("no
  supervisor token found" in the log). It now starts with
  `#!/usr/bin/with-contenv bashio`, as Home Assistant's own add-ons do. With the
  token the add-on announces itself, so the HMS Baby Remote integration shows up
  under Discovered (SDD-013), the Mosquitto add-on is found without setting
  `mqtt_host`, and links into the add-on (the Configuration link, the reminder
  link) work.

## 2026.6.0 - 2026-12-05

- **new: Home Assistant without MQTT, for the HMS Baby Remote integration
  (SDD-013).** A websocket at `/api/ha/watch` sends the add-on's entities once on
  connect and then each change as it happens, plus every logged event and alert.
  The add-on announces itself to Home Assistant through the Supervisor, so the
  integration shows up under Discovered. When the integration is set up it takes
  the entities over from MQTT discovery (`/api/ha/owner`), keeping their entity
  ids, so nothing shows twice; removing it brings MQTT discovery back. The Baby
  Remote and every other `baby/*` topic are unchanged. MQTT discovery now comes
  from the same entity table, and publishes exactly the configs it did before.
  The integration: https://github.com/hms-homelab/hms-baby-remote-homeassistant
- **new: contraction buttons in Home Assistant (SDD-011, #11).** Contraction Mild,
  Medium and Intense as buttons, so a Zigbee or WiFi button logs a rated
  contraction through Home Assistant with one press. They show while the
  Contractions tab is shown and are removed when it is hidden.
- **fixed: Home Assistant alerts speak the language picked in the app (SDD-010,
  #9).** A language picked in the app's menu is now the server's too (the add-on
  option still wins when it names one); the feed and pump alerts translate the
  subtype and side; the fever alert and the supply reminders are no longer
  English only (en, es, fr, nl).

## 2026.5.4 - 2026-09-05

- **fixed: a Supervisor lookup that fails no longer fails silently forever.** The
  add-on asks the Supervisor for its own slug to build links into its own pages
  (the Configuration link, and the link on a reminder alert). That lookup was
  wrapped in a bare exception suppressor and its empty result cached for the life
  of the process, so on an install where the Supervisor hands the add-on no
  token — which happens even with `hassio_api: true` — every such link was
  quietly dead, indistinguishable from running standalone, with nothing in the
  log to say why. The failure is now logged once with its reason, and retried
  every five minutes instead of being cached, so a Supervisor that starts
  answering is picked up without restarting the add-on. Nothing depends on the
  lookup succeeding: an empty slug still just means "no link".

## 2026.5.3 - 2026-09-05

- **fixed: the reminder link now actually opens the app.** 2026.5.2 pointed it at
  `/hassio/ingress/<slug>`, which returns 404 — the add-on's panel is at
  `/<slug>`.
- **fixed: landing on the right series no longer depends on the link.** Home
  Assistant renders an add-on panel as an iframe of
  `/api/hassio_ingress/<session>/` and does not pass a fragment through, so
  `#reminder=<id>` reached the panel and never the app inside it. The app now
  falls back to marking the series that fired most recently (within the last
  hour) — which is the one whose notification you just tapped — and still honours
  the fragment when it does survive, opening the app directly or standalone.

## 2026.5.2 - 2026-09-05

Two defects in the reminder series shipped in 2026.5.0, both found the first
night of living with one.

- **fixed: "every 6h" now means six hours from the dose you actually gave.** A
  series fired on the grid it was armed on, whatever time the dose was really
  given. Wake up twenty minutes late and the next alert was only 5h40m after the
  dose, and the gap walked in further every night — the number on the screen did
  not mean what a parent reads it to mean. Logging a dose from its reminder now
  restarts that series' countdown.
  - The record carries the series it came from, so a Tylenol series and an
    antibiotic series never reset each other. A dose logged from the journal
    carries no series and re-anchors nothing — deliberate, because guessing which
    of two `medicine` series a row belongs to is worse than not guessing.
  - A daily series is a wall-clock time and is never dragged. A backfilled past
    dose never moves a live countdown. A snooze is not a dose: it moves only the
    pending alert and leaves the row and the fire count alone.
- **fixed: the alert was a dead end.** It named the series and stopped there, so
  acting on it meant unlocking the phone, opening Home Assistant, finding the
  add-on and finding the row — at 3am. Alerts now carry a link that opens the app
  on the series that called you, plus **Log it** and **Snooze 15m** buttons that
  work without unlocking into the app.
  - New inbound topic `baby/reminder/action` carries the button press;
    `DOCS.md` has the two automations to copy. MQTT rather than REST because an
    Ingress call needs a session a notification action cannot hold.
  - Every armed series in the Reminders card gets the same **Log it** button, and
    `POST api/reminders/{id}/log` / `POST api/reminders/{id}/snooze` expose it.
- **fixed:** `/api/log` dropped the series a dose was logged from, so the journal
  could not tell a reminder-logged row from a hand-logged one.

## 2026.5.1 - 2026-09-04

- **fixed: the remote's pump-due flag no longer lands on the notifications bus.**
  `ALERT_TOPIC` was defined twice in `mqtt.py`, so the second definition
  (`baby/alert`) silently shadowed the first (`baby/remote/alert`) and the
  display refresh retained a bare `"1"`/`"0"` on `baby/alert`. Two effects, both
  present since 2026.4.1: the ESP32 remote never got its pump-due LED and chime,
  and the bus an automation triggers on to notify phones carried a payload with
  no `kind`, `title` or `message`. The device flag is now `DEVICE_ALERT_TOPIC`
  and goes where it always should have. If you ran an affected version, clear the
  stale retained value once: `mosquitto_pub -t baby/alert -r -n`.

## 2026.5.0 - 2026-09-03

- **added: turn any logged row into a repeating reminder (SDD-007).** Tap a
  journal row, press **Remind me**, and give it a title, a schedule (**every N
  hours/minutes** or **every day at HH:MM**) and, if you want, a stop date. The
  series is armed the moment you save, with no restart and nothing to wait for.
  Built for the 3am case it came from: a dose of infant Tylenol every 6 hours,
  then an antibiotic twice a day for ten days, tracked next to the doses
  themselves instead of in a timer app on one parent's phone.
  - The first alert lands one full interval later, never on save, because the
    dose that prompted the series was just given.
  - A new **Reminders** card lists the armed series with their next fire, the
    schedule, and how many have been sent, with **Pause** and **Stop**. It stays
    out of the way until a series exists, and `hidden_modules: [card.reminders]`
    removes it (and the **Remind me** button) entirely.
  - Series live in the database, are included in backup and restore, and are
    re-armed on startup. One that comes due while the add-on is restarting still
    fires if it is less than an hour late, and a series that slept through a long
    outage rolls forward to its next slot instead of firing a burst of missed
    ones.
  - Each fire publishes `{"kind": "reminder", …}` on the existing `baby/alert`
    bus, carrying `reminder_id`, `reminder_title` and the source row's
    `event_type`, so the automation already notifying you about pump, feed and
    supply reminders delivers these with no changes.
  - REST: `GET`/`POST /api/reminders`, `PATCH`/`DELETE /api/reminders/{id}`.
  - **This is a timer, not a medical device.** It repeats exactly what you ask
    for: it does not know a safe dosing interval, does not cap doses per day, and
    will not warn you about either.

## 2026.4.16 - 2026-09-02

Five fixes from the Dutch testing on issue #9 (thanks @mkampstra).

- **fixed: the translation editor's edits never reached the web UI.** Save
  wrote them to `/data`, the editor showed them as in effect, and the app kept
  the shipped text, because the browser loaded the catalog straight from the
  image. The catalog files are now served from the merged view, and the page
  drops its cached copy after a Save or Revert, so the UI updates in place as
  the docs always said it would.
- **fixed: Last feed and Last diaper printed the raw subtype** (`bottle`,
  `both`, `pee`) in every language. They now use the same labels as the
  buttons.
- **fixed: journal rows for Bath, Medicine and Tummy time were always English**,
  and contraction rows appended the raw intensity (`mild`). Four new catalog
  keys, translated in all four languages.
- **fixed: the Get Ready list came back after a restart.** The six starter
  items were re-seeded whenever the list was empty, so deleting them all only
  held until the add-on next started. Seeding now happens once, when the table
  is first created.
- **changed: the Get Ready starter items follow the `language` option** instead
  of always arriving in English. Existing installs keep their current list.

## 2026.4.15 - 2026-08-28

- **added: a 24-hour clock (issue #10).** A new `time_format` option switches
  every time the app prints from `8:30 PM` to `20:30`. It applies **everywhere
  at once**: the journal, the Health and Growth tabs, Home Assistant
  notifications, pump and feed reminders, the MQTT sensor attributes and the AI
  summary card. Default is `12h`, so an install that never opens the option page
  sees exactly what it saw before.
- Note there is **no per-browser toggle**, unlike the language picker. The
  journal's timestamp and the notification text are both built server-side, so a
  browser-side pick could move the first and never the second, and the same event
  would read `20:30` in the app and `8:30 PM` in the notification.
- **fixed: the contraction assessment's time had a stray leading zero.** It
  printed `02:05 PM` where the journal and notifications print `1:05 PM`
  (issue #2). All five clocks now come from one helper, so they agree.

## 2026.4.14 - 2026-08-16

- **added: `Last Sleep` timestamp sensor.** `baby/state` now includes
  `last_sleep_at` (and `last_sleep_type`) from the most recent sleep event —
  start time while the baby is asleep, otherwise the last end time. A new
  auto-discovered `sensor.baby_tracker_last_sleep` (device_class `timestamp`)
  renders a live "X ago", matching the existing Last Feed / Last Diaper sensors.
  Previously sleep was only exposed as `is_sleeping` + `sleep_total_today`, so
  dashboards had no real last-sleep time to bind to.

## 2026.4.13 - 2026-08-12

- **added: hide the modules you do not use (discussion #8).** A new
  `hidden_modules` option takes any number of entries and removes them from the
  web UI: whole tabs (`tab.contractions`, `tab.get_ready`, ...), button groups
  (`group.pump`), single buttons (`feed.bottle`, `sleep`), or the AI and
  backfill cards. Once the baby is home the pre-birth tabs have done their job,
  and a breastfeeding-only household has no use for Bottle and Solid. It is a
  **hide-list, not an enable-list**, so the default is empty, nothing changes for
  existing installs, and a module added in a future version shows up on its own
  instead of going missing from a saved selection. **Hiding is presentation
  only**: entries already logged still appear in the journal, and the API and
  MQTT keep accepting hidden event types, so the Baby Remote and existing
  automations keep working. A group whose buttons are all hidden loses its
  heading, and a `default_tab` pointing at a hidden tab falls back to Baby.
- **added: `summary_openai_url`, so the `openai` provider reaches any
  OpenAI-compatible service (discussion #8).** Previously it was pinned to
  `api.openai.com` with no way to override the host, which locked out OpenRouter,
  Ollama and Ollama Cloud, LiteLLM, LM Studio, vLLM and Groq even though they all
  speak the same chat-completions format. Blank keeps the old behaviour. The URL
  is forgiving about the exact form: with or without `/v1`, with or without a
  trailing slash, or a full `.../v1/chat/completions` pasted from the docs.

## 2026.4.12 - 2026-08-09

- **added: multi-language support (issue #9).** The Ingress UI ships in
  **English, Dutch, Spanish and French**, picked from a new flag button in the
  header. The choice is per browser (`localStorage`), so two parents on one
  install can each read their own language; an **Automatic** entry follows the
  new `language` add-on option, or the browser's own language when that is
  `auto`. Every string moved out of the source and into shared catalogs at
  `web/i18n/<code>.json`, so **adding a language is one JSON file and no code**.
- **added: an in-app translation editor.** Language menu -> *Edit translations*.
  Lists every string with its English source, grouped by area of the app, with a
  progress bar and Missing/Machine/Device filters. Edits are saved as an override
  layer under `/data/i18n/`, so they **survive an add-on update**, and **Export
  JSON** produces a complete language file that can be sent back for everyone.
  Issue #9's reporter said he is not a programmer; this is so contributing a
  translation never requires a pull request.
- **added: the Baby Remote's OLED text is translated too**, via the `language`
  option. That firmware has an **ASCII-only 5x7 font and a 21-character row**,
  and it substitutes `?` per byte, so an accented letter would arrive as two
  question marks and an overlong row would be cut off mid-word without error.
  Device strings are therefore folded to ASCII (`Tetee`, `strasse`) and gated at
  21 characters, falling back to English **for that line only** if a translation
  will not fit. The editor blocks Save past the limit and the server re-checks
  every write. Note the picker moves the **web UI only**: one remote serves the
  whole household, so the device follows the add-on option.
- **added: the AI daily summary follows the UI language.** A single
  `Respond in <language>.` line is *appended* to the prompt, never substituted,
  so a custom `summary_prompt` survives intact. English appends nothing, so a
  default install sends a **byte-identical prompt** to 2026.4.11.
- **changed:** Dutch, Spanish and French ship as a **machine first pass**, marked
  `machine` in the picker and editor, and are not yet reviewed by native
  speakers. The 40 device strings were hand-checked against the ASCII and
  21-character limits before release. Corrections welcome.
- **fixed:** the feed reminder banner on the remote used the raw database
  subtype, so a translated banner would have read half in English
  (`vorige bottle 23:59`). Subtypes are now translated and length-checked too.
- **fixed: Export JSON silently dropped unsaved work.** It fetched the file
  from the server, so it contained only *saved* edits. Someone could translate
  a whole language, press Export without pressing Save, and send back the old
  file believing they had sent their work. Since the point of the editor is
  that a non-programmer can contribute without a pull request, that failure
  landed on exactly the person it was built for, and it failed silently.
  Export is now built from what is on screen and always matches what you see,
  saved or not. The exported file still carries the translator notes, so it
  matches the repo's files byte for byte, and a message names the download.
- **fixed: the Save and Export buttons could be unreachable.** The string list
  is a flex item and had no `min-height: 0`, so it refused to shrink below its
  content and pushed the whole footer off the sheet. The sheet was also capped
  at `92vh`, and on mobile `vh` measures the viewport with the browser toolbar
  collapsed, so the footer hid behind the URL bar. Now `92dvh` with a `vh`
  fallback, plus safe-area padding for the iOS home indicator.
- **fixed: Save was styled lighter than every other Save in the app.** The
  footer rules re-declared type and dropped the button to font-weight 700
  against the house 800. Those rules are now layout only, so type, colour,
  radius and the drop-shadow are inherited. Save is also no longer the
  smallest control in its own row: equal-width grid with the primary action
  given the extra column, and `Revert to shipped` shortened to `Revert` so
  nothing wraps at 360px.

Save and Export remain separate on purpose: **Save** applies a translation to
this install (persisted in `/data`, survives add-on updates, reaches the Baby
Remote), **Export** is how the work travels back to the repo for everyone else.
- **tests:** 42 new (97 total). A locale whose key set drifts from English fails
  CI, as does an accent or an overlong value in a `device.*` string, a typo'd key
  in the HTML/JS, an override that invents a key, and an exported file the repo
  would not accept.

## 2026.4.11 - 2026-07-22

- **added: the MQTT `baby/remote/event` handler now honors an optional
  `logged_at`, `value` and `value_unit`.** A client (e.g. the Baby Remote
  companion app) can now backfill an event it logged *while offline* at its real
  time, and carry a numeric reading (temperature/weight/…) over MQTT — previously
  only the REST API accepted these, so an offline event synced over MQTT got the
  reconnect time and dropped its value. Fully **additive and backward-compatible**:
  a payload that omits the fields behaves exactly as before (`now()`, no value),
  so the ESP32 remote, HA buttons and every existing publisher are unaffected.

## 2026.4.10 - 2026-07-13

- **fixed: "Last Feed" / "Last Diaper" entities are now timestamps**
  ([#6](https://github.com/hms-homelab/hms-baby-tracker/issues/6)). They
  published a minute count into retained MQTT state, which is a snapshot: it
  read 0 right after logging and only changed when state was republished, and
  the entity's own last-changed was polluted by unrelated logs/edits/deletes.
  They are now `device_class: timestamp` sensors holding the actual event time,
  so a dashboard shows a live, self-ticking "x minutes ago" that tracks the real
  last feed/diaper and nothing else. (The add-on's own web UI is unchanged.)
- **fixed: numeric readings no longer show single-precision float noise.** The
  Postgres archive stores `value` as `real`, so a clean 100.8 read back as
  100.80000305175781 and rendered with 8-9 junk digits in Home Assistant, the
  panel and notifications. Readings (temperature, weight, length, head) are now
  rounded on read; the value never carries more than 2 real decimals so this is
  lossless.

## 2026.4.9 - unreleased

- **removed: phone notifications via `notify_targets`**
  ([#3](https://github.com/hms-homelab/hms-baby-tracker/issues/3)). This called
  Home Assistant's `notify.*` services through the Supervisor's API proxy,
  which needs a per-add-on Supervisor token. That token has proven unreliable
  in practice: it's been missing at boot on real, correctly-configured HAOS
  installs (not a user-environment issue), matching a class of long-standing,
  unresolved Supervisor bugs reported across many unrelated add-ons since at
  least 2021 with no consistent fix. Rather than ship a feature that silently
  doesn't work, it's removed. Use an MQTT automation instead (documented in
  "Phone notifications" in the README/DOCS), which needs no Supervisor token
  and achieves the same result. `notify_targets` is gone from `config.yaml`; add-ons
  already using it can delete the option.

## 2026.4.8 - 2026-07-06

- **feat: redesigned summary card**
  ([#1](https://github.com/hms-homelab/hms-baby-tracker/issues/1)). Last feed,
  last diaper and sleep are now clear stat cards instead of cramped
  pipe-separated text lines, and all read in hours + minutes (`15m`, `2h`,
  `1h 35m`) rather than raw minutes. The sleep card now shows whether baby is
  currently asleep or awake and for how long, plus total sleep today. Pumps,
  baths, medicine, tummy time, contractions, Get Ready, temperature and weight
  are compact tappable chips; tap one to pin it up into a full stat card (tap
  again to unpin). Your pinned layout is remembered on this device.
- **fix: a missing Supervisor token no longer logs as an error**
  ([#3](https://github.com/hms-homelab/hms-baby-tracker/issues/3)). No token is
  now treated as a normal, silently-handled case: notifications and MQTT
  auto-discovery are just skipped and everything else runs as usual, instead of
  printing a WARNING plus a `bashio` `ERROR: Unable to access the API,
  forbidden` (from probing the Supervisor for MQTT with no token to
  authenticate with).

## 2026.4.7 - 2026-07-06

- **fix: notifications "SUPERVISOR_TOKEN missing"**
  ([#3](https://github.com/hms-homelab/hms-baby-tracker/issues/3)). The add-on now
  also accepts the token under the legacy `HASSIO_TOKEN` variable, which some
  Supervisor versions inject instead of `SUPERVISOR_TOKEN`. When neither is
  present the startup log now lists which token-related env vars exist and asks
  for your HA/Supervisor version, so a lingering case is diagnosable without a
  reinstall.

## 2026.4.6 - 2026-07-05

- **change: AI summaries are now OFF by default (opt-in)**
  ([#4](https://github.com/hms-homelab/hms-baby-tracker/issues/4)). Nothing ever
  leaves the add-on until you explicitly enable `summary_enabled`. A 3rd-party
  call, even a de-identified one, should never be on without consent. Existing
  installs keep whatever they had set; new installs start off.
- **feat: back up and restore your data**
  ([#5](https://github.com/hms-homelab/hms-baby-tracker/issues/5)). New **Back up
  data** / **Restore** buttons in the web UI export every event, supply and
  checklist item to a single JSON file and reload it later — a per-add-on backup
  that does not depend on Home Assistant's system-wide snapshots. Also exposed as
  `GET /api/export` and `POST /api/import`.

## 2026.4.5 - 2026-07-05

- **feat: AI summary now sees a 3-day rolling view.** The anonymized digest sent
  to the model includes feeds / diapers / sleep for each of the last three days
  (not just today), so the recap can spot trends across days. Still tiny (~170
  tokens) and still de-identified: counts and totals only, never notes or names.

## 2026.4.4 - 2026-07-05

- **fix: edit-time picker showed the wrong time**
  ([#2](https://github.com/hms-homelab/hms-baby-tracker/issues/2)). The
  date/time pickers now anchor to the add-on's configured `timezone` (exposed
  via `GET /api/config`) instead of the viewing device's, so they match the
  journal times regardless of where you're viewing from or what timezone your
  phone/browser is set to.
- **fix: journal times drop the leading zero** on the hour (`7:42 PM`, not
  `07:42 PM`).

## 2026.4.3 - 2026-07-05

- **feat: AI daily summaries (SDD-003).** A warm, plain-language recap of the
  baby's day, shown in the summary card — an automatic digest each morning plus a
  **Summarize now** button (2/day). It reads all event types and gently flags
  anything that stands out (a longer feed gap, fewer diapers than yesterday, a
  fever).
  - **Privacy:** the model only ever receives an **anonymized digest** (counts,
    sleep, trends, last temp/weight) — never a name, note, or any free text.
  - **Providers:** a hosted proxy (default), your own **Ollama**, or a **Claude /
    Gemini / OpenAI** key — set with `summary_provider` + `summary_api_key`.
  - The instruction is an editable `summary_prompt` (pre-filled); the code always
    appends the digest, so edits change tone, not what's sent.
  - New `sensor.baby_summary` + retained `baby/summary` MQTT topic. A one-time
    in-app notice discloses the hosted default and points to the opt-out.
  - **On by default** via the hosted proxy (`babytracker.shmaestro.com`); the
    prompt only ever carries the anonymized digest. Switch the provider or turn
    it off in Configuration.

## 2026.4.2 - 2026-07-05

- **fix: stale UI after an update.** The Ingress SPA is now served with
  `Cache-Control: no-cache`, so the browser revalidates `index.html` / `app.js` /
  `styles.css` on every load (cheap 304s via ETag). Updating the add-on now shows
  the new UI immediately — no more clearing the browser/app cache by hand.

## 2026.4.1 - 2026-07-05

The Health and Growth tabs go live (SDD-002, phase 2), completing the six-tab
set.

- **feat: Growth tab.** Log **weight**, **length**, and **head circumference**
  over time; each metric shows the latest value, the **delta since the previous
  reading**, and a tiny inline sparkline of the trend. Backed by new numeric
  `value`/`value_unit` columns on `baby_events` and a `GET /api/growth` endpoint.

- **feat: Health tab.** Log a **temperature** (°C or °F) — flagged as a **fever**
  when it's at/above `fever_threshold_c` (default 38.0) — plus free-text
  **symptom** notes and **medicine** doses (with a "last dose / N today"
  readout). New `temperature` and `symptom` event types.

- **feat: units + measurement system.** New `measurement_system` option
  (`imperial` default, or `metric`) sets the default unit pickers: temperature
  °F/°C, weight **lb + oz** or kg, length/head in or cm. Weight in `lb` uses a
  dedicated lb + oz entry and shows deltas in ounces.

- **feat: one shared note bar.** The per-tab note inputs are consolidated into a
  single always-visible note bar (with the ⭐ special toggle) below the tabs, so
  every tab — including Health — can jot a note.

- **feat: summary dashboard.** The summary card now rolls up every tab —
  contractions today (and in the last 2h), Get Ready progress (done/total), the
  latest temperature and weight — plus a **notifications strip** that surfaces
  active alerts (fever, low-stock and refill-due supplies) in one place instead
  of only inside each tab.

- **feat: unified `baby/alert` MQTT bus + new sensors.** All actionable alerts
  (fever, supply low/refill-due, feed/pump reminders) now publish to one
  `baby/alert` topic with a `kind` field, so an HA automation can subscribe once.
  A live temperature at/above the fever threshold fires a server-side alert. New
  discovery sensors: **Contractions Today**, **Get Ready** (done/total), **Low
  Supplies**. `baby/supply/reminder` stays as a legacy alias.

- **feat: numeric readings.** `POST /api/event` accepts `value` + `value_unit`;
  they flow into the event's title/message, the journal, and the growth series.
  Additive `value`/`value_unit` columns are migrated onto existing `baby_events`
  archives (guarded `ALTER TABLE ADD COLUMN`, SQLite + Postgres).

- **fix: diaper "Change" icon** is now 🩲 (was a placeholder 🔄).

## 2026.4.0 - 2026-07-05

Tabbed redesign + Supplies + a Get Ready checklist (SDD-002, phase 1). The web
UI now has a pinned summary on top, a tab bar, and a pinned journal below that
still logs everything across tabs.

- **feat: tabs.** The Ingress UI is organized into **Get Ready**, **Baby**,
  **Contractions**, and **Supplies** tabs (Health + Growth land in 2026.5.0).
  The tab the app opens on is a new **`default_tab`** option (default `baby`) —
  set it to `contractions` or `get_ready` to lead with the pre-birth phase, then
  switch to `baby` after the arrival. `GET /api/config` exposes it to the UI.

- **feat: Get Ready checklist.** An open, editable prep list seeded with popular
  suggestions (crib, diaper bag, newborn clothes, bottles, wipes + cream, car
  seat), with a progress readout and a manual **Uncheck all**. Optional daily
  auto-reset via **`checklist_reset_hour`** (0 = off). New `baby_checklist` table
  + `GET/POST/PATCH/DELETE /api/checklist` + `/api/checklist/reset`.

- **feat: Contractions tab.** Three big severity buttons — **Mild** (green),
  **Medium** (orange), **Intense** (red) — plus a note and a contraction
  backfill, and a live "N in last 2h · last X min ago · avg gap" readout. Rides
  on the existing `contraction` event + Ollama assessment; `medium` is a new
  intensity alias for `moderate`.

- **feat: Supplies.** Register consumables (formula, diapers, wipes, creams,
  other) with quantity + brand + type. Each can **auto-count-down** from a
  matching baby event (e.g. a bottle feed decrements formula) and remind you to
  refill by a **low-stock threshold** and/or a **days cadence** (whichever fires
  first). Manual −/＋ and Refill too; refills are logged to the journal. New
  `baby_supplies` table + `/api/supplies` CRUD + `/adjust` + `/refill`, a daily
  reminder sweep at **`supply_reminder_hour`** (default 9), and a
  `baby/supply/reminder` MQTT topic for HA automations.

- **fix: journal row editor.** Opening the inline editor on a row that has a
  note no longer squeezes the label into a one-character-per-line column — the
  editor wraps onto its own full-width line. Tapping an open row now **collapses**
  it (and opening another row closes the first).
- Backfilled/edited past events do not auto-decrement supplies (only live ones).
- New tables auto-create on existing installs; existing events are untouched.

## 2026.3.1 - 2026-07-05

- **feat: distinct breast vs bottle icons.** Answers the follow-up on
  [#1](https://github.com/hms-homelab/hms-baby-tracker/issues/1). Breast feeds now
  show 🤱 and bottle feeds 🍼 across the buttons, journal and manual-entry
  dropdown, so the two read apart at a glance. Pump keys move to 🫙 (matching the
  summary and journal) and the diaper "Change" key to 🔄.

- **feat: attach/edit a note when editing a logged event.** Also from
  [#1](https://github.com/hms-homelab/hms-baby-tracker/issues/1). The inline row
  editor now has a note field, pre-filled with the event's existing note, saved
  alongside the time via `PATCH api/event/{id}`.

## 2026.3.0 - 2026-06-24

- **feat: "nocturnal nursery" dashboard redesign.** The Ingress web UI now matches
  the Baby Remote app exactly: a dark, warm theme with a single amber nightlight
  accent, a per-event colour system, the Bricolage Grotesque / Hanken Grotesk /
  JetBrains Mono type set, a glowing summary hero, dark "remote key" buttons with
  colour-coded icons, and a clean mono-timestamped journal. Same logging,
  backfill and inline-edit behaviour, restyled.

- **feat: edit an event's time, backfill a missed one, or delete it.** Answers
  [#1](https://github.com/hms-homelab/hms-baby-tracker/issues/1). Miss a feed or
  log one late and it no longer skews the timeline:
  - **Add / backfill an event** card in the web UI: pick a type, set a past
    date/time, optional note, then Add.
  - **Tap any journal row** to fix its time or delete the event inline.
  - New REST endpoints: `POST api/event` accepts an optional `logged_at`
    (ISO8601) for backfill; `PATCH api/event/{id}` edits `logged_at` / `note` /
    `event_subtype`; `DELETE api/event/{id}` removes an event. All work on both
    the SQLite and Postgres backends.

  Edits and deletes recompute stats and refresh the device OLED immediately, but
  do not re-fire `baby/event` or send a push (those stay reserved for new events),
  and backfilled past events don't arm a feed/pump reminder. See DOCS, "Editing
  and backfilling events".

## 2026.2.3

- **feat: publish every stored event on MQTT (`baby/event`)** — in addition to
  writing the DB (and the optional `notify_targets` push), each event is now
  re-fired on `baby/event` (non-retained) for ANY source (web UI, app REST, or
  the remote). Build your own HA automation with an MQTT trigger on `baby/event`
  and the notify target picker works normally — fixing the case where selecting
  targets directly didn't notify. Payload carries `event_type`, `event_subtype`,
  `note`, `logged_at`, `title`, `message`, `id`, `source`. Kept separate from the
  inbound `baby/remote/event` topic to avoid a re-ingest loop. See DOCS → "Build
  your own automation (MQTT)".

## 2026.2.2

- **fix: restore phone notifications (Supervisor token re-inject)** — the running
  container had lost its `SUPERVISOR_TOKEN` after manual restarts/rebuilds, so the
  add-on couldn't reach the core notify proxy (`notify_targets set but no
  SUPERVISOR_TOKEN; skipping`). The manifest already requests it
  (`hassio_api`/`homeassistant_api`); a version bump forces the Supervisor to
  recreate the container under its own management and re-inject the token. Also
  added a startup log line reporting whether `SUPERVISOR_TOKEN` is present (token
  value never logged) so this is diagnosable at a glance next time.

## 2026.2.1

- **fix: alert published on change only** — stops the piezo beeping every 60s on
  display refresh. The device firmware chimes on every received
  `baby/remote/alert` "1" (no rising-edge tracking), so re-emitting the retained
  "1" on each 60s display refresh beeped the piezo every minute. The add-on now
  publishes the alert only when it changes, so the chime fires once on the real
  0→1 transition. The OLED display rows (`baby/remote/display`) still refresh
  every 60s, silently.

## 2026.2.0

- **Contraction AI assessment (opt-in)** — ports the n8n "Contraction AI
  Assessment" workflow into the add-on. When `ollama_enabled: true`, each logged
  `contraction` event triggers a local Ollama call (`/api/generate`,
  `gpt-oss:120b-cloud` by default) over the last 2 hours of contractions and
  publishes a 2-sentence labor-stage assessment to the new **Contraction
  Assessment** / **Contraction Assessment Time** sensors (retained
  `baby/assessment`) plus, best-effort, the legacy `input_text.ai_assessment[_time]`
  entities. Off by default; new `ollama_*` options. Stat math and prompt are a
  faithful port of the n8n Code node. This was the last baby workflow on n8n.
- **Drives the Baby Remote's OLED directly** — replaces the n8n "Baby Remote
  Display" flow. A 60 s job (and an instant refresh after every feed/pump)
  publishes the 3 display rows to `baby/remote/display` and the pump-due flag to
  `baby/remote/alert` (both retained), computed from the latest feed/pump using
  `pump_hours` as the due threshold. Payloads are byte-compatible with the n8n
  flow the firmware was built against.
- **Feed reminders now pop a banner on the device** via `baby/remote/reminder`
  (`{"l1","l2","secs":4}`) in addition to the phone notification, matching the
  n8n "Notify Device" node.
- **Contraction events** now have their own icon (⏱️) instead of falling back to
  📝, in the UI, MQTT discovery and history replay.
- With these, the add-on is a full standalone replacement for the n8n baby
  workflows (event/note logging, display, reminders, stats, history replay) — no
  n8n dependency.

## 2026.1.3

- **Feed reminders.** Each breast/bottle feed (re)arms a single timer; when it
  fires (default `feed_hours: 3`) a "🍼 Feed Reminder" notification goes to your
  `notify_targets`, mirroring the existing pump reminder. Any newer feed resets
  the clock. New `feed_hours` option (env `FEED_HOURS` for the standalone image).

## 2026.1.2

- Sleep is now logged as two explicit actions: **Sleep Start** and **Sleep End**
  (two MQTT buttons + two tiles in the web UI) instead of a single auto-toggling
  Sleep button. The ESP32 remote maps this onto one physical key: a single tap
  is sleep start, a double tap (two presses under ~1s apart) is sleep end. The
  backend still accepts a missing/`toggle` subtype and auto-derives start/end, so
  un-reflashed remotes keep working.

## 2026.1.1

- MQTT broker resolution is now **auto-first**: the Supervisor-provided broker
  (Mosquitto add-on) is used automatically with zero config; the `mqtt_host`
  option is a **fallback** for an external broker (e.g. EMQX). Previously the
  explicit option took precedence over auto-discovery.
- Pre-built ghcr images: installs now **pull** instead of building on-device
  (add-on multi-arch + a standalone non-HA image), published on `v*` tags.
- Docs: document the MQTT options and the auto-discover/fallback behavior.

## 2026.1.0

Initial release.

- Ingress web UI for logging and reviewing baby-care events (feeds, diapers,
  sleep, baths, medicine, tummy time, weight, pumping, free-text notes).
- FastAPI backend (`app.main:app`) on port 8099 behind Home Assistant Ingress.
- REST API under `api/` (relative URLs, Ingress-path-aware):
  `GET api/log`, `POST api/event`, `POST api/note`, `POST api/reset`.
- MQTT bridge:
  - Subscribes to `baby/remote/event` (ESP32 button remote + HA buttons) and
    `baby/note`.
  - Publishes retained stats to `baby/state` and availability to `baby/status`.
  - Auto-creates native Home Assistant entities via MQTT discovery (sensors,
    a `Sleeping` binary_sensor, and one button per event type).
- Pump reminders: arms a configurable (`pump_hours`) reminder after each pump.
- Optional phone notifications via `notify_targets` (HA `notify.*` services).
- Configurable timezone; optional external database via `database_url`.
- SQLite persistence in `/data` (survives restarts/updates).
- Multi-arch: aarch64, amd64, armv7, armhf, i386.
