-- Row level security on the tables added after 0001 skipped it: audit_log, model_usage, orders,
-- order_items, price_history and supplier_payments were readable and writable by any Supabase key
-- that reached the database. Deny-by-default like the rest: RLS on, no permissive policy, so the
-- anon and authenticated keys see nothing. The backend is unaffected — it connects with a
-- privileged role, and a table's owner bypasses RLS unless the table also forces it.
--
-- auth.uid() policies and Supabase Auth are still to come before a second shop exists; this only
-- makes the default safe.
alter table audit_log enable row level security;
alter table model_usage enable row level security;
alter table orders enable row level security;
alter table order_items enable row level security;
alter table price_history enable row level security;
alter table supplier_payments enable row level security;
alter table suppliers enable row level security;
