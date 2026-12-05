# SDD-012: The feed sheet and the Stats tab (contributed, issue #14)

Status: ACCEPTED (order decided 2026-12-04), not built
Origin: issue #14, by TuureParviainen, with a working branch
(`TuureParviainen/hms-baby-tracker`, `feat/feed-dialog-stats`, 7 commits,
20 files, +2778 / -73, 247 tests passing per the issue)
Baseline: 2026.5.4 (`main` 689d006)
Depends on: SDD-009 (stats over time windows; `logged_at` in UTC)

## 1. Problem

A feed has a side and a length, a pump and a bottle have an amount, and none of
that has a field. Parents type it into the note ("L, 13mins"), where nothing can
count it. And there is no view of patterns: how feeds and sleep spread over a day,
a week or a month.

## 2. What the contribution brings (from the issue and the branch)

1. **Feed sheet**: Breast / Pump / Bottle open a bottom sheet with Left / Right, a
   start time (±1 h / ±10 m / ±1 m), a duration (-10 to +10 min), an amount in ml
   for pump and bottle, "Start now" with a running timer, and Undo. Journal rows
   open the same sheet to edit.
2. **Stats tab**: a 24 h clock for a day; week, month and custom ranges as
   stacked per-day pattern rows; feeding and sleep per day with averages; type
   filters. Computed in Python (DST-safe) behind `/api/stats`, drawn as SVG with no
   new dependency.
3. **Old-notes reader**: fills side and minutes from notes like "L, 13mins", with
   a preview first.
4. **Data model**: additive columns on `baby_events` (`side`, `duration_min`,
   `running`) on SQLite and Postgres; old backups still import.
5. **Three fixes**, each checked on `main` and real:
   - `MQTT_ENABLED=0` is parsed into `cfg.mqtt_enabled` and never read, so MQTT
     runs anyway;
   - restore renumbers reminders: the backup leaves out reminder ids
     (`REMINDER_FIELDS` has no `id`) while events keep their `reminder_id`, so
     after a gap events point at the wrong reminder;
   - mixed UTC offsets in `logged_at` (live rows UTC, backfilled and MQTT rows the
     client's offset) sort wrong as text on SQLite. SDD-009 section 3.3 takes
     this one.

## 3. How it lands (decisions for the maintainer)

The contributor offered to split it (fixes, data model, sheet, stats) or to write
an SDD first. This SDD is that SDD. Open decisions:

1. **Accept the feature**: the feed sheet and the Stats tab as described.
2. **The split and the order.** The contributor's proposal: the fixes, then the
   data model, then the sheet, then the stats.
3. **Stats and SDD-009**: the Stats tab reads time windows; SDD-009's
   `db.between()` and the UTC normalisation should be what it builds on, so one
   implementation, not two.
4. **The old-notes reader**: in, as an opt-in tool with its preview, or left out.
5. **i18n**: every new string (sheet, Stats tab, reader) goes through SDD-004's
   keys, filled for `en`, `es`, `fr`, `nl`.

**Decided (maintainer, 2026-12-04):** the feature is accepted and lands in the
contributor's order, as small PRs: (1) the fixes, (2) the data model, (3) the
feed sheet, (4) the Stats tab, built on SDD-009's time windows and UTC
`logged_at`.

**Decided (maintainer, 2026-12-05):** the old-notes reader is in (decision 4), as
an opt-in tool that shows its preview before it writes anything. It lands after
the data model PR, since it fills the new columns.

## 4. Review checklist for each PR

- Additive schema only, on both backends; a backup from 2026.5.4 imports.
- Tests run on SQLite and Postgres.
- No new runtime dependency.
- Strings in the i18n tables, overridable in the editor.
- The journal's "Show older" paging (SDD-009) keeps working with the new fields.
