# SA Grade — System Research, Integration and Gap Map

**Review date:** 2027-01-01  
**Target branch:** `phase-8.7`  
**Current integration boundary:** draft PR #16; `main` is not an implementation target.  
**Purpose:** establish a source-backed, measurable final hardening programme for the existing MWASA AI / ESMH.TRADE system. This is an integration and upgrade plan, not a rebuild proposal.

## 1. Executive assessment

The repository already contains substantially more infrastructure than a feature-list review suggests. It has one Mother Brain contract, an independent Risk Guardian, bounded agent runtime and policy enforcement, a supervisor hierarchy, live team and skill registries, data provenance/licence gates, a quant library, a strategy-validation department, market-event intelligence, capital/risk modules, provider inventories, an execution gateway, worker recovery, observability, security controls and a React frontend.

The remaining work is not to create another brain, agent registry, event bus, quant engine, execution gateway, database, or provider catalogue. It is to close the integration gaps between the existing parts and prove the complete system under normal, adversarial and sudden-change conditions.

**Current conclusion: SA GRADE is not yet achieved.** Important capabilities are implemented or tested in isolation, but the complete connected system has not been verified on the current head, several runtime intelligence capabilities are absent, and external provider evidence is missing.

The phrase “100 human brains” is treated as an ambition for breadth and parallel expertise, not a literal or scientifically measurable claim. The engineering target is a coordinated, bounded, observable multi-agent system whose capability, latency, reliability, risk and decision quality can be measured.

## 2. Baseline discovered in the repository

| System area | Existing foundation found | Current limitation / evidence boundary |
|---|---|---|
| Central authority | One `app/orchestration/mother_brain.py`; DATA → INTELLIGENCE → NEWS → STRATEGY → RESEARCH → HARD RISK → EXECUTION; veto invariants | Deterministic intent generation; no learned model currently proposes market intent |
| Agent coordination | `agent_policy.py`, `agent_runtime.py`, `supervisor.py`, task persistence and audited delegation | Fixed plans; no objective-driven task tree or dynamic parallelism/model/cost selection |
| HMACA | 12 registered teams; team probes; 17 capability fields with measured/declared distinction | 13 of 18 named roles are implemented and 5 partial; no L1 executive layer; four absent departments are recorded |
| Skills | 35 registered skills, market compatibility and activation evidence | No evaluation dataset per skill, version history or automated promotion workflow |
| LLM/Buddy | One central `app/llm/` router; local HTTP contract tests; rule-based Buddy | No provider configured in this deployment; Buddy cannot answer arbitrary questions; no model-backed agent reasoning in production |
| Data | Dataset registry, immutable versions, hashes, licence/purpose gate, Parquet reader, freshness checks | Only three datasets are currently decision-grade; other sources are unmeasured, research-only or licence/data blocked |
| Quant | Indicators, volatility, HMM, Kalman, EVT, Monte Carlo, cointegration, microstructure, costs and quant capability registry | Several advanced models need caller assumptions or stronger data; order-flow and options-chain data are not verified |
| Research/validation | In-sample/out-of-sample, walk-forward, regime splits, Monte Carlo, deflated Sharpe, PBO, benchmark, provenance and champion/challenger | Live/demo outcome learning is measured but does not automatically create a candidate update; provider cost and funding inputs remain incomplete |
| News/events | 19 event categories, provenance, deduplication, impact scenarios, persistence; news can only hold or dampen | Source adapters are unavailable; collection is supplied by API/operator rather than authenticated feeds |
| Capital/risk | Risk Guardian, position sizing, VaR/CVaR/drawdown/concentration, temperament brake, capital tiers and dynamic-risk modules | Risk limits are process defaults, not fully governed per-account profiles; joint margin and simultaneous portfolio constraints are incomplete |
| Execution | One gateway, idempotency, account-scoped adapters, sandbox/live separation, lifecycle and reconciliation | Current lifecycle hardening is partial; no current-head CI run or external provider sandbox acceptance evidence |
| Connectivity | Single provider catalogue, API/WebSocket/OAuth/SDK/MCP/browser/terminal/FIX/no-API route metadata | Catalogue entries are not adapters; no division currently qualifies as live-ready under the two-distinct-verified-venues rule |
| MT5 | Windows bridge/client and account-scoped adapter contract | Isolated per-connection Windows worker is not deployed; broker-demo evidence is missing; MT4 remains out of scope |
| Cybersecurity | RBAC, encrypted credentials, MFA, step-up, audit, redaction, rate limits, security headers, Bandit, dependency and secret scans in CI | No scheduled vulnerability scan; no runtime prompt-injection/tool-output defence because no LLM is connected; no independent penetration-test evidence |
| Reliability | Worker leases, bounded retries, dead-letter handling, queue recovery, health and latency recorder | Recovery is limited to queue repairs; it does not restart failed handlers, reconnect provider clients or perform autonomous failover; host circuit breaker is process-local |
| Frontend | React dashboard, component tests, build, bundle-secret scan and API contract checks | No browser-level end-to-end test of full user journeys or live multi-agent incident workflow |
| Scale | Database pool limits, statement timeout, indexes and constant-query list endpoints | Multi-worker contention, provider rate-limit saturation, long-running task isolation and production load/failover need measured tests |

