# AGENTS.md

Guidance for AI agents and humans working in this repository. Read this before changing code.

## What this product is

Deriv4 is a self-hostable, multi-market Deriv trading workspace: React + TypeScript dashboard, FastAPI
service, PostgreSQL, Docker Compose deployment.

- Every user connects their own Deriv account — demo (virtual funds) or live (real funds).
- The connected account balance is the money that trades in this app spend. Manual trades and agent
  trades both submit real orders on live accounts.
- Coverage is the full Deriv catalogue: synthetics, forex, stock indices, commodities, cryptocurrencies
  and the rest of `active_symbols` — more than ten market families. Never hardcode a market list.
- The trading desk is quantitative: tick statistics, contract-horizon win probability, proposal EV,
  confidence, portfolio exposure, and daily target/stop policy across five reviewer roles.
- There is no LLM in the product. The desk is deterministic and auditable in
  `backend/app/agent_team.py`. `litellm/config.yaml` is optional infrastructure for *coding agents*
  that talk to models; the running app does not use it.

## Execution controls (must remain in force)

Live trading is a supported feature, not a forbidden one. What is forbidden is *silent* live risk.
Keep these controls intact when you change anything:

1. Live execution is opt-in, per user, default **off** (`agent_settings.live_execution_enabled`).
   Nothing — no default, no schedule, no migration — may turn it on without an explicit user action in
   the dashboard or API.
2. Agent execution requires that the user has configured **both** a daily profit target and a daily
   loss stop. Unconfigured goals block the run (`goal_pass` in `agent_team.review_trade`).
3. Live agent orders must pass every gate: market open, quant threshold, stake/exposure/risk caps,
   daily target and loss stop. Any blocked gate returns `wait` with a per-agent report.
4. `POST /api/trades` on a live account still requires `acknowledge_live_risk: true`; the agent cycle
   sets it only because the user enabled live execution.
5. Stake bounds are enforced server side: `MIN_TRADE_STAKE`, `MAX_TRADE_STAKE`, and
   `MIN_CRYPTO_TRADE_STAKE` for crypto markets, plus the 2% balance and 5% exposure caps in the risk gate.
6. Symbols are validated against Deriv `active_symbols` before any proposal or purchase.
7. Deriv API tokens are stored encrypted with `TOKEN_ENCRYPTION_KEY` (Fernet) and never returned by any
   endpoint.
8. All data access is scoped to the authenticated user. Cross-user reads must stay impossible.
9. Money is `Decimal` end to end. Never introduce `float` arithmetic for stakes, balances or P/L.
10. Every agent decision is persisted in `agent_runs`, whether or not an order was placed.

If a change would loosen items 1-4, stop and surface it for a product decision instead of shipping it.

## Architecture map

| Path | Role |
| --- | --- |
| `backend/app/main.py` | All HTTP routes, agent orchestration, Deriv interaction glue, schema upgrades |
| `backend/app/agent_team.py` | Pure functions: `estimate_win_probability`, `review_trade` (5 agent gates) |
| `backend/app/deriv.py` | Async Deriv WebSocket client: connect, `call`, `authorize`, `active_symbols`, `ticks_history` |
| `backend/app/models.py` | SQLAlchemy models: `User`, `TradingAccount`, `Trade`, `AgentRun`, `AgentSettings` |
| `backend/app/schemas.py` | Pydantic request/response contracts |
| `backend/app/security.py` | Argon2 hashing, JWT issue/verify, Fernet token encryption |
| `backend/app/config.py` | `Settings` (pydantic-settings, env driven) |
| `backend/app/database.py` | Engine, `SessionLocal`, `get_db` dependency |
| `backend/tests/` | pytest suite, including a fake Deriv WebSocket server |
| `frontend/src/` | React app: `App.tsx` (auth), `Dashboard.tsx` (desk, trades, agents), `api.ts` |
| `litellm/` | Optional LiteLLM proxy config for coding agents |
| `.github/workflows/ci.yml` | Tests, build, full Docker stack health check |
| `.github/workflows/publish.yml` | Container publishing to GHCR on `main` |

