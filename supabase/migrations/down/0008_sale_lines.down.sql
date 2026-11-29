-- Rolls back 0008_sale_lines.sql.

drop view if exists sale_lines;

do $do$
begin
    if to_regclass('public.schema_migrations') is not null then
        execute 'delete from schema_migrations where filename = ''0008_sale_lines.sql''';
    end if;
end;
$do$;
