# AGENTS.md

Guidance for AI agents and humans working in this repository. Read this before changing code.

## What this product is

Deriv4 is a self-hostable, multi-market Deriv trading workspace: React + TypeScript dashboard, FastAPI
service, PostgreSQL, Docker Compose deployment.

- Every user connects their own Deriv account — demo (virtual funds) or live (real funds).
- The connected account balance is the money that trades in this app spend. Manual trades and agent
  trades both submit real orders on live accounts.
- Coverage is the full Deriv catalogue: synthetics, forex, stock indices, commodities, cryptocurrencies
  and the rest of `active_symbols` — more than ten market families. Never hardcode a market list, and
  never cap the number of pairs or coins: the catalogue is the union of Deriv's default response and
  every configured landing company (`DERIV_LANDING_COMPANIES`), merged by symbol.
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
11. Every order attempt is appended to `order_audit` with `source` (`manual`, `demo-cycle`,
    `live-cycle`, `demo-auto`) and `outcome` (`submitted`, `rejected`, `blocked`). Never write audit
    rows conditionally on success.
12. `EXECUTION_HALT=true` is the operator kill switch. When set, `POST /api/trades` and every agent
    cycle return 503 before touching Deriv. It must stay a read of `settings`, so flipping the
    environment and restarting the API is enough.
13. Order placement runs inside `locks.user_execution_lock(user_id)`: an asyncio lock per user plus a
    Postgres session advisory lock (`pg_advisory_lock`) so several workers cannot pass the risk caps
    concurrently. Do not evaluate risk outside that lock in a new execution path.
14. `RATE_LIMIT_PER_MINUTE` guards the API (per JWT subject when authenticated, otherwise per IP).
    `/api/healthz` is exempt so container health stays honest.
15. `MAX_ORDERS_PER_HOUR` caps orders per account per hour. Both the manual path and the agent gate
    enforce it; do not add an order path that skips the check.
16. Nothing may truncate the market catalogue: no `[:n]` on `active_symbols`, no privileged landing
    company, no default cap on `/api/quant/symbols`.
17. Browsers authenticate with an httpOnly `deriv4_session` cookie plus a 30 day `deriv4_refresh` cookie.
    JavaScript never receives the access token, so never reintroduce a bearer token in `localStorage` or
    in a response body the browser reads. API clients may still send `Authorization: Bearer`.
18. Every cookie-authenticated write must echo `deriv4_csrf` in `X-CSRF-Token`; `app/cookies.py` rejects
    the request with 403 otherwise. Bearer requests are exempt; do not exempt cookie requests.
19. Bumping `users.token_version` revokes every token already issued for that account. Logout does it;
    any future password change must do the same.
20. Rate limits, the market catalogue cache and the breaker state live behind `app/store.py`. Use the
    shared store instead of module globals, or two API workers will disagree.
21. `GET /api/system/live-readiness` is the single place that lists what is missing before a real-money
    order can be placed (account, toggle, goals, caps, TLS, store, kill switch). Keep it honest: it must
    never report ready for a check the execution path would still reject.
22. Every venue is registered twice (`demo` and `live`) in `app/venues.py` even when only one environment
    exists in practice. Never let a call default to live: `mode` is always an explicit argument backed by
    separate credentials (`*_LIVE_*`) and a `VENUE_LIVE_ENABLED` allowlist entry.
23. Venue orders reuse the Deriv gates: kill switch, hourly cap per `<venue>-<mode>`, stake caps (priced to
    notional first for OANDA), per-user execution lock and an `order_audit` row. A new venue path that skips
    any of them is a bug, not a feature.
24. Market data from a venue without credentials must stay read-only (`app/binance.py`). No API key may be
    stored outside `TOKEN_ENCRYPTION_KEY` encryption, even for a read-only call.
25. Sample size beats cleverness in the quant layer: `horizon_scan` only offers a horizon once the
    stored ticks reach `MIN_SAMPLES`, and `symbol_calibration` shrinks small samples toward the global
    prior (`prior_weight`). Do not remove either guard to make a number look better.

If a change would loosen items 1-4 or remove 12-13, stop and surface it for a product decision
instead of shipping it.

## Architecture map

