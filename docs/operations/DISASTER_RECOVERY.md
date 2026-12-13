# Disaster Recovery

## Recovery objectives

These are targets for the current single-host deployment, not guarantees.

| Objective | Target |
| --- | --- |
| RPO (max data loss) | 24 hours with daily dumps; 5 minutes with WAL archiving |
| RTO (time to restore) | 1 hour on a prepared host |
| Restore verification | Every restore is checked against `/api/system/health` and a login |

## What must be backed up

1. PostgreSQL database (all tables, including `audit_events`).
2. `.env` (secrets) — stored in a secret manager, **never** with the database
   dump, because the encryption key decrypts the tokens in the dump.
3. `TOKEN_ENCRYPTION_ROTATION_KEYS` if a rotation is in progress.
4. The deployed commit SHA (`git rev-parse HEAD`).

Not backed up: container images (rebuildable), `node_modules`, `dist`.

## Daily logical backup

```bash
docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  --format=custom --no-owner > "deriv4-$(date -u +%Y%m%dT%H%MZ).dump"
```

Store off-host, encrypted, with a retention of at least 30 days.

## Restore

```bash
# 1. Stop the API so nothing writes during the restore
docker compose stop api

# 2. Recreate the database
docker compose exec -T db psql -U "$POSTGRES_USER" -d postgres -c \
  "DROP DATABASE IF EXISTS $POSTGRES_DB;"
docker compose exec -T db psql -U "$POSTGRES_USER" -d postgres -c \
  "CREATE DATABASE $POSTGRES_DB;"

# 3. Restore
docker compose exec -T db pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  --no-owner < deriv4-YYYYMMDDTHHMMZ.dump

# 4. Start the API (it runs migrations to head)
docker compose start api
```

## Verify a restore

```bash
curl -fsS http://127.0.0.1:8080/api/system/health | python -m json.tool
```

Check all of:

1. `schema_revision` equals the expected Alembic head (`0002` in Phase 1).
2. `components[].database.status` is `ok`.
3. A known user can log in.
4. `GET /api/trades` returns the expected history.
5. `GET /api/system/audit-events` (as `admin` or `risk_operator`) shows recent
   events, proving the audit table survived.

If the dump predates a migration, `alembic current` reports the older revision and
the API upgrades it on the next start. A dump that already contains the newer
tables but an older `alembic_version` will fail; restore the matching `alembic_version`
row or run `alembic stamp <revision>` deliberately.

## Credential and key incidents

If `TOKEN_ENCRYPTION_KEY` is suspected compromised:

1. Generate a new key; set it as `TOKEN_ENCRYPTION_KEY` and move the old key to
   `TOKEN_ENCRYPTION_ROTATION_KEYS`.
2. Restart the API. Existing tokens still decrypt.
3. Re-encrypt each account with `rotate_token` (Phase 2 will add a maintenance
   command; until then, ask each user to reconnect, which re-encrypts on
   `/api/account`).
4. Remove the old key from the environment.
5. Revoke the affected Deriv tokens in the Deriv account settings. Key rotation
   alone does not invalidate a token that has already leaked.

If `JWT_SECRET` leaks: rotate it and restart. Every session is invalidated
immediately, which is the desired outcome.

If the database is compromised: assume broker tokens are compromised. Rotate the
encryption key, force every user to reconnect, and revoke all Deriv tokens.

## Disaster scenarios

| Scenario | Action |
| --- | --- |
| Host loss | Provision a new host, restore `.env` from the secret manager, restore the dump, `docker compose up -d`, verify |
| Corrupt database | Restore the most recent dump; accept RPO data loss |
| Failed migration | `alembic downgrade` to the previous revision, or restore the pre-migration dump |
| Deriv outage | Market data fails; `/api/markets` and analysis return errors; no data is fabricated. Trading resumes when Deriv recovers |
| Disk full | Postgres stops accepting writes; free space, then restart `db` and `api` |
| Lost `.env` | Encrypted tokens are unrecoverable without `TOKEN_ENCRYPTION_KEY`; users must reconnect and a new key must be generated |

## Phase 2 improvements

- Automated nightly dumps with off-site replication.
- WAL archiving for a 5-minute RPO.
- Restore drills with a recorded result.
- Alerting on `/api/system/health` status transitions.