## 3. Research findings and technology to adapt

Public repositories and research are references for patterns, not permission to copy code. Before any code reuse, inspect its licence, security posture, dependencies, maintenance and data provenance.

### 3.1 Agent orchestration and security

- OWASP's 2026 Agentic Applications guidance identifies tool misuse/exploitation as a distinct agent risk, including prompt injection, unsafe delegation, tool chaining and unintended data access. The system therefore needs policy checks at every tool boundary, not just a safe system prompt: https://genai.owasp.org/agentic-applications-2026/asi02-tool-misuse-and-exploitation/
- OWASP MCP Top 10 highlights token mismanagement, scope creep, tool poisoning and supply-chain attacks: https://owasp.org/projects/mcp-top-10/
- MCP security guidance requires audience-bound tokens, short-lived/scoped credentials, inbound token validation and no passthrough of the caller's token to upstream APIs. It also describes confused-deputy and state-handle hijacking risks: https://modelcontextprotocol.org/specification/2026-07-28/basic/authorization/security-considerations and https://modelcontextprotocol.org/docs/2026-07-28/tutorials/security/security_best_practices

**Adopt:** per-agent identity, task-scoped grants, explicit user consent, tool schema/provenance verification, output validation, immutable audit, budget/time limits, correlation IDs, replay protection, and isolation between user/account scopes. MCP is a transport/protocol option, not a permission bypass.

### 3.2 Quant and forecasting research

- Google TimesFM models are available on Hugging Face, including TimesFM 2.5 and 3.0: https://huggingface.co/google/timesfm-2.5-200m-pytorch and https://huggingface.co/google/timesfm-3.0-pytorch
- A 2026 financial-return benchmark compared pretrained time-series foundation models with neural baselines and found that ranking can improve while gains over random-walk benchmarks remain sparse and small. A foundation model must therefore enter as a challenger, not as a trusted trading oracle: https://huggingface.co/papers/2606.27100
- FRED/ALFRED provide macroeconomic time series and vintage/revision-aware observations. Use point-in-time vintages to avoid feeding revised macro values into historical decisions: https://fred.stlouisfed.org/docs/api/fred/

**Adopt:** model ensembles with simple baselines, calibrated probabilities, uncertainty intervals, regime-conditional evaluation, point-in-time data, and strict out-of-sample comparison. No forecast model may override deterministic arithmetic, Hard Risk or execution controls.

### 3.3 Open-source engineering patterns reviewed

- Omega Quant Platform: event-driven research/execution, OMS, portfolio/option risk, market-data adapters and operator workstation — https://github.com/RobbieRao/Omega-Quant-Platform
- SHPE Capital: shared event-driven engine for replay, paper and live modes; strategy, risk, portfolio and monitoring separation — https://github.com/SHPE-Capital/trading-platform
- QuantTradingOS core: deterministic event loop and clear separation of market events, strategy state and execution — https://github.com/QuantTradingOS/qtos-core
- QuantDesk: portfolio optimisation, historical/Monte Carlo VaR/CVaR and offline reproducible tests — https://github.com/pcsadz4/quantdesk
- quant-engine: research-to-live parity and explicit execution-cost modelling — https://github.com/akaloic/quant-engine

