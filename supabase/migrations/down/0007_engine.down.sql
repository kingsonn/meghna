-- Rolls back 0007_engine.sql. Run by hand, in this order: 0007, 0006, 0005, 0004, each in down/.

drop view if exists customer_balances;
drop function if exists meghna_confirm_sale(bigint, text, bigint, text, jsonb, text);
drop function if exists meghna_record_khata_payment(bigint, text, bigint, bigint, text, text);
drop function if exists meghna_adjust_stock(bigint, text, bigint, integer, text, text);
drop function if exists meghna_confirm_purchase_order(bigint, text, bigint);
drop function if exists meghna_post_ledger(bigint, uuid, text, text, bigint, text, text, bigint, text);

drop table if exists events;
drop table if exists idempotency_keys;
drop table if exists proposals;

do $do$
begin
    if to_regclass('public.schema_migrations') is not null then
        execute 'delete from schema_migrations where filename = ''0007_engine.sql''';
    end if;
end;
$do$;
