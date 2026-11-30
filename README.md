# Meghna — voice-first kirana bookkeeping

A small, modular starter for Meghna, a multilingual voice assistant for kirana shop owners and
counter workers. It is built for people who cannot rely on precise screen navigation: one oversized
mic action, plain spoken status, a typed path for screen-reader users, and large high-contrast
targets.

Phases 1–4 are in place: say or type a sale, stock query, price question or credit payment → hear it
read back → say yes → it is written to PostgreSQL and shown in the ledger. Photograph a supplier
invoice and its lines are read back the same way, and a dashboard answers "how was today" from SQL.

## What works today

- One turn-based voice session: `POST /api/sessions` then `POST /api/sessions/{id}/turn`
- Typed tools: `get_shop_info`, `record_sale`, `check_stock`, `update_stock`, `lookup_price`,
  `record_credit_payment`, `customer_outstanding` (read) and the writes behind a spoken confirmation
- Supplier invoices: `POST /api/sessions/{id}/invoice` reads a photo into line items and parks a
  purchase that is written only after "yes"
- A dashboard: `GET /api/dashboard?range=day|week` — period totals, top products, low stock, credit
- A mock reasoning provider that works with **no API keys** (deterministic keyword parser)
- Live providers behind the same interface: Gemini, Groq, Cerebras (reasoning); Groq Whisper (speech);
  Gemini vision (invoices)
- One mobile-first screen in Hindi, Marathi and English, with spoken replies (browser speech synthesis)
- A live ledger panel and dashboard fed by the API, not by client state
- Synthetic demo data for one shop (10 products, 3 customers, past sales and one past purchase)
- Backend tests against a real PostgreSQL database

## Architecture

```
browser (React + Vite)
  │  typed text or MediaRecorder audio  →  /api/sessions/{id}/turn
  ▼
FastAPI route ──► SessionStore (in-process, TTL)      app/orchestrator/session_manager.py
  ▼
Orchestrator.handle_turn                              app/orchestrator/orchestrator.py
  ├── pending?  yes / no / re-read                    (confirmation is enforced here)
  ├── SpeechProvider.transcribe(audio)                app/providers/gemini.py (Groq Whisper)
  ├── ReasoningProvider.plan(...) → Plan(tool,args)   app/providers/{mock,gemini,openai_compat}
  ├── validate args against the tool's Pydantic model app/orchestrator/tools.py
  └── tool.run(ctx, args)                             app/services/{sales,inventory,customers,analytics,shops}
        └── SQLAlchemy → PostgreSQL                   supabase/migrations/0001_init.sql
```

The model never sees a database handle and cannot run SQL. It returns a tool name plus arguments;
arguments are validated against a closed Pydantic model, and only registered handlers in
`backend/app/services` can read or write. A write tool first returns a spoken read-back and parks
the validated call on the session; only a "yes" turn executes it.

Money is integer paise everywhere. Totals are computed in `services/sales.py`, prices come from the
database, and the client only formats.

## Run it with Docker (whole app, one command)

Requirements: Docker with the compose plugin. Nothing else — no Python, Node or Postgres, and no
API keys.

```bash
git clone https://github.com/kingsonn/meghna.git && cd meghna
cp .env.example .env          # optional; the stack also runs without it
docker compose up --build     # first build ~5 min, then http://localhost:3000
```

That starts three containers:

| Service | Image | What it does |
|---|---|---|
| `web` | nginx + the built Vite app | serves the app on port `WEB_PORT` (3000) and proxies `/api`, including the voice websocket |
| `api` | Python 3.12 / uvicorn | FastAPI, applies `supabase/migrations/*.sql` on start, runs the back-office worker |
| `db` | Postgres 16 | the shop's database, in the `db_data` volume; not reachable from outside the compose network |

With no keys in `.env` the app still opens and works: the reasoning provider falls back to the
deterministic mock parser, so typed turns, the setup flow, the ledger, the dashboard and the
back-office notices all run. Add `GEMINI_API_KEY` / `GROQ_API_KEY` / `SARVAM_API_KEY` to `.env` and
run `docker compose up -d api` to get live planning, the Sarvam ear and the female voice.

Every setting the API reads is listed in `.env.example` with its default. To use Supabase instead of
the bundled database, set `DATABASE_URL` to your Supabase DSN and `docker compose up -d api`.

Useful commands:

```bash
docker compose logs -f api            # what the agent is doing
docker compose up -d --build api      # rebuild one service after a code change
docker compose down                   # stop; the db_data volume (the books) is kept
docker compose down -v                # stop and DELETE the database volume
```

Rollback: `docker compose down`, `git checkout <previous-commit>`, `docker compose up --build`. The
database volume is untouched, so no sale or khata entry is lost.

