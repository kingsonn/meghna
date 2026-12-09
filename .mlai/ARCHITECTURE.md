# Meghna — architecture

Voice-first kirana back office. Frontend React+TS+Vite at the repo root (`src/`), backend FastAPI in
`backend/app`, PostgreSQL via SQLAlchemy 2 + psycopg2 (Supabase Mumbai `ap-south-1` in production).
Working memory is Postgres; Redis is unused. A shop belongs to an owner who signs in with a mobile
number and a 4-digit PIN.

## Identity and login
`0020_auth.sql` + `0021_auth_onboarding.sql` + `0022_entry.sql`, HTTP in `app/api/auth.py`.
- `owners` (phone is the username), `owner_credentials` (bcrypt PIN, separate table),
  `auth_sessions` (sha256 of a 180-day sliding token; raw token only in the httpOnly cookie
  `meghna_session`), `auth_attempts` (5 wrong PINs → 15 min, then 60; 20 per IP per 15 min),
  `onboarding_sessions` (15 min, no PIN).
- Sign-up is one transaction, `meghna_owner_register_new`: shop (or the phone's existing unowned
  prototype shop) + owner + PIN hash + device binding + session. Nothing is written earlier, so an
  abandoned sign-up leaves no empty shop.
- The door asks one question at a time: `POST /api/auth/phone` (`meghna_phone_lookup`) says whether
  the number already has a shop, so an existing owner gets the PIN pad and only a new number goes on
  to language, name and PIN setup. `meghna_device_login` signs in with the PIN alone when the device
  is already bound, so the number is never stored or resent by the app. Lookups are logged in
  `auth_phone_lookups` (RLS on, no policy) and capped at 30 per IP per 15 min.
- `meghna_device_status` → `needs_choice` (unknown phone), `needs_registration` (bound, no owner),
  `needs_login` (owner exists). A phone never gets a shop without signing up.
- Non-GET calls need `X-Device-Id` matching the session's device: the cookie proves the phone is
  signed in, the header proves it is the same phone's app.
- `current_shop()`: session cookie → `devices` binding → `DEMO_SHOP_SLUG` (curl, tests). `shop_id`
  never comes from the client.

## Request path
`POST /api/sessions` → in-process `SessionStore` (TTL, `orchestrator/session_manager.py`)
→ `POST /api/sessions/{id}/turn` → optional `SpeechProvider.transcribe`
→ `Orchestrator.handle_turn` → first-run setup gate → `ReasoningProvider.plan` returns a Pydantic
`Plan(tool, arguments, reply)` → args validated against the tool's Pydantic model in
`orchestrator/tools.py` → the engine → `ToolSpec.run` → `app/services/*` → SQLAlchemy.

Rules that must not be broken:
- The model never touches SQL. Only registered `ToolSpec`s call services.
- Write tools speak a read-back and park args on the session; the write happens only on a later
  "yes" turn (`detect_confirmation`). Never write on a plan turn.
- Money is integer paise; totals in `services/sales.py`; prices always from the DB.
- `shop_id` comes from the session or device binding, never from the client.
- The model returns only `tool` / `arguments` / `reply` (`plan_response_schema`).
- Spoken copy lives in `app/messages.py`, never a raw exception string.

## Three layers
`app/engine/` (`modes.py` tools per mode, `engine.py` begin/apply, `proposals.py` durable and
idempotent on shop+tool+arguments, `idempotency.py` `run_once` and `emit`); `app/backoffice/`
(worker claims unpublished `events` with `FOR UPDATE SKIP LOCKED`, checkpoints in `workflow_runs`;
inbox lists and answers, approving runs once); `app/services/` — the only code that touches tables.
A confirmed write emits an `events` row named after the tool; the worker routes on it.
`POST /api/backoffice/tick` runs one batch.

## Money: ledger and khata
- `services/ledger.py` is the only writer of `ledger_entries`: one balanced debit/credit pair per
  move (sale: till or `customer_khata` → `sales`; khata payment: till → `customer_khata`).
- `khata_entries` is the balance's source of truth; `customer_balances` sums it.
  `customers.credit_paise` is a mirror for old readers — never read it for a balance.
- `ledger_entries` is append-only; DELETE is allowed only while its shop is gone (0010).

