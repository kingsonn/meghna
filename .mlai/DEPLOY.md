# Deploy

## One-command stack (local / any compose host)

```bash
cp .env.example .env        # optional — the stack runs with no .env
docker compose up --build   # http://localhost:3000
```

| Service | Dockerfile | Notes |
|---|---|---|
| `db` | `postgres:16.6-alpine` | `db_data` volume, not published, trust auth on the private network |
| `api` | `backend/Dockerfile` (root build context) | Python 3.12 venv, non-root uid 10001, applies `supabase/migrations/*.sql` on start |
| `web` | `Dockerfile` (node:22 build → nginx:1.27) | serves `dist/`, proxies `/api` incl. `/api/voice/ws` |

`nginx/default.conf.template` is rendered at container start by the nginx image's envsubst step with
`NGINX_ENVSUBST_FILTER=API_UPSTREAM`, so only that variable is replaced and nginx's own `$host`,
`$uri`, `$connection_upgrade` survive. Default `API_UPSTREAM=api:8000` (compose); on Fly it is
`meghna-api.internal:8000`. Everything else about the origin is fixed here: same-origin `/api`, no
CORS, 20 MB body limit for camera stills, one-hour read timeout for the voice socket.

## Fly.io (the public deploy path)

Two apps from the same images, configs at the repo root:

```bash
fly auth login
fly apps create meghna-api && fly apps create meghna-web
fly secrets set -a meghna-api DATABASE_URL='<Supabase DSN>'
fly deploy -c fly.api.toml --remote-only     # API first, private app + /api/health check
fly deploy -c fly.web.toml --remote-only     # https://meghna-web.fly.dev
```

`fly.api.toml`: `BACKOFFICE_WORKER=true`, checks on `/api/health`, no public service — reachable only
over Fly's 6PN. `fly.web.toml`: `force_https`, one machine always on, public port 80.

GitHub is authenticated in the workspace (`gh`), Fly and Vercel are not — a host token is the only
missing piece for a real deploy.

## Environment contract

`.env.example` is the full list with keyless defaults; compose passes every value as
`${VAR:-default}`, so no `.env` is required. `DATABASE_URL` overrides the bundled Postgres.
With no provider keys the router resolves to the offline mock and browser speech: `/api/tts`
answers 503, `/api/voice/ws` closes 1013, dashboard shows "Local mock (offline)".

## Pinning policy

Base images pinned by minor version. No secrets in build args or layers; keys are runtime env only.
The runtime image installs nothing from apt (Debian mirrors are blocked in this sandbox), so new
dependencies must come from a wheel or be copied from the builder stage.

## Release and rollback

`docker compose up -d --build` is the release; on Fly, `fly deploy -c <toml> --remote-only` per app.
Rollback: `git checkout <previous-commit>` and re-run the same command; the `db_data` volume (or the
Supabase database) is untouched, so no ledger or khata row is lost. `docker compose down -v` deletes
the books — never on a shop with data.

## Gotchas found the hard way

- `backend/app/schemas.py` needs `from __future__ import annotations`: class bodies reference models
  defined later, which Python 3.14 tolerates and 3.12 does not.
- The voice socket must `accept()` before `close(1013)`; closing first becomes a 403 handshake and
  the browser logs an error instead of falling back.
- `pipecat-ai[silero,sarvam]` — the `sarvam` extra ships `sarvamai`; without it the voice pipeline
  raises ImportError inside the websocket handler.
- Microphone and camera need HTTPS or `localhost`; plain `http://<lan-ip>:3000` gives typed turns only.
