# Conventions

## Guards (added after a mistake repeated)
- Stop the servers and background commands you started; long-lived work goes in a job or the preview.
- Do not skip tests to make a run pass unless the task asks for it.
- Before calling UI work done, render it at 390px and 1280px and check overflow, clipped text, overlap and contrast.
- A sentence that names the counter ("dukaan band kar do", "dukan khol do") is a command, not a yes: `COUNTER_WORDS` in `orchestrator.py` skips the closing-phrase check and the yes/no steer.
- Any timestamp compared with `sales.created_at` comes from the database clock (`select func.now()`), never Python's `datetime.now()`: `now()` is the transaction start, so a Python stamp at `set_open` landed after a sale written in the same transaction.
- Pack words and verb particles belong in `spoken._UNITS` / `_PARTICLES`: "daal do" once priced a line at ₹2 (the "do"), and "peti" once became part of the product name.
- The counter state is derived, never stored twice: `services/lifecycle.py` reads `shop_setup`, the catalogue and `shops.is_open`. Do not add a `shop_days` totals table; it would drift from the ledger.

## The agent (skills, queue, clarification)
- One plan carries up to three steps; a write step is the last one and the rest stays in `voice_sessions.plan_state`, so the "haan" turn finishes the sentence. Never leave the queue only in process memory.
- A question the assistant asks is state (`session.pending_clarification`), not a new plan call: the next breath fills the slot, or picks a candidate by name or place ("doosra wala" → `app/orchestrator/choice.py`).
- Trigger words live in each skill (`app/agent/skills/*.py`) and must be specific: a bare "नया" made every new product open shop setup; a bare "जोड़ो" made "ग्राहक जोड़ा" a catalogue job.
- Understanding comes from the model, never from a phrase list. The model returns `reading` (command / confirm / reject / close / greeting / question) and the orchestrator acts on that; add a language, not a word.
- A plan that reads the turn as `command` and calls no tool parks nothing, so the next "haan" has nothing to confirm; `_plan_turn` asks the model once more with that said plainly.
- A "haan" that also names a rate ("haan, 45 rupaye kilo karke bech do") is not a bare yes: `_re_prices_the_bill` sends that turn to the planner, and `executor.BILL_EDITS` (add_item / remove_item / set_price) runs the steps before the parked payment instead of read-backing them again. Without both, the sale was written at the old price.
- A read-back is answered with the detail it asked for: `tools.answers_parked` merges it into the parked arguments when only blank fields are filled in, and refuses when a field it already had changed (that is new work). An agreed `take_payment` over an open bill settles it; a bare "nakad" still read-backs.
- A name said in one script is matched in the other by `spoken.name_key` (Devanagari consonants to Latin, vowels dropped both sides: "शर्मा जी" = "Sharma Distributors"). Only when it names exactly one row; two sharing a key is a question, never a guess.
- Prompt: `static_block(language)` is the cacheable prefix and comes first, byte for byte; anything that changes per turn comes after. An example must validate against its tool's args model — `tests/test_prompt.py` checks all of them, two per skill.
- Shop setup alone is gated by the mode table (`engine/modes.py`); every other turn sees every non-setup tool and `_permits()` lets it run. Intent, not the mode, decides there.

## Money and the book
- Never write `ledger_entries` or `khata_entries` outside `app/services/ledger.py`.
- Every money move posts one balanced pair; never edit or delete a posted ledger row (post a reversing entry).
- A customer balance is the khata sum (`customer_balances` / `customers.outstanding_paise`), never `customers.credit_paise`, which is only a mirror for old readers.
- A new table that history hangs off gets `on delete cascade` from `shops`, or `seed.reset_demo_data` must delete it explicitly in FK order.
- The open bill is mirrored to `drafts` (kind `sale`) and restored only into a session already in `SALE` mode that lost its cart.
- A closed counter refuses `start_sale`, `add_item` and `take_payment` with `ShopClosed`, offers "dukaan khol doon?" and parks the open — never open the shop as a side effect of a refusal.

## Memory (agent notes)
- `agent_notes` is knowledge, never a transaction: `services/notes.py` is its only writer and it touches no stock, money, price or supplier. Append-only — `forget` sets `status='deleted'`; the same fact said twice is one active row.
- Recall is hybrid and portable: Postgres full-text plus a stored embedding compared by SQL `cosine_similarity`, fused by reciprocal rank fusion. Supabase has no pgvector, so the vector is `double precision[]`; do not add an extension for it.
- A note still saves when the embedder fails and recall falls back to words; that, and a query that found nothing, are logged. A note carrying a phone number or a rate is put back to the model once as a record (`_record_left_out`).

## Suppliers (back office)
- The back office is the supplier channel only: `supplier_messages` is the thread per supplier, `services/supplier_channel.py` resolves who is on the other end, `backoffice/worker.py` drains the outbox. No LangGraph, no checkpoint table; do not reintroduce a second workflow engine.
- WhatsApp is transport, never understanding: `/api/whatsapp/webhook` (`providers/whatsapp.py`) takes the business number plus the sender's text, checks `X-Hub-Signature-256` when `WHATSAPP_APP_SECRET` is set, and `providers/translate.py` puts it in the owner's language before the model sees it.
- `WHATSAPP_TOKEN` and the Vault's `WHATSAPP_ACCESS_TOKEN` are one secret (`config.py` alias). A shop without WhatsApp configured loses no order: the dispatcher reports `skipped`.

## Product matching
- `services/inventory.find_product` matches whole words only: every spoken word must land on one name or alias (spelling expansions and one-letter slips via `WORD_MATCH_RATIO`), never a partial phrase.
- Between products that both cover the words the tightest key wins; equal scores raise `AmbiguousProduct`, which is a question the orchestrator parks and retries on the answer.
- No pg_trgm guessing in the product matcher; it accepted anything above 0.3 similarity.

## Registry hygiene
- Every `ToolSpec` is owned by one skill, offered on some turn, or listed in `HIDDEN_TOOLS` / `LEGACY_TOOLS`; `tests/test_agent_skills.py` fails otherwise.
- The mode→tool table in `app/engine/modes.py` is a permission table, not context, and governs shop setup only.

## Database exposure
- RLS is on every table with no permissive policy; `tests/test_ledger_khata.py::test_every_table_denies_the_public_keys_by_default` fails if a new table lacks it.
- `auth.uid()` policies and Supabase Auth do not exist yet; they are needed before a second shop is on the database.

## Tests
- A new write path ships with a test that reads the rows back (service-level, or API-level for paths the mock planner cannot phrase).
- `tests/` run against `meghna_test`; `apply_schema()` applies new migrations there first.
- Report a check as passing only after running it in the same task, with its command and result; otherwise write "Not verified:".
- Suite: `cd backend && ../.venv-check/bin/python -m pytest -q` (system `python3` has no pytest).
- Live gates on Azure: `--suite setup` (85 %/90 %), `--suite open` (80 %/90 %) and `--suite memory` (`evals/memory_cases.jsonl`, 40 conversations, 90 %/92 % — a wrong reading there spends money or loses a fact, so its bar is the highest). Supplier cases: `--suite open --only supplier`. One eval process at a time — two share `meghna_eval` and the second resets the demo shop under the first.
