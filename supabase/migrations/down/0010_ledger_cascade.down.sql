-- Rollback for 0010: restore the blanket append-only guard from 0004.

create or replace function meghna_ledger_append_only() returns trigger
language plpgsql as $fn$
begin
    raise exception 'ledger_entries is append-only; post a reversing entry instead'
        using errcode = 'check_violation';
end;
$fn$;
