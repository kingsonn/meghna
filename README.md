# Meghna

**A voice-first back office for a kirana shop — hands-free, in Hindi, Marathi or English.**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](backend/requirements.txt)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](backend/app/main.py)
[![React 19](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)](package.json)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)](supabase/migrations)
[![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C)](backend/app/backoffice/workflows.py)
[![Docker](https://img.shields.io/badge/Docker%20Compose-ready-2496ED?logo=docker&logoColor=white)](docker-compose.yml)

Meghna is an end-to-end spoken shop counter. The owner says *"do Maggi aur ek Parle-G, cash"*, Meghna reads the bill back and asks for a spoken **haan**, then writes the sale, the stock movement, a balanced ledger pair and an audit row in one transaction — and follows up on its own when stock runs low or a supplier needs an order.

There is no form to fill, no menu to learn and nothing to read on screen. The interface is one orange orb that listens, thinks and speaks. The same system serves a sighted owner and a blind counter worker identically.

---

## Contents

- [Why this exists](#why-this-exists)
- [What works today](#what-works-today)
- [Tech stack](#tech-stack)
- [Architecture](#architecture)
- [Process flow: one sale, end to end](#process-flow-one-sale-end-to-end)
- [Design decisions](#design-decisions)
- [Quickstart](#quickstart)
- [Configuration](#configuration)
- [API surface](#api-surface)
- [Data model](#data-model)
- [Testing](#testing)
- [Deployment](#deployment)
- [Known limits](#known-limits)
- [About us](#about-us)

---

## Why this exists

A kirana shop runs on a notebook, a calculator and memory. Existing billing software assumes a screen, a keyboard and a literate operator. That excludes the people who actually stand behind the counter — including blind and low-vision workers, who can run a shop perfectly well by voice and touch.

Three rules shaped the product:

1. **Audio only.** Every turn is speech in, speech out. Nothing on screen is required to complete a sale.
2. **The model never calculates.** The LLM chooses *which* tool to call. Python validates the arguments, does the paise arithmetic and writes the rows. Prices always come from the database, never from the model.
3. **Nothing moves money without a spoken yes.** Every write is parked as a proposal with a 120-second window and only commits on a confirmation turn.

## What works today

| Area | What the owner can do |
|---|---|
| First run | Empty shop, guided setup by voice: name the shelf, Meghna reads stock and prices back, then asks "shall I open the shop?" |
| Sales | Basket sale from one utterance plus a spoken confirmation; add/remove items, read total, take payment, cancel |
| Khata (credit) | Open a customer's book, add credit, record a payment, read a balance — balances come from the ledger, not a mirror column |
| Stock | Check stock, receive a delivery, adjust stock, expiry check, cash-drawer check |
| Catalog | Add or update a product, set a price, add spoken aliases, disable a product, scan a shelf with the camera |
| Suppliers | Add a supplier, link products, see dues, pay a supplier, draft and send an order, reorder suggestions |
| Back office | The worker runs supplier-order, khata-reminder, morning-brief and delivery-check workflows and parks anything that needs the owner in an inbox |
| Language | The reply language follows what the owner actually speaks; Hinglish needs two agreeing turns before it flips |
| Voice | Hands-free via the live socket (Pipecat + Sarvam speech), with tap-to-talk as a fallback |

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Client | React 19, TypeScript, Vite, MediaPipe tasks-vision | One orb, camera stills on request, no router or state library needed |
| Speech | Pipecat pipeline, Sarvam (STT + Bulbul TTS), Silero VAD | Streaming Indian-language speech with local endpointing for low latency |
| Brain | Azure GPT-OSS 120B, Cerebras as the fallback, via an internal router | Per-model budgets, automatic failover, every call logged |
| Logic | FastAPI, Pydantic v2, plain Python | Validation and money maths stay deterministic |
| Data | PostgreSQL (Supabase in production), SQLAlchemy 2 + psycopg2 | One source of truth; migrations are plain SQL |
| Back office | LangGraph with a Postgres checkpointer | Multi-step workflows that pause, resume and survive restarts |
| Delivery | Docker, nginx, Azure Container Apps, Supabase | One compose stack locally, one bicep template in the cloud |

Frontend runtime dependencies are deliberately few: `@mediapipe/tasks-vision` for camera stills and two variable font families (Newsreader, Noto Sans Devanagari) for Hindi/Marathi type.

## Architecture

![Meghna system architecture](docs/images/architecture.jpg)

Three layers, one database. Layer 1 is the only place an LLM speaks; Layer 2 is the only place a row is written; Layer 3 is the only place work happens without the owner present.

```mermaid
flowchart LR
    O(["Owner speaks"]) -->|"audio"| PWA["PWA · one orb"]
    PWA -->|"WSS /api/voice/ws"| VOICE["Voice loop<br/>Pipecat + Sarvam"]
    PWA -->|"HTTPS /api"| API["FastAPI"]
    VOICE --> L1
    API --> L1["Layer 1 · Brain<br/>mode tools → tool call"]
    L1 -->|"validated tool call"| L2["Layer 2 · Engine<br/>proposal → commit"]
    L2 -->|"one transaction"| DB[("Postgres / Supabase")]
    L2 -.->|"spoken receipt"| VOICE
    DB -.->|"outbox events"| L3["Layer 3 · Back office<br/>LangGraph worker"]
    L3 -.->|"inbox item"| API
    L1 --- RT["Model router<br/>Azure · Cerebras"]
    VOICE --- SARVAM[("Sarvam AI<br/>STT + TTS")]
```

**Request path.** `POST /api/sessions` → `POST /api/sessions/{id}/turn` (or a frame on `/api/voice/ws`) → `SpeechProvider.transcribe` → `Orchestrator.handle_turn` → `ReasoningProvider.plan` returns a Pydantic `Plan(tool, arguments, reply)` → arguments validated against that tool's model in `orchestrator/tools.py` → `Engine.begin` parks a proposal and reads it back → the next turn's confirmation runs `Engine.apply` → `ToolSpec.run` → `app/services/*` → SQLAlchemy.

**Layer 2** (`backend/app/engine/`) holds the mode state machine (`modes.py`): `IDLE`, `SETUP`, `SALE`, `KHATA`, `STOCK`, `CATALOG`, `SUPPLIERS`, `SUPPLIER_ORDER`, `INBOX`. Each turn offers the model only that mode's tools plus a small global set (`confirm`, `reject`, `help`, `get_shop_info`, `setup_status`). A mode switch is a validated tool call, not a prompt suggestion.

**Layer 3** (`backend/app/backoffice/`) is a LangGraph worker on a Postgres checkpointer. It claims unpublished rows from `events` with `FOR UPDATE SKIP LOCKED`, runs the matching workflow, checkpoints every step in `workflow_runs`, and parks anything needing the owner in the inbox. A confirmed sale emits an event; the worker routes on the tool name (`record_sale` → stock watch).

## Process flow: one sale, end to end

![Meghna hands-free shop counter process flow](docs/images/process-flow.jpg)

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant P as PWA (voice)
    participant A as FastAPI
    participant L as Layer 1 · Brain
    participant E as Layer 2 · Engine
    participant D as Postgres
    participant W as Layer 3 · Worker

    O->>P: "do Maggi aur ek Parle-G, cash"
    P->>A: audio over /api/voice/ws
    A->>A: STT → transcript + language
    A->>L: turn(native text)
    L->>L: mode = SALE, tools = SALE ∪ global
    L-->>A: record_basket_sale(items, payment=cash)
    A->>E: begin(proposal)
    E->>D: insert proposal (pending, 120 s TTL)
    A-->>O: "2 Maggi + 1 Parle-G = ₹33 cash. Confirm?"
    O->>P: "haan"
    P->>A: audio
    A->>L: turn("haan")
    L-->>A: confirm
    A->>E: apply(proposal) — run_once on proposal id
    E->>D: one transaction: sale + items + stock + ledger pair + audit + event
    E-->>O: "Done. ₹33 cash sale recorded. Maggi ab 3 pack." (TTS)
    W->>D: claim event (SKIP LOCKED)
    W->>D: stock_watch → low stock found
    W-->>D: inbox item (surfaced when counter is idle)
```

The same gate protects every write path: catalog edits, supplier payments, khata entries, stock adjustments and supplier orders. A timeout never becomes a silent success — the proposal expires and the owner is told nothing was recorded.

## Design decisions

The full reasoning, the options rejected and the consequences are in [ADR 0001 — three-layer voice-first architecture](docs/adr/0001-three-layer-voice-first-architecture.md). The short version:
- **The model cannot reach SQL.** Tools are the only door; each is a Pydantic-validated `ToolSpec`, and `shop_id` comes from server config, never from the request body.
- **Money is integer paise.** Totals live in `services/sales.py`; GST/MRP logic is code, not prompt.
- **One balanced ledger pair per money move.** `services/ledger.py` is the only writer of `ledger_entries`, and the table rejects `UPDATE`. A mistake is fixed with a reversing entry.
- **Write-once commits.** `proposals` are unique per shop+tool+arguments and `idempotency_keys` guard the commit, so a duplicated "haan" or a retried request cannot bill twice.
- **The outbox pattern.** A confirmed write emits an `events` row in the same transaction; the worker consumes it later. Nothing is lost if the worker is down, and nothing blocks the sale if the model is down.
- **Provider router, not a vendor.** `routing/catalog.py` picks a model per task within free-tier budgets, fails over on error, and logs every call (provider, model, tokens, latency) to `model_usage`.
- **Speech never leaks exceptions.** Spoken copy lives in `app/messages.py`; a bad tool argument says `messages.unclear_arguments`, and pydantic's text goes to the log instead of the speaker.
- **Whole-word product matching.** `services/inventory.find_product` requires every spoken word to land on a name or alias; the tightest match wins and an equal score raises `AmbiguousProduct` so Meghna asks instead of guessing.

## Quickstart

### One command (whole stack)

```bash
docker compose up --build      # → http://localhost:3000
```

Brings up Postgres (with migrations applied on API start), the FastAPI service and nginx serving the built frontend. It runs with **no API keys** — the model router falls back to the offline mock planner and the browser's own speech voices, so the orb still answers.

### Local development

```bash
npm install
npm run dev:all                # vite on :3000 + uvicorn on :8000 (backend/.env)
```

Or separately: `npm run dev` and `npm run dev:api`.

The database is Postgres; set `DATABASE_URL` in `backend/.env` (copy `.env.example`). Migrations in `supabase/migrations/*.sql` are applied automatically at API startup by `apply_schema()`.

### Try it

Open the app, tap the orb and say one of:

- *"do Maggi aur ek Parle-G, cash"* → then *"haan"*
- *"kitna stock bacha hai?"*
- *"Ramesh ko do box Maggi mangwa do"*
- *"mera khata dikhao"*

## Configuration

`.env.example` is the full list, all keyless by default. Keys are runtime environment only — never build args, never committed.

| Variable | Effect |
|---|---|
| `DATABASE_URL` | Postgres DSN. For Supabase use the pooler (`postgresql+psycopg2://postgres.<ref>:<pw>@<region>.pooler.supabase.com:6543/postgres?sslmode=require`); the direct `db.<ref>.supabase.co` host is IPv6-only, and a container has no route to it. `GET /api/health` names the host it reached |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `CEREBRAS_API_KEY` | The brain; any subset works, the router skips what is missing |
| `SARVAM_API_KEY` | Streaming speech in and out; without it the app uses browser speech |
| `REASONING_PROVIDER`, `SPEECH_PROVIDER`, `INFERENCE_PROVIDER` | Force a provider, or `auto` to route |
| `DEMO_SHOP_SLUG` | Which shop this deployment serves (one shop per deployment today) |
| `VOICE_STOP_SECS`, `VOICE_ACK_DELAY_SECS` | Endpointing and filler-ack timing for low-latency replies |

## API surface

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Liveness |
| `GET` | `/api/meta` | Provider and capability discovery for the client |
| `POST` | `/api/tts` | Warm-cached speech synthesis |
| `POST` | `/api/sessions` | Open a conversation session |
| `GET` | `/api/sessions/{id}` | Session state (mode, parked proposal, language) |
| `POST` | `/api/sessions/{id}/turn` | One typed turn |
| `POST` | `/api/sessions/{id}/camera` | A camera still → catalog scan or cash check, then a normal turn |
| `WS` | `/api/voice/ws` | Full-duplex voice loop (VAD → STT → turn → TTS) |
| `GET` | `/api/dashboard` | Read-only view: today's sales, stock, dues |
| `GET` | `/api/ledger` | Ledger and khata entries |
| `GET` | `/api/products`, `/api/orders`, `/api/audit`, `/api/routing` | Catalog, purchase orders, audit trail, which model answers what |
| `POST` | `/api/backoffice/tick` | Run one worker batch |
| `GET` | `/api/backoffice/inbox` | What is waiting for the owner |
| `POST` | `/api/backoffice/inbox/{id}` | Answer an inbox item |

## Data model

Migrations are plain SQL in `supabase/migrations/` (0001 → 0019, with `down/` for the later ones). Roughly six groups:

- **Catalog** — `products`, `product_aliases`, `price_history`, `inventory`, `stock_movements`
- **People** — `suppliers`, `supplier_products`, `customers`, `reply_templates`
- **Money** — `sales`, `sale_items`, `payments`, `khata_entries`, `ledger_entries` (append-only), and the `customer_balances` view
- **Purchasing** — `purchase_orders`, `purchase_order_items`, `deliveries`, `delivery_items`, `supplier_payments`
- **Agent state** — `proposals`, `idempotency_keys`, `workflow_runs`, `events`, `agent_memory`, `voice_sessions`, `model_usage`
- **Platform** — `shops`, `shop_setup`, `devices`, `audit_logs`

Row-level security is on for every table with no permissive policy (deny-by-default for public keys). `ledger_entries` rejects `UPDATE` at the database level.

## Testing

```bash
cd backend
DATABASE_URL="postgresql+psycopg2://postgres:postgres@localhost:5432/meghna_test" \
  python3 -m pytest -q          # 190 tests
npx tsc --noEmit                # frontend type check
```

The suite covers the voice session, the plan/confirm split, setup onboarding, the money and khata invariants, the back office worker and inbox, the tool spec table, intent evaluation over recorded transcripts, and a schema test that fails if a new table is created without RLS.

## Deployment

**Local / any compose host:** `docker compose up --build`. `docker compose down -v` deletes the books — never run it on a shop with data.

**Azure Container Apps:** `infra/main.bicep` provisions an ACR, a Container Apps environment, `meghna-api` (internal ingress, one warm replica so the worker ticks) and `meghna-web` (public nginx). Postgres is Supabase; the DSN, provider keys and SMTP password are Container App secrets. Both apps run `activeRevisionsMode: 'Multiple'`, so a deploy adds a revision and leaves the previous one standing.

```bash
az acr login -n meghnacr1
docker build -f backend/Dockerfile -t meghnacr1.azurecr.io/meghna-api:<tag> .
docker build -t meghnacr1.azurecr.io/meghna-web:<tag> .
docker push meghnacr1.azurecr.io/meghna-api:<tag> && docker push meghnacr1.azurecr.io/meghna-web:<tag>
az deployment group create -g meghna-rg --template-file infra/main.bicep \
  --parameters @params.json -p apiImage=meghnacr1.azurecr.io/meghna-api:<tag> \
  -p webImage=meghnacr1.azurecr.io/meghna-web:<tag>
```

`params.json` (git-ignored) holds the non-secret values; the SMTP password and every other secret are passed on the command line from the environment, never written to a file in the repo:

```bash
az deployment group create -g meghna-rg --template-file infra/main.bicep \
  --parameters @params.json -p smtpPassword="$SMTP_PASSWORD" -p smtpUsername=hansonnnnnnn@gmail.com \
  -p supplierOrderEmail=kingson.org25@gmail.com -p apiImage=... -p webImage=...
```

`build-push.yml` builds both images for every push to `main` and tags them `<sha7>` and `latest`. It deploys only when the repository variable `AZURE_DEPLOY` is `true` and the `production` environment exists with the federated-credential secrets `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` plus `PROD_PARAMS_JSON` (the `params.json` content as one secret string); without them the job is skipped, so a missing credential never turns the build red.

### Rollback

A bad revision is one traffic change away from undone, and the old revision is still there:

```bash
az containerapp revision list -n meghna-api -g meghna-rg -o table
az containerapp ingress traffic set -n meghna-api -g meghna-rg --revision-weight <previous-revision>=100
az containerapp revision deactivate -n meghna-api -g meghna-rg --revision <bad-revision>
```

The image-tag route works too: rerun `az deployment group create` with the previous `<sha7>` tags. Old revisions keep a warm replica while they are active, so deactivate the one you rolled away from.

`PROVIDER_TIMEOUT_SECONDS`, `PLAN_DEADLINE_SECONDS`, `VISION_TIMEOUT_SECONDS` and `VOICE_STOP_SECS` are template parameters with the measured defaults (25/30/25/0.4). They are never left to a local `.env`: a 4 s timeout silently drops Azure even though the model answered.

Three ingress details are already fixed in the template and worth knowing before changing it: the internal ingress listens on port 80 (not the container's 8000), nginx must send `Host $proxy_host`, and the internal API app sets `allowInsecure: true` so it does not 301 to an internal HTTPS host no browser can follow.

## Known limits

- One shop per deployment, no authentication yet. RLS and `auth.uid()` policies are required before a second shop shares the database.
- Outbound messages (supplier replies, reminders, morning brief) are simulated in-app; WhatsApp/SMS delivery is the next adapter.
- Voice quality depends on the Sarvam key and the device microphone; the offline mock speaks browser voices.
- No invoice/GST document generation.
- English, Hindi and Marathi are wired end to end; other Indian languages need transcript fixtures and spoken copy before they can be claimed.

## About us

Meghna is built by a small team that kept watching shop counters run on memory and a paper notebook — and kept meeting shopkeepers who cannot use the software that exists because it assumes reading and typing.

We are building the opposite: software you talk to, that answers out loud, that never guesses about money, and that does the paperwork in the background while the counter keeps moving. The product decisions above are not fashion — the spoken *haan* gate, the integer paise, the append-only ledger and the audio-only interface are what make a voice system trustworthy enough to run someone's business on.

If you are building for low-literacy or low-vision users, or you run a kirana chain and want to try this, we would like to hear from you.

<!-- Add team names, links, email and any pilot/partnership details here. -->
