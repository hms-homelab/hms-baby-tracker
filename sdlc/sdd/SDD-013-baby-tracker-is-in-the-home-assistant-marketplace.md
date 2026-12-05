# SDD-013: Baby Tracker is in the Home Assistant Marketplace

Status: APPROVED 2026-12-05, Albin: "yes go" (decisions in section 10). Add-on side
RELEASED in 2026.6.0 (2026-12-05, PR #18; Albin: "verion 1.0.1 yes", then 2026.6.0
because Home Assistant reads 1.0.1 as older than 2026.5.4). Integration repo
`hms-homelab/hms-baby-remote-homeassistant` created 2026-12-05 at 1.0.0 (Albin: "yes do
create the repo at 1.0.0"), RELEASED v1.0.0 2026-12-05 after the proof on the hub
(section 13). Supervisor discovery needs the add-on's 2026.6.1. Left: the `hacs/default`
PR from Albin's account
Origin: Albin, 2026-12-05: "I want to do that with the add on of the hms-baby-tracker,
but we need to create an integration that works with it"
Baseline: 2026.5.4 (`main` 100ff07)
Precedent: the CpapDash integration, `hms-homelab/cpapdash-homeassistant` 1.0.1
(released 2026-12-04), built the same way for hms-cpap.

## 1. Why an integration, and not the add-on

Home Assistant 2026.11 built HACS in as the **Marketplace**. It lists custom
integrations, dashboard cards, themes and template macros. It does not list add-ons
(apps): "HACS does not handle apps", and the community add-on repository does not take
third party add-ons. So the add-on stays a repository a user adds
(`hms-homelab/hms-baby-tracker`, slug `baby_tracker`).

What can be listed is a **companion integration**: a small Home Assistant integration
that talks to the add-on (or the standalone Docker image) over its HTTP API and turns
its state into entities, buttons, services and events, set up from Settings > Devices,
with **no MQTT broker needed**.

Today a user without Mosquitto gets no entities at all: `run.sh` logs "bridge disabled"
and the Baby Tracker device never appears.

## 2. What exists today (checked against `main` 100ff07)

- **MQTT discovery** (`app/mqtt.py` `_publish_discovery`), one device, identifiers
  `["baby_tracker"]`, manufacturer "Smart Home Maestro":
  - 9 sensors (`SENSORS`): last feed, last diaper, last sleep (timestamps), feeds,
    diapers, sleep and contractions today, Get Ready (`done/total`), low supplies.
    unique_ids `baby_<oid>`, all read from the retained `baby/state` JSON.
  - 1 binary sensor: sleeping (`baby_sleeping`, occupancy).
  - 2 sensors only while `ollama_enabled`: contraction assessment and its time.
  - 1 sensor only while `summary_enabled`: daily summary (`baby_summary`).
  - 14 buttons (`BUTTONS`, unique_ids `baby_btn_<oid>`), each publishes
    `{"event_type","event_subtype"}` on `baby/remote/event`.
  - 3 contraction buttons (SDD-011), only while the Contractions tab is shown
    (shown by default).
  - So 27 entities on a default install, 30 with everything on (counted from the
    published configs, `tests/fixtures/discovery_golden.json`).
- **MQTT that is not Home Assistant**: the Baby Remote (ESP32) uses `baby/remote/event`,
  `baby/remote/display`, `baby/remote/alert`, `baby/remote/reminder` and the history
  backfill topics. Automations can trigger on `baby/event` (every logged event) and
  `baby/alert` (pump due, supplies, reminders).
- **HTTP API** on port 8099 (`app/main.py`), no auth: `/api/log`, `/api/event` (POST,
  PATCH, DELETE), `/api/note`, `/api/config`, `/api/summary` (GET, POST), `/api/growth`,
  `/api/supplies` (+ adjust, refill), `/api/reminders` (+ log, snooze),
  `/api/checklist` (+ reset), `/healthz`. No push route: the web UI re-reads after
  each change.
- **The add-on** publishes no port (`ingress: true`, `ingress_port: 8099`, no `ports:`),
  so inside Home Assistant it is reachable on the internal network as
  `http://<repo-hash>-baby-tracker:8099` and not from the LAN. The standalone image
  (`Dockerfile.standalone`) publishes 8099 on the LAN.
- **Name collisions in the Marketplace** (checked 2026-12-05 against `hacs/default`):
  domain `baby_tracker` is taken (wtadler/ha-baby-tracker), `babytracker` is taken
  (Lukelumia/HA_Baby-Tracker), `baby_logger` and `ha_baby_tracker` too, and three of them
  are named "Baby Tracker". Both our domain and display name must differ (D2).

## 3. Goal

A user installs the integration from the Marketplace, the add-on is found on its own,
one click adds it, and the same entities MQTT gives today appear (plus services and
events for automations), with or without Mosquitto. The Baby Remote keeps working over
MQTT exactly as today.

## 4. Decision (proposed)

D-numbers point at section 9 where Albin has a choice.

1. **Its own public repo** (D1), MIT, one `custom_components/<domain>/` (D2), `hacs.json`,
   `brand/icon.png` (the add-on's icon), README, CONTRIBUTING, tests, GitHub Actions
   (hassfest, the HACS action with `category: integration`, pytest with an 80% coverage
   floor). Same layout as `cpapdash-homeassistant`.
2. **The add-on describes its own entities** (the CpapDash design). A new websocket
   route `/api/ha/watch` sends one `snapshot` frame on connect (server info, devices,
   entities with name, component, device class, unit, icon, state; actions), then one
   `state` frame per change. The frame format is the CpapDash one (`hello`, `ping`/`pong`,
   `snapshot`, `state`, `available`), so the integration's client and coordinator are a
   near copy. The entity list moves out of `mqtt.py` into one table that both MQTT
   discovery and the watch route read, so the two can never disagree.
3. **Push, no polling** (D6). The integration is `iot_class: local_push`. The add-on
   sends a frame from the same place it publishes `baby/state` today
   (`ingest_and_broadcast`, the scheduler, summary and assessment writes). A dropped
   socket marks the entities unavailable and reconnects with a backoff; the snapshot after
   a reconnect is the truth.
4. **Buttons**: every MQTT button, same names; pressing one POSTs `/api/event`, which
   takes the same path as a Baby Remote press (`ingest_and_broadcast`).
5. **Services** (D3), for automations and scripts:
   - `log_event` (type, subtype, optional time to backfill, note, value),
   - `add_note`,
   - `generate_summary` (counts against the daily cap, as "Summarize now"),
   - `reminder_log`, `reminder_snooze`,
   - `supply_adjust`, `supply_refill`,
   - `checklist_reset`.
6. **Home Assistant events** (D3): each logged event fires `<domain>_event` and each alert
   fires `<domain>_alert`, carrying what `baby/event` and `baby/alert` carry today, so
   automations work without MQTT. The MQTT topics stay.
7. **Discovery** (D5):
   - the add-on announces itself to the Supervisor (`discovery: [<domain>]` in
     `config.yaml`, a POST to `/discovery` from `run.sh` with host and port 8099), so
     the integration shows up under Discovered with the URL filled in;
   - a typed URL for the standalone Docker image (default `http://homeassistant.local:8099`);
   - optional: mDNS `_hmsbaby._tcp` from the standalone image.
8. **MQTT and the integration never both create entities** (D4). When the integration is
   set up, it claims the tracker (`PUT /api/ha/owner`, CpapDash's route shape); the add-on
   then clears its retained discovery configs (an empty retained payload, as it already
   does for hidden contraction buttons) and stops publishing them. The integration
   re-registers the MQTT entities under the same entity ids, so recorder history and
   statistics continue. Removing the integration releases the claim and MQTT discovery
   comes back. **Only the Home Assistant discovery stops**: the Baby Remote topics,
   `baby/state`, `baby/event` and `baby/alert` keep going.
9. **Version check**: the config flow reads `/api/config` and refuses an add-on that does
   not list the `ha_watch` feature, with a message to update the add-on.
10. **Translations**: en, nl, es, fr (the add-on's languages), `translations/<lang>.json`.
11. **Copy**: README and listing in neutral voice, no "you/your", nothing medical (the AI
    summary is a recap, not advice). The README links to the add-on repository with the
    "Add repository to my Home Assistant" button.

## 5. What it is not

- Not a replacement for the add-on: the integration holds no data, the add-on keeps the
  database, the web UI, reminders, the AI summary and the Baby Remote.
- Not a cloud integration: it talks to the add-on on the internal network or the LAN.
- Not a new UI: the Ingress panel stays the place to log and edit.
- No auth on the API (D7), as today.

## 6. Marketplace requirements (as of 2026-12-01, same list CpapDash met)

- Public repo, issues on, description and topics, an OSI license GitHub recognises.
- `manifest.json`: `domain`, `name`, `version` (= the release tag), `documentation`,
  `issue_tracker`, `codeowners`, `iot_class`, `config_flow: true`, `integration_type`.
- `translations/en.json`, `brand/icon.png`, `hacs.json` with `name` and the minimum
  Home Assistant version.
- hassfest and the HACS action passing with nothing ignored; a full GitHub release.
- Submission: a PR to `hacs/default` adding the repo to `integration`, from the owner's
  personal account. Until it merges, the
  `my.home-assistant.io/redirect/marketplace_repository/?owner=hms-homelab&repository=<repo>&category=integration`
  link installs it.

## 7. The add-on repo, alongside

- `repository.yaml` maintainer is a personal Gmail; a support address instead (Albin
  names it).
- The "Add repository to my Home Assistant" badge in the README if missing, and GitHub
  topics (`home-assistant-addon`, `home-assistant`, `hassio-addon`).

## 8. Order

1. Albin decides section 9.
2. Add-on release (version is Albin's): the shared entity table, `/api/ha/watch`,
   `/api/ha/owner`, the `ha_watch` feature in `/api/config`, the Supervisor discovery
   announce, the HA-events payloads. Tests first, MQTT parity test (the table produces the
   same discovery configs as today).
3. The integration repo: config flow, coordinator, platforms, services, events, takeover,
   translations, tests, CI.
4. Prove it on the hub's Home Assistant: with and without Mosquitto, the MQTT to
   integration move keeping entity history, the Baby Remote still working, removal giving
   the entities back to MQTT. Screenshots for Albin's OK.
5. First release, Marketplace link in both READMEs, then Albin's `hacs/default` PR.

## 9. Albin decides

| # | Question | Recommendation |
|---|---|---|
| D1 | Repo name | `hms-homelab/hms-baby-tracker-homeassistant` |
| D2 | Domain and display name (`baby_tracker`, `babytracker` and "Baby Tracker" are taken) | Albin, 2026-12-05: "hms baby remote can be done". Read as: display name "HMS Baby Remote", domain `hms_baby_remote` (free in `hacs/default` on 2026-12-05). To confirm |
| D3 | Scope of the first release | everything (entities, buttons, services, events), as CpapDash did |
| D4 | MQTT alongside | the integration takes over Home Assistant discovery only; Baby Remote and `baby/*` topics untouched; same entity ids so history carries |
| D5 | Discovery | Supervisor discovery + typed URL; mDNS for the standalone image left out until someone asks |
| D6 | Updates | push over `/api/ha/watch`, no polling |
| D7 | Auth | none, as today (internal network inside Home Assistant; trusted LAN for standalone) |
| D8 | Who submits to `hacs/default` | Albin's personal account |
| D9 | Where it falls against SDD-012 (feed sheet, Stats tab, accepted, not built) | after SDD-012 ships, so the entity table includes its new fields once |
| D10 | Support address for `repository.yaml` and the integration's codeowners | Albin's to name |

## 10. Decided (Albin, 2026-12-05)

Answered one by one, each against the recommendation above.

| # | Decision |
|---|---|
| D1 | Repo `hms-homelab/hms-baby-remote-homeassistant` (public, MIT) |
| D2 | Display name "HMS Baby Remote", domain `hms_baby_remote` ("hms baby remote can be done", then confirmed) |
| D3 | Everything in the first release: entities, buttons, services, Home Assistant events |
| D4 | The integration takes over Home Assistant discovery only; Baby Remote and `baby/*` topics untouched; same entity ids so history carries |
| D5 | Supervisor discovery for the add-on + typed URL for the standalone image; no mDNS |
| D6 | Push over `/api/ha/watch`, no polling |
| D7 | No auth |
| D8 | The `hacs/default` PR from Albin's personal account (Marketplace rule) |
| D9 | **Before SDD-012**: this is built first; SDD-012 adds its feed fields to the shared entity table when it lands |
| D10 | Support address `support@shmaestro.com` ("there's already one u can use support@shmaestro.com"), in `repository.yaml` now and in the integration's README |

Consequence of D9 for section 8: step 2 starts now on `main` 100ff07. The shared entity
table is the one place SDD-012 has to touch for Home Assistant, so the contributor's branch
gets a note on the issue once the table lands.

## 11. What was built (add-on side, branch `sdd013-ha-watch`, 2026-12-05)

- `app/ha.py`: `ENTITIES`, the one table (30 entries: 13 sensors and binary sensors with
  their MQTT template and the same value computed in Python, 17 buttons with their
  `/api/event` body, each with the condition that shows it). `HaHub` serves the watch
  route and keeps the owner in `/data/ha_owner.json`; `server_id` is a random
  `baby_<12 hex>` minted once in `/data/server_id` (not the hosted-summary token).
- `app/mqtt.py`: discovery is built from the table. Parity test
  (`tests/test_sdd013.py`) against the configs published before this change, captured
  in `tests/fixtures/discovery_golden.json` for three installs (default, everything on,
  Contractions hidden). Every `publish_*` tells the hub first, before the broker check,
  so the integration gets each change with no broker at all.
- Frames: `snapshot` (server, one device `baby_tracker`, entities; a button entity
  carries `press` = method, path, body, and no state; `actions` is empty), `state`,
  `event` (what `baby/event` carries), `alert` (what `baby/alert` carries), `pong`. A
  `state` frame goes out only when an entity's value changed.
- Routes: `GET`/`PUT`/`DELETE /api/ha/owner`. `PUT` answers 409 with the owner's name
  when another Home Assistant owns it, 503 while MQTT is set up but its broker is away;
  on success MQTT discovery is cleared (an empty retained config per entity). `DELETE`
  brings it back. `/api/config` adds `server_id`, `version`, `features: ["ha_watch"]`.
- Supervisor discovery: `discovery: [hms_baby_remote]` in `config.yaml`; at start the
  add-on posts `{"service":"hms_baby_remote","config":{"host":<hostname>,"port":8099}}`
  to the Supervisor, with the hostname from the same `/addons/self/info` answer the slug
  comes from (and on its retry cooldown). Checked in the Supervisor and Home Assistant
  sources: the Supervisor accepts any service the add-on lists, and Home Assistant
  starts the config flow of the integration whose domain is that service.
- Both images carry `VERSION`, so the snapshot and `/api/config` report it.
- `websockets==13.1` in `requirements.txt`: without a websocket library uvicorn
  answers every upgrade with 404, so the watch route was dead under uvicorn while the
  TestClient tests passed. Found by running the integration's own client against the
  add-on under uvicorn; a test now holds the dependency.
- Tests: 229 pass (211 before, 18 new). End to end under uvicorn with the
  integration's client: 27-entity snapshot, a button press arriving as two `state`
  frames and an `event`, a note as an `event`, a second claim refused, release.
- Not built here: the services (D3) need no new add-on route, they call the existing
  ones (`/api/event`, `/api/note`, `/api/summary`, the reminder, supply and checklist
  routes); the contraction assessment is not stored, so the integration's two
  assessment sensors start empty after an add-on restart until the next assessment
  (MQTT keeps it retained).

## 12. The integration repo (2026-12-05)

- `hms-homelab/hms-baby-remote-homeassistant`, public, MIT, first commit d949c14,
  `manifest.json` version 1.0.0. Built from `cpapdash-homeassistant` 1.0.1 (client,
  push coordinator, takeover keeping entity ids, config flow) with: buttons that POST
  their `press`, the `event`/`alert` frames fired as `hms_baby_remote_event` and
  `hms_baby_remote_alert`, eight services (`log_event`, `add_note`, `generate_summary`,
  `reminder_log`, `reminder_snooze`, `supply_adjust`, `supply_refill`,
  `checklist_reset`) over the tracker's existing routes, translations en, nl, es, fr.
- CI on the first push: hassfest, the HACS action and the tests all green. 52 tests,
  90% coverage (floor 80%), Home Assistant 2026.10.4.
- Protection as `cpapdash-homeassistant`: signed commits, one approving review, no
  force push or deletion on `main`, required checks hassfest, hacs and tests, branch
  creation for admins only.
- Not yet: the `hacs/default` PR (Albin's personal account, D8).

## 13. Proven on the hub's Home Assistant, and released (2026-12-05)

On Home Assistant 2026.12.0 at the hub, with the add-on installed fresh for the test
(Albin: "go ahead and instal it again"), SQLite, MQTT to the hub's broker:

- MQTT discovery from the shared table: the same 27 entities.
- Supervisor discovery did not work on 2026.6.0: the add-on logged "no supervisor token
  found". Cause, proven: `run.sh` began `#!/usr/bin/env bashio`, and s6-overlay resets
  the environment unless the script uses `with-contenv`. 2026.6.1 (Albin: "Yes,
  2026.6.1") starts it with `#!/usr/bin/with-contenv bashio`; the token arrives, the
  slug resolves and `POST /discovery` answers 200. After a restart Home Assistant offered
  "Baby Tracker · HMS Baby Remote" under Discovered.
- Takeover: all 27 entities to the integration, same entity ids, no `_2`, MQTT device
  removed, no retained discovery configs left, `baby/state` still published, history
  continuous. Button press, `add_note`, `log_event`, `checklist_reset`, and the
  `hms_baby_remote_event` and `hms_baby_remote_alert` events all seen live.
- Removal first gave five `_2` entity ids: Home Assistant drops the entry's registry
  entries only after `async_remove_entry` returns, and the tracker republishes MQTT
  discovery on release. Integration PR #1 frees the ids first; proven on the hub.
- The phone automation that notifies on `baby/*` was paused during the event checks; one
  MQTT button test before the pause reached both phones.
- Albin's OK on the screenshots ("lookd good"). Released: integration v1.0.0 (PR #1
  merged, 0de7ccb, GitHub release, CI green); the Marketplace link is in this README.
  Then the test install was removed from the hub ("and remove the tracker"): integration
  entry, add-on, the 31 retained MQTT messages, the integration files.
