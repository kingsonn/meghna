# Meghna

**A voice-first back office for a kirana shop — hands-free, in Hindi, Marathi or English.**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](backend/requirements.txt)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](backend/app/main.py)
[![React 19](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)](package.json)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)](supabase/migrations)
[![Azure GPT‑6 Luna](https://img.shields.io/badge/Azure-GPT--6%20Luna-0078D4)](backend/app/routing/catalog.py)
[![Docker Compose](https://img.shields.io/badge/Docker%20Compose-ready-2496ED?logo=docker&logoColor=white)](docker-compose.yml)

Meghna is a spoken shop counter. The owner says *“do Maggi aur ek Parle-G, cash”*, Meghna reads the bill back and waits for a spoken **haan**, then writes the sale, the stock movement, a balanced ledger pair, an audit row and an outbox event in one transaction — and carries on alone afterwards: reads a supplier’s bill from a photo, emails an order, parks the reply in an inbox and speaks it when the counter is quiet.

There is no form to fill, no menu to learn and nothing to read on screen. The interface is one orange orb that listens, thinks and speaks, and the same system serves a sighted owner and a blind counter worker identically.

![Meghna process flow: one sale, end to end](docs/images/process-flow.png)

Six moments, two acts, one rule: above the write line there is only a parked proposal, below it one transaction — [how a sale moves](#how-a-sale-moves-through-the-system), and [the architecture behind it](#architecture).

---

## Contents

- [Why this exists](#why-this-exists)
- [What makes it different](#what-makes-it-different)
- [Tech stack](#tech-stack)
- [Architecture](#architecture)
- [The ten skills](#the-ten-skills)
- [How a sale moves through the system](#how-a-sale-moves-through-the-system)
- [One turn, end to end](#one-turn-end-to-end)
- [The executor: what Python refuses to let happen](#the-executor-what-python-refuses-to-let-happen)
- [Money, khata and the ledger](#money-khata-and-the-ledger)
- [Vision: the camera as a second input](#vision-the-camera-as-a-second-input)
- [Memory and recall](#memory-and-recall)
- [The back office](#the-back-office)
- [Routing, effort and latency](#routing-effort-and-latency)
- [Identity and tenancy](#identity-and-tenancy)
- [Quickstart](#quickstart)
- [Configuration](#configuration)
- [API surface](#api-surface)
- [Data model](#data-model)
- [Testing](#testing)
- [Deployment](#deployment)
- [Rollback](#rollback)
- [Known limits](#known-limits)
- [Repository layout](#repository-layout)

---

## Why this exists

A kirana shop runs on a notebook, a calculator and memory. Every billing product on the market assumes a screen, a keyboard and a literate operator — which excludes the people who actually stand behind the counter, including blind and low-vision workers who can run a shop perfectly well by voice and touch.

Four rules shaped the product, and the code enforces all four:

1. **Audio only.** Every turn is speech in, speech out. Nothing on screen is required to finish a sale.
2. **The model never calculates and never touches SQL.** It chooses *which* tool to call and what to say. Python validates the arguments, does the paise arithmetic and writes the rows. Prices always come from the database.
3. **Nothing moves money without a spoken yes.** Every write parks as a proposal with a 120-second window and commits only on a confirmation turn.
4. **Nothing waits on the background.** Paperwork leaves through an outbox and is retried until it lands, so a dropped socket or a slow supplier never holds up the next customer.

## What makes it different

**Skills, not modes.** The old agent switched between modes (setup / catalog / sale) and could only see one mode’s tools. A shopkeeper does not speak in modes — *“udhaar likho aur aata bhi mangwa do”* is one breath with two jobs in it. The agent now holds a book of **ten skills owning 65 of the 67 registered tools**, and the selector loads the one to three skills a turn actually needs. Trigger words and the skill that just ran decide it deterministically; only a genuine tie costs a model call. The registry refuses to start if two skills claim the same tool.

**The model proposes, the executor disposes.** A plan is a queue of at most three steps, each with a tool name, arguments and the sentence to say. Every argument is validated against that tool’s Pydantic model before anything runs, a bad call returns once as a repair observation instead of an apology to the owner, and a turn is capped at four model calls and eight tool runs so a runaway plan stops itself. The model has no SQL handle at all — the only path to a row is a registered `ToolSpec`.

**A spoken yes is a database row.** A write does not happen on the turn that asked for it. It parks as a `proposals` row holding the validated arguments, gets read back in the owner’s language, and commits on a later confirmation — once, under an idempotency key on shop + tool + arguments. A repeated *“haan”*, a retried HTTP request or a refreshed socket cannot bill twice. A yes that also names a rate re-prices the bill *before* the parked payment runs.

**Money is integer paise and nothing else.** Totals, change, khata balances and supplier dues are computed in `app/services/*` from database prices. The model is never asked for a number it could get wrong, and MRP is guarded so a spoken discount cannot invent a price above the pack. A bill total is the sum of its rows, not a figure the model carried in its head.

**Paperwork happens off the counter.** A confirmed order emits an event in the same transaction that wrote it; an outbox worker claims it with `FOR UPDATE SKIP LOCKED`, checkpoints each step in `workflow_runs`, emails the supplier, and parks anything needing a decision in an inbox the owner answers by voice — *“haan”* — at their convenience.

**Built blind-first, not screen-first.** Every flow can be finished by voice alone; the orb is the only control and the screen is optional. Wake is a tap or the name, not a phrase to memorise, and after a reload the first touch unlocks the audio graph instead of leaving a dead listen.

**Measured, not promised.** Turn latency p50 **2.0 s** (p90 3.9 s, p99 6.4 s) on the live planner with **86% of prompt tokens served from cache**; **1.24 s** from speech end to first sound; **37/50** open-shop conversations and **19/20** closed-shop setup conversations passing against the live model. Every number is in `reports/` with the run that produced it.

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Client | React 19, TypeScript, Vite, MediaPipe | One orb, wake word, camera stills; no router or state library needed |
| Voice | Pipecat pipeline, local VAD, Sarvam Saaras (STT) and Bulbul (TTS) | Streaming Indian-language speech in and out, barge-in safe |
| Agent | Skill book + selector + planner, one plan of ≤ 3 steps | Only the relevant tools reach the model; fewer tokens, fewer wrong tools |
| Brain | Azure **GPT‑6 Luna**, Cerebras `gpt-oss-120b` as failover | Strong planner, a second provider when Azure is busy, both metered |
| Executor | Plain Python: Pydantic, proposals, idempotency | Deterministic, testable, and the only path to a write |
| Back office | Postgres outbox + `SKIP LOCKED` worker, SMTP mailer | Survives restarts, no broker to run, retries until it lands |
| Data | PostgreSQL 16 (Supabase Mumbai in production), SQLAlchemy 2 + psycopg2 | One source of truth, append-only ledger, RLS by default |
| Speech fallback | Browser Web Speech + HTTP turns | A phone with a bad socket still works |

## Architecture

Three layers, one database, and a strict rule about which layer may decide what. The full reasoning, the options that lost and the consequences are in
[`docs/adr/0001-three-layer-voice-first-architecture.md`](docs/adr/0001-three-layer-voice-first-architecture.md).

![Meghna system architecture](docs/images/architecture.png)

The diagrams in `docs/images/` are hand-written SVG (`process-flow.svg`, `architecture.svg`) rasterised to PNG, so they can be edited as text and diffed like code — see [ADR 0002](docs/adr/0002-diagrams-as-svg.md).

### Containers

| Container | What runs in it | It may | It may not |
|---|---|---|---|
| **Client** (`src/`) | React 19 PWA: orb, wake word, MediaPipe, camera, live socket | speak, listen, take a still | hold a total, see another shop |
| **Voice gateway** (`backend/app/voice/`) | Pipecat over one WebSocket: VAD → Saaras STT → turn → Bulbul TTS | end a turn on silence, cache hot lines | decide intent |
| **Turn engine** (`backend/app/orchestrator/`, `agent/`) | FastAPI, session store, selector, planner, executor | plan, validate, park, repair once | write a row on a plan turn |
| **Services** (`backend/app/services/`) | sales, ledger, khata, stock, catalogue, vision, mailer | compute money, write rows | call the model |
| **Back office** (`backend/app/backoffice/`) | outbox worker, workflows, inbox | claim events, retry, park a decision | block a turn |
| **Postgres** (`supabase/migrations/`) | 34 migrations, RLS on every table | be the one source of truth | accept an update to `ledger_entries` |

### The trust boundary

The model sees text: the static system prompt, the selected skills’ tool schemas, shop facts and the conversation. It returns data: `tool`, `arguments`, `reply`, `reading`. It never sees a connection string, another shop’s rows, or the code that turns its plan into SQL — and its output is a JSON object that must validate before anything moves.

That boundary is also what makes the cost work: the static block is written first and byte-stable, so Azure’s prompt cache serves ~86% of prompt tokens, and per-turn facts follow it. A prompt change that reorders the block would silently undo that.

### When a dependency lets us down

| Dependency slow or down | What happens | Where |
|---|---|---|
| Azure planner | Cerebras `gpt-oss-120b` answers the same plan in the same turn; the router cools Azure down and a refused payload shape is remembered per model | `routing/router.py`, `providers/openai_compat.py` |
| The socket | turns still run over HTTP and the browser speaks the reply, on a slower path the app admits to | `src/lib/live.ts`, `voice/pipeline.py` |
| The model’s answer | Pydantic refuses the call, the failure goes back once as an observation, then the owner is asked — never guessed | `agent/executor.py` |
| SMTP or the supplier | the event stays unpublished and is retried; a failed email cannot roll back a sale | `backoffice/worker.py` |
| Postgres | no turn writes outside a transaction, so a drop is a rollback, not a half sale | `services/*` |

### The three layers

**Layer 1 — the agent.** A turn arrives as text (typed, spoken, or read from a photo). The selector picks skills from trigger words, the previous skill (stickiness) and bare continuations like *“haan”*; the planner — Luna, with Cerebras behind it — receives only the selected skills’ tools and returns a plan: a short list of steps, each `tool` + `arguments` + `reply`. Nothing here can write.

**Layer 2 — the executor.** `app/agent/executor.py` runs the queue one step at a time: validate, preflight, repair, park or run. Write steps park a `PendingIntent`; read steps run and their facts become the next step’s context. Money, stock and choice resolution live in `app/services/*` in plain Python.

**Layer 3 — the back office.** The same transaction that commits a write emits an event. The worker claims unpublished events, runs the supplier-channel workflow with a checkpoint per step, and either finishes, retries, or parks a proposal in the inbox for the owner’s spoken approval.

**The database** is the only thing any layer trusts. The model has no handle to it; `app/services/*` is the only code that touches tables; `ledger_entries` is append-only; balances are derived from the khata sum, never stored twice.

## The ten skills

Each skill owns a disjoint set of registered tools, a one-line description that is always in the prompt, and a body that only loads when the skill is selected. The registry refuses to start if two skills claim the same tool, which is what keeps “who is allowed to do this” answerable.

| Skill | Tools | What it is for | Example |
|---|---|---|---|
| `sale` | 9 | Cart, total, payment, bill edits | “do Maggi aur ek Parle-G, cash” |
| `khata` | 5 | Customers, credit, repayments | “Ramesh ke khate mein 500 likh do” |
| `catalogue` | 8 | Products, prices, aliases, photo intake | “Parle-G ka price 12 kar do” |
| `stock` | 6 | Shelf counts, deliveries, adjustments | “kitna stock bacha hai?” |
| `order` | 8 | Purchase orders to suppliers, customer orders | “Ramesh ko do box Maggi mangwa do” |
| `supplier` | 9 | Supplier bills, cards, replies | “Sharma ji ka bill padho” + photo |
| `inbox` | 4 | What is waiting on the owner | “kya pending hai?” |
| `memory` | 3 | Remember and recall shop facts | “yaad rakho Sharma ji Tuesday aate hain” |
| `setup` | 5 | First-run shelf, in its own gated mode | first launch |
| `general` | 8 | Facts, day brief, control | “aaj ka hisaab sunao” |

Ten skills own 65 of the 67 registered tools; the other two (`record_purchase`, `add_catalog_batch`) are hidden helpers the setup and catalogue skills reach for internally, never the planner directly.

Setup is the only mode left in `app/engine/modes.py`: it gates the first-run conversation so the shelf is built before anything else. Every other turn is decided by intent.

## How a sale moves through the system

The diagram at the top of this page is the whole product in six moments. Read it as two acts separated by the write line.

**Act 1 — before the yes, nothing exists.**

1. **One breath.** 16 kHz PCM over a single socket; local VAD ends the turn; Sarvam Saaras streams the transcript in the owner’s own words, Hindi and English in one sentence. No wake phrase has to be learned.
2. **One plan.** Only the relevant skills’ tools reach the model, so one call returns one answer — steps of `tool` + `arguments` + `reply` — and two jobs in one breath (*“udhaar likho aur aata bhi mangwa do”*) stay one turn.
3. **Read back, parked.** Every argument is checked against that tool’s Pydantic model, the sentence is spoken from copy in `app/messages.py` in the owner’s language, and the validated call is parked as a single `proposals` row with a two-minute life.

**The write line.** Above it: proposals. Below it: rows that matter — and only after a spoken yes.

**Act 2 — at the yes, everything or nothing.**

4. **“haan”.** Or a correction: *“nahi”* drops the proposal, a question is answered from the parked row, and a yes that names a rate re-prices the bill before the parked payment runs.
5. **One transaction.** The sale, its items, the payment, the stock movement, a balanced ledger pair, an audit row and an outbox event commit together or not at all. The idempotency key means a repeated yes finds the first answer instead of billing twice.
6. **Carry on.** The worker claims the event, emails the supplier, checkpoints each step and parks decisions in an inbox. The owner has already turned to the next customer.

The two things that make this hold under real conditions: a proposal is durable state, not a variable in a process (a dropped socket does not lose the pending sale), and the commit is a database transaction, not a sequence of requests (a failed email cannot roll back a sale, and a half-written bill cannot exist).

## One turn, end to end

The same six moments at file level, for reading the code rather than the product:

```
POST /api/sessions/{id}/turn
  api/routes.py          session, language, optional camera still
  voice/pipeline.py      STT when the turn arrived as audio
  orchestrator.py        parked proposal?  yes / no / re-read  → done, no planning
                         selector  (agent/selector.py)  → 1–3 skills
                         planner   (providers/*)        → 1 model call, typed plan
                         executor  (agent/executor.py)  validate → preflight → park | run
  services/*             the only writers: sale, ledger, khata, stock, mailer
  backoffice/worker.py   later, on its own clock: events → supplier email → inbox
```

A clarification is state, not a new plan: *“Parle-G ₹10 wala ya ₹20 ka family pack?”* is remembered in `session.pending_clarification`, and the next breath fills the slot or picks a candidate by name or place (*“doosra wala”*).

## The executor: what Python refuses to let happen

The executor is the part that makes a language model safe to put behind a counter. Its rules, in `app/agent/executor.py` and `app/orchestrator/`:

- **No unregistered tool.** A plan naming a tool that is not a `ToolSpec` is refused before it runs.
- **No unvalidated arguments.** A tool is a Pydantic model; the model’s plan is checked against it, and a failure returns to the planner once with the reason instead of reaching the owner as a stack trace.
- **No write on a plan turn.** A write step can only preflight and park; only a later confirmation turn runs it.
- **No invented entities.** A name that matches no row is not “created”; it becomes a question.
- **No model arithmetic.** Every total and balance is computed in `app/services/*` from rows; the model’s sentence is copy, never the source of a number.
- **No double billing.** `idempotency_keys` on shop + tool + arguments, and a proposal is consumed once.
- **No silent expiry.** A proposal older than 120 seconds is refused and said out loud.
- **No runaway loops.** Four model calls and eight tool runs per turn.
- **No exception in the speaker.** Spoken copy lives in `app/messages.py`; Pydantic’s text goes to the log.

The tests encode those contracts: the plan/confirm split, the repair path, parked proposals, the tool registry, and a schema test that fails if a new table is added without RLS.

## Money, khata and the ledger

- Every amount is integer **paise** end to end; formatting to ₹ happens once, at the edge.
- `app/services/ledger.py` is the only writer of `ledger_entries`: one balanced debit/credit pair per move (sale: till or customer khata → sales; khata payment: till → customer khata).
- `khata_entries` is the balance’s source of truth; `customer_balances` sums it. `customers.credit_paise` is a mirror for old readers and is never read for a balance.
- `ledger_entries` is append-only; a mistake is corrected with a reversing entry, never an edit.
- Today’s cash / UPI / credit split is computed with the khata share subtracted, so a part-cash bill does not speak its khata part twice.
- One sale is one transaction — bill, ledger pair, audit row, outbox event — and if any part fails, none of it exists.

## Vision: the camera as a second input

`app/services/vision.py` turns a still into validated structure — a shelf scan (`CatalogScan`), a cash read (`CashScan`), a supplier card, or a bill. The picture never reaches a tool on its own.

- **One model.** The scan uses `AZURE_TEXT_DEPLOYMENT` (Luna) with `AZURE_VISION_ENDPOINT` only as a fallback host, so camera tokens share the day budget and a stale `.env` cannot pin the camera to an old model.
- **Bounded time.** One attempt per model inside a 20-second vision budget, each attempt timed `min(15 s, budget left)`; another model only if at least 4 seconds remain.
- **Shelf pricing during setup.** Meghna names up to four products that need prices, skipping products with a printed price. Answer in the order spoken. For tea, soap and milk, say “twenty and thirty and forty rupees” or give one price and wait for the remaining names. Use “और” in Hindi or “आणि” in Marathi. A quantity or pack question is answered separately. Listen to the full read-back before confirming. See the [release checks](reports/shelf-pricing-qa.md).
- **The draft pattern.** A scan fills a draft; the owner hears the rows and the same spoken *“haan”* gate commits them. A blurry photo earns *“dobara dikhao”*, not a made-up row.
- **The phone side matters too.** `src/lib/camera.ts` waits up to 8 seconds for a first frame, retries once, and speaks *“camera off”* when a phone cannot open the lens, instead of going quiet.
- **A camera turn is never spoken.** The owner asked for the lens, so the phone takes the still at once and the tool’s own read-back is the only line heard.

## Memory and recall

Working memory is Postgres, not a prompt. `agent_notes` stores what the owner asked Meghna to remember (a delivery day, a credit habit, a supplier’s number) and recall runs two ways: a keyword search over `tsvector`, which indexes exactly the words the shop said, and an optional embedding for meaning — *“where does the flour come from”* reaching a note that says *“aata Sharma ji se aata hai”*.

Embeddings are providers behind one interface (`EMBEDDING_PROVIDER`): an Azure embedding deployment, a local multilingual-e5-small over onnxruntime, or a deterministic stand-in for tests. None is required: without one, every note is still stored and still found by its words.

## The back office

Deliberately small: the supplier channel and nothing else, because that is the paperwork that actually arrives by itself.

- **Outbox.** The commit writes an `events` row. The worker claims unpublished rows with `FOR UPDATE SKIP LOCKED`, so two replicas never process the same one.
- **Checkpoints.** Each step records in `workflow_runs` (`running` / `waiting` / `done` / `failed`), so a crash resumes instead of repeating an email.
- **Supplier channel.** A message from a supplier — text, voice note or bill photo — is read into structured rows; a confirmed order leaves as email through `app/services/mailer.py`; with no SMTP configured it is logged, never dropped. A failed send is retried until it leaves, then left alone.
- **Inbox.** Anything that needs a human decision waits as a proposal and is answered by voice or from `GET /api/backoffice/inbox`.

`POST /api/backoffice/tick` runs one batch, so this is testable without a scheduler.

## Routing, effort and latency

`app/routing/catalog.py` describes every provider; `router.py` picks one per task, honours a per-provider budget, cools down a provider after errors, fails over to Cerebras, and logs the outcome in `model_usage`. `GET /api/routing` shows what answered and why, and never lets a provider disappear silently — a spent budget is visible, not a mystery.

Effort is per task, not per model: `quick` (short turns) runs at effort `none`, `plan` at `low`, `vision` at `none`. The static prompt is the cacheable prefix and comes first byte for byte; per-turn facts follow it.

Measured on the voice path (audit in `reports/voice-latency-audit.md`): **1.24–1.26 s from speech end to the first sound**, ~3.1–3.5 s to finish a normal reply. The remaining cost is largely database round trips, which is why the pool is sized for the pooler (4 + 2) and the hot lines never wait for TTS.

The planner itself, after the prompt and reasoning work in `reports/latency-and-model-eval-2026-12-12.md`: **p50 2.0 s, p90 3.9 s, p99 6.4 s** per turn (from 3.6 / 8.1 / 20.9 s), with **85.7%** of prompt tokens served from Azure’s cache.

## Identity and tenancy

- **One shop per owner, many owners per deployment.** Sign-up is one transaction (`meghna_owner_register_new`): shop, owner, bcrypt PIN hash, device binding and session commit together — an abandoned sign-up leaves no empty shop.
- **Phone + 4-digit PIN.** The door asks one question at a time: `POST /api/auth/phone` says whether the number already has a shop, so an existing owner goes straight to the PIN pad. 5 wrong PINs → 15 minutes, then 60; 20 attempts per IP per 15 minutes.
- **Sessions are device-bound.** A 180-day sliding token lives in an httpOnly cookie; its sha256 is the only copy in `auth_sessions`. Non-GET calls carry `X-Device-Id`, which must match the session’s device.
- **`shop_id` never comes from the client.** It comes from the session cookie → device binding, with `DEMO_SHOP_SLUG` for local curl and tests.

## Quickstart

```bash
docker compose up --build      # → http://localhost:3000
```

Brings up Postgres (migrations applied on API start), the FastAPI service and nginx serving the built SPA. It runs with **no API keys**: the router falls back to the offline mock planner and the browser’s own speech voices, so the orb still answers.

Local development instead:

```bash
npm install
npm run dev:all                # vite on :3000 + uvicorn on :8000 (reads backend/.env)
```

Or separately: `npm run dev` and `npm run dev:api`. The database is Postgres; copy `.env.example` to `backend/.env` and set `DATABASE_URL`. Migrations in `supabase/migrations/*.sql` are applied automatically at startup by `apply_schema()`.

Things to say:

- *“do Maggi aur ek Parle-G, cash”* → then *“haan”*
- *“kitna stock bacha hai?”*
- *“Ramesh ko do box Maggi mangwa do”*
- *“Ramesh ke khate mein 500 likh do”*
- *“yaad rakho Sharma ji Tuesday aate hain”*

## Configuration

`.env.example` lists everything; all of it runs keyless. Secrets are runtime environment only — never build args, never committed, never in a layer.

| Variable | Effect |
|---|---|
| `DATABASE_URL` | Postgres DSN. On Supabase use the pooler host for the project’s own region; `GET /api/health` names the host it reached. Apply schema runs at startup |
| `AZURE_API_KEY`, `AZURE_TEXT_ENDPOINT`, `AZURE_TEXT_DEPLOYMENT` | The planner and the camera (default `gpt-6-luna`) |
| `CEREBRAS_API_KEY` | Failover planner |
| `SARVAM_API_KEY`, `SARVAM_SPEECH_MODEL`, `SARVAM_TTS_MODEL` | Streaming speech in and out |
| `LLM_PRIORITY` | Provider order, default `azure,cerebras` |
| `REASONING_EFFORT_QUICK`, `_PLAN`, `_VISION` | Per-task effort, default `none` / `low` / `none` |
| `PROVIDER_TIMEOUT_SECONDS`, `PLAN_DEADLINE_SECONDS`, `VISION_TIMEOUT_SECONDS` | Timeouts, clamped to floors so a short local value cannot abandon a healthy provider |
| `EMBEDDING_PROVIDER` | `azure`, `local`, `hashing` or `auto` — recall works without any of them |
| `SUPPLIER_CHANNEL`, `SUPPLIER_ORDER_EMAIL` | Where a confirmed order goes |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` | The mailer; unset means orders are logged |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | Pool per process, sized for the Supabase pooler’s client limit (4 + 2) |
| `DEMO_SHOP_SLUG` | The shop curl and tests talk to |
| `VOICE_STOP_SECS` | Endpointing: how much silence ends the turn |

## API surface

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Liveness, and the database host actually reached |
| `GET` | `/api/meta`, `/api/status` | Provider and capability discovery for the client |
| `POST` | `/api/tts`, `/api/hear` | Warm-cached synthesis; one-shot transcription |
| `POST` | `/api/sessions` | Open a conversation session |
| `GET` | `/api/sessions/{id}` | Session state: language, parked proposal, pending question |
| `POST` | `/api/sessions/{id}/turn` | One typed or spoken turn |
| `POST` | `/api/sessions/{id}/camera` | A still → scan → a normal turn |
| `WS` | `/api/voice/ws` | Full-duplex voice: VAD → STT → turn → TTS |
| `POST` | `/api/auth/phone`, `/login`, `/pin`, `/register/*` | The door: number lookup, PIN, sign-up |
| `GET` | `/api/devices`, `POST /api/devices/{id}/revoke` | Bound phones and their revocation |
| `GET` | `/api/dashboard`, `/api/ledger`, `/api/products`, `/api/orders`, `/api/audit` | Read-only views |
| `GET` | `/api/routing` | Which model answered what, and why |
| `GET` | `/api/backoffice/inbox` | What is waiting for the owner |
| `POST` | `/api/backoffice/inbox/{id}`, `/api/sessions/{id}/inbox/{id}` | Answer an inbox item |
| `POST` | `/api/backoffice/tick` | Run one worker batch |
| `GET`/`POST` | `/api/whatsapp/webhook` | Supplier channel ingress |

## Data model

Plain SQL migrations in `supabase/migrations/` (`0001` → `0035`, with `down/` for the later ones), applied on startup. Six groups:

- **Catalogue** — `products`, `product_aliases`, `price_history`, `inventory`, `stock_movements`
- **People** — `owners`, `owner_credentials`, `auth_sessions`, `auth_attempts`, `devices`, `shops`, `shop_setup`, `customers`, `suppliers`, `supplier_products`
- **Money** — `sales`, `sale_items`, `payments`, `khata_entries`, `ledger_entries` (append-only), the `customer_balances` view, `supplier_payments`
- **Purchasing** — `purchase_orders`, `purchase_order_items`, `deliveries`, `supplier_messages`, `supplier_invoices`
- **Agent state** — `proposals`, `idempotency_keys`, `agent_notes`, `events`, `workflow_runs`, `voice_sessions`, `model_usage`
- **Platform** — `audit_logs`, `auth_phone_lookups`

Row-level security is on everywhere with no permissive policy (deny-by-default for public keys). `ledger_entries` rejects `UPDATE` at the database level.

## Testing

```bash
cd backend
DATABASE_URL="postgresql+psycopg2://postgres:postgres@localhost:5432/meghna_test" \
  ../.venv-check/bin/python -m pytest -q      # 40 test modules
npx tsc --noEmit && npm run build              # frontend type check and bundle
```

The suite covers the voice session, the plan/confirm split, the executor and its repair path, skill selection and the tool registry, setup onboarding, money and khata invariants, the back office worker and inbox, the supplier channel, camera tools, provider resilience and routing, and a schema test that fails if a new table is created without RLS.

Two live suites grade behaviour against the real model, not against wording — they check the tools that ran and the rows that were written:

- `backend/evals/setup_cases.jsonl` — **19/20** first-run and closed-shop conversations (`reports/setup-capabilities.md`); `c07` fails, where pack words (“dozen”, “box of 24”) must convert to units before they reach the shelf
- `backend/evals/open_cases.jsonl` — **37/50** open-shop conversations (`reports/open-capabilities.md`)

Run them with `python3 scripts/eval_setup_capabilities.py` and `python3 scripts/eval_open_capabilities.py` against a real `.env`.

## Deployment

Two Azure Container Apps (`api`, `web`) in front of Azure Container Registry, described entirely by `infra/main.bicep`; images are built by `.github/workflows/build-push.yml`.

- **Images.** On every push to `main`, the workflow builds `backend/Dockerfile` and the root `Dockerfile` for `linux/amd64`, tags them `<sha7>` and `latest`, and caches layers in the registry. ACR Tasks are not permitted on this subscription, so the build runs on the runner.
- **Deploy.** The second job runs only when the repository variable `AZURE_DEPLOY` is `true`, and deploys the `<sha7>` tags (never `latest`) so a rollback is one parameter. It logs in with a federated credential — no stored cloud password — and passes `PROD_PARAMS_JSON` for the secrets.
- **Runtime.** Both apps run in `Single` revision mode with one replica each, https-only, with `DB_POOL_SIZE=4` and `DB_MAX_OVERFLOW=2` so one process cannot exhaust the Supabase pooler’s client limit. Secrets are Container App secrets, never plain env values in the template.
- **Health.** `GET /api/health` checks the database and names the host it reached; the app has a container probe and the web app waits for the API to be healthy.

Manual deploy of a specific commit:

```bash
az containerapp update -n meghna-api -g <rg> \
  --image meghnacr1.azurecr.io/meghna-api:<sha7>
```

## Rollback

The image tag is the rollback switch. Every deploy is pinned to a `<sha7>` tag, and the previous tags are still in the registry:

```bash
# 1. See what ran before
az containerapp revision list -n meghna-api -g <rg> -o table

# 2. Point the app back at the last good image (new revision, same single-revision mode)
az containerapp update -n meghna-api -g <rg> \
  --image meghnacr1.azurecr.io/meghna-api:<previous-sha7>

# 3. Confirm
curl -s https://<api-host>/api/health
```

Database changes are additive on purpose: a new migration may add a table or a nullable column, and a rollback to the previous image therefore still runs against a schema it understands. A destructive migration is never part of a deploy.

## Known limits

- One shop per owner; the deployment is no longer pinned to a single demo shop, but there is no multi-shop switcher in the UI.
- The back office covers the supplier channel only — no scheduled morning brief or khata reminders.
- The live conversation suites are graded by a model rubric, so a pass is evidence, not a proof: 37/50 open-shop conversations pass, and the 13 that do not are mostly multi-intent turns.
- Hindi and Marathi are the quality bar; English works but is less exercised.
- Setup still mis-converts pack words: 19/20 of the closed-shop suite passes, and `c07` (dozen / box-of-24 to units) is the one that does not.

## Repository layout

```
backend/app/
  agent/            selector, executor, slots, drafts, skills/
  orchestrator/     the turn: proposals, confirmation, tools registry
  engine/           mode gate (setup only), engine, idempotency
  backoffice/       outbox worker, workflows, inbox
  services/         the only code that touches tables (sales, ledger, khata, stock, vision, mailer)
  providers/        prompt, OpenAI-compatible client, Azure, Sarvam, embeddings, http
  routing/          provider catalog and the budget-aware router
  voice/            Pipecat pipeline
  api/              HTTP and websocket routes, auth
supabase/migrations/  plain SQL, applied on startup
src/                  React PWA: orb, wake word, camera, live socket
docs/adr/             the architecture decision record
docs/images/          the two diagrams, as editable SVG plus PNG
infra/main.bicep      the whole Azure footprint
scripts/              dev runner and the live capability suites
reports/              measured results: capabilities, latency
```
