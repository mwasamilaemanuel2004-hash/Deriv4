# AGENTS.md

Repository-specific knowledge for agents working on Deriv4 (MWASA AI / ESMH.TRADE).
Phase 1 delivered the institutional foundation, Phase 2 the classical AI layer,
Phase 3 the quantum research layer.

## Layout

- `backend/app` — FastAPI application. Entry point `app/main.py`.
- `backend/app/security` — passwords, token crypto, JWT, RBAC, audit, rate limit, headers, MFA.
- `backend/app/markets` — division contracts, registry, Deriv division adapters.
- `backend/app/orchestration` — `risk_guardian.py` (leaf module) and `mother_brain.py`.
- `backend/app/integrations` — provider adapters and the integration registry.
- `backend/app/quantum` — Phase 3 research layer: `contracts`, `simulator`,
  `providers`, `qml`, `optimization`, `patterns`, `research`. Pure numpy; no
  order path, no hardware in this build.
- `backend/app/api/system.py` — system health, architecture, integrations, Mother Brain, audit.
- `backend/app/api/quantum.py` — research API (`quantum.read` / `quantum.operate`).
- `backend/migrations` — Alembic (`0001_baseline`, `0002_platform_foundation`,
  `0003_quantum_research`).
- `backend/tests` — `unittest`; `support.py` must be imported before `app.*`.
- `frontend/src` — React + TypeScript. `SystemPanel.tsx` (Phase 1) and
  `ResearchPanel.tsx` (Phase 3).
- `docs/` — architecture, security, integrations, operations, testing, roadmap,
  `quantum/` and `research/`.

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
../.venv/bin/python scripts/quantum_benchmark.py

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
- Quantum honesty: `RunProvenance.is_hardware` comes from the provider kind, never
  from a caller flag. A hardware provider that is not reachable raises; it never
  returns an optimistic default. `hardware` stays `unknown` until a real backend
  answers a job. Do not add a config switch that claims hardware.
- The Mother Brain `RESEARCH` stage only accepts `validated` evidence, adds at
  most `0.10` confidence, and runs before the risk gate. Never move research
  after risk and never let evidence satisfy a risk veto.
- Quantum results are `experimental` until an independent re-run validates them;
  a discovery is not a trading signal.
- New quantum tables live in migration `0003`; update `QUANTUM_TABLES` in
  `tests/test_migrations.py` if you add one.
- Frontend tests rely on `src/test-setup.ts` calling `cleanup()` after each test.
  Keep it, otherwise duplicate-text queries fail.

## Environment

- Project venv: `/workspace/project/Deriv4/.venv` (Python 3.13). `fastapi` is not
  installed globally.
- Tests create a per-process SQLite file in `/tmp`; an exported `DATABASE_URL` is
  overridden by `tests/support.py`.
- Alembic CLI works from `backend/` and reads `DATABASE_URL` from the environment.
