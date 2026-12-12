# Decisions

## gpt-6-luna is the Azure planner (2026-12-10)
`AZURE_TEXT_DEPLOYMENT` is `gpt-6-luna` (vision = gpt-4.1-mini). Luna refuses the shared payload: `max_completion_tokens` not `max_tokens`, default temperature only. `providers/http.py` surfaces the provider's 400; `providers/openai_compat.py` adapts on that refusal and remembers it per (endpoint, model) on the class — the router builds a fresh provider per turn, so instance state would re-pay two refused round trips (~1 s) every turn. Nothing is pre-switched by name; Cerebras takes `max_tokens`, `temperature=0`. Eval: first turn ~4.8 s, later ~2.4–2.7 s. Reasoning effort quick/vision `none`, plan `low` (`Settings.reasoning_effort_*`); a refused field warns.

## One Azure deployment does text and vision (2026-12-10)
`azure.vision()` reads with `AZURE_TEXT_DEPLOYMENT`; `AZURE_VISION_ENDPOINT` is only a fallback host and `AZURE_VISION_DEPLOYMENT` is gone, so a stale `.env` cannot pin the camera to an old model. One catalogue spec (`azure-oss`): camera tokens share the daily budget. Luna reads the shelf fixture in 8–13 s warm against 4.3 s; the lever is output tokens, not image size.

## Timeouts sized to the measured provider, and floored (2026-12-10)
PROVIDER_TIMEOUT_SECONDS=25, PLAN_DEADLINE_SECONDS=30, VISION_TIMEOUT_SECONDS=15. Never ship a timeout under the measured tail: Luna answers in 2.5–5 s but single turns reached 13.1 s and 23.5 s, and at 10 s the owner heard "समझने वाली सेवा अभी जवाब नहीं दे रही है" mid-list. A local `.env` carried 4 s/6 s while Azure's 200 landed at 5.9 s, so `Settings` clamps the three to 10/15/15 s and `main.py` logs the effective `routing:` line. Usage from the provider's own `usage` block; `len//4` is the fallback.

## Camera reads and setup answers (2026-12-11)
`vision.scan` is one attempt per model inside `vision_total_seconds` (20 s; each attempt `min(15 s, budget left)`; another model only with ≥4 s left). `camera.waitForFrame` returns `null` at its deadline, `grabFrame` waits 8 s and retries once, `takePhoto` speaks `copy.cameraOff`. `setup.context()` carries `queued_items` and a `next_step` from `slots.pending_question`, `_without_generic_ask` drops "start the shop" mid-queue, `setup_status` names the queued lines (count only when asked "kitne").

## A camera turn is a request, and it is never spoken (2026-12-12)
`pipeline._answer` returns before any audio when the turn carries `camera`: the text still crosses (RTVI + HTTP `Turn.reply`), but no hot PCM, no TTS, no `TTSSpeakFrame`. The phone takes the still at once; the tool's own read-back is the only line heard, since the ask used to play under it. `tests/test_voice_session.py::test_a_camera_request_is_sent_but_never_spoken` pins it.

## The owner's language is the reply language (2026-12-12)
The spoken language comes from `shops.preferred_language`, chosen at the door, never from the language the microphone heard: an English question to an English shop answered in Hindi. `services/owners.py.primary_language` returns it only when `owners` has an active row, so the demo curl and the tests keep the screen's language; the orchestrator pins it every turn and camera read, `set_language` overrides for that turn. `voice/pipeline._speak_in` points the live Sarvam socket at the language *and* speaker (`SARVAM_TTS_SPEAKERS` hi=kavya, mr=ishita, en=simran) after each turn — bulbul keeps the speaker it was built with, so a Hindi voice read English copy. `messages`, `reply_templates`, `engine/modes`, `backoffice/workflows`, `providers/translate` carry hi/mr/en with no silent Hindi fallback. `tests/test_language_copy.py` guards the pin and the tables.

