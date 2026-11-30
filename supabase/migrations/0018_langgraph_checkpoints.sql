-- Phase 6: the back office runs as a LangGraph workflow, so each run keeps a checkpoint per node.
-- The tables are LangGraph's own shape (langgraph-checkpoint-postgres 1.x): four tables, no
-- foreign key to shops on purpose — a checkpoint must survive its shop, and deleting a shop with
-- cascaded runs must not fail on a blob table.

create table if not exists checkpoint_migrations (
    v integer primary key
);

create table if not exists checkpoints (
    thread_id text not null,
    checkpoint_ns text not null default '',
    checkpoint_id text not null,
    parent_checkpoint_id text,
    type text,
    checkpoint jsonb not null,
    metadata jsonb not null default '{}',
    primary key (thread_id, checkpoint_ns, checkpoint_id)
);

create table if not exists checkpoint_blobs (
    thread_id text not null,
    checkpoint_ns text not null default '',
    channel text not null,
    version text not null,
    type text not null,
    blob bytea,
    primary key (thread_id, checkpoint_ns, channel, version)
);

create table if not exists checkpoint_writes (
    thread_id text not null,
    checkpoint_ns text not null default '',
    checkpoint_id text not null,
    task_id text not null,
    idx integer not null,
    channel text not null,
    type text,
    blob bytea not null,
    primary key (thread_id, checkpoint_ns, checkpoint_id, task_id, idx),
    task_path text not null default ''
);

create index if not exists checkpoints_thread_id_idx on checkpoints (thread_id);
create index if not exists checkpoint_blobs_thread_id_idx on checkpoint_blobs (thread_id);
create index if not exists checkpoint_writes_thread_id_idx on checkpoint_writes (thread_id);

-- The thread a `workflow_runs` row continues on. Null for runs that finished before this migration.
alter table workflow_runs add column if not exists thread_id text;

-- Same exposure rule as every other table: RLS on, no permissive policy (see 0014).
alter table checkpoints enable row level security;
alter table checkpoint_blobs enable row level security;
alter table checkpoint_writes enable row level security;
alter table checkpoint_migrations enable row level security;

drop policy if exists checkpoints_no_public on checkpoints;
create policy checkpoints_no_public on checkpoints for all using (false) with check (false);
drop policy if exists checkpoint_blobs_no_public on checkpoint_blobs;
create policy checkpoint_blobs_no_public on checkpoint_blobs for all using (false) with check (false);
drop policy if exists checkpoint_writes_no_public on checkpoint_writes;
create policy checkpoint_writes_no_public on checkpoint_writes for all using (false) with check (false);
drop policy if exists checkpoint_migrations_no_public on checkpoint_migrations;
create policy checkpoint_migrations_no_public on checkpoint_migrations for all using (false) with check (false);

-- The worker writes a checkpoint and its run row together; the thread id is what a restart uses.
update workflow_runs set thread_id = 'workflow:' || id where thread_id is null;
