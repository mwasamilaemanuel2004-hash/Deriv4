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

The web container exposes port `8080` on the host and proxies API requests internally. For a public deployment, place it behind HTTPS, restrict host access, use unique production secrets, and configure encrypted backups for both the database and `TOKEN_ENCRYPTION_KEY`.

## Included features

- Email/password registration and login with Argon2 password hashing and signed bearer tokens.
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

- `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`
- `POST /api/account`, `GET /api/account`, `DELETE /api/account`
- `POST /api/trades`, `GET /api/trades?limit=50`
- `GET /api/agents/team`, `GET/PUT /api/agents/settings`, `POST /api/agents/scan`, `POST /api/agents/demo-cycle`, `POST /api/agents/live-cycle`, `GET /api/agents/runs?limit=20`
- `GET /api/healthz`

## Development and tests

The backend test suite runs without network access: `backend/tests/fake_deriv.py` serves a local Deriv-compatible WebSocket API, and the API runs against SQLite.

```sh
cd backend
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q tests
```

Frontend checks:

```sh
cd frontend
npm ci
npm run build
```

`tests/test_agent_team.py` covers the review rules, `tests/test_api.py` covers the HTTP contract end to end, and `tests/test_deriv.py` covers the WebSocket client, including request timeouts.

## Running the LiteLLM proxy for agents

`litellm/config.yaml` defines three OpenRouter-backed model groups (`deepseek-v4.1-flash`, `qwen3-coder-480b`, `glm-4.5`) with cross-fallbacks. Each group uses its own `OPENROUTER_API_KEY*` variable so that a per-key daily limit only disables that group; fallbacks cannot help when every group shares one key.

```sh
cp litellm/.env.example litellm/.env   # then fill in the keys
docker run --rm -p 4000:4000 --env-file litellm/.env \
  -v "$PWD/litellm/config.yaml:/app/config.yaml" \
  ghcr.io/berriai/litellm:main-stable --config /app/config.yaml
```
