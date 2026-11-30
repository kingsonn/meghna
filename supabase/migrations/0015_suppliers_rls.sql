-- 0014 enables RLS on `suppliers`, but a database that applied 0014 before that line was added
-- recorded the filename and never ran the statement, leaving suppliers readable by any Supabase
-- key. `enable row level security` is idempotent, so this file re-asserts it for those databases
-- and is a no-op everywhere else. Same deny-by-default rule as the rest: no permissive policy.
alter table suppliers enable row level security;
