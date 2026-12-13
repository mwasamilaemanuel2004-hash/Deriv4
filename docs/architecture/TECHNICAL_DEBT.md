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

### 4. No background jobs

`automation_jobs` and `system_health_snapshots` exist but nothing schedules them.
Health is computed on request and not persisted.

Needed: one worker with a job contract, retries and dead-letter handling.

### 5. Quantum results run on a simulator only

`app/quantum/providers.py` connects only `deriv4.statevector`. Every hardware
adapter (`ibm.quantum`, `aws.braket`, `dwave.annealer`) reports `unavailable`
because no credentials are configured, and `hardware` is `unknown` everywhere.
Consequence: no result in this build involves quantum hardware, and none should
be read as evidence about hardware behaviour.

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

### 7. Research scope is declared, not wired

`pattern_lab_catalogue()` lists seven labs; only Deriv has a symbol family list,
and `data_available` is `false` for every lab because no adapter feeds a lab
directly. A run needs a caller-supplied series.

Needed: a scheduler that pulls a series from a verified adapter, records its
provenance and runs the registered experiments on a cadence.

### 5. Rate limiting is per process

`RateLimitMiddleware` uses an in-memory fixed window. Behind multiple replicas
each replica enforces its own limit. nginx covers the single-replica deployment.

Needed: Redis-backed counters if replicas are added.

### 6. MFA is schema and policy only

`mfa_credentials` exists and `app/security/mfa.py` defines TOTP provisioning and
verification, but no endpoint enrols a factor and login does not check one.

### 7. Tick history is not persisted

`market_data_cursors` and `instruments` exist; raw ticks do not. That is
deliberate: ticks do not belong in the primary relational database.

Needed: a time-series or object-store strategy before any model training.

### 8. Audit events are not immutable

`audit_events` rows are written through the application session factory. An
operator with database access can alter them.

Needed: append-only role, WORM storage or hash chaining.

### 9. Live trading switch is process-wide

`LIVE_TRADING_ENABLED` is global. There is no per-account or per-bot live
enablement, and no second approver.

### 10. No strategy or bot runtime

`strategy_definitions`, `strategy_versions` and `bots` exist with no engine that
loads or runs them. `StrategyEngine` in `app/markets/contracts.py` is the
intended seam.

## Low

### 11. SQLite is the test database

Tests run on SQLite; production is PostgreSQL. Dialect-specific SQL would only be
caught in the CI stack job. Keep migrations portable.

### 12. `main.py` is large

726 lines with auth, account, trades, agents and the Deriv error mapping. It
should be split into routers when the execution gateway lands.

### 13. Frontend has no routing

`Dashboard.tsx` renders everything on one page and uses anchor links. Institutional
navigation (Home, Markets, Portfolio, Bots, Settings) needs a router.

### 14. `request.state` is unused

`get_current_user` sets `request.state.user`; only audit uses it indirectly. A
structured request-context object would simplify logging.

### 15. Bundle size

The production JS bundle is ~177 kB (55 kB gzip). Acceptable; revisit after the
router and charting land.

## Accepted trade-offs

- The Fernet envelope keeps the existing key format. AES-256-GCM is not adopted
  because the stored ciphertext format is already authenticated encryption and a
  migration would risk existing credentials for no measurable gain.
- Two JSON columns (`agent_runs.agents`, `audit_events.detail`) are used where a
  normalised table would be heavier. Both are append-mostly and queried by id.