**Adopt:** common event contracts, replay parity, explicit portfolio state, deterministic risk, realistic costs, observable OMS lifecycle and offline reproducibility. Do not transplant another repository's broker integration or trust its reported performance without independent review.

### 3.4 Hugging Face data/model candidates

- `google/timesfm-2.5-200m-pytorch`: Apache-2.0 tag in the model metadata; candidate forecasting challenger, subject to model-card and runtime review.
- `google/timesfm-3.0-pytorch`: current model candidate; metadata reports a non-standard/other licence tag, so legal review is required before deployment.
- `baptle/financial_headlines_market_based`: MIT-tagged headline/next-day-market-impact dataset candidate. It is not automatically decision-grade; inspect the dataset card, schema, timestamps, leakage and source provenance before use.
- `usamaahmedsh/financial-markets-dataset-15y-train`: Parquet candidate, but its search metadata did not establish a usable licence. Do not ingest for decisions until licence and provenance are verified.

All data must pass the existing `app/data/sources.py` purpose gate. A Hugging Face listing or public GitHub CSV is not proof of a licence, quality, market representativeness or permission to inform live decisions.

## 4. System coordination design — one nervous system, not many brains

Use the existing Mother Brain, supervisors, AgentRuntime, worker queue, audit trail, data provenance and observability. Do not add a parallel orchestrator or event database.

### 4.1 Shared event envelope

Every inter-module/agent message should carry a typed, versioned envelope:

- `event_id`, `correlation_id`, `causation_id`, schema version and idempotency key.
- authenticated actor/agent identity, user/tenant scope, account and exact connection scope where relevant.
- market division, instrument identity and timeframe.
- event time, provider time, ingestion time, sequence number and freshness assessment.
- source URI/provider, licence/purpose, content hash and data-quality status.
- policy/grant reference, budget/deadline and output classification.
- payload, evidence references, confidence/uncertainty and explicit status.

The existing worker queue carries durable tasks; existing audit/order events remain authoritative for their domains. The envelope should be introduced as a shared contract and integrated with those stores, not as another source of truth.

### 4.2 Authority and communication rules

1. Mother Brain decomposes the objective and assigns bounded read/research tasks to the correct supervisors.
2. Supervisors delegate only to agents in their reporting chain.
3. Agents communicate through typed proposals/events, never through unscoped direct tool access.
4. Each agent has a least-privilege policy, explicit dataset/tool grants, token/time/retry budgets and a correlation ID.
5. A critic/reviewer checks evidence quality, disagreement and missing sources; it cannot enlarge risk.
6. Risk Guardian independently evaluates account, portfolio, market, strategy and trade limits.
7. Only the existing execution gateway may submit/cancel/modify orders.
8. Every output returns to the shared evidence/audit trail; failed or stale dependencies cause WAIT/BLOCK/PAUSE, not invented values.

### 4.3 Adaptive objective planning

Extend `supervisor.py` and the existing `AgentRuntime` to create a bounded task graph from a goal:

- classify objective and market scope;
- discover only eligible teams/skills from the live registries;
- produce a dependency DAG (data → market → quant → event/news → portfolio → risk review);
- parallelise independent read-only tasks within budgets;
- enforce deadlines, cancellation, retry class and maximum fan-out;
- merge results with provenance and disagreement;
- ask for human approval where a skill or action requires it;
- fall back to deterministic analysis or WAIT when a model/provider is unavailable.

Planning is adaptive; authority is not. Dynamic routing cannot grant new permissions or bypass the hierarchy.

## 5. Adaptive intelligence and sudden-change response

Implement a common detector/response policy using existing market quotes, behaviour profiles, news, drift, risk metrics, provider health and worker health.

