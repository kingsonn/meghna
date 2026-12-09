-- The counter opens and closes. A closed shop keeps its books; it just refuses new sales until the
-- owner opens it again. `shops.is_open` is the permission, not a display flag.
alter table if exists shops
    add column if not exists is_open boolean not null default true;
alter table if exists shops
    add column if not exists opened_at timestamptz;
alter table if exists shops
    add column if not exists closed_at timestamptz;

-- A pack word the owner uses ("peti", "carton") and how many base units it holds in this shop.
-- Learned once, so the next "2 peti" is 24 bottles without asking again.
create table if not exists product_units (
    id bigserial primary key,
    shop_id bigint not null references shops(id) on delete cascade,
    label text not null,
    base_unit text not null default 'pc',
    factor integer not null check (factor > 0),
    created_at timestamptz not null default now(),
    unique (shop_id, label)
);
create index if not exists product_units_shop_idx on product_units (shop_id);

-- Deny-by-default for the public keys, like every other table (tests/test_ledger_khata.py).
alter table product_units enable row level security;
