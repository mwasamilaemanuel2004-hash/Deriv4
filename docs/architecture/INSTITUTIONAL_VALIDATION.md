# Institutional validation (Phase 4C)

> **Current status: TESTED, not yet VALIDATED.** The validation machinery works
> and is covered by the test suite, but it has no real market data to validate
> against. Deriv is recorded as `DISCONNECTED` (provider HTTP 520), so every
> dataset-dependent scenario is `blocked` or `skipped`. See
> `docs/architecture/BLOCKER_REGISTER.md` (B1, B3) before describing Phase 4 as
> institutionally validated.

The validation layer answers one question with evidence: *which parts of this
platform have actually been proven to work, and which have not?* It never
answers that question with a guess. Every result below is produced by code that
ran, stored in PostgreSQL, and readable through `/api/validation`.

Statuses used everywhere, in this order of strength:

| Status | Meaning |
| --- | --- |
| `passed` / `verified` | The check ran against real inputs and met its expectation. |
| `partial` | The suite ran; some checks passed and some were blocked or unverified. |
| `unverified` | The check needs a tool or credential that is not present. It is not a pass. |
| `blocked` | The scenario cannot be exercised because the component under test does not exist yet. |
| `failed` | The check ran and did not meet its expectation. |
| `skipped` | The job declined to run for a stated reason (no data, no adapter, too large). |
| `never_run` | No record exists. |

`passed` never includes `blocked` or `unverified`. A run whose checks are mixed
is stored as `partial`, so a green dashboard cannot hide a missing component.

## Components

### 1. Datasets (`app/data/datasets.py`)

Market history is ingested once, validated, hashed and versioned. Nothing else
in the platform re-fetches history for research.

- `validate_series` measures bars, duplicates, ordering, gaps, non-positive
  prices and maximum gap, and returns a `QualityReport` (`passed` plus `issues`).
- `normalise` drops duplicate timestamps and sorts by time; it never invents a
  bar and never fills a gap.
- `content_hash` is a SHA-256 over symbol, division, source, timestamps and
  prices. Identical content is deduplicated: re-ingesting the same history does
  not create a new version.
- Changed content creates a new version with `parent_version_id` and
  `lineage` (`source`, `request`, `retrieved_at`, `checks`).
- Storage is bounded by `MAX_STORED_BARS` (5000). Tick history belongs in a
  time-series store, not in the relational database; the relational record holds
  metadata, quality and a bounded sample for replay. See
  `docs/architecture/TECHNICAL_DEBT.md`.
- `freshness_gate(version, cadence_minutes)` refuses use once the data has
  exhausted twice the lab cadence. Stale data is reported as `stale`, never
  silently reused.

Provenance fields are mandatory: a dataset version without `source` cannot be
created, and a synthetic series is only ever created inside tests.

### 2. Deterministic replay (`app/validation/replay.py`)

Replay re-runs a registered strategy bar by bar and proves three things:

- **Determinism** — two runs over the same dataset and strategy produce the same
  `decision_digest` (SHA-256 over every `(index, position, equity)` step).
- **No look-ahead** — `verify_no_lookahead` perturbs every future bar and
  asserts the decision at the probe index does not change.
- **Resumability** — checkpoints every N steps allow a run to stop and continue
  with the same digest.

The reference implementation re-evaluates the strategy over the window ending at
each bar, which is quadratic: ~160 ms for 500 bars. `MAX_REPLAY_BARS` (2000)
bounds it, and a larger dataset is refused with a stated reason rather than
truncated silently.

### 3. Risk scenarios (`app/validation/risk_scenarios.py`)

24 named scenarios (RS-01 … RS-24) exercise the Risk Guardian and the data
layer: daily loss, drawdown, consecutive losses, exposure, correlation,
position sizing, kill switch, stale data, invalid observations, adapter
disconnection, and the execution paths.

Current result on a clean database: **24 scenarios, 20 passed, 0 failed, 4
blocked** (RS-12, RS-13, RS-14, RS-15). The blocked four need an execution
gateway that does not exist. They stay `blocked` — and the suite reports
`partial` — until it does.

### 4. Security checks (`app/validation/security_checks.py`)

11 checks (SEC-01 … SEC-11) assert the platform's own security invariants:
password hashing, token encryption, RBAC, account isolation, live-trading
default, Mother Brain order routing, credential redaction, CORS, security
headers, dependency audit and secret scanning.

Current result: **11 checks, 9 passed, 0 failed, 2 unverified**. SEC-10
(`pip-audit`) and SEC-11 (secret scan) are `unverified` in the worker process
because the tools are not installed there. CI runs them as real gates.

`app/security/redaction.py` is the shared redactor used by SEC-09 and by any
adapter that surfaces a provider error.

### 5. Division readiness (`app/markets/readiness.py`)