| Signal | Detection | Immediate safe response |
|---|---|---|
| Quote stale, sequence regression or source mismatch | Existing quote assessment/ledger | Block new entries; retain exits and risk-reducing actions |
| Volatility/regime jump | Realised volatility, HMM posterior, change-point/CUSUM and spread shock | Re-evaluate sizing; reduce or pause new exposure |
| Spread/slippage/depth deterioration | Live quote/order-book only when available | Refuse marketable orders whose cost exceeds policy |
| News/cyber/outage event | Authenticated primary sources, source tier and event materiality | Hold/dampen; escalate confirmed exchange or security incidents |
| Provider timeout, 429, auth revocation, disconnect | Per-connection health, error class, breaker and heartbeat | Stop unsafe retries; mark data stale; reconcile uncertain orders |
| Correlated portfolio drawdown/margin stress | Cross-asset covariance, concentration, margin and stress scenarios | Portfolio-level reduce/pause/exit according to approved policy |
| Strategy/model drift | Rolling calibration, residuals, Brier score, feature/data drift and live-vs-paper gap | Demote candidate to research; do not auto-promote another strategy |
| Agent/tool anomaly | Policy violation, unusual call graph, prompt injection signals, output schema drift | Stop task, revoke task grant, quarantine output and create incident |

The response ladder must use the existing Mother Brain commands: TRADE, WAIT, REDUCE, EXIT, PAUSE, BLOCK, SWITCH_STRATEGY and EMERGENCY_MODE. Exits and risk-reducing actions must remain available where provider capability and account permissions allow them.

## 6. Quant finance, indicators and capital programme

### 6.1 Quant stack

Build on `app/quant`, `app/research` and `app/backtesting`; do not create a second quant library.

- **Mathematical core:** linear algebra, matrix conditioning, gradients, numerical methods, constrained/stochastic optimisation.
- **Statistical inference:** probability, Bayesian updating, bootstrap, Monte Carlo, multiple-testing correction, calibration and confidence intervals.
- **Time series/regimes:** ARIMA/state-space, VAR/VECM where data supports them, GARCH/EWMA, Kalman, HMM, structural-break and change-point detection.
- **Portfolio:** mean-variance, risk parity, covariance shrinkage, Black-Litterman as research, factor exposures, concentration, marginal/conditional risk and joint margin.
- **Options/derivatives:** Greeks and volatility surface only with verified chain/contract data; Heston and other stochastic-volatility models remain research until calibrated against market observations.
- **Microstructure:** spread, depth imbalance, microprice, queue and market impact only when real trade/order-book data is available. Synthetic books are test fixtures, not market evidence.
- **Quantum:** compare quantum-inspired/classical methods against strong classical baselines; no quantum-hardware or production advantage claim without hardware evidence and reproducible benchmarks.

### 6.2 Adaptive indicator framework

For each indicator, record formula/version, input requirements, warm-up, look-ahead test, numerical edge cases, market compatibility, regime usefulness and incremental value over a baseline. Dynamic indicator selection must be based on walk-forward evidence, not on the indicator that best fits the last window. Keep the existing `LookaheadTests` and capability registry authoritative.

### 6.3 Capital and growth controls

- Per-account risk profiles with approved limits, currency and environment.
- Equity/balance/free-margin freshness and per-asset balances; never sum unlike currencies without timestamped FX rates.
- Position sizing by risk budget, volatility, stop distance, contract multiplier, minimum lot and total portfolio exposure.
- Daily/weekly loss stops, max drawdown, risk-of-ruin estimate only when an empirical edge is established, and hard emergency stop.
- Shared margin, correlated exposure, simultaneous positions, funding/borrow, fees, slippage and liquidity capacity.
- Capital growth measured net of fees, spread, slippage, funding, taxes where applicable and deposits/withdrawals. Deposits are not trading profit.
- No martingale, no automatic leverage increase, no rounding up to venue minimums, no automatic live risk increase.

## 7. Cybersecurity and adversarial testing

Extend the existing security controls and validation suite. Minimum attack catalogue:

- cross-user/account/connection IDOR and confused-deputy tests;
- leaked, replayed, expired, wrong-audience and over-scoped tokens;
- MCP tool poisoning, schema poisoning, tool shadowing and malicious server metadata;
- prompt injection in news, webpages, datasets, model cards and tool outputs;
- memory/context poisoning and malicious instructions inside retrieved documents;
- SSRF, redirect abuse, DNS rebinding, unsafe URL fetch and webhook forgery;
- secret leakage in logs, traces, frontend bundles, crash reports and model prompts;
- duplicate, reordered, delayed and replayed messages; idempotency collisions;
- rate-limit exhaustion, dependency compromise, malicious package updates and supply-chain provenance;
- provider credential revocation, permission reduction and account-environment mismatch;
- concurrent cancel/fill/submit races and partial provider outages.

