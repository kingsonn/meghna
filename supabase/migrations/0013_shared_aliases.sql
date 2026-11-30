-- Two products may share a spoken name: "chai" can mean tea masala or sugar, and the matcher then
-- asks which one instead of guessing (find_product raises AmbiguousProduct). The shop-wide unique
-- on (shop_id, alias_norm) from 0004 forbade that, so it becomes unique per product.
alter table product_aliases drop constraint if exists product_aliases_shop_id_alias_norm_key;

create unique index if not exists product_aliases_shop_product_alias_key
    on product_aliases (shop_id, product_id, alias_norm);