## Routing budget is a runaway guard, not a quota (2026-12-10)
Azure's daily token ceiling (`routing/catalog.py`) is ~50M (was 800k: the ~17k token post-setup prompt fit ~47 turns a day, then Azure dropped silently and looked "not being called"). The gate sits far above real use, so it only trips on runaway loops; `available()` logs the reason and /api/routing shows `exhausted_since`. Never drop a provider silently again.

## Production Postgres is the Supabase Mumbai project ytcbxvygbijmlamrcwjl (2026-12-10)
Production `DATABASE_URL` is the Supavisor pooler `aws-0-ap-south-1.pooler.supabase.com`, tenant `postgres.ytcbxvygbijmlamrcwjl`; the Tokyo project `bfetdasqlwmyxposjsmi` is abandoned, data not copied. A pooler host must carry its project's region: `aws-1-ap-northeast-1` answers "(ENOTFOUND) tenant/user postgres.<ref> not found" and the api exits at startup, so a hostname edit is never a region switch. A fresh project needs no manual SQL — `apply_schema()` runs `supabase/migrations/*.sql` on startup. A switch is `containerapp secret set database-url` **plus a new revision** (a secret change alone reaches nothing), confirmed by `/api/health` and one real signup. Credentials live only in the Container App secret.

## A voice turn is one spoken line (2026-12-10)
`voice/pipeline.py` pushed a pre-rendered "ठीक है।" whenever the planner took longer than 350 ms — every turn — and the owner hears "theek hai, theek hai". The ack is gone; only the answer is spoken. Client too: no entry bell, no MediaPipe boxes, no follow-up timer that closes the microphone. The counter has no sleeping state: the name "Meghna" or a tap starts a turn, a tap never ends one.

## A shop is closed until its shelf is set up (2026-12-10)
`shops.is_open` was born `true` (0027), so a new owner had a shop that said "open" with nothing on it. 0032 flips the column default to `false` and closes shops open only by that default (no products, setup never finished); the model default is `false`; `load_empty_shop` is closed while `load_demo_data` is explicitly open. `c10_open_with_zero_stock` asserts it.

## The setup queue only takes what the owner said (2026-12-10)
`orchestrator/tools.py._setup_lines` drops a line whose name is a sentence (>4 words or 32 characters), a name nobody said this turn (`slots.said_in`, name-key aware so "अंडे" matches "ande"), a lexicon word about the list ("nahi", "photo", "bas"), and rewrites an item already queued when it returns in the other script (`slots.same_item`). Without these, "mera saaman bol kar likhwana milk" became a product. `replay` skips `merge_stock` and the "said this turn" check (trimming parked lines against "bas save kar do" blanked their names) and the write takes `slots.priced_items`: 10 jam jars plus "6 more" was written as 6 otherwise.

## A frame with nothing in it is not read (2026-12-10)
An empty, blurred table came back as a product. `vision.scan` refuses a catalog frame whose grey standard deviation is under 18 (`_featureless`, no model call), and every catalog line carries a `confidence` out of 100 with lines under 60 dropped. Such a frame asks for the items by voice.

## The setup capabilities suite is the regression gate (2026-12-10)
`backend/evals/setup_capabilities.json` holds twenty closed-shop conversations (English, Hindi, Marathi, Hinglish; 122 turns; 8 photo steps); `scripts/eval_setup_capabilities.py` plays them through the real `/turn` and `/camera` on a fresh shop each, live on Azure only (empty `CEREBRAS_API_KEY`, `LLM_PRIORITY=azure,cerebras`). Expectations are structural — status, tool, the queue's open slot, rows written — never a fixed sentence, because the conversation must pass in any language. A partial run needs `--merge` with `--only`. Last run on Luna: 20/20.

## Socket, card and ledger (2026-12-11)
The socket re-reads its `voice_sessions` row every turn (`SessionStore.refresh`, per-breath scratch kept) and answers a proposal another path confirmed with `already_applied`, never "पुरानी हो गई"; `idle_timeout_secs=None`. `db.retry_once()` retries one dead pooled read, never a write. `scan_supplier` asks for `camera="supplier_card"` and parks `add_supplier`; the card is read back and written on "haan". A lone cash/UPI word with no bill answers `no_bill_open`, not `read_total`.
