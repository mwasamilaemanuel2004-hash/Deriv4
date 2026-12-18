# Current System Audit

Audit date: Phase 1 (institutional foundation). Scope: the repository as it stood
before this change plus the Phase 1 additions described in
`TARGET_ARCHITECTURE.md`.

Status vocabulary used in this repository:

| Label | Meaning |
| --- | --- |
| IMPLEMENTED | Code exists and runs |
| TESTED | Covered by automated tests that pass |
| VERIFIED | Tested and exercised against the real external service |
| EXPERIMENTAL | Works, but the interface or behaviour may change |
| UNVERIFIED | Written, never exercised end to end |
| STALE | Previously worked, not exercised recently |
| DISCONNECTED | Exists but currently cannot reach its provider |
| UNAVAILABLE | Not implemented, or no access to the provider |

Nothing in this repository is marked VERIFIED for live broker trading.

## 1. What the product is

A self-hostable Deriv trading workspace:

- React 18 + TypeScript single-page dashboard.
- FastAPI backend with SQLAlchemy 2.0 and PostgreSQL (SQLite is used only for tests).
- Docker Compose deployment (`db`, `api`, `web`).
- Manual Rise/Fall (CALL/PUT) contracts on Deriv.
- An optional, demo-only five-agent review pipeline that can submit a demo contract.

## 2. Backend inventory

`backend/app` (4,400+ lines):

| Area | Files | Status |
| --- | --- | --- |
| HTTP application | `main.py` | IMPLEMENTED, TESTED |
| Deriv WebSocket client | `deriv.py` | IMPLEMENTED, TESTED (unit); real network use is UNVERIFIED in CI |
| Rule agents | `agent_team.py` | IMPLEMENTED, TESTED |
| Schemas | `schemas.py` | IMPLEMENTED, TESTED |
| Database models | `models.py` | IMPLEMENTED, TESTED |
| Migrations | `migrations/`, `migrations.py` | IMPLEMENTED, TESTED |
| Configuration | `config.py` | IMPLEMENTED, TESTED |
| Security | `security/` | IMPLEMENTED, TESTED |
| Market division contracts | `markets/` | IMPLEMENTED, TESTED |
| Orchestration | `orchestration/` | IMPLEMENTED, TESTED (advisory only) |
| Integration adapters | `integrations/` | IMPLEMENTED, TESTED (only Deriv is real) |
| System API | `api/system.py` | IMPLEMENTED, TESTED |

### API routes

| Method | Path | Auth | Notes |
| --- | --- | --- | --- |
| GET | `/api/healthz` | none | Liveness, `{"status":"ok"}` |
| GET | `/api/markets` | none | Deriv active symbols |
| POST | `/api/auth/register` | none | Audited |
| POST | `/api/auth/login` | none | Audited, including denials |
| GET | `/api/auth/me` | bearer | |
| POST | `/api/account` | bearer | Validates the Deriv token live, encrypts it |
| GET | `/api/account` | bearer | Live balance from Deriv |
| DELETE | `/api/account` | bearer | Audited |
| GET | `/api/trades` | bearer | Last 50 contracts |
| GET | `/api/agents/team` | bearer | Static team description |
| GET/PUT | `/api/agents/settings` | bearer | PUT is audited |
| GET | `/api/agents/runs` | bearer | |
| POST | `/api/agents/scan` | bearer | Analysis only, never submits |
| POST | `/api/agents/demo-cycle` | bearer | Demo-only, audited |
| GET | `/api/agents/policies` | bearer | What each agent may do; none grants execution |
| POST | `/api/agents/proposals` | bearer | Judge one proposal; never executes |
| POST | `/api/agents/tasks` | `agents.write` | Run a bounded task; produces proposals only |
| GET | `/api/agents/tasks` | `agents.read` | Recent agent tasks and their verdicts |
| POST | `/api/trades/analyze` | bearer | |
| POST | `/api/trades/demo-auto` | bearer | Demo-only, delegates to the demo cycle |
| POST | `/api/trades` | bearer | Manual order, stake limits, live gates, audited |
| GET | `/api/system/health` | none | Component health, schema revision, execution policy |
| GET | `/api/system/architecture` | `system.read` | Division contracts and limitations |
| GET | `/api/system/integrations` | `system.read` | Registry with honest capability states |
| POST | `/api/system/integrations/{provider}/probe` | `system.operate` | Deriv only; 409 for others |
| POST | `/api/system/mother-brain/evaluate` | `trade.read` | Advisory decision, never routes orders |
| GET | `/api/system/audit-events` | `audit.read` | Newest 200 audit records |

