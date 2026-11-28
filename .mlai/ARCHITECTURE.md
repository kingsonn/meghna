# Meghna — architecture (Phase 2 complete)

Voice-first kirana bookkeeping. Frontend React+TS+Vite at the repo root (`src/`), backend FastAPI in
`backend/app`, PostgreSQL via SQLAlchemy 2 + psycopg2. No Redis, no auth, one shop per deployment.

## Request path
`POST /api/sessions` → in-process `SessionStore` (TTL, `backend/app/orchestrator/session_manager.py`)
→ `POST /api/sessions/{id}/turn` → optional `SpeechProvider.transcribe` (returns `Transcript(text,
language)`) → `Orchestrator.handle_turn` → `ReasoningProvider.plan` returns a Pydantic
`Plan(tool, arguments, reply)` → args validated against the tool's Pydantic model in
`orchestrator/tools.py` → `ToolSpec.run` → `app/services/*` → SQLAlchemy.

Rules that must not be broken:
- The model never touches SQL or the DB. Only registered `ToolSpec`s can call services.
- Write tools (`record_sale`) return a spoken read-back and park validated args on the session;
  the write only happens on a later "yes" turn (`detect_confirmation`). Never write on a plan turn.
- Money is integer paise; totals computed in `services/sales.py`; prices always from the DB.
- `shop_id` comes from `DEMO_SHOP_SLUG`, never from the client.
- The model returns only `tool` / `arguments` / `reply`, constrained by `plan_response_schema`.

## Schema
`supabase/migrations/0001_init.sql` is the single source: `apply_schema()` in `app/db.py` strips
comment lines, splits on `;`, and executes it against local Postgres; the same file runs on Supabase.
`app/seed.py` is idempotent (`python -m app.seed`, `--reset` reloads).

## Providers
`providers/base.py` protocols: `ReasoningProvider` (mock, gemini, groq, cerebras via
`openai_compat.py`) and `SpeechProvider` (mock, groq_whisper, both in `providers/gemini.py`).
Registry in `providers/registry.py`; selection by env (`REASONING_PROVIDER`, `SPEECH_PROVIDER`).
Mock is the default and needs no keys; mock speech cannot decode audio, so the typed box is the
input path in mock mode. Mock replies are localised through `app/messages.py` like live ones.

- Gemini is called with `responseMimeType: application/json` + `responseSchema` built from the
  tools' Pydantic fields (`plan_response_schema`).
- Groq Whisper uses `verbose_json` with no language hint; `app/language.py` (`detect_language`,
  `from_whisper`) settles Hindi vs Marathi from script markers, and the route switches the session
  language when audio was spoken in another one. Typed text keeps the chosen language.
- All provider HTTP goes through `providers/http.py` `request_json`: retries timeouts, dropped
  connections, 429 and 5xx with exponential backoff, never retries 4xx, raises `ProviderError`,
  which the orchestrator speaks via `messages.provider_failed`.
- Default models: `GEMINI_TEXT_MODEL=gemini-3.5-flash-lite`, `GROQ_TEXT_MODEL=openai/gpt-oss-120b`
  (the old 2.0-flash / llama-3.3 defaults are refused upstream). Gemini returns 404 naming its
  replacement model, and the full `-flash` tiers 503 under load.

## Frontend
Single screen (`src/App.tsx`): `Header`, `VoiceStage` (hold-to-talk mic, typed fallback, aria-live
status), `LedgerPanel` (reads `/api/ledger`). Design tokens are all CSS variables at the top of
`src/styles.css` (Counter Console: dark #0E1410, amber #FFD166, radius 14). Fonts:
Space Grotesk + Inter + Noto Sans Devanagari (bundled via @fontsource-variable). UI copy in
`src/i18n.ts`, backend spoken copy in `backend/app/messages.py`. Prices and dates go through
`formatPaise` / `formatTime` in `src/api.ts`, which take the active language and use `Intl`
(`hi-IN` / `mr-IN` / `en-IN`), so Marathi shows Devanagari digits and dates.

## Running
`npm run dev` (Vite :3000, proxies /api to :8000) plus `npm run dev:api`, or both with
`npm run dev:all`. Tests: `cd backend && python -m pytest -q` against `meghna_test`.

## Tests
`tests/test_voice_session.py` (end-to-end API path), `tests/test_intent_eval.py` over
`tests/fixtures/transcripts.json` (18 Hindi/Marathi/English transcripts — add one before changing
keyword handling), `tests/test_language.py`, `tests/test_provider_resilience.py`.

## Known limits
Sessions are in-process (lost on restart; the client retries with a new session on 404).
"Today" is UTC. Single shop, no auth/RLS policies yet (Phase 4). Language detection is heuristic and
audio-only. Next phase: analytics tools and a read-only dashboard.
