# Deployment

## Requirements

- Docker 24+ with Compose v2.
- A host with at least 2 vCPU / 2 GB RAM for the three services.
- Outbound TLS to `wss://ws.derivws.com` (market data and trading).

## 1. Configure secrets

```bash
cp .env.example .env
```

Generate the required values:

```bash
python - <<'PY'
import base64, os, secrets
print("POSTGRES_PASSWORD=" + secrets.token_urlsafe(24))
print("JWT_SECRET=" + base64.urlsafe_b64encode(os.urandom(48)).decode())
print("TOKEN_ENCRYPTION_KEY=" + base64.urlsafe_b64encode(os.urandom(32)).decode())
PY
```

`JWT_SECRET` must be at least 32 characters (validated at startup).
`TOKEN_ENCRYPTION_KEY` must be a Fernet key (32 url-safe base64 bytes).

Keep `LIVE_TRADING_ENABLED=false` unless the owner has explicitly accepted
real-funds risk. `CORS_ALLOWED_ORIGINS` stays empty for the bundled nginx setup
because the browser talks to the same origin.

## 2. Start

```bash
docker compose build
docker compose up -d
docker compose ps
```

The stack has three services: `db`, `api` and `worker`. The API runs migrations
and seeds roles on startup; the worker waits for the API's healthcheck and then
runs `python scripts/worker.py --loop --seed --interval 30`. First boot logs
`Running upgrade -> 0001` … `0005 -> 0006`. A pre-existing database without an
`alembic_version` row is stamped at `0001` first (`adopted_existing_schema`), then
upgraded in place.

The worker is optional for read-only use of the API and required for any
scheduled or queued work (validation runs, research labs, dataset ingestion). If
it is not running, `/api/validation/summary` reports `worker.state = "absent"`
and queued jobs stay `pending`. Nothing is silently skipped.

## 3. Verify

```bash
curl -fsS http://127.0.0.1:8080/api/healthz
curl -fsS http://127.0.0.1:8080/api/system/health | python -m json.tool
```

Expect:

- `schema_revision: "0006"`.
- `execution.live_trading_enabled: false`.
- `execution.mother_brain_routes_orders: false`.
- `components[].database.status: "ok"`.

Check headers:

```bash
curl -fsSI http://127.0.0.1:8080/api/healthz
```

Expect `x-content-type-options`, `x-frame-options`, `referrer-policy` and
`cache-control: no-store`.

## 4. Roles

Register the first account through the UI or API; it becomes `trader` (default
role). To promote it to `admin` (needed for `system.operate` and `audit.read`):

```bash
docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
INSERT INTO user_roles (user_id, role_id)
SELECT u.id, r.id FROM users u, roles r
WHERE u.email = 'owner@example.com' AND r.name = 'admin'
ON CONFLICT DO NOTHING;"
```

There is no role-management endpoint yet; this is a documented Phase 2 gap.

## 5. Updates

```bash
git pull
docker compose build
docker compose up -d
```

Migrations run automatically. To inspect or control them:

```bash
docker compose exec api alembic current
docker compose exec api alembic history
docker compose exec api alembic downgrade 0001   # removes Phase 1 tables only
```

`alembic downgrade 0001` drops the 25 platform tables and keeps the five original
tables and their data. Do not downgrade in production without a backup.

## 6. Operations

```bash
docker compose logs -f api worker
docker compose exec api alembic current
docker compose exec api python -c "from app.migrations import current_revision; print(current_revision())"
docker compose run --rm --no-deps worker python scripts/worker.py --once --seed-validation
docker compose restart worker
```

`GET /api/validation/summary` (permission `system.read`) reports the worker
heartbeat, queue depth, datasets, division readiness, the latest run per
validation kind and the list of blockers. See `docs/operations/WORKER.md`.

## 7. Configuration reference

| Variable | Default | Notes |
| --- | --- | --- |
| `DATABASE_URL` | required | `postgresql+psycopg://...` |
| `JWT_SECRET` | required | >= 32 chars |
| `TOKEN_ENCRYPTION_KEY` | required | Fernet key |
| `TOKEN_ENCRYPTION_ROTATION_KEYS` | empty | comma-separated old keys |
| `DERIV_APP_ID` | `1089` | Deriv app id |
| `DERIV_WS_URL` | `wss://ws.derivws.com/websockets/v3` | override only for testing |
| `MIN_TRADE_STAKE` | `0.35` | server-enforced |
| `MIN_CRYPTO_TRADE_STAKE` | `5` | used by the UI hint |
| `MAX_TRADE_STAKE` | `100` | server-enforced |
| `ENVIRONMENT` | `development` | `development`/`test`/`production` |
| `LIVE_TRADING_ENABLED` | `false` | live order master switch |
| `CORS_ALLOWED_ORIGINS` | empty | comma-separated |
| `JWT_EXPIRE_MINUTES` | `1440` | session TTL |
| `RATE_LIMIT_AUTH_PER_MINUTE` | `10` | per IP |
| `RATE_LIMIT_DEFAULT_PER_MINUTE` | `120` | per user/IP |
| `AUDIT_LOG_ENABLED` | `true` | |
| `DB_POOL_SIZE` | `5` | Postgres only |
| `DB_MAX_OVERFLOW` | `10` | Postgres only |
| `ULTRON_MCP_URL` | 51Ultron MCP URL | unused in Phase 1 |
| `ULTRON_ENABLED` | `false` | contract only |
| `ULTRON_TOKEN` | empty | never commit |
| `WORKER_ID` | `worker-1` | heartbeat identity; keep unique per worker process |

## 8. Local development

```bash
python -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
cd backend
DATABASE_URL=sqlite:///./dev.db JWT_SECRET=dev-secret-dev-secret-dev-secret-1234 \
TOKEN_ENCRYPTION_KEY=<fernet-key> ../.venv/bin/uvicorn app.main:app --reload
```

Frontend: `cd frontend && npm ci && npm run dev` (Vite proxies `/api` to the API
in the compose setup; run behind nginx for the full stack).

## 9. Known deployment limitations

- Containers run as root (no `USER` directive).
- Single API replica; the rate limiter is per process.
- One worker process. Claims are serialized by conditional updates, so a second
  worker is safe but does not yet parallelise throughput.
- No TLS termination in the bundled compose file. Put a TLS proxy in front, or
  extend nginx with certificates, before exposing the host.
- No automated backups (see `DISASTER_RECOVERY.md`).
