# Requirement traceability matrix

Every row names the component that implements the requirement, the evidence that
it works, and the gap that remains. A row is `VERIFIED` only when a test or a
recorded observation exists; a class name or a sentence in a document is not
evidence.

Statuses: `VERIFIED`, `IMPLEMENTED_UNVERIFIED`, `PARTIAL`, `PLANNED`, `BLOCKED`,
`DATA_REQUIRED`, `UNAVAILABLE`, `NOT_IMPLEMENTED`, `REGRESSION`.

Baseline for this matrix: commit `e8e04a9` on `phase4-master-reconciliation`,
CI run `49878976040` (all four jobs green), plus the local runs recorded in the
pull request.

## P0 — safety, integrity, reliability

| ID | Requirement | Existing implementation | Status | Evidence | Gap | Dependencies | Risk | Priority | Next action | Acceptance criteria |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R-P0-01 | Users authenticate and sessions are tokens | `app/api/*` auth routes, `app/security/tokens.py`, `passwords.py` | VERIFIED | `tests/test_api_*.py` register/login flows; every API test asserts 401 without a token | None known | — | Unauthorised access | P0 | Keep | 401 on every protected route |
| R-P0-02 | Roles gate sensitive actions | `app/security/rbac.py`, role checks in routers | VERIFIED | `tests/test_security_rbac.py`, 403 assertions in API tests | Role set is small | — | Privilege escalation | P0 | Keep | 403 for a viewer calling an operator route |
| R-P0-03 | Hard Risk vetoes independently and cannot be overridden | `app/orchestration/risk_guardian.py`, `mother_brain.py` (`RiskOverrideError`) | VERIFIED | `tests/test_risk_guardian.py`, `tests/test_mother_brain.py` raise on `execution_permitted` with a veto; gateway re-reads evidence | None known | — | Unbounded loss | P0 | Keep | A veto cannot produce TRADE |
| R-P0-04 | Live trading is disabled by default | `app/execution/modes.py`, `settings.live_trading_enabled` | VERIFIED | `test_live_is_refused_while_disabled`; health reports `live_trading_enabled: false`; CI contract asserts it | Enabling is a deliberate operator act | — | Real money loss | P0 | Keep | Live order returns 409/refused |
| R-P0-05 | Simulation and live are isolated | `app/execution/modes.py`, adapter factory | VERIFIED | `tests/test_execution_modes.py`; only the simulated adapter is registered (`order_gateway: simulated_only` in health) | — | — | Simulated fill mistaken for real | P0 | Keep | Only `simulated` in the venue list |
| R-P0-06 | Broker credentials are encrypted at rest | `app/security/crypto.py` (Fernet), `crypto_inventory.py` | VERIFIED | `tests/test_security_crypto*.py`; inventory states the scheme honestly | AES-256-GCM migration is a plan, not done | Key management | Credential disclosure | P0 | Evaluate GCM migration with a re-encrypt path | Existing rows still decrypt |
| R-P0-07 | No secret reaches the shipped bundle | `frontend/scripts/check-bundle-secrets.mjs`, CI step `Scan the built bundle for secrets` | VERIFIED | `frontend/scripts/check-bundle-secrets.test.mjs` (5 tests, planted JWT / DB URL / key block); the step ran green in CI run `49920244679` | Gate is pattern-based; a novel format would pass | Build must run before scan | Leaked key in a public asset | P0 | Keep; add a pattern when a provider is added | CI fails on a planted secret |
| R-P0-08 | Sensitive actions are audited | `app/security/audit.py`, `AuditEvent` | VERIFIED | Audit assertions in API, execution and policy tests | No retention policy per event class | — | No forensics | P0 | Keep | Each sensitive route writes one row |
| R-P0-09 | Documentation matches the implementation | `docs/architecture/*` | PARTIAL | `docs/architecture/RECONCILIATION_2026-12-16.md` closes B4 and B5; other entries still to re-check | Long register, re-verified one entry at a time | — | False confidence | P0 | Continue entry-by-entry reconciliation | Every CLOSED entry names a test |

## P1 — provider and data reliability

