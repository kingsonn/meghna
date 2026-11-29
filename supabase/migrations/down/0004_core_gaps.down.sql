-- Rolls back 0004_core_gaps.sql.

-- Products were mirrored into inventory from the moment 0004 ran, so products.stock_qty already holds
-- the live level; dropping inventory loses no stock. Ledger rows are not restorable (append-only).
drop trigger if exists products_seed_inventory on products;
drop trigger if exists products_guard_stock on products;
drop trigger if exists inventory_sync_stock on inventory;
drop trigger if exists ledger_entries_no_update on ledger_entries;

drop function if exists meghna_seed_inventory_row();
drop function if exists meghna_guard_product_stock();
drop function if exists meghna_sync_stock_to_product();
drop function if exists meghna_ledger_append_only();

drop table if exists reply_templates;
drop table if exists ledger_entries;
drop table if exists payments;
drop table if exists khata_entries;
drop table if exists supplier_products;
drop table if exists inventory;
drop table if exists product_aliases;

drop index if exists price_history_product_idx;

alter table audit_log drop column if exists idempotency_key;
alter table audit_log drop column if exists after_state;
alter table audit_log drop column if exists before_state;
alter table audit_log drop column if exists action;
alter table audit_log drop column if exists actor;

alter table suppliers drop column if exists notes;
alter table products drop column if exists reorder_level;
alter table shops drop column if exists preferred_language;

-- pg_trgm is left installed: other objects may use it, and dropping an extension is not a rollback.

do $do$
begin
    if to_regclass('public.schema_migrations') is not null then
        execute 'delete from schema_migrations where filename = ''0004_core_gaps.sql''';
    end if;
end;
$do$;
