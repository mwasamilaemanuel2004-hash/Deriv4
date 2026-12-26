# Task Registry

One list for every unfinished item in the repository, merged from PR #5, the technical
debt register, the blocker register, the capability registry notes and the integration
documentation. Duplicates were merged; nothing was deleted.

States: `DONE` `IN_PROGRESS` `BLOCKED_EXTERNAL` `NOT_STARTED`.
Priority: `P0` integrity and security, `P1` broken data and execution correctness,
`P2` BT and market intelligence, `P3` models and research, `P4` latency, `P5` terminal and
packaging.

## P0 - integrity and security

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| SEC-01 | Secrets never reach the browser | DONE | - | no route returns a credential; tests assert the secret is absent from every response | `tests/test_api_connections.py`, `tests/test_connections.py` |
| SEC-02 | Withdrawal and transfer are not delegable | DONE | - | construction refuses, evaluation refuses, API answers 422 | `tests/test_delegation.py`, `tests/test_api_delegation.py` |
| SEC-03 | A delegation cannot bypass Hard Risk | DONE | - | every decision reports `risk_gate_required=True`, `execution_permitted=False`, including waived-approval profiles | `tests/test_delegation.py::AuthorizeTests` |
| SEC-04 | Persist delegations and write one audit row per decision | NOT_STARTED | migration | a revoked grant stops working across processes; audit shows who granted what, to whom, when | - |
| SEC-05 | MFA enrolment UI | NOT_STARTED | - | TOTP enrolment and recovery codes usable from the interface | backend exists in `app/security/mfa.py` |
| SEC-06 | Dependency and secret scanning on every PR | DONE | - | CI fails on a committed secret | `.github/workflows`, secret scan job |

## P1 - connectors, data, execution

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| CON-01 | Universal connections catalogue with honest blockers | DONE | - | an unavailable venue cannot be connected and says why | `docs/integrations/UNIVERSAL_CONNECTIONS.md` |
| CON-02 | Retry, circuit breaker and latency percentiles on venue calls | DONE | - | transport faults retried twice, auth faults never retried, breaker opens after 5 failures | `tests/test_reliability.py` |
| CON-03 | Several accounts per provider | NOT_STARTED | migration widening `(user_id, provider, environment)` | two Binance accounts can be stored and told apart | - |
| CON-04 | Bind an agent to a specific connection | NOT_STARTED | CON-03 | a delegation names an account, not just a venue | - |
| CON-05 | Order placement on MEXC and Kraken | NOT_STARTED | real credentials | order lifecycle verified against demo | MEXC/Kraken clients are read-only |
| CON-06 | Verify a live account end to end | BLOCKED_EXTERNAL | the owner's keys, and a venue that does not geo-block this host | one successful authenticated call recorded with its timestamp | Binance 451, Bybit 403 from this host |
| CON-07 | MT5 / cTrader / MT4 adapters | BLOCKED_EXTERNAL | terminal gateway, OAuth2 app | connect and read balance from a demo account | see `docs/integrations/UNIVERSAL_CONNECTIONS.md` |
| CON-08 | Venue failover when one feed dies | NOT_STARTED | CON-02 | a second venue serves the same instrument within one failover policy | - |
| EXE-01 | Post-trade reconciliation for non-Deriv venues | NOT_STARTED | CON-05 | a filled order is matched to a position automatically | Deriv only |

## P2 - BT and market intelligence

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| BT-01 | BT research contract: an evidence-backed report with sources and timestamps | NOT_STARTED | - | a report refuses to state a number it cannot source | - |
| BT-02 | BT agent registered as an L3 specialist with a policy | NOT_STARTED | BT-01 | BT is in the agent catalogue, may read and propose, may never execute | - |
| BT-03 | BT terminal workspace: watchlists, chart, calendar, news, risk | NOT_STARTED | BT-01 | works at 375 px, no fabricated indicators | - |
| BT-04 | Mother Brain consumes BT intelligence with a visible confidence | NOT_STARTED | BT-02 | a decision names the BT input and its evidence | - |
| INT-01 | Cross-market regime detection shared by divisions | IN_PROGRESS | - | one detector, one contract, seven divisions reading it | `app/markets` |
| INT-02 | Contradiction detection between specialists | NOT_STARTED | BT-02 | Mother Brain flags conflicting advice instead of averaging it | - |