To publish it for real users, two Fly configs are ready at the repo root — `fly.api.toml` (private
app, only reachable by the web app) and `fly.web.toml` (public, TLS and the domain). The browser
only ever talks to the `web` origin, so no CORS or absolute backend URL changes.

```bash
fly auth login                                  # the one step only you can do
fly apps create meghna-api && fly apps create meghna-web
fly secrets set -a meghna-api DATABASE_URL='<your Supabase DSN>'
fly secrets set -a meghna-api GEMINI_API_KEY=... SARVAM_API_KEY=...   # optional
fly deploy -c fly.api.toml --remote-only        # the API first: the web app needs it
fly deploy -c fly.web.toml --remote-only        # https://meghna-web.fly.dev
```

`fly.api.toml` runs the API with the back-office worker on and a `/api/health` check;
`fly.web.toml` sets `API_UPSTREAM=meghna-api.internal:8000`, which is the only value the web image
needs to point at a different API. Any other Docker host works the same way: build both images from
the repo root and set `API_UPSTREAM` to wherever the API is reachable.

Two things the browser insists on and compose cannot fix by itself: the microphone (and the camera)
only work on `https://` or `localhost`. Serving the stack over plain `http://<lan-ip>:3000` gives a
working screen and typed turns but no mic; Fly terminates HTTPS for you.

## Run it locally

Requirements: Python 3.12+, Node 20+, PostgreSQL 14+.

```bash
# 1. dependencies
cd backend && pip install -r requirements.txt && cd ..
npm install

# 2. database (local PostgreSQL)
createdb meghna            # or use a Supabase connection string in .env
cd backend && python -m app.seed && cd ..      # applies the schema + demo data (safe to re-run)

# 3. run both servers
npm run dev:api &          # FastAPI on :8000
npm run dev                # Vite on :3000
# or run both in one terminal: npm run dev:all
```

Open http://localhost:3000. Type `do kilo cheeni bech di`, press Send, hear and read the read-back,
then type `haan`. The entry appears in the ledger and survives a reload.

Configuration is read from `backend/.env` (see `.env.example` at the repo root for the full list).

### Mock mode (default, no keys)

`REASONING_PROVIDER=mock` uses a deterministic parser in `backend/app/providers/mock.py`: it
recognises sale phrases (`becha`, `bech diya`, `sold`), quantities (digits, Hindi/Marathi number
words), payment mode (`udhaar`/`credit`, `upi`) and shop questions (`hisaab`, `dukaan`, `aaj`).
`SPEECH_PROVIDER=mock` cannot decode audio, so the typed box is the input path in mock mode — it is
also the accessible path for screen-reader and low-vision users.

### Live mode

```bash
# backend/.env
REASONING_PROVIDER=gemini        # or groq / cerebras
SPEECH_PROVIDER=groq_whisper
GEMINI_API_KEY=...               # store in the Vault, not in git
GROQ_API_KEY=...
```

Keys are read in the backend process only; `/api/meta` reports provider *names*, never keys.

What live mode adds:

- **Structured plans.** Gemini is called with `responseMimeType: application/json` and a
  `responseSchema` built from the registered tools (`plan_response_schema` in
  `app/providers/gemini.py`) — it can only return `tool`, `arguments` and `reply`, and the
  arguments surface is exactly the union of the tools' Pydantic fields.
- **Spoken language detection.** Whisper is asked for `verbose_json` and no language hint, so it
  reports what it heard. `app/language.py` then checks the transcript's script and function words,
  because Whisper confuses Hindi and Marathi. The session switches to the detected language, so a
  worker who speaks Marathi to a phone left in English is answered in Marathi.
- **Localised prompts.** Each language gets its own guidance (Devanagari for Hindi/Marathi, plain
  Indian English) and three worked examples in `app/providers/prompt.py`.
- **Retries and spoken failures.** `app/providers/http.py` retries timeouts, dropped connections,
  429 and 5xx with exponential backoff (`PROVIDER_MAX_ATTEMPTS`,
  `PROVIDER_RETRY_BACKOFF_SECONDS`), never retries a 4xx, and raises `ProviderError`, which the
  orchestrator speaks in the worker's language instead of showing it.

Model names move: Gemini refuses retired models with a 404 that names the replacement, and the busy
`-flash` tiers answer 503 under load. `GEMINI_TEXT_MODEL` and `GROQ_TEXT_MODEL` in `.env` are the
override; the defaults in `app/config.py` are the ones verified to work.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | readiness + database ping |
| GET | `/api/meta` | mode, provider names, languages, shop, shop stats |
| POST | `/api/sessions?language=hi` | start a session (scoped to `DEMO_SHOP_SLUG`) |
| POST | `/api/sessions/{id}/turn` | multipart: `text` and/or `audio`, `language` |
| GET | `/api/ledger?limit=8` | today's summary + recent sales |
| GET | `/api/dashboard?range=day\|week` | period totals, top products, low stock, credit |
| POST | `/api/sessions/{id}/invoice` | multipart: `image` (≤8 MB), `language` → read-back |
| GET | `/api/products` | read-only product list |

