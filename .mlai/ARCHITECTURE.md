# Meghna — architecture

Voice-first kirana back office. Frontend React+TS+Vite at the repo root (`src/`), backend FastAPI in
`backend/app`, PostgreSQL via SQLAlchemy 2 + psycopg2, Redis for the agent's working memory.
No auth yet, one shop per deployment (`DEMO_SHOP_SLUG`).

## Request path
`POST /api/sessions` → in-process `SessionStore` (TTL, `orchestrator/session_manager.py`)
→ `POST /api/sessions/{id}/turn` → optional `SpeechProvider.transcribe` (`Transcript(text, language)`)
→ `Orchestrator.handle_turn` → first-run setup gate (below) → `ReasoningProvider.plan` returns a
Pydantic `Plan(tool, arguments, reply)` → args validated against the tool's Pydantic model in
`orchestrator/tools.py` → `ToolSpec.run` → `app/services/*` → SQLAlchemy.

Rules that must not be broken:
- The model never touches SQL or the DB. Only registered `ToolSpec`s can call services.
- Write tools return a spoken read-back and park validated args on the session; the write happens
  only on a later "yes" turn (`detect_confirmation`). Never write on a plan turn.
- Money is integer paise; totals in `services/sales.py`; prices always from the DB.
- `shop_id` comes from `DEMO_SHOP_SLUG`, never from the client.
- The model returns only `tool` / `arguments` / `reply` (`plan_response_schema`).
- Spoken copy lives in `app/messages.py`, never a raw exception string: bad tool arguments speak
  `messages.unclear_arguments` (pydantic's text is logged, not said).

## First-run setup
The shop starts empty. `shop_setup` (`supabase/migrations/0003_setup.sql`) tracks
`pending → collecting → ready`. While not ready, `Orchestrator._setup_turn` owns the turn: it asks
for the products, reads back stock + prices, writes the shelf only on "yes", then
`setup_finish` asks "shall I open the shop?" and marks the shop ready. Tools:
`setup_status`, `setup_add_stock`, `setup_finish` (`orchestrator/tools.py`), services in
`services/setup.py`, live-model script from `providers/prompt.py`. `python3 -m app.seed --empty`
creates an unstocked shop to exercise it; plain `python3 -m app.seed` loads the 10-product demo.

## Working memory
`app/memory.py` `WorkingMemory` is the agent's scratchpad keyed by shop (setup conversation, last
exchange) in Redis at `REDIS_URL` (default `redis://localhost:6379/0`), TTL
`MEMORY_TTL_MINUTES` (180), renewed on every `set`. If Redis is unreachable it falls back to an
in-process dict and logs a warning — durable truth still lives in Postgres only.

## Schema
`supabase/migrations/` is the single source, applied in order by `apply_schema()` in `app/db.py`
(also runnable on Supabase): `0001_init.sql` (shop, products, sales, purchases, ledger),
`0002_back_office.sql` (orders, audit, usage), `0003_setup.sql` (`shop_setup`, RLS on).
`app/seed.py` is idempotent (`--reset` reloads).

## Providers
`providers/base.py` protocols: `ReasoningProvider` (mock, gemini, groq, cerebras via
`openai_compat.py`) and `SpeechProvider` (mock, groq_whisper). Registry in `providers/registry.py`,
selected by env (`REASONING_PROVIDER`, `SPEECH_PROVIDER`, plus `routing/` model routing).
Mock needs no keys but cannot decode audio. Live Gemini calls use
`responseMimeType: application/json` + `responseSchema` from the tools' Pydantic fields.
Groq Whisper uses `verbose_json`; `app/language.py` settles Hindi vs Marathi from script markers.
All provider HTTP goes through `providers/http.py` `request_json` (retries timeouts, dropped
connections, 429/5xx with backoff; never 4xx), raising `ProviderError`, spoken via
`messages.provider_failed`.

## Frontend
One screen, one button (`src/App.tsx`): the orb opens the rear camera (`lib/camera.ts`), MediaPipe
detector + hand landmarks run on the preview (`lib/vision.ts`, assets in `public/mediapipe` and
`public/models`), "Meghna" is detected in `lib/ear.ts`, chimes in `lib/beep.ts`, VAD recording in
`lib/capture.ts`. A frame goes to `POST /api/sessions/{id}/invoice`, spoken turns to `/turn`.
The session id is kept in `localStorage` (`meghna.session`) and resumed through
`GET /api/sessions/{id}` (404 → new session). Tokens are CSS variables in `src/styles.css`;
UI copy in `src/i18n.ts`; prices/dates via `formatPaise` / `formatTime` in `src/api.ts` (Intl).

## Back office
Read endpoints: `/api/ledger`, `/api/products`, `/api/orders`, `/api/audit`, `/api/dashboard`,
`/api/routing`; services in `services/{catalog,orders,audit,analytics,insights,usage}.py`.

## Running
`npm run dev` (Vite :3000, proxies /api to :8000) plus `npm run dev:api`, or `npm run dev:all`.
Redis: `mlai-service start redis`. Tests: `cd backend && python3 -m pytest -q` against
`meghna_test` with Postgres and Redis running (the working-memory test asserts the Redis backend).

## Tests
`test_voice_session.py` (end-to-end API path), `test_setup.py` (first-run setup, spoken copy,
working memory), `test_setup_eval.py` over `fixtures/setup_transcripts.json`, `test_intent_eval.py`
over `fixtures/transcripts.json` (add a transcript before changing keyword handling),
`test_back_office.py`, `test_stock_credit.py`, `test_invoices_dashboard.py`, `test_language.py`,
`test_provider_resilience.py`.

## Known limits
Sessions are in-process (lost on restart; the client opens a new session on 404). "Today" is UTC.
Single shop, no auth or RLS policies on most tables yet (Phase 4). Language detection is heuristic
and audio-only.