## Request flows

Manual trade (`POST /api/trades`):

1. `require_account` -> 404 when no account is connected.
2. Stake bounds and live-risk acknowledgement checks.
3. Insert `Trade` with `status="submitting"` (intent is durable before network I/O).
4. Authorize on Deriv, validate the symbol, enforce the crypto minimum, request a proposal, buy.
5. Persist `contract_id`, `buy_price`, `payout`, `status="open"`. Any `DerivAPIError` marks the trade
   `failed` and returns 502.

Agent scan / cycle (`POST /api/agents/scan`, `/api/agents/demo-cycle`, `/api/agents/live-cycle`):

1. `trade_history` reconciles open contracts with Deriv (and expires stale submissions).
2. `build_trade_analysis` pulls 1000 ticks, requests a proposal, and computes probability/EV/confidence.
3. `review_trade` returns five agent reports plus a decision: `enter`, `signal`, or `wait`.
4. The run is always persisted in `agent_runs`. `demo-cycle` and `live-cycle` additionally place the
   order when the decision is `enter`; `live-cycle` requires a live account and
   `live_execution_enabled`.

## Implementation status

| Capability | State |
| --- | --- |
| Multi-market discovery and validation | Implemented (`/api/markets`, `active_symbols`) |
| Manual demo/live trading with risk acknowledgement | Implemented |
| Demo agent execution | Implemented (`/api/agents/demo-cycle`) |
| Live agent execution with real funds | Implemented, opt-in (`/api/agents/live-cycle`) |
| Daily profit target / loss stop per user | Implemented (UTC, settled P/L of trades opened today) |
| Advanced quant: multi-horizon models, volatility regimes, calibration, walk-forward backtests | Not yet — highest-value next upgrade |
| Background reconciliation / scheduled agent cycles | Not yet (reconciliation is lazy) |
| Multiple Deriv accounts per user | Not yet (one account per user) |
| Refresh tokens / session revocation | Not yet |
| Frontend and end-to-end tests | Not yet |

## Configuration

| Variable | Default | Effect |
| --- | --- | --- |
| `DATABASE_URL` | required | SQLAlchemy URL; `sqlite+pysqlite:///...` works for local runs and tests |
| `JWT_SECRET` | required, min 32 chars | HS256 signing key |
| `TOKEN_ENCRYPTION_KEY` | required | Fernet key for stored Deriv tokens |
| `DERIV_APP_ID` | `1089` | Deriv application ID |
| `DERIV_WS_URL` | `wss://ws.derivws.com/websockets/v3` | WebSocket endpoint; tests point it at the fake server |
| `DERIV_REQUEST_TIMEOUT` | `20` | Seconds before a Deriv request is abandoned |
| `MARKETS_CACHE_SECONDS` | `30` | TTL for the Deriv market list cache; `0` disables |
| `MIN_TRADE_STAKE` / `MAX_TRADE_STAKE` | `0.35` / `100` | Stake bounds |
| `MIN_CRYPTO_TRADE_STAKE` | `5` | Crypto market minimum |

`live_execution_enabled`, `demo_automation_enabled`, `daily_profit_target` and `daily_loss_limit` are
per-user settings in `agent_settings`, not environment variables.

## Commands

```sh
# Backend tests (no network, no database server needed)
cd backend && python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q tests

# Backend compile check (mirrors CI)
cd backend && python -m compileall -q app

# Frontend
cd frontend && npm ci && npm run build

# Full stack
cp .env.example .env   # set POSTGRES_PASSWORD, JWT_SECRET, TOKEN_ENCRYPTION_KEY
docker compose up --build -d && curl -s localhost:8080/api/healthz
```

`/api/healthz` pings the database and returns 503 when it is unreachable, so container health
reflects real readiness.

## Schema changes

There is no migration tool. `Base.metadata.create_all` creates missing tables but never alters existing
ones, so a new column needs an idempotent upgrade in `ensure_schema_upgrades()` in `main.py` (see
`live_execution_enabled`). Add the same upgrade for any column you introduce, and cover it in tests.

