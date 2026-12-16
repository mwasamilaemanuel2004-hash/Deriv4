# Phase 2 to Phase 6 Roadmap

Each phase must ship without reworking the contracts it inherits. A phase is
complete only when its exit criteria are met and its tests pass in CI.

## Phase numbering (owner-agreed)

| Phase | Name | State |
| --- | --- | --- |
| 1 | Foundation and core infrastructure | delivered (`60904a4`) |
| 2 | Market intelligence and data | partially delivered: Coinbase public market data for crypto; five divisions still have no adapter |
| 3 | AI brain, agents and strategy | delivered as the research and validation layer (`ba0d2d8` … `c87ef356`) |
| 4 | Quantitative trading and execution | research and validation delivered; execution gateway and institutional validation open (B3, B4) |
| 5 | Autonomous intelligence and evolution | **not started** — 5A personal buddy, 5B autonomous research and builders, 5C adaptive multi-agent operations |
| 6 | Advanced security, cyber defence and data protection | **not started** — the cryptographic inventory and its endpoint are the first artifact; plan in `docs/roadmap/PHASE_6_SECURITY.md` |

The earlier revision of this file called the operational substrate "Phase 5".
That was a numbering error: the worker, queue, governance, incidents,
authorizations and execution modes are Phase 4 operational components. They are
relabelled below as **Phase 4D**, and Phase 5 now means only the autonomous
intelligence programme, none of which is implemented.

Status: **Phase 1 delivered**, **Phase 3 delivered** (quantum research layer),
**Phase 4 partly delivered** (research, validation and controlled
operationalization; the execution gateway is absent). Phase 2 (a second real
division and the execution gateway) remains open and is the prerequisite for any
live path. Phase 5 and Phase 6 have not started.

## Phase 2 — First real division and the execution gateway

Goal: one additional market division, and one controlled gateway.

Work:

1. Pick one division with real API access (crypto is usually cheapest: Binance or
   OKX public market data, read-only keys for account data).
2. Implement `MarketDataAdapter` with `discover()` and `fetch_ticks()`, honest
   `DataQuality`, and an integration adapter with a real `probe()`.
3. Add instrument synchronisation into `instruments` and cursor tracking into
   `market_data_cursors`.
4. Add a shared provider connection pool and a short-lived cache; remove the
   per-request WebSocket opens for `/api/markets`.
5. Implement the execution gateway: the only code allowed to submit orders. It
   consumes `BrainDecision`, refuses `execution_permitted=false`, re-checks
   `LIVE_TRADING_ENABLED`, per-account acknowledgement and stake bounds, and
   writes `orders`, `executions`, `risk_assessments` and an audit event.
6. Move the manual `POST /api/trades` guards into the gateway so there is one
   enforcement point.
7. Add per-account live enablement and a two-step approval for live orders.
8. Market behaviour profiles, regime detection, pattern records and market
   memory (`market_behaviour_profiles`, `pattern_records`) so that
   `MarketIntelligence` comes from real computation instead of the caller.
9. Strategy registry: `strategy_definitions` + `strategy_versions`, immutable
   versions, parameter schemas, `StrategyEngine` implementations per division.

Exit criteria:

- The new division reports `TESTED` (not `VERIFIED` unless exercised against the
  provider in staging).
- Gateway tests cover every refusal path, including a forged `BrainDecision`.
- No order can be submitted without a persisted `risk_assessments` row.
- Mother Brain consumes real intelligence instead of caller-supplied regime.
- No fabricated metrics: an untested strategy is `EXPERIMENTAL`.

## Phase 3 — Quantum integration and research centre (delivered)

Goal: a quantum research layer that improves research, not a claim of quantum
advantage.

Delivered:

1. Exact statevector simulator with a validated gate set
   (`app/quantum/simulator.py`).
2. Provider registry that separates simulator from hardware and refuses to
   report a connection it does not have (`app/quantum/providers.py`).
3. Quantum machine learning: VQC, QNN, QSVM, with exact parameter-shift
   gradients and classical baselines (`app/quantum/qml.py`).
