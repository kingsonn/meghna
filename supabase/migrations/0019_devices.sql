-- The prototype has no login: a browser is a shop. Each device id the app generates gets its own
-- shop, so two people trying the demo never see or edit each other's stock, sales or khata.

create table if not exists devices (
  device_id    text primary key,
  shop_id      bigint not null references shops(id) on delete cascade,
  created_at   timestamptz not null default now(),
  last_seen_at timestamptz not null default now()
);

create index if not exists devices_shop_idx on devices (shop_id);

alter table devices enable row level security;

-- A cart left open when the owner walks away must not swallow the next customer's order.
alter table voice_sessions add column if not exists cart_at timestamptz;
