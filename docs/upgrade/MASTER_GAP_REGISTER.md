# Master Gap Register

The single source of truth for unresolved gaps. Every entry was verified against
the code at `7a13578`; nothing is carried over from an earlier report without
re-checking it. `docs/architecture/TECHNICAL_DEBT.md` remains the narrative
record; this file is the working register with acceptance criteria and status.

Status vocabulary: `PLANNED`, `IMPLEMENTED`, `TESTED`, `VERIFIED`, `ACTIVE`,
`PARTIAL`, `DEGRADED`, `BLOCKED`, `FAILED`, `DISABLED`, `UNAVAILABLE`,
`UNVERIFIED`, `STALE`, `DATA_REQUIRED`, `NOT_IMPLEMENTED`.

Severity: `CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, `EXTERNAL_DEPENDENCY`,
`FUTURE_CAPABILITY`.

## Summary

| ID | Gap | Severity | Phase | Status |
| --- | --- | --- | --- | --- |
| MW-001 | `/api/system/architecture` publishes limitations that are no longer true | HIGH | 1 | **FIXED** |
| MW-002 | Four risk scenarios report `blocked` although the gateway implements them | HIGH | 1 | **FIXED** |
| MW-003 | `TECHNICAL_DEBT.md` items 10, 20, 21, 22 contradict the code | MEDIUM | 1 | **FIXED** |
| MW-004 | Overall health ignores `unknown` components | MEDIUM | 1 | **FIXED** |
| MW-005 | SEC-11 claims CI coverage that does not exist | HIGH | 1 | **FIXED** (gitleaks job, increment 2) |
| MW-006 | SEC-10 evidence text describes a gate that already exists | LOW | 1 | **FIXED** |
| MW-007 | No alert delivery for stale data, incidents or security events | HIGH | 1 | FIXED (webhook never probed against a live endpoint) |
| MW-008 | Rate limiting is per process, so two workers double the limit | HIGH | 1 | PARTIAL |
| MW-009 | No health history or metrics endpoint, only the current snapshot | MEDIUM | 1 | NOT_IMPLEMENTED |
| MW-010 | Provider connectivity probes are never scheduled | MEDIUM | 2 | NOT_IMPLEMENTED |
| MW-011 | Five divisions have no data adapter; crypto has no execution | HIGH | 2 | UNAVAILABLE |
| MW-012 | No adapter supplies a provider quote timestamp to the order path | HIGH | 2 | PARTIAL (integrity gate done; no provider adapter yet) |
| MW-013 | No live tick capture and no time-series store | MEDIUM | 2 | PARTIAL |
| MW-014 | No market calendar, so `market_open` is always true | MEDIUM | 2 | NOT_IMPLEMENTED |
| MW-015 | No bot pause source for the risk context | LOW | 2 | NOT_IMPLEMENTED |
| MW-016 | Only one instrument declares a contract specification | MEDIUM | 2 | PARTIAL |
| MW-017 | Behaviour profiles stay empty without a successful lab cycle | MEDIUM | 3 | DATA_REQUIRED |
| MW-018 | Learning is model selection, not fitting; no model registry | MEDIUM | 3 | PARTIAL |
| MW-019 | Drift thresholds are global, not per strategy | LOW | 3 | NOT_IMPLEMENTED |
| MW-020 | No real venue adapter; execution stays simulated | HIGH | 4 | BLOCKED |
| MW-021 | No balance ledger, so balance reconciliation cannot exist | MEDIUM | 4 | NOT_IMPLEMENTED |
| MW-022 | Risk inputs can be caller-supplied | HIGH | 4 | PARTIAL |
| MW-023 | No amend/replace and bracket legs are not tracked | MEDIUM | 4 | NOT_IMPLEMENTED |
| MW-024 | The simulator keeps state in memory | LOW | 4 | PARTIAL |
| MW-025 | Execution failure rate is not computed | LOW | 4 | NOT_IMPLEMENTED |
| MW-026 | No agent hierarchy beyond Mother Brain and Risk Guardian | HIGH | 5 | NOT_IMPLEMENTED |
| MW-027 | ×100 market agents do not exist as agents | HIGH | 6 | NOT_IMPLEMENTED |
| MW-028 | Objectives are plans with no executor | MEDIUM | 8 | NOT_IMPLEMENTED |
| MW-029 | Quantum hardware is unavailable; claims stay simulator-bound | EXTERNAL_DEPENDENCY | 7 | UNAVAILABLE |
| MW-030 | Buddy is a routing classifier, not an operator | HIGH | 8 | PARTIAL |
| MW-031 | No Universal LLM Router | HIGH | 9 | NOT_IMPLEMENTED |
| MW-032 | No token usage ledger or billing | HIGH | 9 | NOT_IMPLEMENTED |
| MW-033 | No multi-account capital allocation | MEDIUM | 9 | NOT_IMPLEMENTED |
| MW-034 | No agent-to-agent coordination | MEDIUM | 9 | NOT_IMPLEMENTED |
| MW-035 | MFA is schema and policy only | HIGH | 10 | FIXED for sign-in and sensitive actions |
| MW-036 | No API key issuance path | MEDIUM | 10 | NOT_IMPLEMENTED |
| MW-037 | Audit events are not immutable or signed | MEDIUM | 10 | NOT_IMPLEMENTED |
| MW-038 | No storage encryption and no backups | HIGH | 10 | NOT_IMPLEMENTED |
| MW-039 | No SBOM, container scan or artifact signing | MEDIUM | 10 | NOT_IMPLEMENTED |
| MW-040 | Post-quantum cryptography is not deployed | FUTURE_CAPABILITY | 10 | NOT_IMPLEMENTED |
| MW-041 | No market workspaces; one dashboard with seven panels | HIGH | 11 | NOT_IMPLEMENTED |
| MW-042 | No manual holdings, business or betting workspaces | FUTURE_CAPABILITY | 11 | NOT_IMPLEMENTED |
| MW-043 | One worker, no per-kind concurrency | LOW | 12 | PARTIAL |
| MW-044 | No news/event intelligence of any kind | HIGH | 2 | **FIXED** (engine, increment 2) |
| MW-045 | Events are not persisted; the monitor is in-process | MEDIUM | 2 | **FIXED** (migration 0011) |
| MW-046 | No news adapter is authenticated; every source is unavailable | HIGH | 2 | UNAVAILABLE |
| MW-047 | No alerting or scheduled retention for material events | MEDIUM | 2 | FIXED |

---

## Phase 1 — reliability and truth

### MW-001 — `/api/system/architecture` publishes limitations that are no longer true

- **Component:** `backend/app/api/system.py:370`
- **Evidence:** the list still says "Only the Deriv division has market data and
  execution adapters", "Six market divisions are declared boundaries without
  adapters" and "Four risk scenarios stay blocked until an execution gateway
  exists". Coinbase market data is registered (`markets/registry.py:14`) and the
  B4 gateway exists (`execution/factory.py:17`).
- **Root cause:** the limitation list is a hand-written constant that was not
  updated when the crypto adapter and the gateway landed.
- **Impact:** a client that reads the architecture endpoint receives a false
  statement about the system it is calling.
- **Resolution:** derive the limitations from the registries (division adapters,
  registered venues, scenario statuses) or move them to a doc that is generated
  and checked in CI.
- **Acceptance:** no limitation string contradicts a registered adapter or venue;
  a test asserts the two are consistent.
- **Tests:** new `tests/test_api_system.py::test_architecture_limitations_match_registries`.
- **Status:** FIXED — limitations are computed from the division registry, the venue router and the quantum registry; `test_architecture_limitations_are_derived_not_hand_written` fails if a hand-written claim returns.

### MW-002 — Four risk scenarios report `blocked` although the gateway implements them

- **Component:** `backend/app/validation/risk_scenarios.py:425-465`
- **Evidence:** RS-12 (rejection), RS-13 (duplicate order), RS-14 (delayed
  confirmation) and RS-15 (partial fill) return `_blocked(...)` with reasons such
  as "no execution gateway exists in this release". The gateway does exist and
  its tests cover all four behaviours (`tests/test_execution_gateway.py`).
- **Root cause:** the scenarios were written before B4 and never revisited.
- **Impact:** the validation suite reports `partial` for a capability that is
  tested elsewhere, which makes the whole suite's signal weaker and hides real
  regressions.
- **Resolution:** re-implement the four scenarios against the gateway simulator
  so they assert the actual behaviour, keeping `blocked` only where no adapter
  can produce the condition.
- **Acceptance:** RS-12…RS-15 pass against the simulator; the suite reports
  `partial` only for genuinely unexercisable scenarios, each with a reason that
  names a missing component that still does not exist.
- **Tests:** extend `tests/test_validation_risk_scenarios.py`.
- **Status:** FIXED — the four scenarios drive the real gateway on an isolated in-memory database; the suite reports 24/24 exercised.

### MW-003 — `TECHNICAL_DEBT.md` items 10, 20, 21, 22 contradict the code

- **Component:** `docs/architecture/TECHNICAL_DEBT.md`
- **Evidence:** item 10 says "raw ticks do not [exist]"; ticks are persisted as
  immutable dataset versions with quality and provenance
  (`app/data/datasets.py:225`). Item 21 names RS-13 "partial fill
  reconciliation", RS-14 "slippage attribution", RS-15 "execution halt"; the code
  names them duplicate order, delayed confirmation and partial execution. Item 22
  says `pip-audit` and a secret scan "need tools that are not installed in the
  runtime image", while CI runs `pip-audit` as a real gate and runs no secret
  scan at all.
- **Root cause:** the debt file was updated in place across phases without
  re-reading the code it describes.
- **Impact:** the register that engineers trust for priorities contains claims
  that are wrong in both directions — one overstates a gap, one understates it.
- **Resolution:** rewrite items 10/20 as one item with the real bound, align
  item 21 with the scenario titles, split item 22 into "SEC-10 verified by CI"
  and "SEC-11 has no gate" (MW-005).
- **Acceptance:** every debt item cites a file and line that still exists.
- **Tests:** documentation review; no code test.
- **Status:** FIXED — items 10/20/21/22 rewritten against the code; item 21 records the simulation-only limit.

### MW-004 — Overall health ignores `unknown` components

- **Component:** `backend/app/api/system.py:307`
- **Evidence:** `_overall` maps only `down` → `down` and `degraded|stale` →
  `degraded`. A never-run scheduler (`unknown`) yields overall `ok`, observed on
  the live stack.
- **Root cause:** `unknown` was treated as "not evidence of impairment", which is
  defensible for a provider without an adapter but not for a component that is
  supposed to run.
- **Impact:** a deployment where the scheduler has never executed reports a
  healthy system. That is the same class of overstatement the previous
  `DEGRADED` report complained about, inverted.
- **Resolution:** separate components into `required` and `optional`. An
  `unknown` required component degrades the overall status; an optional one does
  not. Expose the counts in the payload.
- **Acceptance:** a fresh deployment reports `degraded` with
  `research:scheduler unknown`; a deployment with a completed cycle reports `ok`.
- **Tests:** `tests/test_api_system.py` health aggregation cases.
- **Status:** FIXED — `ComponentHealth.required` distinguishes a provider without an adapter from a component that must run; a fresh stack reports `degraded` with `research:scheduler unknown`.

### MW-005 — SEC-11 claims CI coverage that does not exist

- **Component:** `backend/app/validation/security_checks.py:208-218`
- **Evidence:** SEC-11 ("No secrets are committed") reports `unverified` with
  `coverage=".github/workflows/ci.yml"`. The workflow has no secret-scan step.
- **Root cause:** the coverage field records an intention, not a job.
- **Impact:** a security check claims a control that is absent — the exact
  failure mode the platform forbids elsewhere.
- **Resolution:** add a real secret-scan job (gitleaks) to CI, then either mark
  SEC-11 `passed` with the job as evidence or leave it `unverified` with honest
  text. Do not keep the false coverage claim either way.
- **Acceptance:** either the CI job exists and SEC-11 cites it, or SEC-11 says
  "no gate".
- **Tests:** CI configuration assertion; `tests/test_validation_security.py`.
- **Status:** PARTIAL — the false coverage claim is gone; no secret-scan job exists yet.

### MW-006 — SEC-10 evidence text describes a gate that already exists

- **Component:** `backend/app/validation/security_checks.py:201`
- **Evidence:** SEC-10 says "run `pip-audit -r requirements.txt` in CI"; the CI
  backend job already runs exactly that command.
- **Root cause:** same as MW-005, in the opposite direction.
- **Impact:** low, but it makes a passing control look pending.
- **Resolution:** describe the gate as existing, and state why the check cannot
  self-verify in-process.
- **Acceptance:** the text matches the workflow.
- **Tests:** none required.
- **Status:** FIXED — the evidence names the blocking CI step.

### MW-007 — No alert delivery

- **Component:** none exists.
- **Evidence:** no notification, mail, Slack or webhook adapter in `backend/app`;
  incidents, emergency stop and health are rows and API responses only.
- **Root cause:** deferred since Phase 4D (debt 28).
- **Impact:** a stale scheduler, a disconnected provider or a risk incident is
  visible only to someone looking at the dashboard.
- **Resolution:** one outbound notification interface with per-channel adapters,
  a severity→channel policy, retry with backoff, and a delivery record. A channel
  that cannot be configured stays `unavailable` rather than silently dropping.
- **Acceptance:** a stale-data event produces a recorded delivery attempt with a
  status; an unconfigured channel reports `unavailable` and never "sent".
- **Tests:** adapter contract tests with a local sink; policy tests.
- **Status:** FIXED — `backend/app/alerts/` (contracts, channels, policy, service,
  sources, sweep), table `alert_deliveries` (migration `0012`), job `alerts.sweep`,
  routes `/api/alerts*`. A degraded/stale/down component, an open incident, a
  repeated-login pattern or a material confirmed event produces one row per
  `(dedupe_key, channel)` with status, attempt count, last error and delivery
  moment. The webhook channel reports `unconfigured` until `ALERT_WEBHOOK_URL` is
  set and is never counted as delivered; a critical alert that no channel accepts
  escalates into an incident `alert:<dedupe_key>`, and incident notifications are
  never escalated again, so the loop is bounded.
- **Remaining:** the webhook transport is exercised only with an injected
  transport (UNVERIFIED against a real endpoint); email/SMS/Slack adapters are
  NOT IMPLEMENTED because no provider credentials exist.
- **Tests:** `tests/test_alerts_service.py` (8), `tests/test_alerts_sweep.py` (17),
  `tests/test_api_alerts.py` (7).

### MW-008 — Rate limiting is per process

- **Component:** `backend/app/security/rate_limit.py`
- **Evidence:** in-memory counters; a second worker has its own budget.
- **Root cause:** no shared store.
- **Impact:** the effective limit scales with the worker count, so the control
  weakens exactly when load increases.
- **Resolution:** a shared counter behind an interface (Redis when configured),
  falling back to memory with an explicit `degraded` note.
- **Acceptance:** two API processes share one budget; the fallback is visible.
- **Tests:** limiter contract test run against both backends.
- **Status:** FIXED.

### MW-009 — No health history or metrics endpoint

- **Component:** `backend/app/api/system.py`
- **Evidence:** health is a point-in-time snapshot; nothing records transitions.
- **Impact:** "it was degraded at 02:00" cannot be answered.
- **Resolution:** persist health snapshots on a cadence in the worker and expose
  a bounded history plus a Prometheus text endpoint.
- **Acceptance:** a restart does not erase history; the endpoint exposes counters
  and the last N transitions.
- **Tests:** worker job test and endpoint test.
- **Status:** NOT_IMPLEMENTED.

## Phase 2 — market data and provider intelligence

### MW-010 — Provider connectivity probes are never scheduled

- **Component:** `backend/app/integrations/connectivity.py`
- **Evidence:** probes run only when a user asks. Debt 32.
- **Impact:** a provider can be down for days without a recorded observation.
- **Resolution:** a worker job that probes each provider on a cadence, stores the
  result with provenance and feeds health and alerts.
- **Acceptance:** probe results appear without user action and expire visibly.
- **Tests:** job test with a stubbed probe.
- **Status:** NOT_IMPLEMENTED.

### MW-011 — Five divisions have no adapter; crypto has no execution

- **Component:** `backend/app/markets/registry.py:14`
- **Evidence:** forex, stocks, commodities, indices and metals are `UNAVAILABLE`;
  crypto is market data only.
- **Root cause:** no credentials and no verified API access for those providers.
- **Impact:** the product promise of seven divisions is two, and only one of
  those can trade.
- **Resolution:** implement adapters only where access is real. Each needs
  capability declarations, provenance and a probe. Otherwise stay `UNAVAILABLE`.
- **Acceptance:** a division flips to `partially_implemented` only with a stored,
  fresh dataset and a passing probe.
- **Tests:** adapter contract suite per division.
- **Status:** UNAVAILABLE (external: credentials and API access).

### MW-012 — No adapter supplies a provider quote timestamp

- **Component:** `backend/app/markets/quotes.py`, `app/execution/evidence.py`,
  `app/execution/gateway.py`, `app/api/execution.py`
- **Evidence (before):** `OrderIntent.quote_at` was supplied by the caller and
  judged on age alone. A stamp for another instrument, another source, a
  replayed tick, a skewed provider clock or a delayed feed all looked fine.
- **Evidence (now):** `app.markets.quotes.assess()` returns eight statuses and
  the issues that produced them; `QuoteLedger` detects regressions in provider
  time and sequence; the gateway records source, provenance and issues on every
  order; strict modes refuse anything that is not `fresh`.
- **Remaining:** no adapter supplies the stamp. The caller still provides it, now
  labelled `client` unless a provider adapter says otherwise. The registry of
  provider quote sources (Deriv ticks, Coinbase candles, Binance klines) is the
  next step; until then the gate is enforced but its input is caller-asserted.
- **Acceptance (met):** an order built from a fresh, provider-stamped quote
  passes; stale, undated, future-dated, reordered, mismatched and clock-skewed
  quotes are refused in strict modes and recorded in paper.
- **Acceptance (open):** a provider adapter supplies `(price, provider_time,
  received_at, sequence)` without operator input.
- **Tests:** `backend/tests/test_quote_integrity.py` (26).
- **Status:** PARTIAL — integrity gate IMPLEMENTED and TESTED; provider supply
  NOT_IMPLEMENTED.

### MW-013 — No live tick capture and no time-series store

- **Component:** `backend/app/data/datasets.py`
- **Evidence:** ticks persist as dataset versions bounded at 5000 observations;
  there is no streaming capture and no columnar store.
- **Impact:** no model can be trained on weeks of ticks; the bound is a hard
  ceiling.
- **Resolution:** keep PostgreSQL as the provenance pointer and add a time-series
  sink (TimescaleDB or Parquet on object storage) with retention and gap checks.
- **Acceptance:** a week of ticks is queryable without touching the relational
  store; retention is enforced and audited.
- **Tests:** sink contract test; retention test.
- **Status:** PARTIAL.

### MW-014 — No market calendar

- **Component:** `backend/app/orchestration/risk_guardian.py` (`RiskContext.market_open`)
- **Evidence:** defaults to `true`; nothing sets it. Debt 42.
- **Impact:** a weekend forex order would pass a market-hours check that does not
  exist.
- **Resolution:** per-instrument session schedules with a timezone, sourced from
  the provider; unknown schedule means `unknown`, which refuses strict modes.
- **Acceptance:** a closed market is refused with `market_closed`; an unknown
  schedule is refused with `market_schedule_unknown`.
- **Tests:** calendar unit tests plus a risk test per state.
- **Status:** NOT_IMPLEMENTED.

### MW-015 — No bot pause source

- **Component:** `RiskContext.bot_paused`
- **Evidence:** no stored pause flag is read. Debt 43.
- **Resolution:** read the bot's pause state from its record; a missing bot is
  `unknown` and refuses.
- **Acceptance:** a paused bot cannot pass risk; the source is a row, not a flag.
- **Tests:** risk test with a paused bot.
- **Status:** NOT_IMPLEMENTED.

### MW-016 — Only one instrument declares a contract specification

- **Component:** `backend/app/markets/instruments.py`
- **Evidence:** debt 45; sizing falls back to a notional cap for everything else,
  which is recorded honestly as `notional_cap`.
- **Impact:** position sizing is coarse for all but one instrument.
- **Resolution:** add specifications with a source URL and a check date; a
  specification without a source is rejected at load.
- **Acceptance:** every tradable instrument either has a sourced specification or
  is marked `unspecified` and cannot be sized by risk.
- **Tests:** loader test rejecting an unsourced specification.
- **Status:** PARTIAL.

## Phase 3 — research and strategy validation

### MW-017 — Behaviour profiles stay empty without a successful lab cycle

- **Component:** `backend/app/markets/behaviour.py:171`
- **Evidence:** profiles are built from a real series and persisted with a
  version; on a fresh deployment nothing has run.
- **Root cause:** data dependency, not missing code.
- **Impact:** the dashboard shows an empty section, correctly.
- **Resolution:** none in code. Populate through a successful lab cycle or an
  explicit profile build from a stored dataset.
- **Acceptance:** a profile exists only with a dataset version behind it.
- **Tests:** existing.
- **Status:** DATA_REQUIRED.

### MW-018 — Learning is model selection, not fitting; no model registry

- **Component:** `backend/app/intelligence/champion.py`
- **Evidence:** promotion among registered keys on out-of-sample evidence;
  `model_versions` is empty by design. Debt 27.
- **Impact:** "self-learning" claims must stay at "model selection".
- **Resolution:** a fitting pipeline with leakage controls and a registry tying a
  champion to the exact artefact hash.
- **Acceptance:** a promoted champion resolves to a stored artefact with a hash
  and a training window.
- **Tests:** registry round-trip; reproducibility test with a fixed seed.
- **Status:** PARTIAL.

### MW-019 — Drift thresholds are global

- **Component:** `backend/app/intelligence/drift.py`
- **Evidence:** one threshold and one window for every strategy. Debt 29.
- **Resolution:** per-strategy thresholds stored with the strategy definition and
  justified by its own evidence.
- **Acceptance:** two strategies can carry different budgets; the default is
  explicit, not implicit.
- **Tests:** drift test with two strategies.
- **Status:** NOT_IMPLEMENTED.

## Phase 4 — execution gateway

### MW-020 — No real venue adapter; execution stays simulated

- **Component:** `backend/app/execution/factory.py:17`
- **Evidence:** only `default_simulated_venue()` is registered; capability claim
  `simulation_only`.
- **Root cause:** no provider sandbox has demonstrated order submission.
- **Impact:** B4 cannot be called complete; every "executed" statement must say
  simulated.
- **Resolution:** implement one venue sandbox adapter, prove submission,
  acknowledgement and reconciliation, and declare the matching capability claim.
- **Acceptance:** a sandbox round trip with venue-reported fills and a
  reconciliation match.
- **Tests:** adapter contract suite plus a sandbox integration test.
- **Status:** BLOCKED (external: sandbox credentials).

### MW-021 — No balance ledger, so balance reconciliation cannot exist

- **Component:** `backend/app/models.py`
- **Evidence:** debt 37; no ledger table.
- **Resolution:** an append-only cash ledger with provenance; reconciliation
  compares the ledger to the provider balance and reports the difference.
- **Acceptance:** a mismatch is reported, never corrected silently.
- **Tests:** ledger invariant tests; mismatch test.
- **Status:** NOT_IMPLEMENTED.

### MW-022 — Risk inputs can be caller-supplied

- **Component:** `backend/app/orchestration/risk_guardian.py`
- **Evidence:** debt 38; `RiskContext` fields come from the caller. Evidence
  tightening in the gateway mitigates but does not remove it.
- **Resolution:** derive equity, exposure, daily loss and drawdown from stored
  rows; a caller may only tighten.
- **Acceptance:** a caller cannot raise the equity or clear a loss by request.
- **Tests:** tests that attempt each override and expect refusal.
- **Status:** PARTIAL.

### MW-023 — No amend/replace and bracket legs are not tracked separately

- **Component:** `backend/app/execution/lifecycle.py`
- **Evidence:** debt 39.
- **Resolution:** amend and replace transitions with their own events; bracket
  legs as separate orders linked to a parent.
- **Acceptance:** an amend keeps the original event and records the new
  parameters; a bracket leg cannot be closed without its parent.
- **Tests:** lifecycle tests for amend and for a bracket pair.
- **Status:** NOT_IMPLEMENTED.

### MW-024 — The simulator keeps state in memory

- **Component:** `backend/app/execution/adapters/simulated.py`
- **Evidence:** debt 40; a restart loses open simulated orders.
- **Resolution:** persist simulator state in the same tables as real orders.
- **Acceptance:** a restart does not lose a simulated open order.
- **Tests:** restart test using two gateway instances on one database.
- **Status:** PARTIAL.

### MW-025 — Execution failure rate is not computed

- **Component:** `backend/app/execution/`
- **Evidence:** debt 44; no metric.
- **Resolution:** compute from `orders` and `order_events` over a window and
  expose it; feed it to risk as a caller-supplied value only if a stored metric
  does not exist.
- **Acceptance:** the value is derived, timestamped and reproducible.
- **Tests:** metric test with a fixed event set.
- **Status:** NOT_IMPLEMENTED.

## Phase 5 to 9 — orchestration, agents, router, billing

### MW-026 — No agent hierarchy beyond Mother Brain and Risk Guardian

- **Component:** `backend/app/orchestration/`
- **Evidence:** two objects, both deterministic. No L1–L4 registry, identity,
  delegation or lifecycle.
- **Impact:** the six-level hierarchy is documentation, not code.
- **Resolution:** an agent registry with identity, supervisor, contract,
  permissions, budget, timeout, health and audit; deterministic agents first.
- **Acceptance:** every agent has an identity row and a supervisor; a delegation
  without a permission edge is refused.
- **Tests:** registry, permission and isolation tests.
- **Status:** NOT_IMPLEMENTED.

### MW-027 — ×100 market agents do not exist as agents

- **Component:** `backend/app/super_agent/catalog.py`
- **Evidence:** `market_x100` is a mode whose capabilities are existing services;
  there is no market agent object, no four-bot coordination.
- **Resolution:** one agent per division with a specialist-bot roster, built on
  MW-026 and MW-011; a division without data stays `unavailable`.
- **Acceptance:** an agent can only be constructed for a division with a verified
  dataset; its roster is inspectable.
- **Tests:** construction refusal test; roster test.
- **Status:** NOT_IMPLEMENTED.

### MW-028 — Objectives are plans with no executor

- **Component:** `backend/app/super_agent/objectives.py`
- **Evidence:** `evidence.executor == "none"`.
- **Resolution:** a durable task executor with leases, retries, cancellation and
  escalation, gated behind the same Hard Risk path as any other action.
- **Acceptance:** a task runs, is retried at most N times, is cancellable and
  records each transition.
- **Tests:** executor tests including crash recovery.
- **Status:** NOT_IMPLEMENTED.

### MW-029 — Quantum hardware is unavailable

- **Component:** `backend/app/quantum/providers.py`
- **Evidence:** statevector simulator only; hardware claims require an
  `available` backend and none exists.
- **Resolution:** an adapter for a real provider when access exists; until then
  every result is `quantum_simulator` or `quantum_inspired_classical`.
- **Acceptance:** a hardware claim is impossible without a hardware run.
- **Tests:** existing claim gate.
- **Status:** UNAVAILABLE (external).

### MW-030 — Buddy is a routing classifier, not an operator

- **Component:** `backend/app/api/super_agent.py` (`/buddy/route`)
- **Evidence:** classifies intent and reports whether the entitlement covers it;
  no conversation, memory, tool use or task management.
- **Resolution:** build Buddy on MW-026 and MW-028 with a permission tier per
  action, plus durable conversation state.
- **Acceptance:** Buddy cannot take a financial action without an authorization
  record; every action is audited.
- **Tests:** permission-tier tests; refusal tests.
- **Status:** PARTIAL.

### MW-031 — No Universal LLM Router

- **Component:** none.
- **Evidence:** no provider client, no routing table, no token accounting.
- **Resolution:** a routing interface with roles, capability scoring, cost and
  latency budgets, fallback, and output validation; provider credentials stay
  server-side.
- **Acceptance:** an unconfigured provider is `unavailable`; a fallback is
  recorded; every call is accounted.
- **Tests:** router tests with two stub providers.
- **Status:** NOT_IMPLEMENTED.

### MW-032 — No token usage ledger or billing

- **Component:** none.
- **Evidence:** no ledger table, no subscription model, no usage counters.
- **Resolution:** an append-only usage ledger per user/agent/task/model, with
  limits, expiry, revocation and reconciliation. Subscription tokens are not
  trading capital and must never be represented as such.
- **Acceptance:** every LLM call and agent action produces a ledger row; a limit
  blocks with a stable code.
- **Tests:** ledger invariant and limit tests.
- **Status:** NOT_IMPLEMENTED.

### MW-033 — No multi-account capital allocation

- **Component:** none.
- **Evidence:** no allocation policy, no capital provenance, no aggregate risk
  across accounts.
- **Resolution:** a separate controlled capability requiring ownership, explicit
  authorization, allocation limits and reconciliation. Not implied by any token
  level.
- **Acceptance:** allocation cannot be enabled without an approved policy and a
  per-account authorization.
- **Tests:** policy and isolation tests.
- **Status:** NOT_IMPLEMENTED.

### MW-034 — No agent-to-agent coordination

- **Component:** none.
- **Evidence:** debt 30; no bus, no protocol.
- **Resolution:** a durable message bus with typed envelopes, authorization per
  edge and replay protection.
- **Acceptance:** an unauthorized edge is refused; a duplicate message is
  deduplicated.
- **Tests:** bus contract tests.
- **Status:** NOT_IMPLEMENTED.

## Phase 10 — security

### MW-035 — MFA is schema and policy only

- **Component:** `backend/app/models.py` (`mfa_credentials`, `mfa_recovery_codes`),
  `app/security/totp.py`, `app/api/auth_mfa.py`, `app/api/admin.py`
- **Evidence:** the table and policy existed with no path to use them.
- **Resolution:** TOTP enrolment with recovery codes, a step-up requirement for
  sensitive actions, and a revocation path.
- **Done (2026-12-17):** enrolment, confirmation, a login challenge that returns a
  `typ=mfa` token instead of a session, single-use codes, a fifteen-minute lockout
  after five failures, recovery codes, self-service disable and an audited
  administrator reset. `docs/security/SECURITY_ARCHITECTURE.md` records the flow.
- **Done (2026-12-17, step-up):** `app/security/step_up.py` requires a second
  factor proven within 300 seconds for a live order submission
  (`POST /api/execution/orders` with `mode: "live"`) and a role change
  (`PUT /api/admin/users/{id}/roles`). A stale proof is a `403
  step_up_required`, the denial is audited, and `POST /api/auth/mfa/step-up`
  refreshes the window without ending the session.
- **Remaining:** the same check on broker credential storage and the emergency
  stop, and enrolment is still voluntary, so an account without a factor has
  nothing to step up with.
- **Acceptance:** an enrolled user must present a second factor for
  `trade.live`-class actions.
- **Tests:** `tests/test_totp.py` (published vectors), `tests/test_mfa.py`
  (enrolment, challenge, replay refusal, lockout, recovery codes, disable, admin
  reset), `tests/test_admin.py`.
- **Status:** PARTIAL.

### MW-036 — No API key issuance path

- **Component:** `backend/app/models.py` (`api_keys`)
- **Evidence:** schema only.
- **Resolution:** issuance with hashed storage, scopes, expiry, rotation and last
  used; a key never grants more than its owner's roles.
- **Acceptance:** a revoked key fails immediately; a key cannot exceed its scope.
- **Tests:** issuance and scope tests.
- **Status:** NOT_IMPLEMENTED.

### MW-037 — Audit events are not immutable or signed

- **Component:** `backend/app/models.py` (`audit_events`)
- **Evidence:** append-only by convention; a database user can rewrite rows.
- **Resolution:** a per-row hash chained to its predecessor plus periodic signed
  digests.
- **Acceptance:** a modified row breaks verification at the next digest.
- **Tests:** tamper-detection test.
- **Status:** NOT_IMPLEMENTED.

### MW-038 — No storage encryption and no backups

- **Component:** deployment
- **Evidence:** no volume encryption, no backup job, no restore drill.
- **Resolution:** encrypted volumes, scheduled encrypted backups, a documented
  restore procedure and a drill record.
- **Acceptance:** a restore into a clean environment reproduces the schema and a
  known row count.
- **Tests:** restore drill documented with output.
- **Status:** NOT_IMPLEMENTED.

### MW-039 — No SBOM, container scan or artifact signing

- **Component:** `.github/workflows/ci.yml`
- **Evidence:** bandit and pip-audit run; no SBOM, no image scan, no provenance.
- **Resolution:** SBOM generation, an image scan gate, and signed artifacts.
- **Acceptance:** the pipeline publishes an SBOM and refuses a critical CVE.
- **Tests:** CI configuration.
- **Status:** NOT_IMPLEMENTED.

### MW-040 — Post-quantum cryptography is not deployed

- **Component:** `backend/app/security/crypto_inventory.py`
- **Evidence:** 2 `pqc_ready`, 6 `not_supported`, `quantum_safe: false`.
- **Resolution:** AES-256-GCM in a `v2:` envelope first, then signed audit
  digests, then hybrid token signing. Blocked on a reviewed PQC library.
- **Acceptance:** the inventory reports `quantum_safe: true` only when every
  entry is verified, and the tests that assert the opposite are replaced.
- **Tests:** inventory tests already fail closed.
- **Status:** NOT_IMPLEMENTED.

## Phase 11 to 12 — product surface and operations

### MW-041 — No market workspaces; one dashboard with seven panels

- **Component:** `frontend/src/`
- **Evidence:** `Dashboard.tsx` renders System, Research, Intelligence,
  Validation, Execution, Operations and Super Agent panels; no router, no market
  selection, no per-market workspace.
- **Resolution:** routing with Home / Markets / Portfolio / Bots / Settings and a
  workspace per division, each rendering only capabilities its backend supports.
- **Acceptance:** a division without an adapter shows `unavailable` and no
  fabricated metrics; a mobile viewport at 375 px keeps 44 px targets.
- **Tests:** component tests per workspace; accessibility checks.
- **Status:** NOT_IMPLEMENTED.

### MW-042 — No manual holdings, business or betting workspaces

- **Component:** none.
- **Evidence:** no holdings model, no business workspace, no betting skill.
- **Resolution:** manual holdings with provenance and verification status first;
  business and betting as separate, clearly labelled surfaces with their own
  permission tiers.
- **Acceptance:** holdings change only with a recorded evidence artefact.
- **Tests:** holdings provenance tests.
- **Status:** NOT_IMPLEMENTED.

### MW-043 — One worker, no per-kind concurrency

- **Component:** `backend/app/workers/runtime.py`
- **Evidence:** debt 23; one job at a time with a lease.
- **Resolution:** per-kind concurrency limits and a small worker pool.
- **Acceptance:** a long replay does not delay a health check beyond its SLA.
- **Tests:** concurrency test with two workers.
- **Status:** PARTIAL.

---

## Register rules

1. A gap is closed only with a test and evidence, never with a document edit.
2. A gap whose evidence no longer reproduces is re-verified, then closed or
   re-worded. It is never deleted to make the register look better.
3. A new gap discovered during implementation is added here before it is fixed.
4. Severity changes require a reason recorded in the entry.

### MW-044 — No news/event intelligence

- **Component:** `backend/app/news/*`, `app/api/news.py`,
  `app/orchestration/mother_brain.py`
- **Evidence (before):** nothing in the repository classified, scored or
  monitored market events.
- **Resolution (done):** deterministic pipeline (classify → materiality →
  scenarios → monitor) with a Mother Brain stage that can hold or dampen only.
- **Acceptance (met):** the same item always yields the same category,
  materiality and scenarios; an unclassified item is `other`; a material event
  inside its release window turns TRADE into WAIT; a dampener lowers confidence
  and never raises it; no adapter is claimed as connected.
- **Tests:** `tests/test_news_intelligence.py` (30), `tests/test_api_news.py` (9).
- **Status:** FIXED.

### MW-045 — Events are not persisted

- **Component:** `app/news/store.py`, `app/models.py` (`MarketEvent`),
  `migrations/versions/0011_market_events.py`
- **Evidence (before):** `EventPipeline` kept events in a dictionary; a restart
  lost them and two workers did not share a view.
- **Resolution (done):** `market_events` with a unique fingerprint-derived
  `event_id`, provenance, interpretation, weight and lineage columns. The API
  writes through `store.record_event` and reads through `store.list_events` /
  `store.recent`; the assessment is computed from rows.
- **Acceptance (met):** a stored event is readable from a fresh session; a
  duplicate does not create a second row and cannot be downgraded by a weaker
  copy; retention deletes by retrieval time; the migration reverses cleanly.
- **Acceptance (open):** retention is a function, not a scheduled job, and the
  deletion is not yet audited.
- **Tests:** `tests/test_news_store.py` (7), `tests/test_migrations.py`
  (`0011` reversibility), `tests/test_api_news.py` (persistence and dedupe).
- **Status:** FIXED (scheduling and audit trail remain open, tracked in MW-047).

### MW-046 — No news adapter is authenticated

- **Component:** `app/news/sources.py`
- **Evidence:** every registered source reports `credentials_missing` or
  `unavailable`; no adapter performs a request.
- **Impact:** events can only be analysed when supplied by an operator or
  another service.
- **Resolution:** one adapter per authorized source, each reporting
  `connected`/`disconnected`, rate limits and last success; credentials through
  the existing secret store.
- **Acceptance:** `/api/news/sources` reports the real state after a probe; an
  unreachable source is `DISCONNECTED`, not connected.
- **Tests:** adapter contract test with a recorded fixture.
- **Status:** UNAVAILABLE.

### MW-047 — No alerting or scheduled retention

- **Component:** none
- **Evidence:** the monitor produces an assessment only when asked, and nothing
  calls `store.purge_before`, so the table grows without bound.
- **Resolution:** a worker job that polls stored events, delivers material ones
  to the existing alert channel (MW-007) with dedupe by `event_id`, and applies
  retention with an audit row per purge.
- **Acceptance:** one material event produces one alert; a duplicate fingerprint
  produces none; a purge writes an audit event and keeps the configured window.
- **Tests:** job test with a fake channel; retention test asserting the audit row.
- **Status:** FIXED — `alerts.sweep` (10 min) alerts stored material, confirmed
  events with dedupe key `event:<event_id>`, so a syndicated duplicate that
  updated the same row cannot notify twice. `news.retention` (daily) deletes
  events older than `retention_days` (default 90) and writes one
  `news.retention.purge` audit event carrying the removed count and the cutoff.
- **Tests:** `tests/test_alerts_sweep.py` (`test_stored_material_events_are_delivered`,
  `test_retention_deletes_old_events_and_audits_the_purge`,
  `test_retention_keeps_everything_when_nothing_is_old`).
- **Docs:** `docs/operations/ALERTS.md`.