Readiness is computed from evidence, not configuration:

| Status | Evidence required |
| --- | --- |
| `verified` | Adapter present, a dataset version exists, its quality passed, data is fresh. |
| `partially_implemented` | Adapter present, no fresh verified dataset. |
| `no_adapter` | No adapter is registered for the division. |
| `no_data_source` | Adapter exists but reports no data source. |
| `stale` | Last verified dataset has exhausted its freshness budget. |

Today: `deriv` is `verified` once a dataset exists; the other six divisions are
`no_adapter` and their adapters report `unavailable`. `/api/system/divisions`
and the validation summary both report this verbatim.

## Worker and queue (`app/workers/runtime.py`)

Validation runs are jobs, not request handlers. The request only enqueues.

- `enqueue` writes an `automation_jobs` row and a `pending` `job_runs` row,
  respecting a `slot_key` so one job cannot stack up duplicates.
- `claim_next_job` takes the earliest due job with a row-level lock and marks it
  `running` with a lease. A crashed worker's lease expires and the job returns
  to `pending`.
- `execute_job` runs the handler with a timeout, records duration, attempt and
  outcome, and either schedules the next run (cadence) or applies exponential
  backoff (1, 2, 4 … minutes) on failure.
- After `max_attempts` the run is `dead` and the job is disabled. A dead job
  stays visible with its error; it is never retried silently.
- Every execution writes a heartbeat row, so `/api/validation/summary` can say
  `absent` when no worker is alive instead of pretending the queue is healthy.

Handlers: `data.backfill`, `data.validate`, `validation.replay`,
`validation.risk`, `validation.security`, `research.quantum_scaling`,
`research.lab`, `ops.report`.

## API

| Route | Permission | Behaviour |
| --- | --- | --- |
| `GET /api/validation/summary` | `system.read` | Worker, queue, datasets, divisions, latest run per kind, counts, recent runs, blockers. |
| `GET /api/validation/runs?kind=` | `system.read` | Recorded runs, newest first. |
| `GET /api/validation/runs/{id}` | `system.read` | One run with its full evidence. |
| `POST /api/validation/run` | `system.operate` | Enqueues a job (202). Never runs it inline. |
| `POST /api/validation/jobs/{name}/cancel` | `system.operate` | Disables the job. A run already inside a handler finishes and is recorded. |
| `GET /api/system/divisions` | `system.read` | Division readiness with adapter, data and execution state. |

`POST /api/validation/run` accepts `risk_scenarios`, `security`, `replay`,
`quantum_scaling` and `report`. Unknown kinds are rejected with 422. No route in
this module submits, amends or cancels an order, and live trading remains
disabled.

## Evidence and limits

- A run stores `total`, `passed`, `failed`, `evidence` and `triggered_by`. The
  evidence contains the measurements that produced the status, so a reviewer can
  check the claim without re-running anything.
- The quantum scaling run records classical and simulator timings and memory.
  Every row has `is_hardware = false`; `hardware_available` is `false` and no
  quantum advantage is claimed (`docs/quantum/QUANTUM_BENCHMARKS.md`).
- Validation says nothing about profitability. A strategy that replays
  deterministically can still lose money.

## Champion decisions and drift (Phase 4D follow-up)

Drift detection and demotion are deliberately split between a machine and a
person:

1. `intelligence.drift` compares a champion's recent window with its stored
   baseline and writes a `drift_observations` row with the baseline, the
   observed value, the delta, the threshold, the window and the rule used.
2. A `degrading` verdict opens one `drift:<division>:<symbol>:<strategy>`
   incident (severity `warning`) carrying the observation id, the metric, the
   numbers and the window. Repeated observations reuse the open incident.
3. Nothing demotes automatically. `POST
   /api/intelligence/champions/{division}/{symbol}/demote` requires
   `governance.operate`, a written reason of at least 12 characters, and at least
   two degrading observations inside the 14-day lookback window. An
   administrator (`admin.users`) may force it; the forced flag is stored in the
   event evidence so the exception is auditable.
4. Every promotion, replacement, reinstatement and demotion writes a
   `strategy_champion_events` row with actor, reason and evidence. The
   evaluation history in `strategy_evaluations` is never deleted, so a demoted
   strategy can be re-examined and promoted again if it passes every gate.

A champion is a research designation at every step. `live_eligible` is `false`
in every response that mentions a champion.

## Provider connectivity gates data collection

A recorded provider disconnection changes what the research director proposes.
While `integration:<provider>` is `disconnected`, the director emits one
`provider.connectivity` intent instead of one backfill per symbol; the job kind is
`ops.provider_check`, which runs a real probe and either resolves the incident or
records the newest error. `data.backfill` writes the same record when its request
fails. Evidence: `docs/integrations/DERIV_CONNECTIVITY.md`.
