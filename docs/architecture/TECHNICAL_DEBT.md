# Technical Debt

Ordered by risk. Every item states what exists today so it can be verified.

## High

### 1. Only one market division has adapters

`app/markets/registry.py` registers a bundle for `deriv` only. The other six
divisions are declared `UNAVAILABLE` and reported that way. Consequence: no
forex, crypto, stocks, commodities, indices or metals data exists.

Needed: per-division market data adapters with documented, credentialed APIs.

### 2. Mother Brain is advisory only

`MotherBrain.decide()` is deterministic and tested, and
`/api/system/mother-brain/evaluate` exposes it. It does not call any execution
path. `ExecutionPolicy.gateway_enabled` defaults to the value the API builds,
which is `False` for live and `True` for demo, but no gateway consumes it yet.

Needed: a single execution gateway that consumes `BrainDecision` and is the only
code allowed to submit orders.

### 3. Market data has no cache or rate control

`/api/markets`, `/api/account` and `/api/trades/analyze` open a new Deriv
WebSocket connection per request. `DerivConnection` reconnects per call.

Needed: a shared connection pool per provider, a short-lived cache for active
symbols, and explicit backoff accounting.

### 4. No background worker

`automation_jobs` and `system_health_snapshots` exist, and Phase 4 added lab job
rows with cadence arithmetic (`app/research/scheduler.py`) and a
`POST /api/research/labs/{name}/run` trigger. Nothing schedules them: a lab stays
`pending` until a caller runs it, and health is still computed on request.

Needed: one worker process that consumes due jobs, with retries and
dead-letter handling. The job contract and idempotent job row already exist.

### 5. Quantum results run on a simulator or a classical fallback only

`app/quantum/providers.py` connects only `deriv4.statevector`. Every hardware
adapter (`ibm.quantum`, `aws.braket`, `dwave.annealer`) reports `unavailable`
because no credentials are configured, and `hardware` is `unknown` everywhere.
Consequence: no result in this build involves quantum hardware, and none should
be read as evidence about hardware behaviour.

Phase 4 added `app/quantum/hybrid.py`, which routes problems above the 10-qubit
research budget to verified hardware when available and otherwise to an opt-in
classical fallback recorded as classical. That does not change the status of the
adapters: they are still `unavailable`.

Needed: a credentialed provider, a submission path with job polling, calibration
capture, and a hardware-verified status that is only set after a real job
returns. Until then the honest status is `unknown`.

## Medium

### 6. Pattern discovery has no volume data

`app/quantum/patterns.py` derives drift, volatility, drawdown, skew, range and
level from prices only. Liquidity and order-flow questions cannot be answered
from the Deriv tick stream, and the documentation says so.

Needed: a venue with volume or order-book data, plus a feature set that includes
it, before any liquidity claim is made.

### 7. Research scope is declared, partly wired

`pattern_lab_catalogue()` lists seven labs; only Deriv has a symbol family list.
Phase 4 added `default_jobs()` for five Deriv instruments, a cycle runner that
fetches a series, records a behaviour profile and runs pattern discovery, and a
manual trigger endpoint. What is missing is the worker that calls the runner on
its cadence, and adapters for the other six divisions.

Needed: the worker from item 4, plus per-division data adapters.

### 8. Rate limiting is per process

`RateLimitMiddleware` uses an in-memory fixed window. Behind multiple replicas
each replica enforces its own limit. nginx covers the single-replica deployment.

Needed: Redis-backed counters if replicas are added.

### 9. MFA is schema and policy only

`mfa_credentials` exists and `app/security/mfa.py` defines TOTP provisioning and
verification, but no endpoint enrols a factor and login does not check one.

### 10. Tick history is not persisted

`market_data_cursors` and `instruments` exist; raw ticks do not. That is
deliberate: ticks do not belong in the primary relational database.

Needed: a time-series or object-store strategy before any model training.

### 11. Audit events are not immutable

`audit_events` rows are written through the application session factory. An
operator with database access can alter them.

Needed: append-only role, WORM storage or hash chaining.

### 12. Live trading switch is process-wide

`LIVE_TRADING_ENABLED` is global. There is no per-account or per-bot live
enablement, and no second approver.

### 13. No strategy or bot runtime

`strategy_definitions`, `strategy_versions` and `bots` exist with no engine that
loads or runs them. `StrategyEngine` in `app/markets/contracts.py` is the
intended seam. Phase 4 added four reference strategies and a backtest engine that
can evaluate them, but no live strategy loop.

