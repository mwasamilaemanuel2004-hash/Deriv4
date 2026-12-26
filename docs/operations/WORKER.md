# Background worker

The worker is the only process that executes scheduled and queued work. The API
never runs a job inline; it writes a row and returns.

## What runs

| Kind | Handler | Requires |
| --- | --- | --- |
| `research.lab` | Behaviour profile + backtest + dataset ingest per lab | Market data adapter for the division |
| `data.backfill` | Fetch and version history | Adapter for the division |
| `data.validate` | Re-run dataset quality on the latest version | A stored dataset version |
| `validation.replay` | Deterministic replay of a strategy | A stored dataset version |
| `validation.risk` | 24 risk scenarios | Nothing external |
| `validation.security` | 11 security checks | Nothing external (2 checks stay `unverified`) |
| `research.quantum_scaling` | MaxCut at several sizes, classical vs simulator | Nothing external |
| `ops.report` | Worker, queue, division and dataset snapshot | Nothing external |
| `intelligence.director` | Surveys every division and queues data gaps, evaluations and drift checks | Nothing external (it reads readiness and datasets) |
| `intelligence.champion` | Champion/challenger evaluation of one strategy on one symbol | A verified dataset version |
| `intelligence.drift` | Compares a champion's recent window with its baseline | A champion and a dataset version |
| `ops.provider_check` | Real probe of one provider; records `connected`/`disconnected` and opens or resolves the `provider:<name>:unreachable` incident | The provider's public endpoint |
| `ops.health` | One health snapshot per division and the worker, stored in `system_health_snapshots` | Nothing external |
| `alerts.sweep` | Collects unhealthy components, open incidents, login patterns and material events, delivers them per channel policy and escalates an undeliverable critical alert into an incident. See [ALERTS.md](ALERTS.md) | Nothing external for the local sink; `ALERT_WEBHOOK_URL` for the webhook |
| `news.retention` | Deletes `market_events` older than `retention_days` (default 90) and writes a `news.retention.purge` audit event | Nothing external |

## Running it

```bash
# one pass over everything that is due, then exit
python scripts/worker.py --once

# declare the research and validation jobs, then run one pass
python scripts/worker.py --once --seed

# declare only the validation/operations jobs (no market data needed)
python scripts/worker.py --once --seed-validation

# long-running loop
python scripts/worker.py --loop --seed --interval 30
```

`--interval` is the idle sleep in seconds. The loop exits on SIGINT/SIGTERM
after finishing the job in hand, and marks the heartbeat `stopping`.

In Docker Compose the `worker` service runs
`python scripts/worker.py --loop --seed --interval 30` against the same database
and environment as the API. It exposes no port.

## Job lifecycle

```
pending ──claim──▶ running ──ok────▶ succeeded ──cadence──▶ (claimable again)
                      │
                      ├──error───▶ failed ──backoff(2s,4s,8s…max 300s)──▶ pending
                      │
                      └──error after max_attempts──▶ dead_letter (job disabled)
```

- `enqueue` is idempotent by job name: a second call re-arms the same row instead
  of creating a duplicate. A different `kind` for an existing name is refused.
- A claim is a conditional `UPDATE ... WHERE status = <observed>`; only the
  statement that changes the row wins, so two workers cannot both take a job.
- A finished job stays claimable. `succeeded` and `skipped` are claimable states,
  gated by `next_run_at`, so a cadence job runs again when its cadence arrives.
  `job_runs` holds the outcome history; `automation_jobs.status` holds the last
  outcome.
- If a worker dies mid-run, `recover_stale_runs` fails the run on the next start
  (`"worker restart: the run did not finish and was reclaimed"`) and makes the
  job runnable again.
- One run per `(job, minute)` slot: a duplicate claim inside the same minute is
  recorded as `skipped` with the reason, so a retry storm cannot multiply work.
- `attempt` counts consecutive failed runs. `max_attempts` defaults to 3, after
  which the job is `dead_letter` and disabled.
- Every run records `started_at`, `finished_at`, `duration_ms`, `status` and
  `error`. Errors are stored after `app.security.redaction.redact`, so a provider
  message cannot leak a credential into the database or the UI.
- A `data.backfill` that fails because a provider is unreachable is recorded as
  `skipped` with the provider's own error text, and the provider is marked
  disconnected in `system_health_snapshots`. The research director then proposes a
  single `ops.provider_check` instead of retrying the backfill for every symbol.
  See `docs/integrations/DERIV_CONNECTIVITY.md`.

## Priority, leases and retention

- Each job carries a `priority` (lower number runs first; default 50). The
  director runs at 5, data gaps at 10, evaluations at 40, so a health check or a
  gap backfill never waits behind a long research run.
- A claim takes a lease (`claimed_by`, `lease_expires_at`, default 300 s).
  `recover_expired_leases` fails the orphaned run with
  `"lease expired before the run finished"` and re-arms the job, so a crashed
  worker cannot leave a job claimed forever.
- `prune_history` deletes successful `job_runs` older than `retention_days`
  (default 30). Running rows, job definitions, and every run that failed or was
  dead-lettered are never pruned: a failure is the only record of why a job
  broke, so deleting it would erase the evidence. Each prune writes an
  `audit_events` row (`worker.retention.prune`) with the deleted count and the
  window, so history cannot shrink silently.

## Heartbeat and health

The worker writes a `worker_heartbeats` row each pass with `status`, `age`,
`jobs_completed`, `jobs_failed` and `last_error`.

`/api/validation/summary` reports:

| State | Condition |
| --- | --- |
| `absent` | No heartbeat row exists. Queued work will not run. |
| `stale` | Last heartbeat is older than 90 s (`heartbeat_stale_seconds`). |
| `busy` | A job is running. |
| `idle` | Alive and waiting. |
| `stopping` | Shutdown requested. |
| `error` | Last pass failed. |

The UI shows the state it is given. There is no green dot that is not backed by
a row.

## Failure handling

- A handler that raises is retried with backoff; the error text is recorded.
- A handler that returns `skipped` (no adapter, no data, dataset too large) is
  **not** a failure and is not retried. The reason is stored in the job run.
- A dead job stays in the table with its last error and `enabled = false`. It is
  re-enabled deliberately, never automatically.
- The worker never submits an order. No handler imports an execution adapter.

## Operations

```bash
# what is queued and what failed
GET /api/validation/summary
GET /api/validation/runs?kind=validation.risk

# queue a run
curl -X POST /api/validation/run -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"kind":"security"}'

# stop a schedule
curl -X POST /api/validation/jobs/validation-security/cancel \
  -H "Authorization: Bearer $TOKEN"
```

Scale-out is a single active worker today: claims are serialized by row locks,
which is safe but not parallel. A second worker is safe (leases and conditional
claims prevent double execution) but adds no throughput, because the loop
processes one job at a time. See `docs/architecture/TECHNICAL_DEBT.md`.

The worker still never submits an order. `intelligence.*` jobs read data and
write research records; the execution gate in `app/execution/modes.py` is the
only path to a broker and it refuses live mode while
`LIVE_TRADING_ENABLED=false`.