4. Optimisation: QAOA, quantum-inspired annealing, exhaustive reference and a
   benchmark harness (`app/quantum/optimization.py`).
5. Pattern discovery: kernel novelty, regime transitions, cross-series
   alignment, with quantum and classical scores side by side
   (`app/quantum/patterns.py`).
6. Research engine: reproducible specs, independent validation, hypothesis
   lifecycle (`app/quantum/research.py`).
7. Persistence: migration `0003` adds `quantum_experiments`, `quantum_runs`,
   `research_hypotheses`, `quantum_benchmarks`, `pattern_discoveries`.
8. API `/api/quantum/*` with `quantum.read` / `quantum.operate` and a
   `researcher` role; every mutating call is audited.
9. Mother Brain `RESEARCH` stage with bounded evidence
   (`docs/architecture/MOTHER_BRAIN_CONTRACT.md`).
10. Frontend `ResearchPanel` with honest loading, empty, restricted and error
    states.

Exit criteria, all met:

- Quantum layer implemented and covered by the quantum test modules.
- Classical and quantum engines communicate through the research engine and the
  benchmark harness.
- Deriv Pattern Lab integrated (declared scope; runs need a real series).
- Experiments are reproducible from a spec fingerprint and seed.
- Benchmark comparisons documented with measured numbers
  (`docs/quantum/QUANTUM_BENCHMARKS.md`).
- Research outputs pass independent validation before reaching Mother Brain.
- No fake hardware, fake results or fake performance claims: `hardware` is
  `unknown` everywhere.

Known gaps, carried into the debt register: no hardware provider, no volume data
for liquidity questions, no scheduler that feeds a lab automatically.

## Phase 4 — Institutional validation

Goal: prove the whole system is correct, stable, secure and measurably
performant before live deployment.

Work:

1. Replay validation: run the full pipeline against recorded market sessions and
   compare decisions with expectations.
2. Risk validation: adversarial scenarios (gap risk, stale data, duplicate
   signals, correlated exposure) with recorded outcomes.
3. Quantum validation at a useful scale: 10 to 20 qubit circuits on the
   simulator, a hardware provider if credentials exist, and a documented
   quantum-versus-classical comparison per problem family.
4. Research promotion rules: which validated hypotheses may influence Mother
   Brain, with an expiry when market behaviour changes.
5. Load testing against recorded p95 budgets; failure injection for the database
   and provider connections.
6. Security validation: dependency audit, secret handling review, RBAC matrix
   test, audit-trail completeness.
7. Data quality gates: freshness, gaps, outliers, with a recorded quality report
   per division.
8. Reconciliation drills: settlement polling against `executions` and
   `positions`.

Exit criteria:

- Every division reports a measured quality and latency report.
- Every risk scenario has a recorded, reviewed outcome.
- Quantum claims are limited to what the benchmarks show.
- No unresolved high security finding.

### Status after Phase 4C / 4D

| Item | State |
| --- | --- |
| 1. Replay validation | Implemented. Deterministic digest, no-look-ahead proof, checkpoint resume, `MAX_REPLAY_BARS = 2000`. |
| 2. Risk validation | Implemented. 24 scenarios; 20 passed, 0 failed, 4 blocked on the execution gateway. |
| 3. Quantum validation at scale | Partial. 4 to 10 qubits on the simulator; no hardware provider exists. |
| 4. Research promotion rules | Partial. Mother Brain accepts `validated` evidence only; there is no expiry when market behaviour changes. |
| 5. Load testing and failure injection | Partial. Baselines recorded; no sustained load test and no database/provider fault injection. |
| 6. Security validation | Implemented in-repo (11 checks, 9 passed, 2 unverified) plus CI gates for `pip-audit`, `bandit` and the RBAC matrix tests. |
| 7. Data quality gates | Implemented. Freshness, gaps, duplicates, ordering and non-positive prices; jump thresholds are measured but not gating. |
| 8. Reconciliation drills | Not started. Requires the execution gateway. |

