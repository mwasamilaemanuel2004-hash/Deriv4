# Phase 2 to Phase 5 Roadmap

Each phase must be shippable without reworking the Phase 1 contracts. A phase is
complete only when its exit criteria are met and its tests pass in CI.

## Phase 2 — First real division and the execution gateway

Goal: one additional market division, and one controlled gateway.

Work:

1. Pick one division with real API access (crypto is usually cheapest: Binance or
   OKX public market data, read-only keys for account data).
2. Implement `MarketDataAdapter` with `discover()` and `fetch_ticks()`, honest
   `DataQuality` and an integration adapter with a real `probe()`.
3. Add instrument synchronisation into `instruments` and cursor tracking into
   `market_data_cursors`.
4. Add a shared provider connection pool and a short-lived cache; remove the
   per-request WebSocket opens for `/api/markets`.
5. Implement the execution gateway: the only code allowed to submit orders.
   It consumes `BrainDecision`, refuses `execution_permitted=false`, re-checks
   `LIVE_TRADING_ENABLED`, per-account acknowledgement and stake bounds, and
   writes `orders`, `executions`, `risk_assessments` and an audit event.
6. Move the manual `POST /api/trades` guards into the gateway so there is one
   enforcement point.
7. Add per-account live enablement and a two-step approval for live orders.

Exit criteria:

- The new division reports `TESTED` (not `VERIFIED` unless exercised against the
  provider in staging).
- Gateway tests cover every refusal path, including a forged `BrainDecision`.
- No order can be submitted without a persisted `risk_assessments` row.

## Phase 3 — Intelligence layer (MBPI, regimes, patterns, memory)

Goal: market behaviour understanding per division.

Work:

1. Market behaviour profiles stored in `market_behaviour_profiles`, versioned.
2. Regime detection (trend/range/volatile/illiquid) feeding
   `MarketIntelligence.regime`.
3. Pattern records with outcome tracking in `pattern_records`.
4. Market memory: rolling statistics per instrument, not raw ticks in Postgres.
   Choose a time-series store or object storage for ticks.
5. Strategy registry: `strategy_definitions` + `strategy_versions`, immutable
   versions, parameter schemas, and `StrategyEngine` implementations per division.
6. Backtests recorded in `backtest_records` with the exact data window and
   version ids.

Exit criteria:

- Mother Brain consumes real intelligence instead of caller-supplied regime.
- Every strategy version is reproducible from stored parameters and data window.
- No fabricated metrics: an untested strategy is `EXPERIMENTAL`.

## Phase 4 — Bots, portfolios and automation

Goal: controlled autonomy.

Work:

1. Bot registry in `bots` with per-bot risk limits and schedules.
2. A single background worker with `automation_jobs` (idempotency keys, retries,
   dead-letter handling, UTC timestamps).
3. Portfolio snapshots and exposure aggregation into `portfolio_snapshots`.
4. Correlation-aware limits using real positions.
5. 51Ultron MCP enablement per `docs/integrations/51ULTRON_MCP.md` (allow-listed
   jobs, dry-run first, no order submission).
6. Redis-backed rate limiting if more than one API replica is deployed.

Exit criteria:

- A bot can be paused and resumed, and a paused bot blocks at Risk Guardian.
- A job that fails twice is visible in the API and in the audit trail.
- No automation can place a live order.

## Phase 5 — Institutional hardening and scale

Goal: production readiness for multiple divisions and real capital.

Work:

1. MFA enrolment and enforcement; session revocation.
2. Append-only audit storage (hash chain or WORM).
3. Per-account and per-bot live enablement with two-person approval.
4. Non-root containers, TLS termination, secrets from a manager or KMS.
5. Python lockfile, SBOM, signed images.
6. Load testing with recorded p95 budgets; autoscaling only when measured.
7. Reconciliation: settlement polling into `executions` and `positions`.
8. Model monitoring and drift detection in `model_versions`.
9. Disaster recovery drills with recorded RTO/RPO.
10. Frontend router and the full institutional navigation (Home, Markets,
    Portfolio, Bots, Settings, Mother Brain, Market Intelligence, Strategies,
    Risk Center, Execution, Research Lab, Intelligence Journal, System
    Operations, Security).

Exit criteria:

- Two independent reviewers sign off the live-trading path.
- A restore drill meets the documented RTO.
- Security review closes every high finding in `THREAT_MODEL.md`.

## Standing rules for every phase

1. Preserve working behaviour; no duplicate engines, APIs, databases or
   dashboards.
2. No fabricated data, balances, trades or connection states.
3. Live trading stays disabled by default.
4. Every architectural change ships with tests and documentation.
5. Nothing is labelled VERIFIED without exercising the real provider.
