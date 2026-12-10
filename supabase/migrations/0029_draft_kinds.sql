-- Meghna 0029: two more durable drafts.
--
-- `add_supplier` holds a name whose number the owner has not said yet, so a half-added supplier is
-- not written and the strict gate is not a dead end. `delivery_stock_in` holds a received delivery
-- while the owner answers the one question a bill cannot answer: what a new item sells for.

alter table drafts drop constraint if exists drafts_kind_check;
alter table drafts add constraint drafts_kind_check
    check (kind in ('sale', 'catalog_batch', 'supplier_order', 'add_supplier', 'delivery_stock_in'));