### Existing safety behaviour (preserved)

1. Agent cycles refuse non-demo accounts (`400`).
2. A live account produces `signal`, never an executed order.
3. `POST /api/trades` requires `acknowledge_live_risk` for live accounts.
4. Stake bounds (`MIN_TRADE_STAKE`, `MAX_TRADE_STAKE`) are enforced server-side.
5. Daily loss / profit targets are computed from settled contracts in UTC.
6. Closed markets block new entries.

Phase 1 additions (not replacements): the `LIVE_TRADING_ENABLED` switch (default
`false`), RBAC, audit trail, rate limiting, security headers and the advisory
Mother Brain endpoint.

## 3. Frontend inventory

`frontend/src`: `App.tsx`, `Dashboard.tsx`, `SystemPanel.tsx` (new), `api.ts`,
`styles.css`, `main.tsx`.

- Auth screen and dashboard are implemented and build cleanly.
- All state comes from the API; there are no hardcoded balances or P&L.
- Loading, empty, error and stale states exist for markets, trades and agents.
- Phase 1 added a System status panel with explicit `unavailable` labels and a
  403-aware message for roles that cannot read system health.

## 4. Database

Pre-Phase-1 tables: `users`, `trading_accounts`, `trades`, `agent_runs`,
`agent_settings`.

Phase 1 adds 25 platform tables (see `models.py`): roles, permissions,
role_permissions, user_roles, api_keys, mfa_credentials, audit_events,
automation_jobs, system_health_snapshots, broker_connections, instruments,
market_data_cursors, market_behaviour_profiles, pattern_records,
strategy_definitions, strategy_versions, bots, signals, orders, executions,
positions, portfolio_snapshots, risk_assessments, backtest_records,
model_versions.

Existing tables are untouched by migration `0002`; it only creates new tables.
A pre-existing database without an `alembic_version` row is stamped at `0001`
and upgraded in place (`app/migrations.py`), so no records are lost.

## 5. Deployment and CI

- `docker-compose.yml`: Postgres 16, API, nginx-served frontend.
- The API image includes `alembic.ini` and `migrations/`; migrations run on startup.
- CI (`.github/workflows/ci.yml`) runs backend lint/type/security/tests,
  frontend lint/type/build/tests, then builds the stack and asserts
  `/api/healthz`, the OpenAPI routes, the schema revision, the disabled live
  trading flag and the security headers.

## 6. Findings

Critical or high:

1. **No live-trading master switch existed.** Any connected live account could
   submit orders from the browser with only a confirm dialog. Now gated by
   `LIVE_TRADING_ENABLED` (default off) plus the acknowledgement flag.
2. **Dependency vulnerability.** `cryptography` 45.x has 13 known advisories
   (`pip-audit`). The pin was raised to `>=50,<52`; the audit is clean after the
   upgrade and the full test suite still passes.

Medium:

3. No audit trail for authentication, account changes or orders. Added.
4. No role model. Every authenticated user could use every endpoint they owned.
   RBAC now separates `admin`, `trader`, `viewer`, `risk_operator`.
5. No application-level rate limiting behind the nginx rule. Added.
6. No security headers on API responses. Added.
7. Token encryption was a bare Fernet token with no rotation path. Added a
   versioned envelope (`v1:`) that still decrypts legacy values.
8. No schema migration tooling; `create_all` was the only path. Added Alembic
   with an adopt-legacy-database path.

Low:

9. No type checking or linting in CI. Added `ruff` and `mypy` (backend) and
   ESLint (frontend).
10. Touch targets and input font sizes were below the mobile minimums. Fixed for
    viewports under 760px.
11. Decorative gradients/glow removed from the auth screen, balance card and
    status dots.
12. `/api/markets` and Deriv-dependent endpoints are not cached; each request
    opens a WebSocket connection. Tracked in `TECHNICAL_DEBT.md`.

## 7. What is explicitly not claimed

- No broker other than Deriv is integrated.
- No forex, crypto, stocks, commodities, indices or metals venue is connected.
- No Mother Brain decision reaches an order gateway.
- MFA is enforced for an account that confirmed a factor, and no factor is
  enrolled by default. Enrolment is voluntary; see
  `docs/security/SECURITY_ARCHITECTURE.md`.
- No background worker or scheduler runs automation jobs yet.