## P3 - models and research

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| ML-01 | Walk-forward harness wired to the model registry | IN_PROGRESS | - | a model cannot be promoted without out-of-sample results | `app/learning`, `app/backtesting` |
| ML-02 | Train one baseline gradient-boosted model on real venue history | NOT_STARTED | market history from a venue we can reach | out-of-sample metrics recorded in the registry | - |
| ML-03 | Drift detection on live features | NOT_STARTED | ML-02 | a drifted model is demoted automatically | - |
| STR-01 | Strategy retirement on measured degradation | IN_PROGRESS | - | a strategy that fails its walk-forward window is paused, with the reason stored | `app/research` |
| STR-02 | Strategy parameter search | NOT_STARTED | ML-01 | search runs offline, results are reproducible from a seed | - |
| RES-01 | Scheduled research jobs | NOT_STARTED | worker scheduler | research runs on a schedule with versioned output | - |

## P4 - latency and throughput

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| LAT-01 | Measure what we have | DONE | - | p50/p95/p99 recorded from real calls, not estimated | `app/integrations/reliability.py`, `tests/test_reliability.py` |
| LAT-02 | Surface those percentiles in the operations panel | NOT_STARTED | LAT-01 | the panel shows the numbers the recorder holds | - |
| LAT-03 | Shared market-data fan-out: one subscription, many consumers | NOT_STARTED | - | N agents read one snapshot without N subscriptions | - |
| LAT-04 | Tiered routing: deterministic filter before any LLM call | IN_PROGRESS | - | a tick that fails the filter never reaches a model | `app/intelligence` |
| LAT-05 | Backpressure and queue-depth monitoring | NOT_STARTED | - | queue depth and consumer lag are visible | - |

## P5 - terminal and packaging

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| UI-01 | Design-system contract test | DONE | - | tokens, contrast and numeric tabular figures are asserted | `frontend/src/DesignSystem.test.ts` |
| UI-02 | BT terminal layouts: professional, minimal, institutional | NOT_STARTED | BT-03 | three layouts, each switchable and saved | - |
| UI-03 | Workspace profiles saved per user | NOT_STARTED | UI-02 | a reload restores the layout | - |
| PKG-01 | PWA manifest and service worker | NOT_STARTED | - | installs on Android, reconnects after offline | - |
| PKG-02 | Windows installer | NOT_STARTED | - | a signed installer starts the app against the same backend | - |


## P2b - institutional quantitative research (directive of 2026-12-23)

Architecture, gap assessment, mathematics catalogue, RAG design, risk extensions and
benchmark protocol live in `docs/research/INSTITUTIONAL_QUANT_PROGRAMME.md`. Those
documents come first; the rows below are the implementation order they define.

| ID | Task | State | Depends on | Acceptance |
|---|---|---|---|---|
| IQR-01 | Cost and slippage model | DONE | - | every later backtest reports net, not gross | `app/quant/costs.py`, `tests/test_costs.py` |
| IQR-02 | Cointegration test (Engle-Granger) | DONE | - | recovers simulated cointegrated pairs, refuses spurious ones | `app/quant/cointegration.py`, `tests/test_cointegration.py` |
| IQR-02b | Johansen test for more than two series | NOT_STARTED | IQR-02 | trace test recovers a known rank and refuses rank zero | - |
| IQR-03 | Hidden Markov regime model | DONE | - | OOS likelihood and label instability reported | `app/quant/regimes_hmm.py`, `tests/test_regimes_kalman_evt.py` |
| IQR-04 | Kalman filter | DONE | IQR-02 | beats rolling-OLS hedge ratio OOS or is not used | `app/quant/kalman.py`, `tests/test_regimes_kalman_evt.py` |
| IQR-05 | Monte Carlo engine | DONE | - | simulated drawdown distribution matches realised on holdout | `app/quant/montecarlo.py`, `tests/test_montecarlo_overfitting.py` |
| IQR-06 | Extreme value theory | DONE | IQR-05 | tail-quantile breach counts within stated confidence | `app/quant/evt.py`, `tests/test_regimes_kalman_evt.py` |
| IQR-07 | Deflated Sharpe and PBO | DONE | IQR-05 | every parameter search reports both | `app/quant/overfitting.py`, `tests/test_montecarlo_overfitting.py` |
| IQR-08 | Fractional Kelly under Hard Risk caps | NOT_STARTED | IQR-07 | survives a 20% edge haircut inside the drawdown limit |
| IQR-09 | Knowledge base with citations (RAG) | NOT_STARTED | - | no figure answered without a chunk id; contradictions surfaced |
| IQR-10 | Model registry with promotion gates | NOT_STARTED | IQR-07 | promotion requires OOS calibration and a drift check |
| IQR-11 | Correlation-aware exposure | NOT_STARTED | - | correlated positions priced as one exposure |
| IQR-12 | Alpha decay and strategy retirement | NOT_STARTED | IQR-10 | degradation pauses the strategy and records why |
| IQR-13 | Execution quality per venue | BLOCKED_EXTERNAL | a venue that returns fills | implementation shortfall reported |
| IQR-14 | Institutional specialist agents | NOT_STARTED | IQR-09 | registered propose-only, never execute |


