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
| MFA-ready credential table and policy | IMPLEMENTED, TESTED (not enrolled) |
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
