#!/bin/sh
# Starts the Meghna API. DATABASE_URL comes from docker compose (the bundled `db`, or a Supabase
# DSN set in .env). Demo seeding is opt-in: SEED_DEMO=true writes the 10-product demo shop once.
set -e

if [ "${SEED_DEMO:-false}" = "true" ]; then
    python3 -m app.seed || echo "meghna-api: demo seed skipped"
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*'
