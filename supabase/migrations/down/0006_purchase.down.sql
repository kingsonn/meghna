-- Rolls back 0006_purchase.sql.

drop table if exists delivery_items;
drop table if exists deliveries;
drop table if exists po_items;
drop table if exists purchase_orders;

do $do$
begin
    if to_regclass('public.schema_migrations') is not null then
        execute 'delete from schema_migrations where filename = ''0006_purchase.sql''';
    end if;
end;
$do$;