| Path | Role |
| --- | --- |
| `backend/app/main.py` | All HTTP routes, agent orchestration, Deriv interaction glue, schema upgrades |
| `backend/app/agent_team.py` | Pure functions: `estimate_win_probability`, `review_trade` (5 agent gates) |
| `backend/app/deriv.py` | Async Deriv WebSocket client: connect, `call`, `authorize`, `active_symbols`, `all_active_symbols` (landing-company union), `ticks_history` |
| `backend/app/locks.py` | Per-user execution lock: asyncio lock + Postgres advisory lock |
| `backend/app/store.py` | `MemoryStore` / `RedisStore`: rate windows, market cache, breaker state |
| `backend/app/ratelimit.py` | Sliding-window limiter over the shared store and `RateLimitMiddleware` |
| `backend/app/cookies.py` | Session cookies and the CSRF double-submit middleware |
| `backend/app/retention.py` | `purge_expired` / `retention_counts` for `order_audit` and `tick_samples` |
| `backend/app/calibration.py` | Per-symbol settled-trade table feeding the Beta prior |
| `backend/app/live_setup.py` | Live-trading readiness checks behind `/api/system/live-readiness` |
| `backend/app/venues.py` | Venue registry (Deriv, Binance, Bybit, OANDA, FXCM, IBKR, cTrader, MT5) + egress probe |
| `backend/app/binance.py` | Read-only Binance public market data |
| `backend/app/binance_spot.py` | Binance Spot signed client (testnet and live) |
| `backend/app/oanda.py` | OANDA v20 client (practice and live) |
| `backend/app/bybit.py` | Bybit v5 client, header-signed (demo and live) |
| `backend/app/mt5_bridge.py` | MT5 client for the Windows bridge contract (demo and live) |
| `integrations/mt5_bridge/` | Reference bridge to run beside a MetaTrader 5 terminal |
| `backend/app/venue_http.py` | Shared venue HTTP transport with cold-start retry |
| `scripts/check_egress.sh` | Venue reachability check + firewall allowlist |
| `scripts/backup.sh` | `pg_dump` helper for the Postgres volume (keeps `TOKEN_ENCRYPTION_KEY` warning) |
| `backend/app/ticks.py` | Tick persistence (`tick_samples`) and coverage reporting |
| `backend/app/upstream.py` | Circuit breaker for Deriv upstream reads (fail fast with 503 + `Retry-After`) |
| `backend/app/backtest.py` | Walk-forward harness: in-sample threshold, out-of-sample scoring |
| `backend/app/models.py` | SQLAlchemy models: `User`, `TradingAccount`, `Trade`, `AgentRun`, `AgentSettings`, `OrderAudit`, `TickSample` |
| `backend/app/schemas.py` | Pydantic request/response contracts |
| `backend/app/security.py` | Argon2 hashing, typed JWT issue/verify, revocation, Fernet encryption |
| `backend/app/config.py` | `Settings` (pydantic-settings, env driven) |
| `backend/app/database.py` | Engine, `SessionLocal`, `get_db` dependency |
| `backend/tests/` | pytest suite, including a fake Deriv WebSocket server |
| `frontend/src/` | React app: `App.tsx` (auth), `Dashboard.tsx` (desk, trades, agents), `api.ts`, `markets.ts` |
| `frontend/src/__tests__/` | vitest + testing-library coverage for the client and auth panel |
| `litellm/` | Optional LiteLLM proxy config for coding agents |
| `.github/workflows/ci.yml` | Tests, build, full Docker stack health check |
| `.github/workflows/publish.yml` | Container publishing to GHCR on `main` |

## Request flows

Manual trade (`POST /api/trades`):

1. `user_execution_lock(user_id)` serialises the whole flow against agent cycles for that user.
2. `require_account` (the active account) -> 404 when no account is connected; `EXECUTION_HALT` -> 503.
3. Stake bounds and live-risk acknowledgement checks. Rejections are written to `order_audit`.
4. Insert `Trade` with `status="submitting"` (intent is durable before network I/O).
5. Authorize on Deriv, validate the symbol, enforce the crypto minimum, request a proposal, buy.
6. Persist `contract_id`, `buy_price`, `payout`, `status="open"`. Any `DerivAPIError` marks the trade
   `failed` and returns 502.

Agent scan / cycle (`POST /api/agents/scan`, `/api/agents/demo-cycle`, `/api/agents/live-cycle`):

1. `trade_history` reconciles open contracts with Deriv (and expires stale submissions). This runs
   *before* the lock because reconciliation commits, which would release it.
2. Inside `user_execution_lock`: `build_trade_analysis` pulls 1000 ticks (stored in `tick_samples`),
   requests a proposal, computes a shrunk probability, EV, confidence and the volatility regime.
3. `review_trade` returns five agent reports plus a decision: `enter`, `signal`, or `wait`.
4. The run is always persisted in `agent_runs`; `blocked` decisions add an `order_audit` row.
   `demo-cycle` and `live-cycle` place the order when the decision is `enter`; `live-cycle` requires a
   live account and `live_execution_enabled`.

