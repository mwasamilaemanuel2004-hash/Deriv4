# Deriv4

Deriv4 is a self-hostable, multi-market Deriv trading workspace with a React dashboard, FastAPI service, PostgreSQL database, and Docker Compose deployment. Each user connects their own demo or live Deriv account, and the connected balance is what manual and agent-submitted Rise/Fall contracts trade with. Live agent execution is opt-in per user and stays off until the account owner turns it on.

> **Trading risk:** Live trades — manual and agent-submitted — use real funds and can lose the full stake. Start with a demo account. The server requires an explicit acknowledgement for each manual live trade, live agent execution must be enabled in settings, both a daily profit target and a daily loss stop must be configured, and `MAX_TRADE_STAKE` is enforced in the account's currency.

## Run locally with Docker

Requirements: Docker Engine and Docker Compose v2.

1. Copy `.env.example` to `.env`.
2. Set `POSTGRES_PASSWORD` to a long random value. Generate the application secrets:

   ```sh
   python -c 'import secrets; print(secrets.token_urlsafe(48))'
   python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
   ```

   Put the first value in `JWT_SECRET`, and the Fernet value in `TOKEN_ENCRYPTION_KEY`. Keep `.env` private and backed up; losing the encryption key makes stored Deriv tokens unreadable.
3. Start the stack:

   ```sh
   docker compose up --build -d
   ```