Every refusal must be fail-closed, scoped and auditable. Do not let an LLM authorise its own tool access, approve a strategy, change risk limits or move funds. Withdrawal/funding actions remain separately permissioned and prohibited unless explicitly implemented and independently reviewed.

## 8. Test, replay, benchmark and attack programme

The final acceptance suite must exercise the full chain, not isolated functions only.

### Market scenarios
- ordinary trend, range, gap, flash crash, volatility spike, spread widening, thin liquidity, session close/open, weekend gap and correlated multi-market shock;
- stale/out-of-order quotes, missing bars, provider clock skew, revised macro data and delayed news;
- synthetic replay plus licensed historical data with source/version fingerprints.

### Trading lifecycle
- submit accepted/rejected/timeout/unknown, partial/full fill, duplicate idempotency key, status outage, cancel/fill race, cancel timeout, reconciliation drift and restart recovery;
- account/connection/environment mismatch, permission revoked, provider rate limit and sandbox/live endpoint isolation.

### Agent/system scenarios
- 10–100 concurrent bounded tasks, dependency failure, supervisor mismatch, cyclic task graph, budget exhaustion, cancellation and worker crash;
- agent disagreement, low confidence, missing source, poisoned tool output and malformed model response;
- cross-tenant event replay, correlation mismatch, schema-version mismatch and duplicate event delivery.

### Quant and capital validation
- random walk and injected edge, regime shifts, fat tails, gaps, volatility clustering, non-stationarity, missing data and structural breaks;
- walk-forward, embargoed validation where needed, PBO/deflated Sharpe, bootstrap/Monte Carlo, cost stress, capacity and benchmark comparison;
- capital path with deposits/withdrawals separated from P&L, drawdown, ruin and joint margin stress.

### Required measured outputs
- test result and exact commit SHA;
- latency p50/p95/p99, queue lag, throughput, failure rate, recovery time and breaker state;
- decision calibration (Brier/log loss), false-positive/false-negative rates and uncertainty coverage;
- net performance after costs, drawdown, turnover, slippage and capacity;
- reconciliation completeness, duplicate-order count and unresolved-UNKNOWN age;
- security findings by severity and cross-tenant isolation result.

A synthetic scenario proves the response logic, not a real provider capability. A local fake adapter proves contract behaviour, not a broker acceptance. A model leaderboard score does not prove a trading edge.

## 9. Delivery sequence and exit gates

| Workstream | Scope | Exit gate |
|---|---|---|
| A — Execution integrity | Complete current Stage 4 lifecycle, ambiguity, reconciliation, idempotency and concurrency fixes | Exact-head tests green; no duplicate submit/cancel; unknown outcomes remain unresolved until provider evidence |
| B — System nervous system | Shared event envelope, correlation/causation, schema version, scoped subscriptions and trace propagation | Cross-agent task graph replayable; no event can cross user/account scope |
| C — Adaptive orchestration | Objective decomposition, dynamic bounded plan, parallel read-only agents, critic and graceful fallback | Goal plan is deterministic/reproducible under a fixed seed; budgets and policies always enforced |
| D — Intelligence and model router | Provider health, latency/cost/quality routing, model output validation, retrieval provenance and fallback | No model is marked available without a successful health request; no LLM authority over risk/execution |
| E — Quant and capital | Adaptive research, portfolio joint risk, cost/capacity, per-account limits and outcome evaluation | Out-of-sample evidence and capital stress pass; no automatic live promotion |
| F — Market/network resilience | Freshness, regime/change-point detection, provider breaker, reconnect, incident response and reconciliation | Fault injection produces the correct WAIT/REDUCE/PAUSE/EXIT response without invented state |
| G — Cyber defence | OWASP Agentic/MCP controls, adversarial tests, dependency and secret scanning, runtime incident handling | Critical/high findings resolved or explicitly blocked with owner and mitigation |
| H — Frontend/operator control | Mobile-first system map, team/skill state, data lineage, risk, provider health, incidents and replay controls | Browser-level tests cover onboarding, connection, analysis, approval, pause and recovery |
| I — Production readiness | Load, chaos, backup/restore, migration, observability, deployment and provider acceptance | Exact-head full CI; external sandbox evidence; recovery objectives and runbooks demonstrated |