## First-run setup
`shop_setup` (`0003_setup.sql`) tracks `pending → collecting → ready`. While not ready,
`Orchestrator._setup_turn` owns the turn: asks for products, reads back stock + prices, writes the
shelf only on "yes", then `setup_finish` marks the shop ready. `python3 -m app.seed --empty` makes
an unstocked shop; plain `python3 -m app.seed` loads the 10-product demo.

## Voice transport
One websocket, `/api/voice/ws` (`app/voice/pipeline.py`, `serializer.py`). Binary frames are 16 kHz
mono PCM16 both ways; control frames are JSON. Every control frame carries `{v, seq, ts, turn}`:
`seq` lets the browser drop an out-of-order frame after a reconnect, `turn` starts an answer and
tells the browser to flush the interrupted one. The server pings every 15 s, closes a socket silent
for 45 s; the client answers `pong` and reconnects with backoff (0.5 s → 8 s) on the same session id
(turn state is server-side). `Connections` caps a shop at three sockets. Uplink frames are 60 ms.

## Working memory
`app/memory.py` `WorkingMemory` in `agent_memory` (`0009`), keyed by shop, TTL
`MEMORY_TTL_MINUTES` (180). Keys must be shop-scoped. On a database error it falls back to an
in-process dict for 60 s. `MEMORY_BACKEND` selects supabase or process.

## Frontend
`src/App.tsx` is the gate plus one counter. `fetchAuthStatus()` decides: no session → `SignIn`
(`src/components/SignIn.tsx`). `SignIn` opens on the door — the whole page is one button, editorial
copy in the owner's language — and on that press goes straight to the PIN pad when
`device.known && has_owner`, else to a ten-digit number: a number that exists leads to its PIN, a
new one is read back digit by digit, then language, name, 4-digit PIN twice
(`startSignUp`/`saveSignUpDetails`/`finishSignUp`; nothing is written before the last step). Keypad
or typing, prompts spoken with `speechSynthesis`, the PIN never spoken or stored. Signed in →
`Counter`: the orb opens the rear camera (`lib/camera.ts`), MediaPipe runs on the preview
(`lib/vision.ts`), "Meghna" detected in `lib/ear.ts`, chimes `lib/beep.ts`, VAD `lib/capture.ts`.
Session id in `localStorage` (`meghna.session`), resumed via `GET /api/sessions/{id}` (404 → new).
The design system is one ink-and-paper token set at the top of `src/styles.css` (paper `#FBF8F2`,
ink `#14110E`, accent `#B4441F`, Newsreader display, Inter UI, pill radius).

## Running and tests
`npm run dev` (Vite :3000, proxies /api to :8000) plus `npm run dev:api`, or `npm run dev:all`.
Tests: `cd backend && python3 -m pytest -q` against `meghna_test`. `GET /api/health` names the
database host it reached. Suites: `test_voice_session`, `test_setup`, `test_setup_eval`,
`test_intent_eval` (add a transcript before changing keyword handling), `test_back_office`,
`test_stock_credit`, `test_invoices_dashboard`, `test_language`, `test_provider_resilience`,
`test_ledger_khata` (every money move posts a khata line and a balanced pair), `test_backoffice_flow`,
`test_auth_login`, `test_auth_onboarding`, `test_auth_entry`, `test_voice_protocol`.

## Schema
`supabase/migrations/`, applied in order by `apply_schema()` (`app/db.py`): `0001_init`,
`0002_back_office`, `0003_setup`, `0004_core_gaps`, `0005_sales`, `0006_purchase`, `0007_engine`,
`0008_sale_lines`, `0009_agent_engine`, `0010_ledger_cascade`, `0019_devices`, `0020_auth`,
`0021_auth_onboarding`, `0022_entry`. Rollbacks in `down/`. `app/seed.py` is idempotent (`--reset`
reloads).

## Known limits
Sessions are in-process (lost on restart). "Today" is UTC. One shop per owner. RLS is on everywhere
with no permissive policy; `auth.uid()` policies and Supabase Auth do not exist, so a second shop on
one database needs them. Language detection is heuristic and audio-only. Sales before `0009` have
no ledger rows. A number lookup tells a stranger whether a phone has a shop (rate-limited, no other
owner data), which is the cost of choosing PIN login over PIN setup.
