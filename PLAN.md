# Meghna — Voice-first Kirana Bookkeeping Assistant

## Goal and users

Meghna is a multilingual, voice-first bookkeeping assistant for kirana shop owners and counter
workers in India — including people with visual impairments and disabled workers who cannot rely on
precise screen navigation. They speak a sale, hear it read back, and confirm; the ledger writes
itself.

"Working" for this run means: a worker opens one screen on a phone, says (in a text fallback or by
voice) "do kilo cheeni bech di", hears the entry read back in Hindi, confirms with "haan", and the
sale is stored in PostgreSQL and visible in the ledger panel after a reload — with no API key
configured anywhere.

## Design brief (Counter Console)

- **Who:** a busy kirana counter worker, often glancing at the phone between customers, possibly
  low-vision, in a glare-filled shop.
- **One job per screen:** the single Voice Session screen — speak, hear the read-back, confirm, see
  it land in the ledger. There is one screen.
- **Mood:** steady, loud, trustworthy.
- **Direction:** a high-contrast dark control surface with one oversized mic action, plain status
  signals, and a quiet ledger strip. Amber accent on near-black green; no gradients, no cards grid.
- **Memorable thing:** the mic button physically opens a waveform ring while held, and every state
  change is announced both in speech and in a persistent status line ("Suniye — verifying" →
  "Bol ke suna rahe hain" → "Saved").

## Scope

In scope (this run): repository structure, `.env.example`, Supabase-compatible SQL schema for shops,
products, sales and customers, one working turn-based voice-session path, a read-only `shop_info`
tool, one write tool (`record_sale`) with spoken read-back + confirmation, one mobile-first screen,
project-level mock mode with zero keys, provider abstraction, session manager, synthetic seed data,
tests, README.

Out of scope for now: the bookkeeping dashboard (extension point only), camera/invoice vision,
credit and stock mutation tools, authentication, continuous real-time streaming, Redis.

## Architecture

| Layer | Choice | Why |
|---|---|---|
| Frontend | React 19 + TypeScript + Vite | required stack; single screen, no router needed |
| Backend | Python 3.14 + FastAPI + Pydantic v2 | required stack; typed contracts end to end |
| DB access | SQLAlchemy 2.0 + psycopg3 | required stack; deterministic, parameterised queries |
| Database | PostgreSQL (Supabase in prod) | required stack; same SQL file drives both |
| Speech | `SpeechProvider` protocol: `mock`, `groq_whisper` | replaceable, keys server-side only |
| Reasoning | `ReasoningProvider` protocol: `mock`, `gemini`, `groq`, `cerebras` | thin abstraction, one provider active |
| Inference | `InferenceProvider` protocol: `mock`, `gemini` (vision), extension point | camera phase later |

**Components and flow.**
Browser (`SpeechSynthesis` for TTS, `MediaRecorder` for mic) → `POST /api/sessions/{id}/turn`
→ session manager (in-process, TTL) → `Orchestrator.handle_turn`
→ `SpeechProvider.transcribe` (audio) → `ReasoningProvider.plan` returns a Pydantic `Plan`
(`tool`, `args`, `reply`) → orchestrator validates `args` against the tool's Pydantic model
→ if the tool needs confirmation, the service resolves the real product and returns a spoken
read-back, and the intent is parked as `pending` → the worker says "haan" → the *same* validated
args are executed by the business service → SQLAlchemy write → `TurnResponse`.

**The model never touches SQL.** It only returns a tool name plus arguments; arguments are
validated against a closed Pydantic schema, and only registered handlers in
`backend/app/services/*` can read or write. Unregistered tools and invalid args are rejected
before any service is called.

**Auth boundary.** No user accounts exist in this phase. Every request is scoped to the single
demo shop resolved from `DEMO_SHOP_SLUG`; `shop_id` is never accepted from the client. Provider
keys stay in the backend process only — the frontend receives provider *names* via `/api/meta`.
Phase 2 adds Supabase Auth (`auth.uid() = shops.owner_id`) before any multi-shop use.

**Layer ownership of rules.** Prices, totals and stock are computed in Python services (integer
paise, never floats). The client formats only. Confirmation is enforced server-side: a sale row
cannot be created by a `plan` turn, only by a `confirm` turn over parked args.

**Data model** (see `supabase/migrations/0001_init.sql`):

- `shops(id, slug unique, name, owner_name, address, currency, created_at)`
- `products(id, shop_id → shops, name, name_hi, name_mr, unit, price_paise, stock_qty)`
- `customers(id, shop_id → shops, name, phone, credit_paise)`
- `sales(id, shop_id, product_id, customer_id null, quantity, unit_price_paise, total_paise,
  payment_mode, transcript, created_at)`

