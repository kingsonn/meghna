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
- A new table that history hangs off gets `on delete cascade` from `shops`, or
- Before calling UI work done, render it in the browser at 390px and 1280px and check overflow, clipped text, overlap and contrast.