## Test strategy

- `tests/test_agent_team.py` - pure review rules: gates, targets, horizons, demo and live execution.
- `tests/test_api.py` - HTTP contract end to end: auth, ownership isolation, settings validation,
  stake limits, live acknowledgement, live/demo cycle routing, settlement reconciliation, pagination,
  stale submissions.
- `tests/test_deriv.py` - WebSocket client: connection failure, response timeout, invalid token,
  parsing, error propagation.
- `tests/conftest.py` starts `tests/fake_deriv.py` once per session, sets `DERIV_WS_URL` before the app
  is imported, and builds a throwaway SQLite database in a temp directory.
- Tests share one database, so isolate fixtures by registering a fresh user per test instead of
  truncating tables. Add new Deriv message types to `fake_deriv.respond` rather than mocking
  `DerivConnection`.

## Known weaknesses and expansion candidates

Ordered roughly by value. Each is a real gap, not a style preference.

1. **Risk checks are not atomic.** `evaluate_agent_team` reads exposure and then places a trade, so two
   concurrent cycles (now spending real money on live accounts) can both pass the caps. Fix with
   `SELECT ... FOR UPDATE` on the `trading_accounts` row (Postgres) or an advisory lock per user.
2. **No global kill switch.** Only per-user daily limits exist. Add an operator-level stop, an account-wide
   loss cap, and a max-orders-per-hour guard before running live at scale.
3. **No application-level rate limiting.** Only nginx `limit_req` guards `/api/auth/*`; the API itself is
   unthrottled, and `/api/markets` fans out to Deriv (mitigated only by the 30s cache).
4. **Reconciliation is lazy.** Contract status refreshes only when the user lists trades, one Deriv call
   per open contract. A background job (or a batched subscribe) would fix staleness and N+1 calls.
5. **Quant depth is limited.** Single-horizon tick statistics with a fixed 58% / 55% confidence threshold,
   no volatility regime, no recalibration, no walk-forward validation. The analysis upgrade path: store
   ticks, replay them, calibrate per symbol, and compare payout-adjusted EV against a baseline.
6. **Daily P/L uses `created_at`.** A trade opened before UTC midnight and settled after counts to the
   opening day. Deliberate, but worth revisiting for live targets.
7. **JWT has no revocation or refresh.** Tokens live `JWT_EXPIRE_MINUTES` (24h) with no server-side
   invalidation; a stolen token cannot be revoked.
8. **Frontend keeps the JWT in `localStorage`.** Any XSS becomes account takeover; an httpOnly cookie plus
   CSRF protection is the safer design for a real-money app.
9. **Frontend has no tests.** No vitest or Playwright coverage for the dashboard flows, including the live
   execution toggle.
10. **No structured logging, metrics or tracing.** For real-money execution you want an immutable audit
    trail of every order attempt, request IDs and alerting on repeated failures.
11. **One Deriv account per user.** Multi-account support needs a `TradingAccount` uniqueness change, an
    account switcher and per-account risk budgets.
12. **Market cache is per process.** With multiple API workers each process holds its own copy.
13. **`landing_company` is hardcoded to `svg`** in `DerivConnection.active_symbols`, so symbol
    availability for other landing companies is not fully accurate.
14. **Deriv error text is forwarded to clients** (`deriv_http_error`); it can surface upstream wording.
15. **No backtesting harness.** Nothing validates the gates on historical data today.
16. **LiteLLM fallbacks do not bypass a shared key limit.** Fallbacks only help when each model group uses
    its own provider key; see `litellm/config.yaml`.

## Conventions

- Money and probabilities: `Decimal`, quantised at the boundary, never `float` inside business logic.
- New user-facing error messages: one clear sentence, no stack traces, no secrets.
- Route handlers validate and delegate; keep policy in `agent_team.py` so it stays unit testable.
- Any new environment variable belongs in `config.py`, `.env.example`, the README table and
  `docker-compose.yml` when the container needs it.
- Run `pytest`, `compileall` and `npm run build` before proposing a change; CI runs all three plus a full
  Docker stack health check.
