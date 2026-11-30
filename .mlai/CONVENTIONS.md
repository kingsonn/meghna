# Conventions

## Guards (added after a mistake repeated)
- Before finishing, stop the servers and background commands you started; long-lived work goes in a job or the preview.
- Do not skip tests to make a run pass unless the task asks for it.
- Before calling UI work done, render it in the browser at 390px and 1280px and check overflow, clipped text, overlap and contrast.

## Money and the book
- Never write `ledger_entries` or `khata_entries` outside `app/services/ledger.py`.
- Every money move posts one balanced pair; never edit or delete a posted ledger row (post a reversing entry).
- A customer balance is the khata sum (`customer_balances` or `customers.outstanding_paise`), never `customers.credit_paise`, which is only a mirror for old readers.
- A new table that history hangs off gets `on delete cascade` from `shops`, or `seed.reset_demo_data` must delete it explicitly in FK order.

## Product matching
- `services/inventory.find_product` matches whole words only: every spoken word must land on one name or alias (spelling expansions and one-letter slips allowed via `WORD_MATCH_RATIO`), never on a partial phrase. "gold biscuit" is not Parle-G just because "biscuit" is its alias.
- Between products that both cover the words, the tightest key wins, so "chawal" is Rice and "basmati chawal" is Basmati Rice. Equal scores raise `AmbiguousProduct`.
- No pg_trgm guessing in the product matcher; it accepted anything above 0.3 similarity.

## Database exposure
- RLS is enabled on every table with no permissive policy (deny-by-default for the anon/authenticated Supabase keys). `tests/test_ledger_khata.py::test_every_table_denies_the_public_keys_by_default` fails if a new table is created without it.
- `auth.uid()` policies and Supabase Auth do not exist yet; they are required before a second shop is on the database.

## Tests
- A new write path ships with a test that reads the rows back (service-level for paths the mock planner cannot phrase, API-level otherwise).
- `tests/` run against `meghna_test`; `apply_schema()` applies any new migration there before the suite runs.
- Report a test, build or fix as passing only after running it in the same task; quote the command and its result, and write "Not verified:" otherwise.
