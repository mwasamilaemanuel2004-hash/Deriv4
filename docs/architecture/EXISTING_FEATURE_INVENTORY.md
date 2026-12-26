# Existing Feature Inventory

Every feature that existed before Phase 1, with its status and whether Phase 1
changed it. "Preserved" means behaviour is unchanged for existing users.

## Authentication

| Feature | Status | Phase 1 change |
| --- | --- | --- |
| Email/password registration | TESTED | Audited; default role assigned |
| Email/password login | TESTED | Audited including denials |
| JWT bearer session (`/api/auth/me`) | TESTED | Token TTL configurable |
| Password hashing (pwdlib Argon2) | TESTED | Unchanged; invalid hashes rejected safely |

## Deriv account

| Feature | Status | Phase 1 change |
| --- | --- | --- |
| Connect account (live token validation, demo/live detection) | TESTED | Audited |
| Encrypted token storage | TESTED | Versioned envelope, legacy values still readable |
| Live balance read | TESTED (needs Deriv) | Unchanged |
| Disconnect account | TESTED | Audited |

## Markets and contracts

| Feature | Status | Phase 1 change |
| --- | --- | --- |
| Active symbol discovery | TESTED (needs Deriv) | Unchanged |
| Market grouping in the UI | TESTED | Unchanged |
| Manual CALL/PUT order | TESTED | Live master switch, audit, RBAC permission |
| Trade history (last 50) | TESTED | Unchanged |
| Stake bounds | TESTED | Unchanged |
| Live risk acknowledgement | TESTED | Unchanged, now also behind the master switch |

## Agent team

| Feature | Status | Phase 1 change |
| --- | --- | --- |
| Five-agent analysis (`/api/agents/scan`) | TESTED | Audited |
| Demo agent cycle (`/api/agents/demo-cycle`) | TESTED | Audited |
| Demo auto trade (`/api/trades/demo-auto`) | TESTED | Delegates through the audited path |
| Daily profit target / loss stop | TESTED | Settings changes audited |
| Live accounts are signal-only | TESTED | Unchanged and re-asserted in tests |
| Agent run history | TESTED | Unchanged |

## Platform (new in Phase 1)

| Feature | Status |
| --- | --- |
| RBAC with four seeded roles | TESTED |
| Permission-gated system API | TESTED |
| Audit trail with secret redaction | TESTED |
| Application rate limiting | TESTED |
| Security response headers | TESTED |
| Token envelope + key rotation | TESTED |
| TOTP second factor: enrolment, challenge sign-in, recovery codes, lockout, administrator reset | IMPLEMENTED, TESTED, ENFORCED for confirmed accounts |
| Alembic migrations with legacy adoption | TESTED |
| Seven division contracts | TESTED |
| Risk Guardian (veto authority) | TESTED |
| Mother Brain (advisory decision engine) | TESTED |
| Integration registry (Deriv real, others unavailable) | TESTED |
| 51Ultron MCP contract | IMPLEMENTED, TESTED (no connection) |
| System health, architecture, integrations endpoints | TESTED |
| System status panel in the UI | TESTED |

## Deliberately unchanged

- The dashboard layout, flows and copy.
- The Deriv WebSocket client behaviour.
- The agent rules and thresholds.
- The Docker service topology (three services, same ports).
- All existing database tables and columns.

## Execution gateway (new in Phase 4, B4)

| Feature | Status |
| --- | --- |
| Order contract, instrument rules, capability claims | TESTED |
| Order builder with 26 refusal codes, no silent repair | TESTED |
| Order lifecycle state machine with append-only history | TESTED |
| Execution router with per-venue refusal reasons | TESTED |
| Execution gateway: submit, refresh, cancel, reconcile | TESTED (simulator) |
| Deterministic in-process simulator (`simulation_only`) | TESTED |
| Hard Risk inside the gateway: veto, notional cap, kill switch, proof gate, data freshness | TESTED |
| Position sizing stage delegating to `app/markets/sizing.py` (spot, CFD, forex, futures, Deriv stake) | TESTED |
| Sizing records on every order: method, inputs, formula, rounding, estimated risk | TESTED |
| Evidence gate: kill switch, champion proof standing, quote age, caller-tightening only | TESTED |
| Execution panel: venues, capability claims, orders, sizing and evidence (read-only) | TESTED |
| Idempotent submission and duplicate-order refusal | TESTED |
| Fill capture, position update from fills | TESTED |
| Reconciliation of fills and positions | TESTED |
| Execution API with ownership isolation and role gating | TESTED |
| Migration 0008 and 0009 with downgrade | TESTED |
| Real venue execution | UNAVAILABLE — no submission demonstrated |
| Market calendar / bot pause / execution failure-rate inputs | UNAVAILABLE — no source exists |

Details: `docs/architecture/B4_EXECUTION_GATEWAY.md`.

## Super Agent modes (new in the Phase 6 preparation release)

| Feature | Status |
| --- | --- |
| Mode catalogue with four nested modes and a capability probe per capability | TESTED |
| Capability state derived from the implementation probe, not a label | TESTED |
| Token entitlements (level, opt-in modes, bot delegation, limits, expiry, revocation) | TESTED |
| Limits enforced from recorded rows (objectives today, reviews in the last hour) | TESTED |
| Objective planning with owners, dependencies, approval gates and stop conditions | TESTED |
| Feasibility arithmetic: required return, cost drag, drawdown months, risk of ruin | TESTED |
| Two-person approval; the owner can never approve their own objective | TESTED |
| Specialist bot review built from recorded evaluations, never inferred | TESTED |
| Challenger comparison returning a verdict, never promoting | TESTED |
| Quantum claim gate: repetitions, one specification, hardware evidence | TESTED |
| Buddy request routing with an entitlement check | TESTED |
| Cryptographic inventory and post-quantum summary | TESTED |
| Super Agent panel: modes, capability states, objectives, inventory | TESTED |
| Migration 0010 with downgrade | TESTED |
| Autonomous objective execution | NOT IMPLEMENTED — `evidence.executor` is `none` |
| Token-level billing / self-service purchase | NOT IMPLEMENTED — grants are administrative |
| Multi-account capital allocation | NOT IMPLEMENTED — no approved allocation policy |
| Post-quantum algorithms in use | NOT IMPLEMENTED — inventory reports `not_supported` where true |

Details: `docs/architecture/SUPER_AGENT_MODES.md`,
`docs/security/POST_QUANTUM_READINESS.md`.