## P2c - adaptive trading intelligence directive (2026-12-23)

Full status map: `docs/research/ADAPTIVE_INTELLIGENCE_MASTER_PROMPT.md`.

| ID | Task | State | Depends on | Acceptance |
|---|---|---|---|---|
| MAI-01 | Market data infrastructure core (bar contracts, validation, store, feed health, provider matrix) | DONE | - | refusals tested; perf measured | `app/marketdata/`, `docs/marketdata/MAI01_DATA_INFRASTRUCTURE.md` |
| MAI-01b | Deriv streaming adapter and history backfill through `DataPipeline` | NOT_STARTED | MAI-01 | real provider rows in the store; feed health driven by live messages | - |
| MAI-01c | Postgres bar store with partitioning and migration | NOT_STARTED | MAI-01 | same queries pass against Postgres at 10M rows | - |
| MAI-02 | BT terminal workspace in the UI | NOT_STARTED | MAI-01b | brief, evidence and refusals rendered with real states |
| MAI-03 | Universal RAG store (chunking, hybrid retrieval, citations) | NOT_STARTED | pgvector evaluation | no figure answered without a chunk id |
| MAI-04 | Specialist quant agents (propose-only) | NOT_STARTED | MAI-03 | scored in the evaluation centre before acting |
| MAI-05 | Strategy lab: registry, promotion gate, decay monitoring | NOT_STARTED | IQR-07 | promotion requires OOS, net, deflated evidence |
| MAI-06 | Correlation-aware exposure and fractional Kelly | NOT_STARTED | IQR-07 | Hard Risk prices correlated positions as one |
| MAI-07 | Broker adapters for MT4/MT5/cTrader | BLOCKED_EXTERNAL | vendor SDK and test account | capability discovery reports UNAVAILABLE honestly |
| MAI-08 | Measured latency and backpressure telemetry | NOT_STARTED | - | p50/p95 latency recorded per venue, not advertised |
| MAI-09 | Data leakage and look-ahead test suite | NOT_STARTED | - | a leaking feature fails the suite |
| MAI-10 | Self-maintenance jobs (health, freshness, drift, regression) | NOT_STARTED | MAI-05 | scheduled reports and draft PRs, never autonomous edits |
| MAI-11 | Agent evaluation centre with identical datasets and costs | NOT_STARTED | MAI-05 | no agent labelled superior without comparative evidence |
| MAI-12 | AES-256-GCM vault migration with re-encryption path | NOT_STARTED | Fernet audit | existing credentials readable throughout |


## P2d - institutional research loop (2026-12-23)

Index: `docs/research/INSTITUTIONAL_RESEARCH_ARCHITECTURE.md`.

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| RSH-01 | Hypothesis gate: pre-registration, evidence rules, decision | DONE | - | one dataset can never support; negative net edge rejected | `app/research/hypotheses.py`, `tests/test_research_hypotheses.py` |
| RSH-02 | Experiment runner producing `Evidence` from a backtest run | NOT_STARTED | RSH-01, MAI-01b | net Sharpe, PBO and deflated probability filled from a real run | - |
| RSH-03 | Strategy lab registry fed only by supported hypotheses | NOT_STARTED | RSH-02, IQR-07 | no strategy enters the lab without a SUPPORTED decision | - |
| RSH-04 | Alpha decay monitor against a stored baseline | NOT_STARTED | RSH-03 | degradation pauses the strategy and records why | - |


## P2e - execution kernel (2026-12-24)

Design note with measurements: `docs/execution/NATIVE_KERNEL.md`.

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| EXE-01 | C++ book-walk and pre-trade kernel with parity tests | DONE | - | native and reference agree on 200 random books; 48x on zero-copy batch | `backend/native/mw_kernel.cpp`, `tests/test_execution_native_kernel.py` |
| EXE-02 | Wire the kernel into the order path before `gateway.submit` | DONE | EXE-01 | a screen failure cannot reach the gateway; live stays disabled | `app/execution/authorization.py`, gateway gate test |
| EXE-03 | Slippage estimates from `walk_batch_numpy` in the backtest cost model | NOT_STARTED | EXE-01, RSH-02 | cost model prices book depth, not an assumed spread | - |
| EXE-04 | End-to-end latency measurement against a live venue | BLOCKED_EXTERNAL | MAI-01b, EXE-02 | p50/p95 measured, not advertised | - |