Quant endpoints:

* `POST /api/quant/backtest` replays stored ticks walk-forward and returns per-fold thresholds, win
  rates, ROI per trade and max drawdown. It reads only `tick_samples`, never places orders.
* `GET /api/quant/symbols` lists stored tick coverage so an operator knows what can be replayed.

## Implementation status

| Capability | State |
| --- | --- |
| Multi-market discovery and validation | Implemented (`/api/markets`, `active_symbols`) |
| Manual demo/live trading with risk acknowledgement | Implemented |
| Demo agent execution | Implemented (`/api/agents/demo-cycle`) |
| Live agent execution with real funds | Implemented, opt-in (`/api/agents/live-cycle`) |
| Daily profit target / loss stop per user | Implemented (UTC, settled P/L of trades opened today) |
| Atomic risk checks (no concurrent cycles bypassing caps) | Implemented (`locks.user_execution_lock`) |
| Operator kill switch | Implemented (`EXECUTION_HALT`, `GET /api/system/status`) |
| Order audit trail | Implemented (`order_audit`, `GET /api/audit/orders`) |
| API rate limiting | Implemented (`RATE_LIMIT_PER_MINUTE`, 429 + `Retry-After`) |
| Tick storage | Implemented (`tick_samples`, deduplicated per symbol/epoch) |
| Calibrated probability + volatility regime | Implemented (Beta shrinkage, regime gate) |
| Walk-forward backtesting | Implemented (`POST /api/quant/backtest`) over stored ticks |
| Multiple Deriv accounts per user | Implemented (`/api/accounts`, activate/delete, dashboard switcher) |
| Background reconciliation / scheduled agent cycles | Not yet (reconciliation is lazy) |
| Refresh tokens / session revocation | Not yet |
| Frontend and end-to-end tests | Not yet |
| Full catalogue across landing companies (no pair/coin cap) | Implemented (`all_active_symbols`, `DERIV_LANDING_COMPANIES`) |
| Upstream circuit breaker for market reads | Implemented (`app/upstream.py`, 503 + `Retry-After`) |
| Hourly order cap | Implemented (`MAX_ORDERS_PER_HOUR`, manual + agent gate) |
| Multi-horizon model selection (choose the best duration per symbol) | Not yet — next quant upgrade |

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
| `RATE_LIMIT_PER_MINUTE` | `120` | Requests per minute per user/IP; `0` disables |
| `EXECUTION_HALT` | `false` | Operator kill switch: blocks all order placement with 503 |
| `STORE_TICKS` | `true` | Persist fetched ticks for backtesting |
| `TICK_RETENTION_DAYS` | `30` | `tick_samples` rows kept |
| `DERIV_LANDING_COMPANIES` | `svg,iom,malta,maltainvest,vanuatu,labuan,samoa,seychelles,virtual,cfd` | Landing companies merged into the market catalogue (union, none privileged) |
| `MAX_ORDERS_PER_HOUR` | `10` | Orders per account per hour, enforced for manual trades and agent cycles |
| `MARKETS_CIRCUIT_FAILURES` | `3` | Consecutive Deriv market failures before the breaker stays open |
| `MARKETS_ERROR_CACHE_SECONDS` | `15` | Cooldown after a market failure; requests fail fast with 503 |
| `REDIS_URL` | unset | Shared store for rate limits, market cache and breaker state; unset means in-process `MemoryStore` |
| `JWT_EXPIRE_MINUTES` | `60` | Access token and session cookie lifetime |
| `JWT_REFRESH_DAYS` | `30` | Refresh cookie lifetime |
| `COOKIE_SECURE` | `false` | Set `true` when the app is served over HTTPS |
| `AUDIT_RETENTION_DAYS` | `365` | `order_audit` rows kept |
| `RETENTION_INTERVAL_HOURS` | `6` | Purge cadence in the background task; `0` disables the job |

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
cd frontend && npm ci && npm test && npm run build

# Live Redis store test (skipped unless the server answers)
cd backend && TEST_REDIS_URL=redis://127.0.0.1:6379/0 .venv/bin/python -m pytest -q tests/test_store_redis.py

