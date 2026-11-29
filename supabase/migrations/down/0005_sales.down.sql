-- Rolls back 0005_sales.sql.

alter table if exists khata_entries drop column if exists sale_id;

drop table if exists sale_items;
drop table if exists sales;

-- The legacy per-line table comes back under its old name, with its rows.
do $do$
begin
    if to_regclass('public.sales_legacy') is null then
        raise notice 'sales_legacy is gone; nothing to restore';
    elsif to_regclass('public.sales') is not null then
        raise notice 'public.sales already exists; left sales_legacy in place';
    else
        alter table sales_legacy rename to sales;
    end if;
end;
$do$;

do $do$
begin
    if to_regclass('public.schema_migrations') is not null then
        execute 'delete from schema_migrations where filename = ''0005_sales.sql''';
    end if;
end;
$do$;