### Non-negotiable final gates

1. One Mother Brain, one Hard Risk authority, one execution gateway, one provider catalogue, one dataset registry and one authoritative audit trail.
2. Zero cross-tenant/account/connection access in adversarial tests.
3. Zero duplicate money-moving actions under replay/concurrency tests.
4. No order marked filled/cancelled/rejected without the corresponding evidence.
5. No stale/missing data silently converted into a zero, a current quote or a clean reconciliation.
6. No provider, model, dataset, skill or capability promoted to VERIFIED/ACTIVE without reproducible evidence.
7. Full backend, frontend, security, Docker/API contract and secret checks pass on the exact release commit.
8. External broker sandbox and MT5 deployment evidence are required for the corresponding provider claims; missing credentials remain DATA_REQUIRED.
9. Main branch and PR merge remain untouched until the owner explicitly approves.

## 10. Immediate next implementation order

1. Finish and validate the Stage 4 provider lifecycle safety changes already committed on `phase-8.7`.
2. Run exact-head CI; fix every failure before adding broad features.
3. Implement the shared event envelope and correlation propagation through existing agent tasks, worker jobs, audit and observability.
4. Add objective-driven task decomposition inside the existing supervisor/AgentRuntime chain.
5. Close the largest market-intelligence gaps: authenticated data/news adapters, point-in-time macro data, cross-market shock detection and data quality.
6. Add adaptive quant/capital evaluation and outcome-to-research feedback, with candidate-only promotion.
7. Add agent/MCP threat controls and full adversarial suite.
8. Add browser E2E, multi-agent operator visibility, load/chaos and recovery validation.
9. Obtain owner-controlled sandbox credentials and MT5 Windows host evidence before provider verification.

**Status discipline:** IMPLEMENTED means code exists; TESTED means a named test passed; VERIFIED means the capability was exercised against its real external dependency; ACTIVE means it is currently enabled under policy. Keep DATA_REQUIRED, UNAVAILABLE, UNVERIFIED and BLOCKED visible. Do not collapse these states into a green dashboard.


## 11. First SA Grade implementation increment — 2027-01-01

The first integration slice now has code changes on `phase-8.7`:

### Execution lifecycle hardening
- Submission adapter errors are classified; an ambiguous/unclassified submission is recorded as `UNKNOWN` and explicitly requires reconciliation before resubmission.
- Malformed acknowledgements after a provider call are treated as `UNKNOWN`, because the side effect may already have occurred.
- Fill lookup failures no longer crash the order lifecycle; malformed fills are rejected from local persistence.
- Reconciliation reports malformed venue fills and provider read failures as critical discrepancies rather than silently accepting zero/missing state.
- Status read failures preserve the last known order state.
- Cancel exceptions retain `CANCEL_PENDING`; duplicate cancel requests are refused until provider status is refreshed.
- A confirmed still-open provider status resolves `CANCEL_PENDING` back to `ACKNOWLEDGED`.

### Coordinated objective delegation
- Added deterministic objective decomposition inside the existing supervisor module; it selects only the existing market, quant and risk supervisor chains.
- Added `POST /api/hmaca/delegate/objective`, protected by the existing `agents.write` permission.
- Each coordinated request receives a shared correlation identifier, propagated into each persisted agent task key.
- All tasks still run through `AgentRuntime` and their own policy enforcement. The combined report explicitly returns `executed=false` and `execution_permitted=false`.
- This is an initial adaptive planner, not a claim of autonomous general intelligence or a finished dynamic DAG planner. Model-backed planning, runtime provider availability, evaluation, and multi-worker trace aggregation remain open.

### Regression tests added (not yet run on this branch head)
- Provider fill/status/cancel exceptions and malformed fill handling.
- Uncertain cancellation, duplicate-cancel refusal and recovery after provider confirms the order is still open.
- Objective-to-team selection, cross-chain coordination, correlation propagation and API permission checks.