# Full stack
cp .env.example .env   # set POSTGRES_PASSWORD, JWT_SECRET, TOKEN_ENCRYPTION_KEY
docker compose up --build -d && curl -s localhost:8080/api/healthz
```

`/api/healthz` pings the database and returns 503 when it is unreachable, so container health
reflects real readiness.

## Schema changes

There is no migration tool. `Base.metadata.create_all` creates missing tables but never alters existing
ones, so a new column needs an idempotent upgrade in `ensure_schema_upgrades()` in `main.py` (see
`live_execution_enabled`, `users.token_version`, `trading_accounts.is_active` and the removal of the
legacy `uq_trading_accounts_user_id` constraint). Add the same upgrade for any column you introduce, and cover
it in tests. New tables (`order_audit`, `tick_samples`) are created by `create_all` and need no upgrade.

## Test strategy

- `tests/test_agent_team.py` - pure review rules: gates, targets, horizons, demo and live execution.
- `tests/test_api.py` - HTTP contract end to end: auth, ownership isolation, settings validation,
  stake limits, live acknowledgement, live/demo cycle routing, settlement reconciliation, pagination,
  stale submissions.
- `tests/test_deriv.py` - WebSocket client: connection failure, response timeout, invalid token,
  parsing, error propagation.
- `tests/test_hardening.py` - operator halt, audit rows for submitted/rejected/blocked attempts, 429
  responses, market filters, multi-account connect/switch/delete and cross-user isolation.
- `tests/test_quant.py` - execution lock (asyncio, cross-user, Postgres branch via a stub engine),
  walk-forward scoring, tick storage and the quant endpoints.
- `tests/test_auth.py` - cookie sessions, CSRF double submit exemption for bearer clients, refresh
  rotation, type confusion between access and refresh tokens, revocation through `users.token_version`.
- `tests/test_store_redis.py` - the shared store against a real server (opt in with `TEST_REDIS_URL`).
- `frontend/src/__tests__` - vitest: api client (CSRF header, credentials, one refresh replay on 401),
  market grouping keeps every pair, AuthPanel login/error/register paths.
- `tests/conftest.py` starts `tests/fake_deriv.py` once per session, sets `DERIV_WS_URL` before the app
  is imported, and builds a throwaway SQLite database in a temp directory.
- Tests share one database, so isolate fixtures by registering a fresh user per test instead of
  truncating tables. Add new Deriv message types to `fake_deriv.respond` rather than mocking
  `DerivConnection`.

## Known weaknesses and expansion candidates

Ordered roughly by value. Each is a real gap, not a style preference. Shared rate limits, market cache,
breaker state (Redis), retention jobs, per-symbol calibration with horizon selection, JWT refresh plus
revocation and frontend tests are now implemented.

1. **Landing-company union costs extra round trips.** `/api/markets` makes one Deriv call per configured
   company (once per cache window). With a long `DERIV_LANDING_COMPANIES` list the first call after
   expiry is slower; a single batched subscribe would be cheaper.
2. **Hourly cap counts attempts, not fills.** Rejected or failed submissions also consume the hourly
   budget, which protects Deriv and the account but can surprise a user fixing a validation error.
3. **Reconciliation is lazy.** Contract status refreshes only when the user lists trades, one Deriv call
   per open contract. A background job (or a batched subscribe) would fix staleness and N+1 calls, and
   would feed the calibration table more promptly.
4. **Calibration is per symbol, not per symbol and regime.** `symbol_calibration` pools every settled
   trade for a symbol; splitting by volatility regime needs a much larger sample before it is useful.
5. **Daily P/L uses `created_at`.** A trade opened before UTC midnight and settled after counts to the
   opening day. Deliberate, but worth revisiting for live targets.
6. **No structured logging, metrics or tracing.** `order_audit` covers order intent; request IDs,
   latency histograms and alerting on repeated failures are still missing.
7. **`landing_company` is hardcoded to `svg`** in `DerivConnection.active_symbols`, so symbol
   availability for other landing companies is not fully accurate.
8. **Deriv error text is forwarded to clients** (`deriv_http_error`); it can surface upstream wording.
9. **Backtest harness is tick-only.** Time-based durations are approximated by timestamp bisection over
   stored ticks, and payouts come from a `payout_ratio` input rather than historical proposals.
10. **Frontend coverage is thin outside the auth client.** The dashboard flows (live toggle, account
    switcher, audit table, backtest card) still have no tests.
11. **LiteLLM fallbacks do not bypass a shared key limit.** Fallbacks only help when each model group uses
    its own provider key; see `litellm/config.yaml`.

## Conventions

- Money and probabilities: `Decimal`, quantised at the boundary, never `float` inside business logic.
- New user-facing error messages: one clear sentence, no stack traces, no secrets.
- Route handlers validate and delegate; keep policy in `agent_team.py` so it stays unit testable.
- Any new environment variable belongs in `config.py`, `.env.example`, the README table and
  `docker-compose.yml` when the container needs it.
- Run `pytest`, `compileall` and `npm run build` before proposing a change; CI runs all three plus a full
  Docker stack health check.
