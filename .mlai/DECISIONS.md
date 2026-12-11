# Decisions

## gpt-6-luna is the Azure planner (2026-12-10)
`AZURE_TEXT_DEPLOYMENT` is `gpt-6-luna` (the resource also has `vision` = gpt-4.1-mini). Luna refuses
the shared payload shape: it wants `max_completion_tokens` (not `max_tokens`) and only answers at the
default temperature. `providers/http.py` surfaces the provider's own 400 message and
`providers/openai_compat.py` adapts on that refusal, remembering it per (endpoint, model) on the class
— the router builds a fresh provider per turn, so instance state would re-pay the two refused round
trips (~1 s) every turn. Nothing is pre-switched by name; Cerebras still takes `max_tokens` and
`temperature=0`. Routing eval: first turn ~4.8 s, later ~2.4–2.7 s.

## One Azure deployment does text and vision (2026-12-10)
The camera read used gpt-4.1-mini while plans used gpt-6-luna: two models, two quotas, two places to
get wrong. `azure.vision()` reads with `AZURE_TEXT_DEPLOYMENT`; `AZURE_VISION_ENDPOINT` is only a
fallback host and `AZURE_VISION_DEPLOYMENT` is gone, so a stale `.env` cannot pin the camera to an old
model. One catalogue spec (`azure-oss`) means camera tokens share the daily budget. Luna reads the
shelf fixture in 8–13 s warm against 4.3 s for 4.1-mini; the lever is output tokens, not image size.

## Timeouts sized to the measured provider, and floored (2026-12-10)
PROVIDER_TIMEOUT_SECONDS=25, PLAN_DEADLINE_SECONDS=30, VISION_TIMEOUT_SECONDS=15. Never ship a
timeout under the provider's measured tail: gpt-6-luna answers in 2.5–5 s but single turns reached
13.1 s and 23.5 s, and at 10 s the owner heard "समझने वाली सेवा अभी जवाब नहीं दे रही है" mid-list. A
local `.env` carried 4 s/6 s and Azure was abandoned at 4.0 s while its 200 landed at 5.9 s, so
`Settings` clamps the three timeouts to 10/15/15 s and `main.py` logs the effective `routing:` line.
Usage is charged from the provider's own `usage` block; `len//4` is only the fallback.

## Camera reads and setup answers (2026-12-11)
`vision.scan` is one attempt per model inside `vision_total_seconds` (20 s; each attempt timed
`min(15 s, budget left)`; another model only with ≥4 s left). `camera.waitForFrame` returns `null` at
its deadline instead of the empty video, `grabFrame` waits 8 s for a first frame and retries once, and
`takePhoto` speaks `copy.cameraOff` rather than going quiet. `setup.context()` carries `queued_items`
and a `next_step` from `slots.pending_question`, `prompt.py` prints them, `_without_generic_ask` drops
"start the shop" from a mid-queue reply, and `setup_status` names the queued lines (count only when
the turn asked "kitne"). No `reading` socket hint: the client union is `src/lib/live.ts`, so
`takePhoto` sets `phase='thinking'` itself.

## Routing budget is a runaway guard, not a quota (2026-12-10)
Azure's daily token ceiling in `backend/app/routing/catalog.py` is ~50M (was 800k, which let the ~17k
token post-setup prompt through only ~47 turns a day and silently dropped Azure after that — it
looked like "Azure not being called"). A budget gate sits far above real use so it only trips on
runaway loops; when it does, `available()` logs the reason and /api/routing shows `exhausted_since`.
Never drop a provider silently again.

## Production Postgres is the Supabase Mumbai project ytcbxvygbijmlamrcwjl (2026-12-10)
Production `DATABASE_URL` is the Supavisor pooler `aws-0-ap-south-1.pooler.supabase.com`, tenant
`postgres.ytcbxvygbijmlamrcwjl`. The old Tokyo project `bfetdasqlwmyxposjsmi` is abandoned, data not
copied. A pooler host must carry the project's own region: `aws-1-ap-northeast-1` answers
"(ENOTFOUND) tenant/user postgres.<ref> not found" and the api exits at startup, so a hostname edit
is never a region switch. A fresh project needs no manual SQL — `apply_schema()` runs
`supabase/migrations/*.sql` on startup. A switch is `containerapp secret set database-url` **plus a
new revision** (a secret change alone reaches nothing), confirmed by `/api/health` naming the new
host and one real signup landing a row. Production credentials live only in the Container App secret.

