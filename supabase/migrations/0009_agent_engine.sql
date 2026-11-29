-- Meghna 0009: the three-layer engine on Supabase, and working memory moved off Redis.
--
-- Decisions recorded here:
--   * Working memory is a table, not Redis. The agent's scratchpad (setup draft, last exchange) is
--     keyed like Redis was, but lives beside the data it describes: one database to back up, one
--     place to look when a turn resumes on another worker. Redis stays a supported backend for a
--     single-box deploy (MEMORY_BACKEND=redis), never the default.
--   * The live session owns a mode and a cart. The mode state machine (app/engine/modes.py) is the
--     only writer; a turn cannot call a tool its mode does not allow.
--   * A proposal is one row, whoever wrote it: `source='live'` from the voice turn, or
--     `source='backoffice'` from a workflow waiting in the owner's inbox. `workflow_thread_id`
--     points back at the workflow run that must resume when the owner answers.
--   * `workflow_runs` is the durable checkpoint of the back-office worker. A run records its step
--     and state after every transition, so a restarted worker resumes instead of redoing the work.

-- The scratchpad is expendable: it is not foreign-keyed to the shop, so a stale key can never block
-- a write and a key for a shop that was dropped can never resurrect one. The column is still there
-- for scoping and cleanup.
create table if not exists agent_memory (
    key        text primary key,
    shop_id    bigint,
    value      jsonb not null default '{}'::jsonb,
    expires_at timestamptz not null default now() + interval '180 minutes',
    updated_at timestamptz not null default now()
);

create index if not exists agent_memory_expires_idx on agent_memory (expires_at);
create index if not exists agent_memory_shop_idx on agent_memory (shop_id);

alter table voice_sessions add column if not exists mode text not null default 'IDLE';
alter table voice_sessions add column if not exists cart jsonb not null default '[]'::jsonb;
alter table voice_sessions add column if not exists proposal_id uuid;
alter table voice_sessions add column if not exists context jsonb not null default '{}'::jsonb;

alter table proposals add column if not exists source text not null default 'live';
alter table proposals add column if not exists action text not null default '';
alter table proposals add column if not exists workflow_thread_id text;
alter table proposals add column if not exists result jsonb;

do $guard$
begin
    alter table proposals add constraint proposals_source_chk check (source in ('live', 'backoffice'));
exception
    when duplicate_object then null;
end;
$guard$;

create index if not exists idx_proposals_thread on proposals (workflow_thread_id)
    where workflow_thread_id is not null;
create index if not exists idx_proposals_inbox on proposals (shop_id, created_at desc)
    where source = 'backoffice' and status = 'pending';

-- Retry bookkeeping for the outbox, so a workflow that crashes on one event is retried and, after
-- too many attempts, parked for a human instead of blocking the queue.
alter table events add column if not exists attempts integer not null default 0;
alter table events add column if not exists last_error text;

create table if not exists workflow_runs (
    id          text primary key,
    shop_id     bigint not null references shops (id) on delete cascade,
    workflow    text not null,
    status      text not null default 'running'
                check (status in ('running', 'waiting', 'done', 'failed')),
    step        text not null default '',
    state       jsonb not null default '{}'::jsonb,
    event_id    bigint references events (id) on delete set null,
    attempts    integer not null default 0,
    last_error  text,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now()
);

create index if not exists idx_workflow_runs_shop on workflow_runs (shop_id, created_at desc);
create index if not exists idx_workflow_runs_open on workflow_runs (status) where status in ('running', 'waiting');

-- The owner's inbox, ready for the back-office screen: one row per waiting recommendation.
create or replace view backoffice_inbox with (security_invoker = true) as
select p.id,
       p.shop_id,
       p.action,
       p.arguments,
       p.reply,
       p.workflow_thread_id,
       p.created_at,
       p.expires_at
  from proposals p
 where p.source = 'backoffice'
   and p.status = 'pending'
   and p.expires_at > now();

alter table workflow_runs enable row level security;
alter table agent_memory enable row level security;