4. Open [http://localhost:8080](http://localhost:8080), create a Deriv4 login, then connect a Deriv API token. Create the token from your Deriv account settings with the permissions required for account reads and trading. Connect a demo token first.

The database schema is created when the API starts. PostgreSQL data is kept in the `postgres_data` Docker volume. Use `docker compose logs -f api` to inspect API startup or connection errors.

## Configuration

| Variable | Purpose |
| --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | PostgreSQL credentials |
| `JWT_SECRET` | Signs Deriv4 login tokens; use at least 32 random characters |
| `TOKEN_ENCRYPTION_KEY` | Fernet key used to encrypt Deriv API tokens at rest |
| `DERIV_APP_ID` | Deriv application ID used for WebSocket connections |
| `MAX_TRADE_STAKE` | Maximum stake allowed per contract, in the connected account's currency |
| `RATE_LIMIT_PER_MINUTE` | API requests per minute per user/IP (default 120, `0` disables) |
| `EXECUTION_HALT` | Operator kill switch; `true` blocks every order with 503 |
| `STORE_TICKS` | Persist Deriv ticks so they can be replayed by the backtest harness |
| `DERIV_LANDING_COMPANIES` | Landing companies merged into the market catalogue; none is privileged, so no pair or coin is dropped |
| `MAX_ORDERS_PER_HOUR` | Hourly order cap per account (default 10) |
| `MARKETS_CIRCUIT_FAILURES` / `MARKETS_ERROR_CACHE_SECONDS` | Circuit breaker for Deriv market reads: fail fast with 503 + `Retry-After` instead of a 502 storm |
| `REDIS_URL` | Shared store for rate limits, market cache and breaker state across API workers (unset = in-process) |
| `JWT_EXPIRE_MINUTES` / `JWT_REFRESH_DAYS` | Session cookie lifetime (60 min) and refresh cookie lifetime (30 days) |
| `COOKIE_SECURE` | Set `true` when Deriv4 is served over HTTPS (required for live use) |
| `WEB_PUBLIC_PORT` | Host port the TLS terminator reaches the web container on (default `12000`) |
| `BINANCE_DATA_URL` | Public Binance data host used by the read-only adapter (default `https://data-api.binance.vision`) |
| `TICK_RETENTION_DAYS` / `AUDIT_RETENTION_DAYS` / `RETENTION_INTERVAL_HOURS` | Retention for ticks (30 days) and audit rows (365 days), purged every 6 hours; `0` hours disables the job |

The web container exposes port `8080` on the host and proxies API requests internally. For a public deployment, place it behind HTTPS, restrict host access, use unique production secrets, and configure encrypted backups for both the database and `TOKEN_ENCRYPTION_KEY`.

## Live trading setup

Live trading is opt-in three times over: the operator enables the environment, the user enables live
execution for their account, and every live cycle asks for confirmation. `GET /api/system/live-readiness`
(rendered as a checklist on the agent desk) reports exactly which of these is still missing.

1. **Deriv app id and token.** Create the API token inside app id `DERIV_APP_ID` (default `1089`) with
   `read` and `trade` scopes, and connect the **live** account from the dashboard. Demo and live accounts
   can be connected side by side; the active one decides where orders go.
2. **Environment.** `.env` needs `JWT_SECRET` (32+ random chars), `TOKEN_ENCRYPTION_KEY` (Fernet key),
   `POSTGRES_PASSWORD`, `REDIS_URL`, and `EXECUTION_HALT=false`. `COOKIE_SECURE=true` is required as soon
   as the app is served over HTTPS, otherwise session cookies are rejected by the browser.
3. **HTTPS in front.** The web container serves HTTP on port `80`; map it to whatever port your TLS
   terminator or work host uses (`WEB_PUBLIC_PORT`, default `12000`) and keep the proxy passing
   `Set-Cookie` untouched. Session cookies are `HttpOnly; Secure; SameSite=Lax`.
4. **Per-user activation.** On the agent desk set a daily profit target and loss stop, then tick
   "Allow live agent entries with real funds" and save. Until then the desk runs in signal-only mode.
5. **Caps.** `MAX_TRADE_STAKE`, `MIN_TRADE_STAKE`, `MIN_CRYPTO_TRADE_STAKE`, `MAX_ORDERS_PER_HOUR`, the 2%
   balance cap and the 5% open-exposure cap all apply to live orders. Tighten them before going live.
6. **Backups.** `scripts/backup.sh` dumps Postgres into `backups/`; keep `TOKEN_ENCRYPTION_KEY` with the
   dumps or the stored Deriv tokens become unreadable. Restore command is printed by the script.
7. **Kill switch.** Set `EXECUTION_HALT=true` and restart the API to stop every order immediately;
   `/api/system/status` and the readiness checklist both report it.

## Venues: demo and live

Every venue is registered twice — a demo environment and a live one — each with its own host, its own
credentials and its own egress status. `GET /api/venues` (dashboard panel "Venues: demo and live") is the
source of truth; *Probe egress* re-tests reachability (cached five minutes).

| Venue | Demo | Live | Order routing |
| --- | --- | --- | --- |
| Deriv | virtual accounts on `ws.derivws.com` | real accounts on the same socket | **implemented** |
| Binance Spot | `testnet.binance.vision` | `api.binance.com` | **implemented** (demo + live) |
| OANDA | `api-fxpractice.oanda.com` | `api-fxtrade.oanda.com` | **implemented** (demo + live) |
| Bybit | `api-demo.bybit.com` | `api.bybit.com` | **implemented** (demo + live, HMAC v5) |
| FXCM | FIX demo session | FIX live session | registry only (REST host retired) |
| Interactive Brokers | `api.ibkr.com` paper account | `api.ibkr.com` live account | registry only (needs gateway) |
| cTrader | `demo.ctraderapi.com:5035` | `live.ctraderapi.com:5035` | registry only (needs protobuf client) |
| MT5 / Exness | broker demo server | broker live server | **implemented via `integrations/mt5_bridge`** |

### Ordering through a venue

```sh
# demo is the default target; live requires the venue in VENUE_LIVE_ENABLED
curl -X POST https://host/api/venues/binance/demo/orders \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"symbol":"BTCUSDT","side":"BUY","quote_amount":"50"}'

curl -X POST https://host/api/venues/oanda/demo/orders \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"instrument":"EUR_USD","units":-60}'

curl -X POST https://host/api/venues/bybit/demo/orders \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"symbol":"BTCUSDT","side":"SELL","quote_amount":"50"}'

curl -X POST https://host/api/venues/mt5_exness/demo/orders \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"symbol":"EURUSD","side":"BUY","volume":"0.0002"}'

curl https://host/api/venues/oanda/demo/account      # which account is actually wired
```

MT5 has no HTTP API, so Deriv4 talks to a small bridge you run next to a Windows terminal — one bridge per
terminal (demo and live), HMAC-signed bodies, `integrations/mt5_bridge/README.md` has the exact steps. OANDA
and MT5 orders are priced to notional before the stake cap runs, so `MAX_TRADE_STAKE` means the same thing
on every venue.

Every venue order passes the same gates as a Deriv order — kill switch (`EXECUTION_HALT`), hourly cap
(`MAX_ORDERS_PER_HOUR` per venue and environment), stake caps (`MIN_CRYPTO_TRADE_STAKE`,
`MAX_TRADE_STAKE`; OANDA sizes are priced to notional first), the per-user execution lock, and an
`order_audit` row whose `source` is `<venue>-<mode>` (`binance-demo`, `oanda-live`, …). Two extra switches
apply:

| Variable | Meaning |
| --- | --- |
| `VENUE_ORDERS_ENABLED` | Master switch. `false` (default) makes every venue order answer `409`. |
| `VENUE_LIVE_ENABLED` | Comma separated venue ids allowed to place **live** orders, e.g. `binance,oanda`. Empty means demo only. |

Credentials are per environment and never shared: `BINANCE_API_KEY`/`BINANCE_API_SECRET` are the testnet
pair, `BINANCE_LIVE_API_KEY`/`BINANCE_LIVE_API_SECRET` the live pair; `OANDA_ACCOUNT_ID`/`OANDA_API_TOKEN`
are practice, `OANDA_LIVE_ACCOUNT_ID`/`OANDA_LIVE_API_TOKEN` are live. Keys live in the environment, not in
the database.

### Egress

```sh
./scripts/check_egress.sh    # same probes as the API, plus the firewall allowlist
```

Allow `ws.derivws.com`; `testnet.binance.vision`, `data-api.binance.vision`, `api.binance.com`;
`api-fxpractice.oanda.com`, `api-fxtrade.oanda.com`; `api.bybit.com`, `api-demo.bybit.com`; `api.ibkr.com`;
`live.ctraderapi.com:5035`, `demo.ctraderapi.com:5035`; plus your MT5 broker hostnames.

A `451` (Binance), `403` (Bybit) or `530` (Deriv) means the request reached the venue and your datacentre
range was refused: change region or route, not firewall rules. MT5 needs a Windows terminal running the
`MetaTrader5` package, or a vetted broker bridge, next to the API — plain HTTP egress is not enough.

Adding order routing for a venue that says "registry only" is a reviewed change: registry entry,
fake-server tests that verify the signing or token path, and the same lock, audit, caps and kill switch.

### Your own accounts (connections)

```
POST   /api/connections                        {provider_id, account_name, environment,
                                                permission_mode, credentials{}, confirm_live}
GET    /api/connections
POST   /api/connections/{id}/validate          re-authenticate (health check / reconnect)
PATCH  /api/connections/{id}                   {"permission_mode": "...", "confirm_live": bool}
POST   /api/connections/{id}/revoke            wipe the stored keys
DELETE /api/connections/{id}
GET    /api/connections/{id}/account           live snapshot from the provider
POST   /api/connections/{id}/orders            {symbol, side, amount}
```

Rules the code enforces, not just documents:

- Secrets are Fernet-encrypted (`TOKEN_ENCRYPTION_KEY`) before they touch the database, and no API response
  contains a credential value — `public_view` has no field that could carry one.
- A connection is `connected` only after the provider accepted the keys. Failed validation stores the
  provider's error, marks the row `error`/`invalid`, and still never echoes the secret.
- Permission modes are `READ_ONLY`, `READ_TRADE` (demo only) and `LIVE_TRADING` (live only, needs
  `confirm_live: true` every time it is granted). A mode the provider does not enable is refused with `409`.
- Revoking wipes the ciphertext and the field list before it flips the status, so a revoked connection cannot
  be used by any later request.
- One user's connection ids answer `404` to another user, identical to a missing id.
- Lifecycle actions are appended to `connection_events` (no secrets); orders land in `order_audit` with
  `source = conn:<provider>:<environment>`.
- Provider-side truth still applies: `VENUE_ORDERS_ENABLED` is a master switch and live also needs the venue
  in `VENUE_LIVE_ENABLED`.

### Cross-platform

Installers, APK and AAB come from `.github/workflows/build-apps.yml` and are published on the
[v0.1.0-phase6 pre-release](https://github.com/mwasamilaemanuel2004-hash/Deriv4/releases/tag/v0.1.0-phase6) with
SHA-256 checksums; the dashboard Installation Centre reads `frontend/public/artifacts.json`.
`docs/platform-status.md` is the honest matrix: web + PWA ship here; APK/AAB, IPA and the Windows installer are
`BUILD_REQUIRED`/`SIGNING_REQUIRED` and the dashboard says so instead of showing dead download buttons.
PWA assets live in `frontend/public/` (`manifest.webmanifest`, `sw.js`, icons) and are served from `dist/`.

### Provider catalogue

`GET /api/providers` (dashboard: "Provider catalogue") lists 35 providers with their connection methods,
permission modes, the modes Deriv4 can actually exercise today, an honest status and official links.
`docs/connector-inventory.md` carries the full matrix, the blockers and what is still missing.

Two mode lists matter and they are not the same: `permission_modes` is what the provider offers,
`enabled_modes` is what this build can do. Only the latter can authorise an order — `venue_config_guard`
refuses DEMO_TRADING/LIVE_TRADING unless the catalogue row enables it.

### What each remaining venue still needs

| Venue | Blocker |
| --- | --- |
| FXCM | FIX 4.4 session (their REST host was retired). Needs a FIX engine plus the session certificates, then a FIX adapter that maps to the same `venue_order` guard. |
| Interactive Brokers | Client Portal Gateway running beside the API, OAuth 1.0a credentials, and a daily 2FA session. Needs a gateway container and a re-auth flow before orders are safe. |
| cTrader | Open API is protobuf over gRPC with OAuth token refresh and per-broker account ids. Needs the official protobuf schema compiled into a client. |

Those three are registered with their demo and live hosts and credentials, so nothing has to be guessed
later; they answer `501` until an adapter ships.

## Safety and quant tooling

- **Per-user execution lock.** Order placement runs inside an asyncio lock plus a Postgres advisory lock,
  so two concurrent cycles cannot both slip past the exposure and stake caps.
- **Operator kill switch.** Set `EXECUTION_HALT=true` and restart the API: manual trades and every agent
  cycle return 503 before Deriv is contacted. `GET /api/system/status` reports the current state.
- **Order audit trail.** Every attempt lands in `order_audit` with its source (`manual`, `demo-cycle`,
  `live-cycle`, `demo-auto`) and outcome (`submitted`, `rejected`, `blocked`) plus the reason.
  `GET /api/audit/orders` returns your own trail, and the dashboard shows the last ten.
- **Rate limiting.** Sliding window per user (or IP when unauthenticated) with `429` and `Retry-After`;
  `/api/healthz` stays exempt. The window lives in Redis when `REDIS_URL` is set, so several workers
  share it.
- **Cookie sessions with revocation.** The browser gets an httpOnly session cookie, a refresh cookie and
  a CSRF cookie; JavaScript never holds a bearer token. `POST /api/auth/refresh` rotates both cookies and
  `POST /api/auth/logout` bumps `users.token_version`, killing every token already issued. Cookie-borne
  writes must echo `X-CSRF-Token`.
- **Retention.** A background job purges `tick_samples` after `TICK_RETENTION_DAYS` and `order_audit`
  after `AUDIT_RETENTION_DAYS`; `GET /api/system/retention` reports row counts and
  `POST /api/system/retention/purge` runs it on demand.
- **Calibrated quant.** Probabilities use Beta shrinkage so small samples cannot report certainty, and a
  volatility-regime gate blocks thin-sample entries during volatile stretches. `symbol_calibration` keeps
  wins and losses per symbol from settled trades, so each market gets its own prior (shrunk toward the
  global one) instead of a single house prior; `GET /api/quant/calibration` returns the table.
- **Multi-horizon selection.** `horizon_scan` scores 1, 3, 5 and 10 tick horizons by expected value per
  unit stake. Tick the "Pick the best tick horizon" box and the desk executes the best horizon it can
  back with enough stored ticks, instead of always using the duration you typed.
- **Walk-forward backtests.** Fetched ticks are stored in `tick_samples`; `POST /api/quant/backtest`
  picks a threshold in-sample and scores it out-of-sample per fold, returning win rate, ROI per trade and
  max drawdown. `GET /api/quant/symbols` shows what history is available.
- **Full catalogue, no pair cap.** The market list is the union of every configured landing company
  (`DERIV_LANDING_COMPANIES`) plus Deriv's default catalogue, deduplicated by symbol and preferring an
  open exchange entry. Nothing truncates the list, and tick coverage reporting has no default cap.
- **Hourly order cap.** `MAX_ORDERS_PER_HOUR` limits orders per account; both manual trades and agent
  cycles respect it.
- **Upstream circuit breaker.** When Deriv market reads fail, the API answers 503 with `Retry-After`
  during the cooldown instead of retrying on every request.
- **Multiple accounts.** Connect several demo or live accounts and switch the active one; trades, risk
  caps and agent cycles follow the active account.

## Included features

- Email/password registration and login with Argon2 password hashing; sessions use httpOnly cookies
  with refresh and revocation, and API clients may still use bearer tokens.
- One connected Deriv account per user; demo/live account mode is checked against Deriv authorization data.
- Encrypted Deriv token storage, account balance display, Rise/Fall contract submission, and recent contract settlement status.
- Live Deriv market discovery across Forex, Synthetic Indices, Stock Indices, Commodities, Cryptocurrencies, and other active categories.
- Server-side market-symbol validation before every contract proposal and live-risk acknowledgement for real-money accounts.
- A five-role agent desk (market availability, quantitative signal, risk, profit-goal, and execution supervision) with user-isolated run history, daily profit targets, and daily loss stops.
- Agent execution for demo and live accounts once the user enables it, provided all market, EV, stake, exposure, and daily-limit gates pass. Live execution is off by default, asks for confirmation on every cycle, and falls back to signal-only when it is disabled.
- PostgreSQL persistence, service health checks, and Docker Compose orchestration.

The agent desk uses transparent statistical/rule-based playbooks in this release; it is not a general-purpose AI prediction system and cannot guarantee a profit target. Configure both a daily UTC settled-profit target and settled-loss stop in the dashboard. These controls use settled P/L from trades opened that UTC day. Reaching the target stops new entries, demo or live; it never increases risk to chase a target.

## Public hosting and GitHub automation

The repository includes two GitHub Actions workflows:

- `CI and API health` validates the backend, runs the agent policy tests, builds the frontend, starts the complete Docker stack, and checks API health and market/agent route registration. Live Deriv market availability is checked by the app at runtime.
- `Publish containers` publishes versioned and `latest` API/web container images to GitHub Container Registry on every push to `main`.

To keep the application running on a VPS or cloud host, install Docker Compose, copy `.env.example` to `.env`, set production secrets, pull the published images, and start the stack. An HTTPS reverse proxy is required for public use.

The submitted GitHub links included a `deriv-com/python-deriv-api` repository that is not available at that path. Deriv4 therefore uses the documented WebSocket protocol directly rather than installing an unverifiable package. The app ID and account API token must be valid for your Deriv setup.

## API overview

- `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/refresh`, `POST /api/auth/logout`,
  `GET /api/auth/me`
- `POST /api/account`, `GET /api/account`, `DELETE /api/account`
- `GET /api/accounts`, `POST /api/accounts/{id}/activate`, `DELETE /api/accounts/{id}`
- `GET /api/audit/orders?limit=50`, `GET /api/system/status`
- `GET /api/system/retention`, `POST /api/system/retention/purge`, `GET /api/system/live-readiness`
- `GET /api/venues?probe=`, `GET /api/venues/{venue_id}/ticker?symbol=` (Binance read-only)
- `GET /api/venues/{venue_id}/{demo|live}/account`
- `POST /api/venues/{binance|bybit|oanda|mt5_exness}/{demo|live}/orders`
- `POST /api/quant/backtest`, `GET /api/quant/symbols`, `GET /api/quant/calibration`,
  `POST /api/quant/calibration/backfill`
- `POST /api/trades`, `GET /api/trades?limit=50`
- `GET /api/agents/team`, `GET/PUT /api/agents/settings`, `POST /api/agents/scan`, `POST /api/agents/demo-cycle`, `POST /api/agents/live-cycle`, `GET /api/agents/runs?limit=20`
- `GET /api/markets?market=&open_only=`, `GET /api/healthz`

## Development and tests

The backend test suite runs without network access: `backend/tests/fake_deriv.py` serves a local Deriv-compatible WebSocket API, and the API runs against SQLite.

```sh
cd backend
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q tests
```

Frontend checks (vitest + testing-library, then a production build):

```sh
cd frontend
npm ci
npm test
npm run build
```

`tests/test_agent_team.py` covers the review rules, `tests/test_api.py` covers the HTTP contract end to end, `tests/test_auth.py` covers cookie sessions, CSRF and revocation, and `tests/test_deriv.py` covers the WebSocket client, including request timeouts. `tests/test_store_redis.py` exercises the Redis store against a real server when `TEST_REDIS_URL` is set.

## Running the LiteLLM proxy for agents

`litellm/config.yaml` defines three OpenRouter-backed model groups (`deepseek-v4.1-flash`, `qwen3-coder-480b`, `glm-4.5`) with cross-fallbacks. Each group uses its own `OPENROUTER_API_KEY*` variable so that a per-key daily limit only disables that group; fallbacks cannot help when every group shares one key.

```sh
cp litellm/.env.example litellm/.env   # then fill in the keys
docker run --rm -p 4000:4000 --env-file litellm/.env \
  -v "$PWD/litellm/config.yaml:/app/config.yaml" \
  ghcr.io/berriai/litellm:main-stable --config /app/config.yaml
```