Commits for this increment:
- `19f9b09`, `7aa0aa2`, `39f1096`, `5bb8a64`, `9bad5a7` — execution lifecycle and failure safety.
- `f9cc272`, `681733b`, `6045a50`, `1b48ff7`, `16bb318`, `4667112` — lifecycle regression tests.
- `220f7b1`, `14419dc`, `14a9f90` — bounded objective coordination and correlation propagation.
- `989a34d`, `0dda9bd`, `c0df6be`, `aec986c` — supervisor and API regression tests.

**Validation:** GitHub Actions has not reported a run for the latest commits in the available run lookup. These changes are `IMPLEMENTED / TESTS_ADDED / CI_UNVERIFIED`, not TESTED or VERIFIED. PR #16 remains draft and unmerged; `main` remains untouched.


### Coordination test correction
- `76e30f1` — corrected the regression assertion to inspect the persisted `TaskReport.task_key` field directly; the shared correlation prefix remains the trace link across the coordinated tasks.

**Latest code/test commit inspected before this report amendment:** `76e30f1877533355b48819c6d95afeb978e2240d`. The report amendment is the current branch tip.  
**Exact-head CI:** the inspected code/test SHA had no GitHub Actions run or combined status for either `pull_request` or `push`; validation remains `CI_UNVERIFIED`.


## 12. SA Grade implementation increment — durable coordination and traceability

Additional code changes now exist on `phase-8.7`:

### Durable parent correlation
- Added migration `0033` and nullable `agent_task_runs.correlation_id` with correlation/time indexes. Legacy rows remain valid and unmodified.
- Propagated the parent correlation ID through `AgentTask`, `TaskReport`, the persisted task row and task-start/task-finish audit details.
- Coordinated HMACA delegation now attaches the authenticated requesting user to every child task. This closes the previous gap where coordinated task rows could be persisted without actor attribution.
- Added owner-scoped `GET /api/hmaca/traces/{correlation_id}`; a user can read only their own trace. Invalid IDs are rejected, and trace reads are bounded to 100 task records.

### Wider existing-team coordination
- Objective routing now selects the existing `backtesting_supervisor` / `backtest_analyst` chain when backtest, walk-forward, out-of-sample or validation evidence is requested.
- Objective matching now uses token boundaries and supports core Swahili market/risk terms; this avoids substring false positives such as treating “golden” as “gold”.
- Updated the existing HMACA team inventory to include the registered backtesting roles and to replace stale “fixed plans only” weaknesses with the actual remaining limits.
- The backtesting chain reads stored research evidence and produces proposals. It does not claim to run a new backtest through the agent runtime. Hard Risk remains independent and authoritative for order approval.

### Regression coverage added (not yet executed on the latest head)
- Durable correlation schema and composite index.
- Shared correlation persisted across coordinated task rows.
- Requesting-user attribution for child tasks.
- Owner-only trace retrieval and malformed trace-ID rejection.
- Objective routing into the existing backtesting chain.
- Swahili intent recognition and token-boundary matching.
- CI OpenAPI contract checks for the new HMACA objective and trace routes.

Commits for this increment:
- `e4b4c24` — migration `0033` and model field.
- `e65eed6` — AgentRuntime correlation and audit propagation.
- `4d0d4bc` — actor and correlation propagation through supervisors.
- `f5ee7e0` — authenticated actor attached at the HMACA API boundary.
- `c61c533`, `b9ab7e3` — API and migration tests.
- `4458a93`, `0c9f959` — owner-scoped trace endpoint and tests.
- `77c67f7` — CI API route contract.
- `425cad7`, `5312399`, `791d829`, `ba9985e`, `9e095d9` — backtesting-chain selection, multilingual/token-boundary routing and tests.
- `0a16f37` — HMACA registry reconciled with the implemented chains.