## A voice turn is one spoken line (2026-12-10)
`voice/pipeline.py` used to push a pre-rendered "ठीक है।" whenever the planner took longer than
350 ms — that is every turn, and the owner hears "theek hai, theek hai". The ack and its knob are
gone; only the answer is spoken. Same rule on the client: no entry bell, no MediaPipe boxes, no
follow-up timer that closes the microphone. The counter has no sleeping state — the name "Meghna" or
a tap starts a turn, and a tap never ends one.

## A shop is closed until its shelf is set up (2026-12-10)
`shops.is_open` was born `true` (0027's default), so a new owner had a shop that said "open" with
nothing on it. 0032 flips the column default to `false` and closes shops that were only open by that
default (no products, setup never finished); the model default is `false`; `load_empty_shop` is
closed while `load_demo_data` is explicitly open. `c10_open_with_zero_stock` asserts it.

## The setup queue only takes what the owner said (2026-12-10)
`orchestrator/tools.py._setup_lines` drops a line whose name is a sentence (more than 4 words or 32
characters), a name nobody said this turn (`slots.said_in`, name-key aware so "अंडे" matches "ande"), a
lexicon word that talks about the list ("nahi", "photo", "bas"), and rewrites an item already queued
when the same thing returns in the other script (`slots.same_item`). Without these, "mera saaman bol
kar likhwana milk" became a product and a one-line price answer added a phantom line.

`replay` (the turn is a confirmation) skips both `merge_stock` and the "said this turn" check: the
parked lines were trimmed against the sentence that said them, and trimming again against "bas save
kar do" blanked their names. The write takes the queue (`slots.priced_items`), not the parked
arguments: 10 jam jars plus "6 more" was written as 6 otherwise.

## A frame with nothing in it is not read (2026-12-10)
An empty, blurred table came back as "Dabur Chyawanprash". `vision.scan` refuses a catalog frame whose
grey standard deviation is under 18 (`_featureless`, no model call), and every catalog line carries a
`confidence` out of 100 with lines under 60 dropped. Such a frame takes the "nothing readable" path,
which asks for the items by voice.

## The setup capabilities suite is the regression gate (2026-12-10)
`backend/evals/setup_capabilities.json` holds twenty closed-shop conversations (English, Hindi,
Marathi, Hinglish; 122 turns; 8 photo steps); `scripts/eval_setup_capabilities.py` plays them through
the real `/turn` and `/camera` endpoints on a fresh shop each, live on Azure only (empty
`CEREBRAS_API_KEY`, `LLM_PRIORITY=azure,cerebras`). Expectations are structural — status, tool, the
queue's open slot, the rows written — never a fixed sentence, because the same conversation must pass
in any language. It writes `reports/setup-capabilities.md`; pass `--merge` with `--only`, because a
partial run without it rewrites the report with just that conversation. `fixtures/shelf.jpg` is the
shelf photo (poha, bread, glasses); the "blank" frame is generated at run time. Last run on Luna: 20/20.

## Socket, card and ledger (2026-12-11)
The socket re-reads its `voice_sessions` row every turn (`SessionStore.refresh`, per-breath scratch
kept) and answers a proposal another path already confirmed with `already_applied`, never "पुरानी हो
गई"; `idle_timeout_secs=None`. `db.retry_once()` retries one dead pooled read, never a write.
`scan_supplier` asks for `camera="supplier_card"` and parks `add_supplier`; the card is read back and
written on "haan". A lone cash/UPI word with no bill answers `no_bill_open`, not `read_total`.

## Reasoning effort (2026-12-11)
quick/vision `none`, plan `low` (`Settings.reasoning_effort_*`); a refused field warns.