`TurnResponse.status` is one of `answer`, `needs_confirmation`, `saved`, `cancelled`, `error`.
Errors carry a spoken `reply` plus a machine `error_code` (`product_not_found`, `insufficient_stock`,
`invalid_arguments`, `provider_error`, …).

## Data model

`shops`, `products`, `customers`, `sales`, `purchases` + `purchase_items`, `stock_movements`,
`credit_payments`, `voice_sessions` — see `supabase/migrations/0001_init.sql`. It is the single schema
source: `python -m app.seed` applies the same file locally, and it runs unchanged on Supabase.

`products.stock_qty` is a cache kept in step with the append-only `stock_movements` ledger (sale,
purchase, count correction), and `customers.credit_paise` is the running balance behind
`credit_payments`. Money is integer paise. Row level security is enabled on every table with no
permissive policy, because the browser never talks to Supabase directly — the backend connects with a
privileged key. `auth.uid() = shops.owner_id` policies and Supabase Auth are still required before a
second shop exists.

## Tests

```bash
cd backend
createdb meghna_test      # once
python -m pytest -q
```

They exercise the real app against the real database: read-only tools, confirmation-before-write,
cancellation, stock deduction, unknown-product rejection, prices coming from the database,
multilingual turns, empty input (400) and unknown sessions (404).

- `tests/test_intent_eval.py` runs the transcript eval set in `tests/fixtures/transcripts.json`
  (18 transcripts across Hindi, Marathi and English) through the intent parser and asserts the plan
  each one must produce. Add a transcript there before changing keyword handling.
- `tests/test_language.py` covers spoken-language detection, including Whisper's Hindi/Marathi swap.
- `tests/test_provider_resilience.py` covers retry, no-retry-on-4xx, missing keys and the spoken
  `provider_error` reply.
- `tests/test_stock_credit.py` covers the stock, price and credit tools: negative and zero
  quantities, unknown products, over-credit payments, and the confirm-then-write gate.
- `tests/test_invoices_dashboard.py` covers invoice parsing into line items, one unknown line
  refusing the whole purchase, nothing written before "yes", and the day/week dashboard figures.
  `conftest.py` pins `INFERENCE_PROVIDER=mock` so the suite never calls a vision model.

## Extension points

- **Another tool** — add a `ToolSpec` in `backend/app/orchestrator/tools.py` with a Pydantic args
  model and a service call. Nothing else changes; the model only ever names a registered tool.
- **Another provider** — implement `ReasoningProvider.plan` or `SpeechProvider.transcribe`
  (`backend/app/providers/base.py`) and register it in `providers/registry.py`. Sarvam AI and
  Bhashini fit the speech/translation slots the same way.
- **Camera / invoices** — add an `InferenceProvider` (image → structured line items) beside the
  other protocols, a `POST /api/sessions/{id}/photo` route that returns a confirmation proposal,
  and a capture button in `src/components/VoiceStage.tsx`. Recording goes through the same
  confirmation gate.
- **Bookkeeping dashboard** — `/api/ledger` already returns the aggregates; add
  `GET /api/analytics` + a route in `src/` (e.g. `/dashboard`) rather than a second app.
- **Continuous conversation** — the orchestrator takes one transcript per call; a streaming
  WebSocket route can feed the same `handle_turn` as segments arrive.

## Known limits (Phase 2)

- Sessions live in process memory: a restart drops them (the client transparently starts a new one).
  Phase 3 moves them to a table.
- "Today" is computed in UTC on the server.
- Audio transcription is only available with `SPEECH_PROVIDER=groq_whisper`; mock mode has no ASR.
- Single shop, no authentication yet; every request is bound to `DEMO_SHOP_SLUG`.
- Spoken-language detection applies to audio turns. Typed text stays in the language the worker
  picked on screen, because that is what the labels around it say.
- Whisper still mishears short Marathi as Hindi now and then; the transcript's script corrects the
  reply language, not every word of the transcript.
- Gemini's full `-flash` tiers answer 503 under load (seen during Phase 2 verification). The default
  is the lite flash model; raise `GEMINI_TEXT_MODEL` when the busier tiers are available.

## Layout

```
backend/app/{api,orchestrator,providers,services}   FastAPI app, tools, providers, domain services
backend/tests                                      pytest suite (real PostgreSQL)
supabase/migrations                                schema, shared with Supabase
src/                                               React screen (Counter Console design)
scripts/dev.mjs                                    runs backend + web together
PLAN.md                                            architecture, phases, decisions
```
