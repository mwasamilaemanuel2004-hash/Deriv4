# Increment 3 — Event Persistence

Increment 2 left the event monitor in a dictionary inside the API process. That
was an honest but temporary state: a restart lost the history, two workers
disagreed, and nothing could age out. This increment gives events a table.

## What changed

| Piece | File |
| --- | --- |
| Model | `backend/app/models.py` (`MarketEvent`) |
| Migration | `backend/migrations/versions/0011_market_events.py` |
| Store | `backend/app/news/store.py` |
| API | `backend/app/api/news.py` (ingest writes, reads come from rows) |
| Pipeline | `backend/app/news/pipeline.py` (`assess_records`, `conflicting_records` extracted as pure functions) |

## Schema

```
market_events
  id                 integer primary key
  event_id           varchar(32) unique      -- fingerprint-derived identity
  fingerprint        varchar(32) indexed
  source, tier, confirmation
  category           varchar(32) indexed
  headline, url
  published_at, event_at, retrieved_at
  entities, symbols, divisions, tags, notes, scenarios   -- JSON
  materiality        float
  surprise           float null
  duplicate_of, correction_of                            -- lineage
  created_at, updated_at
```

Indexes: `event_id` (unique), `fingerprint`, `retrieved_at`, `category`, and
`(category, event_at)`.

## Why the shape

* **Identity is the fingerprint.** The same story from two wires is one row.
  The unique constraint makes that a database fact rather than a dictionary
  convention.
* **Interpretation is stored, not recomputed.** A review six months from now
  must see what the engine concluded then, with the notes it wrote about what it
  could not establish — not what today's rules would say.
* **Lineage columns.** `duplicate_of` and `correction_of` let a reviewer walk
  from a corrected story back to the original without a separate audit table.
* **`retrieved_at` drives retention.** Keeping a row is a decision about how
  long we hold what we learned; that is the retrieval time, not the event time.
* **Scores are floats.** Materiality and surprise are ranks, not money, so they
  do not need `Numeric`.

## Behaviour

| Operation | Rule |
| --- | --- |
| `record_event` | Insert, or replace in place when the incoming materiality is at least the stored one |
| `list_events` | Newest retrieval first, bounded by `limit` |
| `recent` | Dated by `coalesce(event_at, published_at, retrieved_at)`, matching the monitor's precedence |
| `purge_before` | Deletes by retrieval time and returns the count |
| `retention_cutoff` | 90 days by default |

`POST /api/news/events` now returns `stored` (created) alongside `duplicate`
(identity already existed). `GET /api/news/assessment` computes from rows, so
Mother Brain and the operator see the same picture across processes and
restarts.

## Migration safety

`0011` only creates a table. `downgrade` drops it. No earlier revision reads it,
so a rollback loses event history and nothing else. `test_market_events_are_
reversible` downgrades to `0010`, asserts the table is gone, and upgrades again.

The head is asserted in three places (`tests/test_migrations.py`,
`tests/test_api_system.py`, the CI health contract) and all three were bumped
together.

## Tests

| File | Count | Covers |
| --- | --- | --- |
| `tests/test_news_store.py` | 7 | Round-trip, duplicate upgrade, weaker copy refused, ordering, monitor reach, assessment from rows, retention |
| `tests/test_api_news.py` | 11 (was 9) | Adds persistence + dedupe and stored-event assessment |
| `tests/test_migrations.py` | 12 (was 11) | Adds `0011` reversibility |

## Still open

* Retention is a function, not a scheduled job; no audit row is written for a
  purge (MW-047).
* `EventPipeline` still exists for the pure `/analyze` path and for the
  Mother Brain in-process use in tests. It is no longer the system of record.
