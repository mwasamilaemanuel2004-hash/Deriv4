# Capability inventory — audited 2026-12-30 on `phase-8.7` @ `8f2b357`

Status vocabulary: IMPLEMENTED, PARTIAL, MOCK_EVIDENCE_ONLY, DATA_REQUIRED, BLOCKED, DEPRECATED.
No row is VERIFIED without a provider response.

| Capability | Location | What actually works | Evidence | Status | Missing | Action | Dependency | Stage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Provider catalogue (17 venues) | `app/accounts/venues.py` | one `VenueSpec` per provider, permissions, environments, blockers | `tests/test_provider_matrix.py` | IMPLEMENTED | 35-provider catalogue not audited one by one | EXTEND | — | 4 |
| Capability registry / provider matrix | `app/accounts/provider_matrix.py` | per-capability status + evidence string, `/provider-matrix` | stage 1 tests | IMPLEMENTED | live rows for most providers are `DATA_REQUIRED` | EXTEND | provider evidence | 4 |
| Connection health | `app/accounts/health.py` | 8 statuses, latency, staleness, bounded reasons, persistence | 30 stage 1.2 tests | IMPLEMENTED | scheduled sweep, history table | EXTEND | — | 2 |
| Credential rotation + audit | `app/accounts/connections.py`, `credential_audit` | re-encrypt via the single crypto service, audit trail | stage 1.2 tests | IMPLEMENTED | provider-side rotation (does not exist at Binance) | REUSE | — | — |
| Instrument rules | `app/accounts/instruments.py` | Decimal rules parsed, persisted per provider with source and expiry, reloaded after a restart, incomplete rows skipped | 15 stage 2 tests | IMPLEMENTED | expiry alone does not yet refuse an order | EXTEND | — | 2 |
| Per-account credential provider | `app/execution/credentials.py` | user+venue+environment → decrypted credential, trading permission enforced | 12 stage 1.4 tests | IMPLEMENTED | none | REUSE | — | — |
| Binance signed order client | `app/execution/providers/binance.py` | submit, status, cancel, fills, account; HMAC verified in tests; error classes | fake-Binance signature verification | MOCK_EVIDENCE_ONLY | no sandbox credential | FIX | owner sandbox keys | 1.4 |
| Live venue adapter | `app/execution/adapters/live.py` | admits nothing unproven; raises on unwired submit/status/cancel/fills | stage 1.3/1.4 tests | IMPLEMENTED | capability claims need provider evidence | REUSE | — | — |
| Gateway adapter registration | `app/execution/factory.py` | simulator always, live venues when `LIVE_TRADING_ENABLED` | stage 1.3 tests, CI contract | IMPLEMENTED | gateway does not yet pass user context to `build_live_adapter` | EXTEND | — | 1.4 |
| Live readiness ladder | `app/execution/readiness.py` | 7 states, 8 gates, per account | 21 stage 1.3 tests | IMPLEMENTED | — | REUSE | — | — |
| Live activation | `LiveActivation`, migration 0026, `/live-activation` | typed confirm, LIVE_READY precondition, audit | stage 1.3 tests | IMPLEMENTED | — | REUSE | — | — |
| Withdrawal prohibition | `app/security/withdrawal.py`, `orchestration/delegation.py` | server-side guard, WITHDRAW unconstructible, tool guard | 6 stage 1.4 tests | IMPLEMENTED | call sites outside delegation not yet exhaustive | EXTEND | — | 1.4 |
| Internal transfer | `delegation.SEPARATELY_AUTHORIZED_OPERATIONS` | refused unless separately authorized | stage 1.4 tests | PARTIAL | no provider funding adapter exists | CREATE | funding API research | 4 |
| Deposit discovery | `app/accounts/scopes.py` claims none | correctly reports unsupported | scopes tests | DATA_REQUIRED | no funding adapter | CREATE | provider docs | 4 |
| MT4/MT5 terminal bridge | none found | nothing | — | BLOCKED | no bridge client exists | CREATE | local connector design | 4 |
| Browser/desktop connectivity | `ConnectionMethod.BROWSER` vocabulary only | enumeration only | scopes tests | BLOCKED | no automation service | CREATE | — | 4 |
| MCP server/tool discovery | integration config fields only | nothing verified | — | BLOCKED | no client, no auth, no audit | CREATE | — | 4 |
| LLM routing | `app/llm/{router,providers,config}.py` | configured providers, availability by response | llm tests | PARTIAL | multi-provider roles, health, fallback scoring | EXTEND | — | 5 |
| Quant engines | `app/quant/` (stochastic, volatility, …) | deterministic maths, no LLM | quant tests | IMPLEMENTED | expand per directive | EXTEND | — | 5 |
| Mother Brain | routing + advisory decisions | DATA→INTELLIGENCE→STRATEGY→HARD RISK→EXECUTION | brain tests | PARTIAL | live routing enabled now, but no verified venue | EXTEND | provider evidence | 3 |
| Risk Guardian | hard-risk pipeline | deterministic vetoes, kill switch | risk tests | PARTIAL | per-account/strategy limits | EXTEND | — | 3 |
| Buddy skills | `app/super_agent/` | catalogue, entitlements, feasibility | super agent tests | PARTIAL | Gmail, calling, video, dropshipping | EXTEND | MCP + connectors | 7 |
| Reconciliation | `app/execution/reconciliation.py` on `ExecutionGateway.reconcile`, job `execution.reconciliation` | account-scoped run records, typed discrepancies, incidents, failures never become a match | 15 stage 2 tests | IMPLEMENTED | needs local executions to reach `matched`; positions for derivatives only | EXTEND | verified venue | 2 |
| Account state sync | `app/accounts/sync.py` | balances stored with provenance; provider failure writes nothing | stage 2 tests | IMPLEMENTED | spot positions not written by design | EXTEND | — | 2 |
| Risk profiles (persisted, versioned) | `app/orchestration/risk_profiles.py` | four scopes with deterministic precedence, Decimal merge, append-only versions, actors and reasons | 27 stage 3 tests | IMPLEMENTED + TESTED | no management API/UI yet | EXTEND | — | 3 |
| Hard-risk gate and approval binding | `app/execution/risk_gate.py`, `ExecutionGateway._check_approval` | binding hash over account/strategy/order, 60s expiry, Stage 2 rules and reconciliation state | stage 3 tests | IMPLEMENTED + TESTED | live gateway not yet constructed with `require_approval=True` | FIX | verified venue | 3 |
| Live approval enforcement | `ExecutionGateway(require_approval=True)`, `app/api/execution.py` | server-issued approval, revalidation at submit, one-approval-one-order claim | 25 stage 3.1 tests | IMPLEMENTED + TESTED | provider verification outstanding | VERIFY | sandbox credentials | 3.1 |
| Risk profile API | `app/api/risk.py` | list/effective/create/history/compare/activate/decisions/exposure/status with ownership and audit | stage 3.1 tests | IMPLEMENTED + TESTED | net exposure not implemented | EXTEND | — | 3.1 |
| Risk management UI | `src/RiskPanel.tsx` | hard limits, versions, effective profile, decisions, explicit states | 6 vitest tests | IMPLEMENTED + TESTED | — | — | — | 3.1 |
| Exposure engine | `app/execution/exposure.py` | fills from executions, pending from remainder, uncertain/unpriced stated | stage 3.1 tests | IMPLEMENTED + TESTED | gross only | EXTEND | — | 3.1 |

