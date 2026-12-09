# Conventions

## Guards (added after a mistake repeated)
- Before finishing, stop the servers and background commands you started; long-lived work goes in a job or the preview.
- Do not skip tests to make a run pass unless the task asks for it.
- Before calling UI work done, render it in the browser at 390px and 1280px and check overflow, clipped text, overlap and contrast.
- A sentence that names the counter ("dukaan band kar do", "dukan khol do") is a command, not the assistant winding down and not a yes: `COUNTER_WORDS` in `orchestrator.py` skips both the closing-phrase check and the yes/no steer. Without it, "band kar **do**" matched the yes-word list and the turn answered "हाँ, बोलिए".
- Any timestamp compared with `sales.created_at` comes from the database clock (`select func.now()`), never Python's `datetime.now()`: Postgres `now()` is the transaction start, so a Python stamp at `set_open` landed *after* a sale written in the same transaction and the close of day under-counted.
- Pack words and verb particles belong in `spoken._UNITS` / `_PARTICLES`: "daal do" once priced a line at ₹2 (the "do"), and "peti" once became part of the product name instead of a unit.
- The counter state is derived, never stored twice: `services/lifecycle.py` reads `shop_setup`, the catalogue and `shops.is_open`, and `day_totals()` sums `sales` since `opened_at`. Do not add a `shop_days` totals table; it would drift from the ledger.

## The agent (skills, queue, clarification)
- One plan may carry up to three steps; a write step is the last one and the rest of the queue is kept in `voice_sessions.plan_state`, so the "haan" turn finishes the sentence instead of dropping it. Never leave the queue only in process memory.
- A question the assistant asks is state (`session.pending_clarification`), not a new plan call: the next breath fills the slot, or picks a candidate by name or by place ("doosra wala" → `app/orchestrator/choice.py`). The setup batch's open question rides in the `catalog_batch` draft (`app/agent/slots.py`), so a parked batch survives a restart.
- Trigger words live in each skill (`app/agent/skills/*.py`) and must be specific: a bare "नया"/"नवीन" made every new product open shop setup; a bare "जोड़ो"/"जोडा" made "ग्राहक जोड़ा" a catalogue job. New trigger, then the gate.
- Understanding comes from the model, never from a phrase list. A word-membership gate ("yes" words, closing words, money words) reads the words and misses the meaning — a paraphrase, a dialect, and every new language costs another list. The model returns `reading` (command / confirm / reject / close / greeting / question) and the orchestrator acts on that; add a language, not a word.
- A plan that reads the turn as `command` and calls no tool parks nothing, so the owner's next "haan" has nothing to confirm. `_plan_turn` asks the model once more with that said plainly; only a second call that still calls nothing is treated as an answer.
- Prompt: `static_block(language)` is the cacheable prefix and must come first, byte for byte; anything that changes per turn (skills, examples, setup, shop, tools) comes after. An example must validate against its tool's args model — `tests/test_prompt.py` checks all 54, and exactly two examples per skill.
- Shop setup alone is gated by the mode table (`engine/modes.py`): every other turn is shown every non-setup skill tool, and `_permits()` lets a turn run any tool a non-setup skill owns. Intent, not the mode, decides there.

## Money and the book
- Never write `ledger_entries` or `khata_entries` outside `app/services/ledger.py`.
- Every money move posts one balanced pair; never edit or delete a posted ledger row (post a reversing entry).
- A customer balance is the khata sum (`customer_balances` or `customers.outstanding_paise`), never `customers.credit_paise`, which is only a mirror for old readers.
- A new table that history hangs off gets `on delete cascade` from `shops`, or `seed.reset_demo_data` must delete it explicitly in FK order.
- The open sale bill is mirrored to `drafts` (kind `sale`) on every turn and restored only into a session already in `SALE` mode that lost its cart; a fresh idle session never inherits another bill.
- A closed counter keeps its books and refuses new work: `start_sale`, `add_item` and `take_payment` raise `ShopClosed`, the reply offers "dukaan khol doon?", and the open is parked for the next "haan" — never open the shop as a side effect of a refusal.

## Product matching
- `services/inventory.find_product` matches whole words only: every spoken word must land on one name or alias (spelling expansions and one-letter slips allowed via `WORD_MATCH_RATIO`), never on a partial phrase. "gold biscuit" is not Parle-G just because "biscuit" is its alias.
- Between products that both cover the words, the tightest key wins, so "chawal" is Rice and "basmati chawal" is Basmati Rice. Equal scores raise `AmbiguousProduct`.
- `AmbiguousProduct` is a question, not an error: the orchestrator parks the candidates and retries the same tool on the answer.
- No pg_trgm guessing in the product matcher; it accepted anything above 0.3 similarity.

## Registry hygiene
- Every registered `ToolSpec` is owned by exactly one skill, is offered on some turn, or is listed in `HIDDEN_TOOLS` (camera-only) / `LEGACY_TOOLS`. `tests/test_agent_skills.py` fails otherwise.
- The mode→tool table in `app/engine/modes.py` is a permission table, not context, and it governs shop setup only: skills say what a job needs, the mode says which of those the setup flow may run right now. Post-setup turns are shown every non-setup tool and checked by `_permits()`, not by the table.

## Database exposure
- RLS is enabled on every table with no permissive policy (deny-by-default for the anon/authenticated Supabase keys). `tests/test_ledger_khata.py::test_every_table_denies_the_public_keys_by_default` fails if a new table is created without it.
- `auth.uid()` policies and Supabase Auth do not exist yet; they are required before a second shop is on the database.

## Tests
- A new write path ships with a test that reads the rows back (service-level for paths the mock planner cannot phrase, API-level otherwise).
- `tests/` run against `meghna_test`; `apply_schema()` applies any new migration there before the suite runs.
- Report a test, build or fix as passing only after running it in the same task; quote the command and its result, and write "Not verified:" otherwise.
- On the workspace VM there is no sudo and the packaged cluster is owned by `postgres`: run a user-owned cluster (`initdb -D /tmp/pgdata -U postgres --auth=trust`, `pg_ctl -D /tmp/pgdata -o "-p 5432" -l /tmp/pg.log start`, `createdb meghna_test`) and the suite as `cd backend && ../.venv-check/bin/python -m pytest -q`; system `python3` has no pytest.
- Open-shop gate: `backend/evals/open_cases.jsonl` (32 natural conversations, hi/mr/en/hinglish, tagged, 15-case regression slice) run by `../.venv-check/bin/python ../scripts/eval_intent.py --suite open` against live Azure. Checks read the database, not the reply alone. Thresholds: 80 % of conversations, 90 % of the regression slice. Shop setup keeps its own gate: `--suite setup`, `backend/evals/setup_cases.jsonl`, 85 % / 90 %.
