-- Meghna 0011: the brain's own tool surface needs a shop language and real alias matching.
--
--   * `shops.preferred_language` is what the shop speaks by default; `set_language` writes it and
--     every new session starts in it.
--   * `pg_trgm` turns `product_aliases` into a fuzzy index: an owner's "chini", "cheeni" and
--     "शक्कर" can all point at the same product even when the letters differ.
--   * trigram indexes on the product names themselves keep the voice path fast.

alter table shops add column if not exists preferred_language text not null default 'hi';

create extension if not exists pg_trgm;

create index if not exists products_name_trgm_idx
    on products using gin (lower(name) gin_trgm_ops);
create index if not exists products_name_hi_trgm_idx
    on products using gin (lower(name_hi) gin_trgm_ops);
create index if not exists products_name_mr_trgm_idx
    on products using gin (lower(name_mr) gin_trgm_ops);
