-- The single durable draft: sale cart, catalogue batch, supplier order — one shape.
-- The sale cart stays in voice_sessions for the live turn (cheap, session-scoped); drafts is the
-- cross-restart, cross-channel home: a photo batch parked for the back office, an order edited by
-- voice then sent the next morning. One row per open draft per shop and kind, so a "haan" always
-- has exactly one thing to apply.
create table if not exists drafts (
  id uuid primary key default gen_random_uuid(),
  shop_id integer not null references shops(id) on delete cascade,
  kind varchar not null check (kind in ('sale', 'catalog_batch', 'supplier_order')),
  status varchar not null default 'open' check (status in ('open', 'confirmed', 'cancelled')),
  payload jsonb not null default '{}'::jsonb,
  created_by varchar not null default 'voice' check (created_by in ('voice', 'photo', 'worker')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists drafts_shop_open_idx on drafts (shop_id, kind) where status = 'open';

-- RLS deny-by-default, like every table.
alter table drafts enable row level security;
