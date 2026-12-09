#!/bin/sh
# Starts the Meghna API. DATABASE_URL comes from docker compose (the bundled `db`, or a Supabase
# DSN set in .env). Demo seeding is opt-in: SEED_DEMO=true writes the 10-product demo shop once.
set -e

# Name the database before serving, so a container that cannot start still says what it tried.
database=$(python3 -c 'from app.config import get_settings; from app.dbcheck import target; print(target(get_settings().database_url))' 2>/dev/null || echo "unknown (DATABASE_URL malformed)")
echo "meghna-api: port ${PORT:-8000}, database ${database}"

if [ "${SEED_DEMO:-false}" = "true" ]; then
    python3 -m app.seed || echo "meghna-api: demo seed skipped"
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*'