**Key routes.** `GET /api/meta`, `POST /api/sessions`, `POST /api/sessions/{id}/turn`,
`GET /api/ledger`, `GET /api/health`.

**Hosting.** Vite dev/preview on 3000 with `/api` proxied to FastAPI on 8000 (the preview runs both).
Supabase Postgres for production via `DATABASE_URL`; `supabase/migrations` is the single schema
source, applied locally by `python -m app.seed`.

**Extension points.** `orchestrator/tools.py` (add a `ToolSpec`), `providers/` (add a class +
register it), `services/` (one module per domain), `supabase/migrations` (next migration),
`frontend/src/components` (camera capture slot already reserved in the status panel).

## Risks and assumptions

- Supabase project credentials are not available in this environment, so the app runs against the
  local PostgreSQL 18 with a Supabase-compatible schema and `DATABASE_URL` swap. Verified locally;
  not verified against a live Supabase project.
- No AI keys are assumed: the default is mock mode, which is deterministic. Cloud providers are
  wired but only exercised if keys are present (they cost money per call).
- Voice input relies on browser `MediaRecorder`; with `speech_provider=mock` audio cannot be
  transcribed, so the typed fallback is the primary accessible path (and is required for
  screen-reader and low-vision users regardless).
- The session store is in-process, so it resets on restart and does not span multiple workers;
  documented as the Phase 3 upgrade (durable session table).

## Phase 1: Foundation slice

Goal: one real voice turn writes a real row to PostgreSQL and reads it back.

- [x] `supabase/migrations/0001_init.sql` + SQLAlchemy models for shops, products, sales, customers
- [x] Idempotent seed script with synthetic kirana demo data (shop, products, customers, a few sales)
- [x] `ReasoningProvider` / `SpeechProvider` protocols with `mock` implementations, plus `gemini`,
      `groq`, `cerebras` adapters behind the same interface
- [x] Central `Orchestrator` + typed tool registry + in-process session manager
- [x] Tools: `get_shop_info` (read-only, sample) and `record_sale` (write, spoken read-back then
      confirmation)
- [x] FastAPI routes: `/api/meta`, `/api/sessions`, `/api/sessions/{id}/turn`, `/api/ledger`
- [x] One mobile-first screen: oversized hold-to-talk mic, live status, transcript, spoken TTS,
      typed fallback, ledger panel with today's total
- [x] pytest suite against a real PostgreSQL database covering the confirm-then-persist path
- [x] `.env.example` and README with local run instructions

Acceptance: with no keys set, open the app, type "do kilo cheeni bech di", submit, see and hear the
read-back, confirm with "haan", and the sale appears in the ledger with the correct total after a
reload — the row is in PostgreSQL.

## Phase 2: Real providers and speech

Goal: the same screen works with a real model and real audio.

- [x] Gemini reasoning provider with structured JSON output (response schema), key-gated
- [x] Groq Whisper transcription for recorded audio, plus spoken language detection
- [x] Hindi/Marathi/English prompts and reply localisation from the model
- [x] Retry, timeout and provider-error handling surfaced as spoken errors
- [x] Transcript test fixtures (a small eval set) for the intent parser

Acceptance: with `GEMINI_API_KEY` and `GROQ_API_KEY` set, speaking a sale on a phone records the
correct product and quantity in the database.

Verified: a Marathi clip (`दोन किलो साखर विकली`) posted to a session opened in English was detected
as Marathi, planned as `record_sale` by Gemini, read back in Marathi, and saved as ₹88 of Sugar
after "हो". The structured plan came back under `responseSchema`, and Whisper overrode a wrong
language hint on both a Hindi and a Marathi clip.

## Phase 3: Stock, prices and credit

Goal: the shop's everyday questions answer from the ledger.

- [x] Tools: `check_stock`, `update_stock`, `lookup_price`, `record_credit_payment`,
      `customer_outstanding`
- [x] Service logic for stock movement and credit balances, all confirmed before writing
- [x] Durable session table replacing the in-process store
- [x] Tests for each tool's validation and edge cases (negative quantity, unknown product, over-credit)

Acceptance: "kitna cheeni bacha hai" answers with the stock from SQL and a purchase raises it.

