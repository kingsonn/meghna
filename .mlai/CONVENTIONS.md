# Conventions

## Guards (added after a mistake repeated)
- Before finishing, stop the servers and background commands you started; long-lived work goes in a job or the preview.
- Do not skip tests to make a run pass unless the task asks for it.
- Before calling UI work done, render it in the browser at 390px and 1280px and check overflow, clipped text, overlap and contrast.

## The agent (skills, queue, clarification)
- One plan may carry up to three steps; a write step is the last one and the rest of the queue is kept in `voice_sessions.plan_state`, so the "haan" turn finishes the sentence instead of dropping it. Never leave the queue only in process memory.
- A question the assistant asks is state (`session.pending_clarification`), not a new plan call: the next breath fills the slot, or picks a candidate by name or by place ("doosra wala" → `app/orchestrator/choice.py`).
- Trigger words live in each skill (`app/agent/skills/*.py`) and must be specific: a bare "नया"/"नवीन" made every new product open shop setup; a bare "जोड़ो"/"जोडा" made "ग्राहक जोड़ा" a catalogue job. New trigger, then the gate.
- Prompt: `static_block(language)` is the cacheable prefix and must come first, byte for byte; anything that changes per turn (skills, examples, setup, shop, tools) comes after. An example must validate against its tool's args model — `tests/test_prompt.py` checks all 54.
- Golden gate (`tests/test_agent_eval.py`, `tests/agent_cases.json`): 90 utterances, 30 per language, 30 multi-intent. Thresholds: skills ≥ 97 %, tool offered ≥ 95 %, multi-intent ≥ 90 %, and zero money writes offered where they must not be. A new trigger or mode change ships with a case.

## Money and the book
- Never write `ledger_entries` or `khata_entries` outside `app/services/ledger.py`.
- Every money move posts one balanced pair; never edit or delete a posted ledger row (post a reversing entry).
- A customer balance is the khata sum (`customer_balances` or `customers.outstanding_paise`), never `customers.credit_paise`, which is only a mirror for old readers.
- A new table that history hangs off gets `on delete cascade` from `shops`, or `seed.reset_demo_data` must delete it explicitly in FK order.
- The open sale bill is mirrored to `drafts` (kind `sale`) on every turn and restored only into a session already in `SALE` mode that lost its cart; a fresh idle session never inherits another bill.

## Product matching
- `services/inventory.find_product` matches whole words only: every spoken word must land on one name or alias (spelling expansions and one-letter slips allowed via `WORD_MATCH_RATIO`), never on a partial phrase. "gold biscuit" is not Parle-G just because "biscuit" is its alias.
- Between products that both cover the words, the tightest key wins, so "chawal" is Rice and "basmati chawal" is Basmati Rice. Equal scores raise `AmbiguousProduct`.
- `AmbiguousProduct` is a question, not an error: the orchestrator parks the candidates and retries the same tool on the answer.
- No pg_trgm guessing in the product matcher; it accepted anything above 0.3 similarity.

## Registry hygiene
- Every registered `ToolSpec` is owned by exactly one skill, offered by some mode, or listed in `HIDDEN_TOOLS` (camera-only) / `LEGACY_TOOLS`. `tests/test_agent_skills.py` fails otherwise.
- The mode→tool table in `app/engine/modes.py` is a permission table, not context: skills say what a job needs, modes say what the shop allows right now.

## Database exposure
- RLS is enabled on every table with no permissive policy (deny-by-default for the anon/authenticated Supabase keys). `tests/test_ledger_khata.py::test_every_table_denies_the_public_keys_by_default` fails if a new table is created without it.
- `auth.uid()` policies and Supabase Auth do not exist yet; they are required before a second shop is on the database.

## Tests
- A new write path ships with a test that reads the rows back (service-level for paths the mock planner cannot phrase, API-level otherwise).
- `tests/` run against `meghna_test`; `apply_schema()` applies any new migration there before the suite runs.
- Report a test, build or fix as passing only after running it in the same task; quote the command and its result, and write "Not verified:" otherwise.