| ID | Requirement | Existing implementation | Status | Evidence | Gap | Dependencies | Risk | Priority | Next action | Acceptance criteria |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R-P1-01 | Deriv market data connects and recovers | `app/deriv.py`, `app/integrations/deriv_adapter.py` | BLOCKED | Adapter and tests exist; no live token in this environment | Cannot be exercised without credentials | `DERIV_TOKEN` | Stale prices | P1 | Owner supplies a token; run the existing adapter test against it | A tick with a provider timestamp |
| R-P1-02 | Coinbase historical ingestion works | `app/integrations/coinbase_adapter.py` | VERIFIED | `tests/test_coinbase_adapter.py` | Public endpoints only | Network in CI | Wrong history | P1 | Keep | Candles with source and timestamps |
| R-P1-03 | Every observation carries provenance and freshness | `app/provenance/*` (contracts, store, freshness, quality) | VERIFIED | `tests/test_provenance*.py`; 14 categories with per-category age limits | None known | — | Stale data used as current | P1 | Keep | A stale observation reports `stale` |
| R-P1-04 | An unavailable feed is never presented as current | `app/provenance/capabilities.py`, `readiness.py` | VERIFIED | Capability matrix reports `data_required` for unsupplied categories | — | — | Fabricated data | P1 | Keep | Unsupplied category is not `active` |
| R-P1-05 | Provider capability declarations are accurate | `app/integrations/registry.py`, `app/markets/registry.py` | PARTIAL | `app/markets/registry.py` registers `deriv` only; others `UNAVAILABLE` | Six divisions have no adapter | Providers, credentials | Overstated capability | P1 | Add adapters one at a time with tests | Each division states its provider or `UNAVAILABLE` |

## P2 — execution and operational readiness

| ID | Requirement | Existing implementation | Status | Evidence | Gap | Dependencies | Risk | Priority | Next action | Acceptance criteria |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R-P2-01 | B4 simulated lifecycle end to end | `app/execution/gateway.py` (1019 lines), `lifecycle.py`, `orders.py`, `sizing.py`, `evidence.py` | VERIFIED (simulated) | `tests/test_execution_gateway.py` (38 tests): intent → risk → routing → sizing → authorization → construction → submit → fill → position → reconcile | Provider confirmation for a real venue | Deriv credentials | Wrong order state | P2 | Keep | Every edge in `order_events` |
| R-P2-02 | A duplicate submission cannot place a second order | gateway idempotency key | VERIFIED | `test_the_same_key_never_submits_twice`, `test_a_duplicate_order_inside_the_window_is_refused`, `test_another_users_key_is_a_conflict` | — | — | Double fill | P2 | Keep | Second submit returns the stored result |
| R-P2-03 | An ambiguous timeout is not treated as a failure | gateway timeout handling | VERIFIED | `test_a_timeout_is_unknown_not_failed` | — | — | Blind resubmission | P2 | Keep | State is `unknown`, not `failed` |
| R-P2-04 | Partial fills are represented and completed | gateway + adapter | VERIFIED | `test_a_partial_fill_is_reported_and_can_complete` | — | — | Phantom position | P2 | Keep | Remaining quantity tracked |
| R-P2-05 | Reconciliation detects drift | `gateway.reconcile` | VERIFIED (simulated) | `test_a_clean_run_reports_matched`, `test_a_deleted_fill_is_detected`, `test_a_position_drift_is_detected`, `test_the_report_is_persisted` | Provider-side comparison | Real venue | Undetected divergence | P2 | Keep | Report persisted per run |
| R-P2-06 | Alerts deliver, retry, deduplicate and record | `app/alerts/*` (`LocalSink`, `WebhookChannel`, `AlertDelivery`) | VERIFIED (local transport) | `tests/test_alerts_service.py`: delivery recorded, cooldown suppression, retry then success, finite retry budget, unconfigured webhook `unavailable` | A real external endpoint has never confirmed a delivery | Owner-provided webhook URL | Silent failure | P2 | Owner supplies a webhook; record one provider-confirmed delivery | One `delivered` row with a provider message id |
| R-P2-07 | MFA end to end | `app/security/totp.py`, `app/security/mfa.py`, `app/api/auth_mfa.py` | VERIFIED | `tests/test_totp.py` (RFC 6238 vectors, SHA-1/256/512); `tests/test_mfa.py`: enrolment, challenge sign-in, replayed code refused, five failures lock, recovery codes single-use, disable needs password + code, admin reset | No SMS or push channel; enrolment is voluntary | — | Account takeover | P2 | Keep | Login with a confirmed factor requires a valid code |
| R-P2-07a | A sensitive action needs a recent proof | `app/security/step_up.py`, applied in `app/api/execution.py` and `app/api/admin.py` | VERIFIED | `tests/test_step_up.py` (12 tests): live order refused with `step_up_required` when the proof is stale, paper order passes, role change refused then allowed after `POST /api/auth/mfa/step-up`, denial audited | Broker credential storage and the emergency stop are not behind it; an account with no factor is not covered | R-P2-07 | Session theft reaching a live action | P2 | Extend to credential storage and the emergency stop | A 403 `step_up_required` on every sensitive route |
| R-P2-08 | Weekly operations are durable | `app/schedule/*`, worker | PARTIAL | Schedule routes and worker tests exist; a missed run after a restart is not yet proven | Durable catch-up semantics | Worker runtime | Missed reporting | P2 | Prove catch-up with a restart test | A missed run executes once after restart |

