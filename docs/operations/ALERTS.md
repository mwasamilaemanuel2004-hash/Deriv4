# Alert delivery (MW-007)

An alert is a recorded claim that something needs attention, together with the
evidence that produced it. This module decides *what* is worth telling someone,
*through which channel*, and *what actually happened when it tried*. It never
assumes a notification was received.

Code: `backend/app/alerts/` (contracts, channels, policy, service, sources, sweep),
table `alert_deliveries` (migration `0012`), routes `/api/alerts*`, jobs
`alerts.sweep` and `news.retention`.

## What becomes an alert

| Source | Condition | Kind | Severity |
| --- | --- | --- | --- |
| Health contract | component `degraded` / `stale` / `down` | `stale_data` for `integration:*`, else `system` | warning, critical when `down` |
| Open incidents | incident status is open | `incident` | the incident's own severity |
| Audit trail | ≥ 5 denied logins in 15 minutes, or a failed `security.*` action | `security` | warning |
| Market events | materiality ≥ 0.60 **and** confirmation `confirmed`/`official` | `material_event` | warning, critical at ≥ 0.85 |

A rumour never becomes an alert. A single wrong password never becomes an alert.
A healthy system produces an empty sweep, and the sweep reports zero alerts
rather than inventing a heartbeat.

## Channels

| Channel | State | Behaviour |
| --- | --- | --- |
| `local` | always `available` | writes one structured log line per alert |
| `webhook` | `unconfigured` until `ALERT_WEBHOOK_URL` is set | POSTs `{"text", "alert"}`; 2xx is a delivery, anything else is a failure with the status code recorded |

`GET /api/alerts/channels` returns the state of each channel. A channel that is
not configured shows `unconfigured` with `configured: false`; it is never
reported as healthy.

## Delivery record

One row per `(dedupe_key, channel)` in `alert_deliveries`:

| Column | Meaning |
| --- | --- |
| `status` | `pending`, `delivered`, `failed`, `suppressed`, `unavailable` |
| `attempts` | attempts that reached the transport (an unavailable channel stays at 0) |
| `last_error` | the last transport error, truncated to 255 characters |
| `delivered_at` | when the condition was last successfully delivered |
| `next_attempt_at` | when the next attempt is allowed |
| `detail` | the evidence: component name, incident key, event id, count |

## Policy

`AlertPolicy` (defaults, overridable per call):

- `cooldown` 30 minutes — the same `dedupe_key` does not notify again inside it.
- `retry_delay` 10 minutes — wait after a transport error.
- `max_attempts` 3 — after which the delivery is `failed`, not `pending`.
- `webhook_min_severity` warning — info stays on the local sink.
- `webhook_enabled` true — set false to keep everything local.

## Escalation

A **critical** alert that no channel accepts becomes an incident
`alert:<dedupe_key>` at `alerts.sweep`. Two guards keep this from looping:

1. An alert whose kind is `incident` is never escalated — incident notifications
   cannot spawn incident notifications.
2. The cooldown and attempt budget apply to the escalated condition like any
   other, so a permanently broken channel escalates once, not every sweep.

An unconfigured webhook counts as "no channel accepted", so a critical alert
with no webhook configured escalates on the first sweep instead of waiting for a
retry budget that can never succeed.

## Jobs

| Kind | Cadence | Does |
| --- | --- | --- |
| `alerts.sweep` | 10 min | collect, deliver, escalate, report counts |
| `news.retention` | daily | delete `market_events` older than `retention_days` (default 90), write `news.retention.purge` to the audit trail |

Both are seeded by `python scripts/worker.py --seed-validation`.

## API

| Route | Permission | Returns |
| --- | --- | --- |
| `GET /api/alerts` | `system.read` | deliveries (newest first) + summary, optional `status` filter |
| `GET /api/alerts/channels` | `system.read` | channel states |
| `POST /api/alerts/sweep` | `system.operate` | the sweep outcome, and writes an `alerts.sweep` audit event |

## Status of this work

| Item | Status |
| --- | --- |
| Alert contract, policy, dedupe, retry budget | IMPLEMENTED, TESTED |
| Local sink delivery | IMPLEMENTED, TESTED |
| Webhook channel | IMPLEMENTED, TESTED with an injected transport; **never exercised against a real endpoint** (UNVERIFIED) |
| Escalation of undeliverable critical alerts | IMPLEMENTED, TESTED |
| `alerts.sweep` and `news.retention` jobs | IMPLEMENTED, TESTED |
| Email / SMS / Slack channels | NOT IMPLEMENTED — no provider credentials exist |
| Alert acknowledgement / silencing UI | NOT IMPLEMENTED |
