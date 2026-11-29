# Meghna — architecture

Voice-first kirana back office. Frontend React+TS+Vite at the repo root (`src/`), backend FastAPI in
`backend/app`, PostgreSQL via SQLAlchemy 2 + psycopg2 (Supabase in production). Working memory is
also Postgres now; Redis is no longer used. No auth yet, one shop per deployment (`DEMO_SHOP_SLUG`).

## Request path
`POST /api/sessions` → in-process `SessionStore` (TTL, `orchestrator/session_manager.py`)
→ `POST /api/sessions/{id}/turn` → optional `SpeechProvider.transcribe` (`Transcript(text, language)`)
→ `Orchestrator.handle_turn` → first-run setup gate (below) → `ReasoningProvider.plan` returns a
Pydantic `Plan(tool, arguments, reply)` → args validated against the tool's Pydantic model in
`orchestrator/tools.py` → the engine (below) → `ToolSpec.run` → `app/services/*` → SQLAlchemy.

Rules that must not be broken:
- The model never touches SQL or the DB. Only registered `ToolSpec`s can call services.
- Write tools return a spoken read-back and park validated args on the session; the write happens
  only on a later "yes" turn (`detect_confirmation`). Never write on a plan turn.
- Money is integer paise; totals in `services/sales.py`; prices always from the DB.
- `shop_id` comes from `DEMO_SHOP_SLUG`, never from the client.
- The model returns only `tool` / `arguments` / `reply` (`plan_response_schema`).
- Spoken copy lives in `app/messages.py`, never a raw exception string: bad tool arguments speak
  `messages.unclear_arguments` (pydantic's text is logged, not said).

## Three layers
- `app/engine/` — the conductor's engine: `modes.py` (which tools a mode offers), `engine.py`
  (`begin` parks a proposal, `apply` runs it), `proposals.py` (durable proposals in Postgres,
  idempotent on shop+tool+arguments), `idempotency.py` (`run_once` write-once guard keyed by
  proposal id, and `emit`, the outbox).
- `app/backoffice/` — the worker (`worker.tick` claims unpublished `events` with
  `FOR UPDATE SKIP LOCKED`, runs the matching workflow, checkpoints every step in `workflow_runs`)
  and the inbox (`list_inbox`, `answer`; approving runs once and closes the run).
- `app/services/` — the only code that touches tables.

A confirmed tool write emits an `events` row with `event_type` = tool name; the worker routes on
that name (`record_sale`/`update_stock` → `stock_watch`, etc.). `POST /api/backoffice/tick` runs one
batch; `GET /api/backoffice/inbox` lists what waits; `POST /api/backoffice/inbox/{id}` answers it.

## Money: ledger and khata
- `services/ledger.py` is the only writer of `ledger_entries`: one balanced debit/credit pair per
  business move (sale: till or `customer_khata` → `sales`; khata payment: till → `customer_khata`).
- `khata_entries` is the customer balance's source of truth; `customer_balances` (SQL view) sums it.
  `customers.credit_paise` is kept as a mirror for old readers only — never read it for a balance.
- `ledger_entries` is append-only (UPDATE raises). DELETE is allowed only while its shop is already
  gone, so a shop delete still works (migration 0010).
- `seed.py` writes an opening khata charge for demo credit so seeded balances match the view.

## First-run setup
The shop starts empty. `shop_setup` (`supabase/migrations/0003_setup.sql`) tracks
`pending → collecting → ready`. While not ready, `Orchestrator._setup_turn` owns the turn: it asks
for the products, reads back stock + prices, writes the shelf only on "yes", then
`setup_finish` asks "shall I open the shop?" and marks the shop ready. Tools:
`setup_status`, `setup_add_stock`, `setup_finish` (`orchestrator/tools.py`), services in
`services/setup.py`, live-model script from `providers/prompt.py`. `python3 -m app.seed --empty`
creates an unstocked shop to exercise it; plain `python3 -m app.seed` loads the 10-product demo.

## Working memory
`app/memory.py` `WorkingMemory` is the agent's scratchpad (setup draft, last exchange) in the
`agent_memory` table (`0009`), keyed by shop, TTL `MEMORY_TTL_MINUTES` (180), renewed on every
`set`. The key carries the shop id and the row has an FK to `shops`, so every key must be
shop-scoped. On a database error it falls back to an in-process dict for 60 seconds and logs a
warning — durable truth still lives in the business tables. `MEMORY_BACKEND` selects supabase (the
default) or process memory.

## Schema
`supabase/migrations/` is the single source, applied in order by `apply_schema()` in `app/db.py`
(also runnable on Supabase): `0001_init`, `0002_back_office`, `0003_setup` (shop_setup, RLS),
`0004_core_gaps` (inventory truth, aliases, khata, payments, ledger), `0005_sales` (sales header +
items, `sales` → `sales_legacy`), `0006_purchase` (PO, deliveries), `0007_engine` (proposals,
idempotency, events, confirm functions, RLS), `0008_sale_lines` (view), `0009_agent_engine`
(agent_memory, workflow_runs, backoffice_inbox view, RLS), `0010_ledger_cascade`. Rollbacks in
`down/`. `app/seed.py` is idempotent (`--reset` reloads) and clears purchase history before
products (those FKs are RESTRICT).

## Providers
`providers/base.py` protocols: `ReasoningProvider` (mock, gemini, groq, cerebras via
`openai_compat.py`) and `SpeechProvider` (mock, groq_whisper, sarvam). Registry in
`providers/registry.py`, selected by env (`REASONING_PROVIDER`, `SPEECH_PROVIDER`, plus `routing/`
model routing). Mock needs no keys but cannot decode audio and fills no customer name on a sale.
Live Gemini calls use `responseMimeType: application/json` + `responseSchema` from the tools'
Pydantic fields. Groq Whisper uses `verbose_json`; `app/language.py` settles Hindi vs Marathi from
script markers. All provider HTTP goes through `providers/http.py` `request_json` (retries
timeouts, dropped connections, 429/5xx with backoff; never 4xx), raising `ProviderError`, spoken
via `messages.provider_failed`.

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
`/api/routing`; services in `services/{catalog,orders,audit,analytics,insights,usage,ledger,
supplier_orders}.py`. `/api/ledger` reads sales, not `ledger_entries`.

## Running
`npm run dev` (Vite :3000, proxies /api to :8000) plus `npm run dev:api`, or `npm run dev:all`.
Postgres: `mlai-service start postgres`. Tests: `cd backend && python3 -m pytest -q` against
`meghna_test` with Postgres running.

## Tests
`test_voice_session.py` (end-to-end API path), `test_setup.py` (first-run setup, spoken copy,
working memory), `test_setup_eval.py` over `fixtures/setup_transcripts.json`, `test_intent_eval.py`
over `fixtures/transcripts.json` (add a transcript before changing keyword handling),
`test_back_office.py`, `test_stock_credit.py`, `test_invoices_dashboard.py`, `test_language.py`,
`test_provider_resilience.py`, `test_ledger_khata.py` (every sale and khata payment posts a khata
line and a balanced pair; the append-only guard), `test_backoffice_flow.py` (low stock → event →
tick → inbox → approval → one purchase order).

## Known limits
Sessions are in-process (lost on restart; the client opens a new session on 404). "Today" is UTC.
Single shop, no auth or RLS policies on most tables yet (Phase 4). Language detection is heuristic
and audio-only. Sales recorded before `0009` have no ledger rows (the journal is forward-only).