## P3 — advanced intelligence

| ID | Requirement | Existing implementation | Status | Evidence | Gap | Dependencies | Risk | Priority | Next action | Acceptance criteria |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R-P3-01 | Agent permissions are explicit and none grants execution | `app/orchestration/agent_policy.py`, `app/api/agents_policy.py`, `app/orchestration/agent_runtime.py` | VERIFIED | `tests/test_agent_policy.py` (25 tests) and `tests/test_agent_runtime.py` + `tests/test_api_agent_runtime.py` (30 tests): the runtime calls `enforce()` for every step, a refusal stops the task, a refusal is never retried, and no order row exists after any run | None | — | Agent exceeds its mandate | P3 | Keep | A refused proposal never reaches the gateway |
| R-P3-02 | Mother Brain is the only L0 orchestrator and stays advisory | `app/orchestration/mother_brain.py` | VERIFIED | `tests/test_mother_brain.py`; health `mother_brain_routes_orders: false` | None | — | Two brains | P3 | Keep | One `MotherBrain` class |
| R-P3-03 | Six-level hierarchy is defined, not faked | `docs/architecture/*`, `agent_policy.AgentRole`, `app/orchestration/agent_runtime.py` | PARTIAL | An L3 agent (market_expert) now runs end to end: policy, bounded task, audit trail, refusal path, durable `agent_task_runs` row. No LLM is wired to a policy yet, so the reasoning step is still a human-supplied step list | Model binding and L1/L2 supervisors are not running | LLM budget | Claimed agents that do not exist | P3 | Bind one model to one policy behind the same `enforce()` gate | A model-generated proposal judged by the runtime and refused when outside the grant |
| R-P3-04 | Pattern memory (market structure) | none | PLANNED | `docs/roadmap/ADDENDUM_IMPLEMENTATION_MAP.md` item 5 | No model, no store | OHLCV history | Overstated structure detection | P3 | Model + store + provenance-gated reads | A pattern without provenance is refused |
| R-P3-05 | Strategy versioning and promotion gates | `strategy_evaluations`, `strategy_champions`, `app/intelligence/champion.py` | PARTIAL | Champion promotion/demotion tests; `tests/test_intelligence*.py` | No explicit version row per strategy revision | — | Unreproducible strategy | P3 | Add `StrategyVersion` with dataset and code revision | Promotion requires an out-of-sample run |
| R-P3-06 | Adaptive risk thresholds stay inside hard bounds | `risk_guardian.py` (hard limits) | PLANNED | Hard limits verified; no adaptation | Adaptation not implemented | — | Risk drift | P3 | Optional layer, disabled by default, property-tested | An adaptive limit can never exceed its bound |
| R-P3-07 | Quantum claims are gated | `app/quantum/*`, `quantum_claims.py` | VERIFIED | `tests/test_quantum_claims.py`: three repetitions, one `spec_hash`, hardware needs an available backend | — | — | False advantage claim | P3 | Keep | A simulator run cannot support a hardware claim |
| R-P3-08 | Quantitative primitives are not sold as live capability | `app/quant/*` + capability docs | VERIFIED | `docs/quant/CAPABILITY_REGISTRY.md`; provenance `data_required` for order book and options | — | — | Misread maths as market access | P3 | Keep | Order-flow features report `data_required` |

## Counts

| Status | Rows |
| --- | --- |
| VERIFIED | 17 |
| IMPLEMENTED_UNVERIFIED | 0 |
| PARTIAL | 5 |
| BLOCKED | 1 |
| PLANNED | 2 |
| REGRESSION | 0 |
| UNAVAILABLE / DATA_REQUIRED / NOT_IMPLEMENTED (as a row's overall state) | 0 |

`IMPLEMENTED_UNVERIFIED` means the code and its tests exist and pass locally, but
the claim is not yet confirmed by CI on the pushed commit. No row is in that
state at `e7faed2`: CI run `49920244679` confirmed the two rows that were.