Phase 4 is therefore **not** complete: items 3, 5 and 8, and the four blocked
risk scenarios, depend on components that do not exist yet. Phase 4D delivered
the operational substrate (worker, queue, datasets, validation records, API and
operations panel) that those items will use.

### Phase 4B — quantitative research library

Phase 4B added a numerical library (`app/quant`) and a capability registry, and
deliberately did not add a second platform:

- Implemented and numerically validated: SMA/EMA/WMA/HMA/VWMA, crossovers, ATR,
  trend strength; historical/realised/EWMA volatility and GARCH(1,1) with
  parameter recovery; GBM, Ornstein-Uhlenbeck and jump-diffusion simulation;
  Black-Scholes with higher-order Greeks, implied volatility, binomial tree,
  Crank-Nicolson PDE and Monte Carlo, each cross-checked against the closed form;
  Kalman local level and Gaussian HMM; VaR, CVaR, drawdown, Kelly, min-variance,
  max-Sharpe, risk parity and the efficient frontier; option payoff and strategy
  analytics, max pain and put/call ratio; spread, imbalance, microprice, VWAP,
  anchored VWAP, volume profile, order-flow imbalance, Amihud illiquidity and a
  modelled slippage cost.
- Registered, not built: Heston, GJR/EGARCH, Black-Litterman, American exercise,
  copulas, classical ML, macro and factor models, trading journal and growth
  planning. The registry reports them as `not_implemented` or `data_required`;
  `docs/quant/CAPABILITY_REGISTRY.md` is generated from the code.
- Coverage: 70 capabilities — 29 `implemented`, 13 `partial`, 6 `data_required`,
  3 `research_only`, 16 `not_implemented`, 3 `unavailable`.
- The registry test asserts that every `implemented` entry names a module and a
  test file that exist, and that nothing marked `not_implemented` claims an
  implementation. That test is what makes the coverage number trustworthy.
- Read-only surface: `GET /api/quant/capabilities` and
  `GET /api/quant/capabilities/{key}`, requiring `trade.read`. No endpoint
  accepts a price series, so there is no unprovenanced data path.

Phase 4B does not change the Phase 4 exit criteria: the research capabilities that
need market data are still blocked by B1, and the execution-dependent items still
need the gateway.

### Phase 4B-2 — Coinbase public market data (delivered)

The research library had no real input because Deriv is unreachable (B1). Phase
4B-2 adds one provider that needs no credential:

- `app/integrations/coinbase.py`: public REST client (clock, products, candles,
  ticker, trades) with throttling, bounded retries and typed errors, plus a
  ticker stream with reconnect and a staleness watchdog.
- `app/markets/crypto_division.py`: the crypto division now registers market data
  (`CoinbaseMarketDataAdapter`). It registers **no execution adapter**, so
  `execution_available` is false for the division.
- `app/research/datafeed.py`: `CoinbaseSeriesSource` produces a `CandleSeries`;
  its close-only view feeds the existing research engine unchanged.
- `app/data/datasets.py`: ingestion stores full OHLCV next to the closes and
  hashes all six fields, so a version cannot hide a different high or low.
- Verified live (2026-12-15): 900 real `BTC-USD` 1m bars, zero gaps, `status=verified`,
  hash `842a6422…`; the stored series replays through the proof gate, which
  rejects the reference strategy. See `docs/integrations/COINBASE.md`.
- Unchanged on purpose: registry statuses (no capability became `implemented`
  without a recorded run), the Deriv integration, the database schema (no
  migration: `dataset_versions.payload` already carries the bars) and live
  trading, which stays disabled.

Phase 4 is still **not** institutionally validated: one dataset and one rejected
reference strategy do not prove a strategy works, and B3 stays open.

Next: a recorded multi-symbol crypto run (unlocks `macro.cross_asset`) and a
footprint run on stored trades (unlocks `microstructure.footprint`). Both need a
dataset hash in the evidence, not a new adapter.

## Phase 4D — Operational hardening (relabelled from "Phase 5")

