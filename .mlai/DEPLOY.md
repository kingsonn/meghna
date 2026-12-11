# Deploy

Two paths, same images: docker compose for local/any compose host, Azure Container Apps for the
public deployment (live at https://meghna-web.calmbay-9cc88429.centralindia.azurecontainerapps.io,
resource group `meghna-rg`, centralindia, registry `meghnacr1.azurecr.io`). Fly and Vercel configs
were removed.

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

`nginx/default.conf.template` is rendered at container start with `NGINX_ENVSUBST_FILTER=API_UPSTREAM`,
so only that variable is replaced and nginx's own `$host`, `$uri`, `$connection_upgrade` survive.
Default `API_UPSTREAM=api:8000`. Same-origin `/api`, no CORS, 20 MB body limit for camera stills,
`proxy_read_timeout 3600s` for the voice socket (nginx-only; a bare uvicorn container relies on its
ping keepalive).

## Azure Container Apps (`infra/main.bicep`)

One resource group: ACR, a Container Apps environment, `meghna-api` (internal ingress, targetPort
8000, one warm replica so the back-office worker ticks) and `meghna-web` (public, nginx). Postgres is
Supabase, not a container. Provider keys and the pooler DSN are Container App secrets, never build args.

### Build and release

`ACR Tasks are refused on this subscription` (`TasksOperationsNotAllowed`) and the coding workspace
has no container runtime, so `az acr build` and a local `docker build` both fail there. The images
are built by `.github/workflows/build-push.yml` on every push to `main` (or `workflow_dispatch`): a
matrix of `backend/Dockerfile` and `Dockerfile`, pushed to
`meghnacr1.azurecr.io/{meghna-api,meghna-web}` tagged with the **short commit sha** plus `latest`,
with registry-cache buildx layers. The push credential is the registry admin user, stored as the
repo secrets `ACR_USERNAME` / `ACR_PASSWORD`.

Release is the image tag on the two apps:

```bash
SHA=$(git rev-parse --short=7 HEAD)
az containerapp update -n meghna-api -g meghna-rg --image meghnacr1.azurecr.io/meghna-api:$SHA
az containerapp update -n meghna-web -g meghna-rg --image meghnacr1.azurecr.io/meghna-web:$SHA
```

`containerapp update --image` keeps env, secrets, ingress, probes and registry credentials and
creates a new revision; the api applies pending migrations on startup, so a deployment is confirmed
only when the revision is `Healthy` and `GET /api/health` on the public host answers
`{"status":"ok", ...}`. Check `az containerapp revision list -n meghna-api -g meghna-rg`, and
`az containerapp logs show -n meghna-api -g meghna-rg --revision <rev> --tail 25` when it is not.

On a machine with Docker, the bicep path still works end to end: `docker build` both Dockerfiles,
push to `meghnacr1`, then `az deployment group create -g meghna-rg --template-file infra/main.bicep
--parameters <params.json>` (webImage / apiImage + secrets). `web` takes `API_UPSTREAM=<api fqdn>`
only; the browser never talks to the api app directly.

Three ingress rules that cost hours, all fixed in the committed template:
- The environment's internal ingress listens on **:80**, not the container's targetPort. `API_UPSTREAM`
  with `:8000` opens a socket that never answers, so `/api` hangs and nginx logs 499.
- It routes on `Host`, so nginx sends `Host $proxy_host` (the upstream name), not the browser's host;
  otherwise the api ingress answers 404.
- With `allowInsecure` unset the internal api ingress 301s HTTP→HTTPS to `<internal fqdn>`, which no
  browser can follow, so the api app is internal-only and sets `allowInsecure: true`.

### Rollback

The previous image is one tag: re-point both apps at it. `88e3b81` is the live release; `7bfacd6`
is the one before it. `containerapp update` keeps env and secrets, so this rolls back code only, in
about a minute, and the bad tag stays available for inspection:

```bash
az containerapp update -n meghna-api -g meghna-rg --image meghnacr1.azurecr.io/meghna-api:7bfacd6
az containerapp update -n meghna-web -g meghna-rg --image meghnacr1.azurecr.io/meghna-web:7bfacd6
```

A secret change alone rolls nothing: the new value reaches the app only when a new revision is
created (`--image` or `--revision-suffix`), so a database switch is `secret set database-url`
**plus** a revision — an empty project needs nothing else, `apply_schema()` builds the schema on
first boot, and a bad DSN only makes the new revision `Unhealthy` while traffic stays put.
Migrations are forward-only: a code rollback does not undo `apply_schema()`, so a schema change has
to be reverted in SQL by hand. `docker compose down -v` deletes the local books — never on a shop
with data.

## Environment contract

`.env.example` is the full list with keyless defaults; compose passes every value as
`${VAR:-default}`, so no `.env` is required. `DATABASE_URL` overrides the bundled Postgres; for
Supabase use the pooler DSN
(`postgresql+psycopg2://postgres.<ref>:<pw>@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=require`)
because the direct `db.<ref>.supabase.co` host is IPv6-only. The pooler host must carry the
**project's own region**: production is the Mumbai project `ytcbxvygbijmlamrcwjl`
(`aws-0-ap-south-1`); the old Tokyo pooler answers `(ENOTFOUND) tenant/user postgres.<ref> not
found` and the api exits at startup. With no provider keys the router resolves to the offline mock
and browser speech: `/api/tts` answers 503, `/api/voice/ws` closes 1013, dashboard shows "Local mock".

## Pinning policy

Base images pinned by minor version. No secrets in build args or layers; keys are runtime env only.
The runtime images install nothing from apt (Debian mirrors are blocked in this sandbox), so new
dependencies must come from a wheel or be copied from a builder stage.

## Gotchas found the hard way

- `backend/app/schemas.py` needs `from __future__ import annotations`: class bodies reference models
  defined later, which Python 3.14 tolerates and 3.12 does not.
- The voice socket must `accept()` before `close(1013)`; closing first becomes a 403 handshake and
  the browser logs an error instead of falling back.
- `pipecat-ai[silero,sarvam]` — the `sarvam` extra ships `sarvamai`; without it the voice pipeline
  raises ImportError inside the websocket handler.
- Microphone and camera need HTTPS or `localhost`; plain `http://<lan-ip>:3000` gives typed turns only.
- A web-only image deployed on its own crashes: nginx cannot resolve the `api` upstream.
- `POST /api/sessions` needs an `X-Device-Id` header (one shop per device, no login); without it the
  API answers 503 "Shop is not set up".
- `ACR Tasks requests for the registry meghnacr1 ... are not permitted` is the subscription, not a
  permission you can grant: use the GitHub Actions build above.
- Pushing to `github.com/kingsonn/meghna` needs a token with write scope: the default credential in
  the coding workspace is read-only and answers `403 Permission ... denied to kingsonn`.
- The coding workspace has no DNS (even `api.github.com` fails) and reaches the internet only through
  the HTTP proxy on 80/443, so Postgres on :5432 is unreachable from it — check SQL from Azure side.