### CI evidence and limitation
The last available PR workflow run (`53114124403`) checked an older synthetic merge commit based on code SHA `5a9b016`, not the current branch tip. Frontend quality/tests and secret scan passed. Backend lint failed on an undefined `CATALOGUED_ONLY` reference in `app/accounts/provider_matrix.py`; type-check, security scan, dependency audit, backend tests and Docker contract were skipped. The current branch version of that file no longer contains the undefined reference (it reports `catalogued_only: 0`), but this is **not** proof that the latest branch passes CI. GitHub Actions has not supplied a run for the latest connector-created commits, and no local execution has been claimed.

**Current state:** `IMPLEMENTED / TESTS_ADDED / CI_UNVERIFIED`. PR #16 remains draft and unmerged. `main` remains untouched.


## 13. Frontend integration increment

- `c330dd9` — the existing Agent Runtime panel now includes a Mother Brain coordinated-review workflow using the authenticated HMACA objective endpoint.
- The panel displays the selected supervisor chains, each agent's proposal-only status, refusal reasons, and the shared correlation ID.
- The user can request the durable owner-scoped trace and inspect persisted agent outcomes.
- `b659cc6` — added a component test covering coordinated objective submission and trace retrieval.
- `c8df1a3` — formatting cleanup for the coordinated-review UI.

This integrates the new backend workflow into the existing frontend instead of creating a separate dashboard or duplicate agent registry. The UI has tests added, but they have not been executed on the latest branch head.


## 14. Security hardening — agent task privacy boundary

A deeper API audit found that the original agent task history and task-detail routes queried task records without filtering by owner. That could expose another user's objectives, agent outcomes and refusal details to any authenticated agent reader who knew a task key or queried the history.

The gap is now closed:
- `recent_runs` requires the authenticated `user_id` and filters at the database query.
- `GET /api/agents/tasks/{task_key}` now filters by both task key and owner; foreign records return 404.
- The task-history response now includes the durable `correlation_id` so the frontend can join a user's tasks to a coordinated trace.
- Fixed-plan HMACA delegation now also records the requesting actor, not only objective-based coordination.
- Regression coverage verifies that one user cannot list or retrieve another user's task, while the owner can still retrieve the task and its correlation metadata.

Commits:
- `7854194`, `3a4c04e` — actor attribution on the fixed-plan HMACA route and regression.
- `205d356`, `8c13313`, `f65f307` — owner-scoped agent history/detail APIs, correlation response and cross-user privacy tests.

This is an application-level ownership fix; it does not replace database row-level security in a future multi-tenant deployment. Exact-head CI and test execution remain outstanding.


## 15. Provider response binding and backtesting coordination correction

- `4cf33bd` fixes the objective planner's omission of the existing backtesting supervisor from plan construction. Detection alone no longer creates a false selected-team claim.
- `440cb5e` binds refresh/cancel responses to the exact persisted provider order ID and validates provider-reported quantities before state transitions.
- `440cb5e` converts provider position-read exceptions into critical reconciliation discrepancies, never a clean or zero-position result.
- `5bffc8b`, `c27be1f` add regression tests for these cases.

These tests are added but not executed on the latest branch head. Exact-head CI remains UNVERIFIED. Provider sandbox credentials, Windows MT5 host/demo evidence, and unimplemented provider-specific OAuth2/FIX/MCP/browser/cTrader paths remain external or implementation blockers; no live capability is promoted.


## 16. Stage 5 — authoritative Risk Guardian reuse

- `d1c10c1` introduces the explicit `BrainContext.authoritative_risk` seam.
- `76c2055`, `a057f6a` add regression coverage for approved TRADE, vetoed BLOCK and operator EMERGENCY paths. When a trusted RiskDecision is supplied, Mother Brain reuses the exact object and does not evaluate a second policy.
- This is an integration seam only. The trusted context resolver and Mother Brain-to-gateway order path remain NOT_IMPLEMENTED; the existing evaluation endpoint remains read-only and caller-context based.


## 17. Non-finite provider data is rejected

- `d6dd1ce` adds finite-Decimal validation to provider fills, status quantities, positions and balances.
- `da284f0` ensures malformed provider positions become critical reconciliation discrepancies rather than contaminating position comparison.
- `164a3a8` adds NaN/infinity regression tests for fill capture, order refresh and position reconciliation.

The code and tests are committed; no test execution is claimed on the latest head. CI remains UNVERIFIED.
