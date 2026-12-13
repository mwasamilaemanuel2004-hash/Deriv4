# AGENTS.md

Repository-specific knowledge for agents working on Deriv4 (MWASA AI / ESMH.TRADE
Phase 1 foundation).

## Layout

- `backend/app` — FastAPI application. Entry point `app/main.py`.
- `backend/app/security` — passwords, token crypto, JWT, RBAC, audit, rate limit, headers, MFA.
- `backend/app/markets` — division contracts, registry, Deriv division adapters.
- `backend/app/orchestration` — `risk_guardian.py` (leaf module) and `mother_brain.py`.
- `backend/app/integrations` — provider adapters and the integration registry.
- `backend/app/api/system.py` — system health, architecture, integrations, Mother Brain, audit.
- `backend/migrations` — Alembic (`0001_baseline`, `0002_platform_foundation`).
- `backend/tests` — `unittest`; `support.py` must be imported before `app.*`.
- `frontend/src` — React + TypeScript. `SystemPanel.tsx` is the Phase 1 addition.
- `docs/` — architecture, security, integrations, operations, testing, roadmap.

## Commands

```bash
# backend (use the repo venv)
cd backend
../.venv/bin/python -m unittest discover -s tests -v
../.venv/bin/ruff check app tests && ../.venv/bin/ruff format --check app tests
../.venv/bin/mypy app
../.venv/bin/bandit -r app -ll -q
../.venv/bin/pip-audit -r requirements.txt
../.venv/bin/python scripts/benchmark.py

# frontend
cd frontend
npm run lint && npm run build && npm test

# stack
docker compose build && docker compose up -d
```

## Conventions and invariants

- `app.config.Settings` is instantiated at import time; tests must set env before
  importing `app.*` (see `tests/support.py`).
- `app/health.py` holds `AdapterHealth` to avoid a circular import between
  `app.markets` and `app.integrations`. Import it from there, not from
  `app.markets.contracts` (which only re-exports it).
- `risk_guardian.py` must stay a leaf module (only `app.enums`).
- `BrainDecision` refuses to construct an executing decision under a veto
  (`RiskOverrideError`). Never weaken this.
- Live orders: `LIVE_TRADING_ENABLED` defaults to false and `POST /api/trades`
  returns 403 for live accounts while false. Agents never submit live orders.
- Capability labels are honest: only mark `VERIFIED` after exercising the real
  provider. Non-Deriv providers must report `UNAVAILABLE`.
- Never fabricate balances, trades, P&L or connection status.
- SQLite is used for tests only; migrations must stay portable to PostgreSQL.
- `models.py` uses `mapped_column`; the `role_permissions` `Table` needs
  `Column(...)` (a `MappedColumn` breaks SQLAlchemy).

## Environment

- Project venv: `/workspace/project/Deriv4/.venv` (Python 3.13). `fastapi` is not
  installed globally.
- Tests create a per-process SQLite file in `/tmp`; an exported `DATABASE_URL` is
  overridden by `tests/support.py`.
- Alembic CLI works from `backend/` and reads `DATABASE_URL` from the environment.
