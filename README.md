# Deriv4

Deriv4 is a self-hostable Deriv trading workspace with a React dashboard, FastAPI service, PostgreSQL database, and Docker Compose deployment. It supports manually submitted demo and live Rise/Fall contracts through Deriv's WebSocket API. It does not run an autonomous trading strategy.

> **Trading risk:** Live trades use real funds and can lose the full stake. Start with a demo account. The server requires an explicit acknowledgement before each live trade and enforces `MAX_TRADE_STAKE` in the account's currency.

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
- A demo-only EV-gated automation endpoint for strategy testing. Real-money unattended automation is disabled by default and must not be enabled without a regulated, independently reviewed control system.
- PostgreSQL persistence, service health checks, and Docker Compose orchestration.

## Public hosting and GitHub automation

The repository includes two GitHub Actions workflows:

- `CI and market health` validates the backend, builds the frontend, starts the complete Docker stack, checks the API, and verifies that Deriv exposes at least ten active markets.
- `Publish containers` publishes versioned and `latest` API/web container images to GitHub Container Registry on every push to `main`.

To keep the application running on a VPS or cloud host, install Docker Compose, copy `.env.example` to `.env`, set production secrets, pull the published images, and start the stack. An HTTPS reverse proxy is required for public use.

The submitted GitHub links included a `deriv-com/python-deriv-api` repository that is not available at that path. Deriv4 therefore uses the documented WebSocket protocol directly rather than installing an unverifiable package. The app ID and account API token must be valid for your Deriv setup.

## API overview

- `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`
- `POST /api/account`, `GET /api/account`, `DELETE /api/account`
- `POST /api/trades`, `GET /api/trades`
- `GET /api/healthz`
