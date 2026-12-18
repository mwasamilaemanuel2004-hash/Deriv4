# Increment 4 — alert delivery and event retention (MW-007, MW-047)

Two gaps closed on the existing architecture, without a new service, queue or
database:

| Gap | Before | After |
| --- | --- | --- |
| MW-007 | incidents, emergency stop and health were rows and API responses only | `alerts.sweep` collects, delivers per channel policy, records every attempt and escalates what it cannot deliver |
| MW-047 | nothing called `store.purge_before`, and material events notified nobody | `alerts.sweep` alerts stored material events; `news.retention` purges and audits |

## What was added

| Path | Purpose |
| --- | --- |
| `backend/app/alerts/contracts.py` | `Alert`, `AlertSeverity`, `AlertKind`, `ChannelState`, `DeliveryStatus`, `ChannelReceipt`, `DeliveryResult` |
| `backend/app/alerts/channels.py` | `LocalSink` (always available) and `WebhookChannel` (`unconfigured` without a URL) |
| `backend/app/alerts/policy.py` | cooldown, retry delay, attempt budget, severity → channel routing |
| `backend/app/alerts/service.py` | the only writer of `alert_deliveries` |
| `backend/app/alerts/sources.py` | health components, open incidents, login patterns, material events |
| `backend/app/alerts/sweep.py` | collect → deliver → escalate, shared by the job and the endpoint |
| `backend/app/api/alerts.py` | `GET /api/alerts`, `GET /api/alerts/channels`, `POST /api/alerts/sweep` |
| `backend/app/models.py` | `AlertDelivery` |
| `backend/migrations/versions/0012_alert_deliveries.py` | the table, its unique pair and two indexes |
| `backend/app/workers/handlers.py` | `AlertSweepHandler`, `NewsRetentionHandler` |
| `backend/scripts/worker.py` | seeds `alerts-sweep` (10 min) and `news-retention` (daily) |

Existing behaviour is untouched: `ops.health`, `ops.report`, the news pipeline,
the incident model and the execution gate are unchanged. No new dependency was
added — the webhook uses the standard library.

## Honesty rules encoded

1. A channel that is not configured reports `unconfigured` and its delivery row
   says `unavailable` with `attempts = 0`. It is never counted as delivered.
2. A rumour is never an alert; only `confirmed`/`official` events with
   materiality ≥ 0.60 qualify.
3. One denied login is not an alert; five inside fifteen minutes is.
4. A healthy system produces an empty sweep, and the response says
   `{"alerts": 0}` rather than reporting a synthetic heartbeat.
5. An undeliverable critical alert becomes an incident; incident notifications
   are never escalated again, so the loop terminates after one level.

## Verification

Backend suite: **1070 passed, 110 subtests passed** (one expectation updated:
`tests/test_validation_center.py::test_registry_exposes_every_handler_kind` now
lists the two new kinds).

| Check | Result |
| --- | --- |
| `ruff check` / `ruff format --check` | clean, 205 files |
| `mypy app` | clean, 134 files |
| `bandit -r app -ll -q` | clean (the webhook call carries a documented scheme guard) |
| Migration `0011 → 0012` and back | `test_alert_deliveries_are_reversible` |

Docker stack (`docker compose up -d --build`), fresh database:

| Probe | Observed |
| --- | --- |
| `alembic` on startup | `0011 -> 0012, alert deliveries` |
| `job_runs` after one worker pass | `alerts.sweep` succeeded, `ops.health` succeeded, `intelligence.director` succeeded |
| sweep with one open incident (real Postgres) | `{'deliveries': {'delivered': 1, 'unavailable': 1}}`, local `attempts=1`, webhook `unavailable` with `ALERT_WEBHOOK_URL is not set` |
| `GET /api/alerts` without a token | 401 |
| `GET /api/alerts/channels` (admin) | `local` available, `webhook` unconfigured |
| `POST /api/alerts/sweep` (admin) | 200, second call `{'suppressed': 1, 'unavailable': 1}` |
| `news.retention` (real Postgres) | `succeeded`, `removed: 0`, cutoff recorded |

The smoke rows created by these probes were deleted from the development
database afterwards; the stack is left clean.

## Still open

| Item | Status |
| --- | --- |
| Webhook against a real endpoint | UNVERIFIED — exercised only with an injected transport |
| Email / SMS / Slack adapters | NOT IMPLEMENTED — no provider credentials |
| Alert acknowledgement and silencing | NOT IMPLEMENTED |
| Alert counts on `/api/system/health` | NOT IMPLEMENTED — the alert record is read through `/api/alerts` |
