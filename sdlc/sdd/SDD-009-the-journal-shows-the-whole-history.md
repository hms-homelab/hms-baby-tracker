# SDD-009: The journal shows the whole history

Status: PROPOSED
Origin: issue #13 ("Why is full history not visible and not in backup")
Baseline: 2026.5.4 (`main` 689d006)

## 1. Problem

Older rows disappear from the journal. The data is still in the database (the
reporter found it there), but `/api/log` builds the whole page from
`db.recent(200)`: the newest 200 events, whatever their age. A newborn logs
feeds, diapers, sleep and pumping many times a day, so 200 events is a few days.
After that, the journal looks like the past was deleted.

The same 200 rows feed more than the journal:

- `/api/log`'s stats and the `baby/state` payload behind the Home Assistant
  sensors (`state_stats()` in `main.py`);
- the AI summary and the contraction assessment read `db.recent(500)`.

The backup is **not** short. `export_all()` selects every row of every exported
table (`SELECT ... FROM baby_events ORDER BY id`, no limit). Checked on a scratch
database: 300 events in, 300 in the export, 200 from `recent(200)`. What the
reporter saw as a short backup was most likely the journal next to it; the reply
says so and asks for the export file if it really is short.

## 2. Non-goals

- No change to the backup format or to what it exports.
- No new database or storage; SQLite and Postgres both keep working.
- No retention or pruning: nothing is deleted, now or later.

## 3. Design

### 3.1 The journal pages back through time

`/api/log` keeps returning the newest page (what the UI shows on open), and gains
a cursor: `GET /api/log?before=<logged_at>&limit=<n>` returns the `n` rows older
than `before`. The journal shows a "Show older" control at its foot that fetches
the next page and appends it; it disappears when a page comes back short. A date
jump (open the journal at a chosen day) uses the same cursor.

Both backends get `db.page(before, limit)`; `recent(limit)` stays for the callers
that really want "the last few".

### 3.2 Stats come from time, not from a row count

Anything that means "today", "last 24 h" or "this week" is computed from the rows
in that time window (`db.between(start, end)`), not from the newest 200. The HA
sensors (`baby/state`) and `/api/log`'s stats switch to the window they
describe. This is also what a Stats tab (SDD-012) needs.

### 3.3 Sorting by time, whatever the offset

Paging by `logged_at` depends on the column sorting by real time. On SQLite it
is stored as ISO text, and a backfilled or MQTT `logged_at` keeps the client's
offset while live rows are UTC (`+00:00`), so text order is not time order (the
third defect in #14). Every `logged_at` is normalised to UTC on write, and a
one-time migration rewrites existing rows to UTC. Postgres stores `timestamptz`
and is unaffected.

## 4. Surface

- `GET /api/log?before=&limit=` (cursor); `db.page()`, `db.between()` on both backends.
- Journal: "Show older" at the foot; a date picker to jump to a day.
- `logged_at` normalised to UTC on insert and edit; a one-time UTC rewrite on
  SQLite at startup, recorded so it runs once.

## 5. Tests

- 500 events across 30 days: paging from the newest back reaches the oldest,
  no row twice, none skipped.
- Mixed offsets (`+00:00`, `-04:00`, `-05:00` across a DST change): order is time
  order after the migration.
- "Today" stats with more than 200 events in the last 24 h count all of them.
- Export still contains every row (the check in section 1, kept as a test).