## P2f - capital intelligence (2026-12-24)

Design note: `docs/capital/CAPITAL_INTELLIGENCE.md`.

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| CIS-01 | Nine capital classes, non-overlapping, with A/B levels | DONE | - | every named boundary lands in exactly one class | `app/capital/classes.py`, 25 tests |
| CIS-02 | Micro-capital eligibility: floor, risk budget, cost multiple | DONE | CIS-01, micro planner | WAIT when edge < multiple of cost; NOT_FEASIBLE below lot | `app/capital/eligibility.py` |
| CIS-03 | Authorisation gate enforces eligibility before the gateway | DONE | CIS-02, EXE-02 | a NOT_FEASIBLE verdict cannot reach the gateway | `app/execution/authorization.py` |
| CIS-04 | Persist class transitions with reasons and equity evidence | NOT_STARTED | CIS-01, audit log | a transition can be replayed from the record | - |
| CIS-05 | Promotion measured net of fees, funding and slippage | NOT_STARTED | CIS-04, RSH-02 | promotion refuses gross-only evidence | - |

## P2g - dynamic risk and the gate (2026-12-24)

Design note: `docs/capital/DYNAMIC_RISK.md`.

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| CIS-03b | Feed a live MarketCondition from regime and volatility calculators | NOT_STARTED | CIS-03, IQR-03 | the multiplier is computed from measured state, not a default | - |
| CIS-03c | Record the multiplier and reasons on the order audit event | NOT_STARTED | CIS-03, CIS-04 | any sized order can be explained from its record | - |

## P2h - AFIBD reliability (2026-12-24)

Design note and honest coverage table: `docs/reliability/AFIBD.md`.

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| AFI-01 | Loss diagnostics with fixed precedence and no invented causes | DONE | - | an out-of-envelope loss with no fault is UNDETERMINED | `app/reliability/losses.py` |
| AFI-02 | Instruction hierarchy and compliance checks | DONE | - | a lower level cannot raise risk or enable live | `app/reliability/discipline.py` |
| AFI-03 | Record diagnoses in the existing incident registry | DONE | governance.incidents | one incident table, evidence in the detail | `test_reliability_losses.py` |
| AFI-04 | Emit failure diagnostic events from agent inactivity and scheduler misses | DONE | observability | a silent agent produces a finding | `app/reliability/watchdog.py` |
| AFI-05 | Notifications with severity, dedupe and escalation | DONE (format/routing) | AFI-03 | no duplicate spam for one incident | `watchdog.Notifier`; transport not wired |
| AFI-06 | Agent and strategy scorecards | DONE (computation) | strategy registry | a repeated failure restricts the agent | `governance_ops`; storage not wired |
| AFI-07 | Connector readiness contract | DONE; live run NOT_STARTED | MAI-01b | auth success is not reported as TRADE_READY | `readiness.ConnectorChecks` |

## P2i - streaming (2026-12-24)

Design note and live results: `docs/marketdata/STREAMING.md`.

| ID | Task | State | Depends on | Acceptance | Evidence |
|---|---|---|---|---|---|
| MAI-01b | Provider-agnostic streaming with honest status | DONE | MAI-01 | a stopped stream cannot yield a stored tick | `app/marketdata/streams` |
| MAI-01c | Live read-only verification of public streams | DONE (3/5) | MAI-01b | only a parsed message counts as verified | `scripts/verify_streams.py --live` |
| MAI-01d | Authenticated account/order streams | NOT_STARTED | credentials | account state comes from the venue | - |
| MAI-01e | Persistent tick sink and bar aggregation | NOT_STARTED | storage budget | ticks land in the existing store | - |

## Revised order of work

P0 first. Then CON-03 and CON-04, then a real BT feed (so briefs stop depending on
caller-supplied candles), then IQR-01 and IQR-02, because every number measured afterwards
depends on costs being net and on a spread test that is allowed to fail.

## Order of work

P0 first because the security claims are the ones a user relies on. Then CON-03/CON-04
because "which account does this agent trade" is the question every later feature asks.
BT comes after that: a terminal that shows numbers it cannot source would violate the rule
this project is built on.
