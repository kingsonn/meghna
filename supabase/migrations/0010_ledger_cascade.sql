-- Meghna 0010: the ledger stays append-only, but a shop can still be removed.
--
-- `0004` blocked every UPDATE and DELETE on ledger_entries. Deleting a shop then failed, because
-- the foreign-key cascade deletes the ledger rows first and rows are still "in" a shop that the
-- database has already removed. The guard now lets a delete through only when its shop is gone:
-- everyday deletes still raise, updating a posted row still raises.

create or replace function meghna_ledger_append_only() returns trigger
language plpgsql as $fn$
begin
    if tg_op = 'DELETE' and not exists (select 1 from shops where id = old.shop_id) then
        return old;
    end if;

    raise exception 'ledger_entries is append-only; post a reversing entry instead'
        using errcode = 'check_violation';
end;
$fn$;
