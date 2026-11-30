# Deploy

## One-command stack (local / any compose host)

```bash
cp .env.example .env        # optional — the stack runs with no .env
docker compose up --build   # http://localhost:3000
```

| Service | Dockerfile | Notes |
|---|---|---|
| `db` | `postgres:16.6-alpine` | `db_data` volume, not published, trust auth on the private network |
| `api` | `backend/Dockerfile` (root build context) | Python 3.12 venv, non-root uid 10001, `apply_schema()` on startup applies `supabase/migrations/*.sql` |
| `web` | `Dockerfile` (node:22 build → nginx:1.27) | serves `dist/`, proxies `/api` incl. `/api/voice/ws` |

`nginx/default.conf.template` is rendered at container start by the nginx image's envsubst step with
`NGINX_ENVSUBST_FILTER=API_UPSTREAM`, so only that variable is replaced and nginx's own `$host`,
`$uri`, `$connection_upgrade` survive. Default `API_UPSTREAM=api:8000` (compose); on Fly it is
`meghna-api.internal:8000`. Everything else about the origin is fixed here: same-origin `/api`, no
CORS, 20 MB body limit for camera stills, one-hour read timeout for the voice socket.

## Fly.io, one app (`meghna`) — current path

`Dockerfile.fly` + `fly.toml` ship the whole app as one machine: a node stage builds `dist/`, the
Python stage builds the venv, and the runtime copies both. `app/main.py` mounts `./dist` at `/`
(SPA fallback to `index.html`) when it exists, so `/`, `/api` and `/api/voice/ws` share one origin
with no nginx. Image is 853 MB, runs as uid 10001, has a `/api/health` HEALTHCHECK.

```bash
fly deploy -c fly.toml --remote-only      # replaces the app's machine, curls /api/health
```

Secrets (never in `fly.toml`): `DATABASE_URL` — Supabase **pooler** DSN
`postgresql+psycopg2://postgres.<ref>:<pw>@aws-1-ap-northeast-1.pooler.supabase.com:5432/postgres?sslmode=require`
(the direct `db.<ref>.supabase.co` host is IPv6-only) — plus `GEMINI_API_KEY`, `GROQ_API_KEY`,
`CEREBRAS_API_KEY`, `SARVAM_API_KEY`. Set with `fly secrets import -a meghna < file`.

`fly.toml` env: `PORT=8000`, `BACKOFFICE_WORKER=true`, `REASONING_PROVIDER/SPEECH_PROVIDER/INFERENCE_PROVIDER=auto`,
`VOICE_PIPELINE=pipecat`, `MEMORY_BACKEND=supabase`, `SEED_DEMO=false`, region `bom`, `shared-cpu-1x` / 1 GB.

Org note: the account's org is `personal` ("Hanson Braganza"); app `meghna-api`/`meghna-web` were never
created. A token from `fly tokens create deploy -a meghna` is app-scoped: it can list, set secrets on
and deploy that app, and `fly apps create` returns `unauthorized`. Use an org token for new apps.

**`fly deploy` is refused inside the workspace shell** (release policy). Stage and verify here, then run
the deploy from a normal terminal or through the product's deploy approval.

## Fly.io, two app layout (`fly.api.toml` / `fly.web.toml`) — kept, not deployed

```bash
fly apps create meghna-api && fly apps create meghna-web
fly secrets set -a meghna-api DATABASE_URL='<Supabase pooler DSN>'
fly deploy -c fly.api.toml --remote-only     # API first, private app + /api/health check
fly deploy -c fly.web.toml --remote-only     # https://meghna-web.fly.dev
```

`fly.api.toml`: `BACKOFFICE_WORKER=true`, checks on `/api/health`, no public service — reachable only
over Fly's 6PN. `fly.web.toml`: `force_https`, one machine always on, public port 80.

## Environment contract

`.env.example` is the full list with keyless defaults; compose passes every value as
`${VAR:-default}`, so no `.env` is required. `DATABASE_URL` overrides the bundled Postgres.
With no provider keys the router resolves to the offline mock and browser speech: `/api/tts`
answers 503, `/api/voice/ws` closes 1013, dashboard shows "Local mock (offline)".

## Pinning policy

Base images pinned by minor version. No secrets in build args or layers; keys are runtime env only.
The runtime images install nothing from apt (Debian mirrors are blocked in this sandbox), so new
dependencies must come from a wheel or be copied from a builder stage.

## Release and rollback

Release: `docker compose up -d --build`; on Fly `fly deploy -c <toml> --remote-only` per app.
Rollback: `git checkout <previous-commit>` and re-run the same command; `fly releases`/`fly releases rollback`
restores the previous image, but the current token is deploy-scoped. The `db_data` volume (or the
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
- `app/config.py` resolves migrations as `<repo root>/supabase/migrations`, so images must copy that
  directory to `/supabase/migrations`.