Delivered: `stock_movements` is an append-only ledger behind every change to `products.stock_qty`
(sale, purchase, count correction), `credit_payments` records each payment and `customers.credit_paise`
is the running balance — a sale on credit adds to it, a payment reduces it, and a payment larger than
the balance is refused with nothing written. Conversation state, including the pending "yes", lives in
`voice_sessions`, so a read-back survives a restart. All three writes are read back and only applied
after a spoken confirmation. The ledger's credit figure now refreshes after a saved turn.

## Phase 4: Camera, invoices and dashboard

Goal: the counter sees paper and answers questions.

- [x] Camera capture slot in the client, images sent to `InferenceProvider` (Gemini vision)
- [x] Supplier invoice → structured line items → confirmed purchase entry
- [x] Read-only bookkeeping dashboard route (day/week totals, top products, credit summary)
- [ ] RLS policies and Supabase Auth before any multi-shop use — RLS is enabled on every table
      (deny-by-default, the backend uses a privileged connection); `auth.uid()` policies and
      Supabase Auth are **not** built and are still required before a second shop exists

Acceptance: photograph an invoice, hear the lines read back, confirm, and the stock and ledger
update; the dashboard shows the day's totals.

Delivered: `POST /api/sessions/{id}/invoice` (multipart `image` + `language`, 8 MB cap) sends the
photo to `InferenceProvider.read_invoice`; the draft's lines are resolved against the product table,
the total is read back in the session language and parked like any other write — the purchase, its
`purchase_items`, the stock movements and the stock rise only on a later "yes". One unmatched line
refuses the whole invoice rather than guessing. `GET /api/dashboard?range=day|week` returns the
period total and count, top products, low stock and outstanding credit for the shop; the screen
shows it under the ledger with day/week buttons. Two decisions: `record_purchase` is hidden from the
planner (nested line schemas do not flatten into Gemini's response schema, and the invoice route
parks the intent itself), and the mock reader parses a JSON invoice payload instead of pretending to
see photos — with no Gemini key it says so out loud.

Decisions: "week" means today plus the six preceding days, not a calendar week. RLS is
enable-only because the browser never reaches Postgres; there is no policy to leak.

## Phase 5: Realtime voice on Pipecat

Goal: one socket carries the microphone up and the answer down, at conversational latency.

- [x] `backend/app/voice/pipeline.py` — Pipecat pipeline: raw PCM in → Sarvam STT → the same
      `Orchestrator.handle_turn` → Sarvam TTS → raw PCM out; hot lines from `reply_templates` skip TTS
- [x] `backend/app/voice/serializer.py` — PCM16 binary frames, JSON control frames (transcript,
      reply text, first-audio latency), plus `ControlChannel` that writes JSON straight to the
      socket because the TTS downstream holds and drops frames it cannot speak
- [x] `WS /api/voice/ws?session_id=` and `POST /api/meta` reporting the pipeline
- [x] `supabase/migrations/0017_reply_template_audio.sql` and the TTS fill for 24 fixed lines
- [x] `src/lib/live.ts` — browser client: 16 kHz PCM capture, queued PCM playback, barge-in hush,
      transcript/reply/latency callbacks, and a clean refusal path
- [x] `src/App.tsx` — takes the socket when it opens and keeps the Web Speech + HTTP turn as the
      fallback; `vite.config.ts` proxies the upgrade (`ws: true`)

Acceptance: with a Sarvam key, tap once and speak; the transcript appears on screen, the reply is
heard before a synthesized file could have arrived, and the latency line shows first audio. With no
key the app still answers over HTTP.

Verified: a typed turn over the socket returns `transcript`, `reply` and `latency` frames and audio
(first audio 744 ms). Not verified: speech-in through a real phone mic on this headless machine.

## Phase 6: Back office on LangGraph

Goal: a worker restart resumes a half-finished workflow instead of abandoning it.

- [x] `backend/app/backoffice/graph.py` — `StateGraph(begin → work → record)` per event, compiled
      with a `PostgresSaver`; `thread_id = workflow:<run id>`, resume by invoking with no input
- [x] `supabase/migrations/0018_langgraph_checkpoints.sql` — the four checkpoint tables, RLS
      deny-by-default, `workflow_runs.thread_id`
- [x] `worker.handle_event` drives the graph; `workflow_runs` stays the operator's view
- [x] Regression test `test_a_run_keeps_a_checkpoint_and_its_thread_does_not_redo_the_work`

Acceptance: a tick writes checkpoints for the run's thread, and driving the same thread again does
not call the workflow body a second time.

Decisions: the inbox remains the pause point (a workflow parks a proposal and completes); the graph
adds durable per-node recovery, not a new approval path.