### 13a. Backtest engine is deliberately simple

One position at a time, full notional, long-or-flat, no funding, no borrow, no
partial fills. It exists to reject bad strategies early, not to model a venue.
Needed before any capital decision: venue-accurate fills, position sizing from
the Risk Guardian, and per-instrument contract mechanics.

### 13b. Research lab scheduler has no persistence of intermediate state

A lab cycle is atomic per run. A crash mid-cycle leaves the job row untouched and
the next run starts from scratch. Acceptable while runs take milliseconds;
revisit when a cycle spans multiple instruments or network calls.

## Low

### 14. SQLite is the test database

Tests run on SQLite; production is PostgreSQL. Dialect-specific SQL would only be
caught in the CI stack job. Keep migrations portable.

### 15. `main.py` is large

726 lines with auth, account, trades, agents and the Deriv error mapping. It
should be split into routers when the execution gateway lands.

### 16. Frontend has no routing

`Dashboard.tsx` renders everything on one page and uses anchor links. Institutional
navigation (Home, Markets, Portfolio, Bots, Settings) needs a router.

### 17. `request.state` is unused

`get_current_user` sets `request.state.user`; only audit uses it indirectly. A
structured request-context object would simplify logging.

### 18. Bundle size

The production JS bundle is ~177 kB (55 kB gzip). Acceptable; revisit after the
router and charting land.

## Phase 4C / 4D additions

### 19. Replay is quadratic

`app/validation/replay.py` re-evaluates the strategy over the window ending at
each bar, which is the honest reference implementation and the reason the
no-look-ahead proof is trustworthy. Cost is ~160 ms for 500 bars and ~2.5 s for
2000, so `MAX_REPLAY_BARS = 2000` refuses anything larger with a stated reason.

Needed: a streaming strategy protocol (`update(bar) -> position`) so replay is
linear, then the reference path is kept as a test oracle for the fast one.

### 20. Tick history is not stored

Dataset versions hold metadata, quality and a bounded sample (`MAX_STORED_BARS =
5000`). Tick-level research over weeks of data would bloat PostgreSQL.

Needed: a time-series store (TimescaleDB, or Parquet on object storage) with the
relational row kept as the provenance pointer. Do not raise `MAX_STORED_BARS`
instead; that trades a real cost for a fake capability.

### 21. Four risk scenarios cannot run

RS-12 (order rejection handling), RS-13 (partial fill reconciliation), RS-14
(slippage attribution) and RS-15 (execution halt) need an execution gateway.
They report `blocked` and force the suite to `partial`. That is the intended
signal: the platform has not proven execution safety because it has no execution
path.

### 22. Two security checks are unverified in the worker

SEC-10 (`pip-audit`) and SEC-11 (secret scan) need tools that are not installed
in the runtime image. They report `unverified`, and CI runs them as real gates.
Either add the tools to a worker image variant or accept `partial` here.

### 23. One worker, no priorities

Claims are serialized by a conditional update. A second worker is safe but does
not parallelise, and there is no priority ordering: a long replay can delay a
security check. Needed: priority column, per-kind concurrency limits, and a
worker pool once the job mix justifies it.

### 24. No retention policy for `job_runs`

Every run is kept forever. At 30-second intervals with a handful of jobs this is
small, but it grows without bound.

Needed: a retention job (keep N days, keep all `failed`/`dead_letter`), plus a
partition or index on `started_at` before volume matters.

### 25. Dataset quality does not gate on jumps

`validate_series` blocks duplicates, ordering, gaps and non-positive prices. Price
jumps are measured (`detect_price_jumps`) and used by the risk scenarios but are
not part of the ingest pass/fail rule, because a legitimate 25% move exists in
some markets. Needed: a per-division jump threshold policy recorded with the
dataset so the decision is auditable.

### 26. Validation runs are system-wide, not per account

`validation_runs`, `datasets` and `job_runs` are operational records with no
`user_id`. That is deliberate: they describe the platform, not a trader's
account. Anything that later carries account-specific evidence (per-account risk
replays, per-bot performance) must add an owner column and a query filter, and
must not reuse these tables without one.

## Accepted trade-offs

- The Fernet envelope keeps the existing key format. AES-256-GCM is not adopted
  because the stored ciphertext format is already authenticated encryption and a
  migration would risk existing credentials for no measurable gain.
- Two JSON columns (`agent_runs.agents`, `audit_events.detail`) are used where a
  normalised table would be heavier. Both are append-mostly and queried by id.
