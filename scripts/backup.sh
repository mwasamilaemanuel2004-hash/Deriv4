#!/usr/bin/env sh
# Dump the database next to the env file. TOKEN_ENCRYPTION_KEY must be backed up with it, otherwise
# every stored Deriv token in the dump is unreadable after a restore.
set -eu

cd "$(dirname "$0")/.."
: "${BACKUP_DIR:=backups}"
mkdir -p "$BACKUP_DIR"

set -a
. ./.env
set +a

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
FILE="$BACKUP_DIR/deriv4-$STAMP.sql.gz"

sudo -n docker compose exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip -9 >"$FILE"
printf 'wrote %s\n' "$FILE"
printf 'restore with: gunzip -c %s | sudo -n docker compose exec -T db psql -U %s %s\n' \
  "$FILE" "$POSTGRES_USER" "$POSTGRES_DB"
printf 'keep TOKEN_ENCRYPTION_KEY from .env with this dump; without it stored Deriv tokens cannot be decrypted.\n'
