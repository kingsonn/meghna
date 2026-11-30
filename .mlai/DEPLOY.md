# Deploy

Docker compose is the only deployment path in the repo. Fly and Vercel configs were removed; Azure
will host the same images (compose / container app with the three services below).

## One-command stack (local / any compose host)

```bash
cp .env.example .env        # optional — the stack runs with no .env
docker compose up --build   # http://localhost:3000
```

| Service | Dockerfile | Notes |
|---|---|---|
| `db` | `postgres:16.6-alpine` | `db_data` volume, not published, trust auth on the private network |
| `api` | `backend/Dockerfile` (root build context) | Python 3.12 venv, non-root uid 10001; `app/main.py` calls `apply_schema()` on startup, which applies `supabase/migrations/*.sql` |
| `web` | `Dockerfile` (node:22 build → nginx:1.27) | serves `dist/`, proxies `/api` incl. `/api/voice/ws` |

`nginx/default.conf.template` is rendered at container start by the nginx image's envsubst step with
`NGINX_ENVSUBST_FILTER=API_UPSTREAM`, so only that variable is replaced and nginx's own `$host`,
`$uri`, `$connection_upgrade` survive. Default `API_UPSTREAM=api:8000`. Everything else about the
origin is fixed there: same-origin `/api`, no CORS, 20 MB body limit for camera stills, `proxy_read_timeout 3600s`
for the voice socket — that timeout exists only when nginx is in front (compose); a plain uvicorn
container has no app-level socket timeout and relies on uvicorn's ping keepalive.

## Hosting the same images elsewhere

Both images build from the repo root and the browser only talks to the `web` origin, so a host needs:
`web` with `API_UPSTREAM=<api host:port>`, `api` with the env from `.env.example` (`DATABASE_URL`,
provider keys, `BACKOFFICE_WORKER=true` if the worker should tick), and TLS in front of `web` —
microphone and camera need `https://` or `localhost`.

## Environment contract

`.env.example` is the full list with keyless defaults; compose passes every value as
`${VAR:-default}`, so no `.env` is required. `DATABASE_URL` overrides the bundled Postgres; for
Supabase use the pooler DSN
(`postgresql+psycopg2://postgres.<ref>:<pw>@aws-1-ap-northeast-1.pooler.supabase.com:5432/postgres?sslmode=require`)
because the direct `db.<ref>.supabase.co` host is IPv6-only.
With no provider keys the router resolves to the offline mock and browser speech: `/api/tts`
answers 503, `/api/voice/ws` closes 1013, dashboard shows "Local mock (offline)".

## Pinning policy

Base images pinned by minor version. No secrets in build args or layers; keys are runtime env only.
The runtime images install nothing from apt (Debian mirrors are blocked in this sandbox), so new
dependencies must come from a wheel or be copied from a builder stage.

## Release and rollback

Release: `docker compose up -d --build`. Rollback: `git checkout <previous-commit>` and re-run it.
The `db_data` volume (or the Supabase database) is untouched, so no ledger or khata row is lost.
`docker compose down -v` deletes the books — never on a shop with data.

## Gotchas found the hard way

- `backend/app/schemas.py` needs `from __future__ import annotations`: class bodies reference models
  defined later, which Python 3.14 tolerates and 3.12 does not.
- The voice socket must `accept()` before `close(1013)`; closing first becomes a 403 handshake and
  the browser logs an error instead of falling back.
- `pipecat-ai[silero,sarvam]` — the `sarvam` extra ships `sarvamai`; without it the voice pipeline
  raises ImportError inside the websocket handler.
- Microphone and camera need HTTPS or `localhost`; plain `http://<lan-ip>:3000` gives typed turns only.
- A web-only image deployed on its own crashes: nginx cannot resolve the `api` upstream.