Goal: production readiness for multiple divisions and real capital.

Work:

1. MFA enrolment and enforcement; session revocation.
2. Append-only audit storage (hash chain or WORM).
3. Per-account and per-bot live enablement with two-person approval.
4. Non-root containers, TLS termination, secrets from a manager or KMS.
5. Python lockfile, SBOM, signed images.
6. Bot registry and one background worker with `automation_jobs`
   (idempotency keys, retries, dead-letter handling, UTC timestamps).
7. Portfolio snapshots and correlation-aware limits from real positions.
8. 51Ultron MCP enablement per `docs/integrations/51ULTRON_MCP.md`
   (allow-listed jobs, dry-run first, no order submission).
9. Redis-backed rate limiting if more than one API replica is deployed.
10. Parameter search and a model registry: tie a champion to the fitted artefact
    in `model_versions`, with the same leakage controls the champion gates use.
11. Disaster recovery drills with recorded RTO/RPO.
12. Frontend router and the full institutional navigation (Home, Markets,
    Portfolio, Bots, Settings, Mother Brain, Market Intelligence, Strategies,
    Risk Center, Execution, Research Lab, Intelligence Journal, System
    Operations, Security).

Phase 4D delivered (recorded here so later phases inherit the contracts; these
are operational components of Phase 4, not Phase 5 autonomous intelligence):

- Background worker with priority, leases and retention
- Research director that queues only justified work
- Champion/challenger promotion behind six evidence gates
- Drift monitoring that opens incidents instead of demoting silently
- Incidents, flags, emergency stop, time-boxed authorizations
- Execution modes with live locked by configuration, authorization and risk
- Governance and intelligence APIs with role-based permissions

Still absent, and named as debt rather than faked: parameter learning, alert
delivery, per-strategy drift thresholds, agent-to-agent coordination.

Exit criteria:

- Two independent reviewers sign off the live-trading path.
- A restore drill meets the documented RTO.
- Security review closes every high finding in `THREAT_MODEL.md`.
- No automation can place a live order.

## Phase 5 — Autonomous intelligence and evolution (planned, not started)

Nothing in this section is implemented. It is recorded so that Phase 4 work is
not mistaken for Phase 5 delivery.

- **5A — Personal buddy and unified agent intelligence.** One conversational
  agent that reads the user's own verified state (accounts, positions,
  research, incidents) and explains it; no autonomous order placement.
- **5B — Autonomous research, opportunity discovery and builders.** The research
  director proposes hypotheses and builds datasets and strategies from verified
  inputs, under the existing proof gate and the multiple-testing controls.
- **5C — Adaptive multi-agent operations and evolution.** Specialised agents
  coordinate market intelligence, risk and execution readiness, and the platform
  adapts its own parameters within Hard Risk limits.

Entry conditions: B3 and B4 closed with recorded evidence, at least two
divisions with verified market data, and the Phase 4 exit criteria met.

## Phase 6 — Advanced security, cyber defence and data protection (planned)

One artifact exists: `GET /api/security/crypto-inventory` reports what the code
actually uses and states that the application is not quantum-safe. The migration
order and the dependency blockers are in `docs/roadmap/PHASE_6_SECURITY.md`.

Phase 6 is a separate main phase, not part of Phase 4 or Phase 5. It covers
threat detection and response, key management and rotation, supply-chain
attestation, penetration testing, red-team exercises and data-protection
controls beyond the Phase 1 baseline.

Security foundations are strengthened now, inside the phase that needs them
(hashing, RBAC, encrypted credentials, audit trails, rate limiting, dependency
audits). That work does not count as Phase 6 delivery.

## Standing rules for every phase

1. Preserve working behaviour; no duplicate engines, APIs, databases or
   dashboards.
2. No fabricated data, balances, trades, connection states or research results.
3. Live trading stays disabled by default.
4. Every architectural change ships with tests and documentation.
5. Nothing is labelled VERIFIED without exercising the real provider.
6. Simulator results are never presented as hardware results.
