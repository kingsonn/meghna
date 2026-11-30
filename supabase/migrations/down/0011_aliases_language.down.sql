-- Rollback for 0011.

drop index if exists products_name_mr_trgm_idx;
drop index if exists products_name_hi_trgm_idx;
drop index if exists products_name_trgm_idx;

alter table shops drop column if exists preferred_language;
