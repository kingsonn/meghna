-- Meghna: first-run setup. A shop is "ready" only after the owner has told Meghna what is on the
-- shelf, so the assistant can never sell from an empty catalog. Additive and safe on an existing db.

create table if not exists shop_setup (
    shop_id      bigint primary key references shops(id) on delete cascade,
    status       text not null default 'pending'
                 check (status in ('pending', 'collecting', 'ready')),
    items_count  integer not null default 0 check (items_count >= 0),
    summary      text not null default '',
    questions    jsonb not null default '[]'::jsonb,
    started_at   timestamptz not null default now(),
    completed_at timestamptz
);

-- Same posture as every other table: no row is readable without a policy that names it. The
-- backend connects as the table owner (service role), which bypasses RLS; the voice never touches
-- the database directly.
alter table shop_setup enable row level security;
