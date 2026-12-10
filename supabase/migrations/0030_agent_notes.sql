-- Meghna 0030: the shop's remembered facts, append-only and searchable.
--
-- A note is knowledge, never a transaction: nothing here moves stock, money or a price. Facts are
-- never overwritten — a contradiction adds a row and the older one is deleted by id, so the log
-- stays auditable and a wrong "forget" is recoverable.
--
-- Hybrid search without an extension: the embedding is a plain `double precision[]` and cosine is
-- one SQL function, so the same query runs on Supabase (where pgvector exists) and on a Postgres
-- where it does not. Exact, not approximate — a shop's notes are hundreds, not millions. Keyword
-- matching uses the `simple` text config on purpose: it keeps Devanagari, Marathi and Hinglish
-- words as tokens, and no stemmer is needed for the languages this shop speaks.

create table if not exists agent_notes (
    id         bigserial primary key,
    shop_id    bigint not null references shops(id) on delete cascade,
    content    text not null,
    tags       text[] not null default '{}',
    embedding  double precision[],
    status     text not null default 'active' check (status in ('active', 'deleted')),
    created_at timestamptz not null default now(),
    deleted_at timestamptz
);

create index if not exists agent_notes_shop_idx on agent_notes (shop_id, status, created_at desc);

-- Every table in this schema denies the public keys by default; the API reaches it as the owner.
alter table agent_notes enable row level security;

do $$
begin
    -- `array_to_string` is only STABLE, so the tags cannot ride in this generated column; tags are
    -- matched as an array filter instead, and the keyword side indexes the words themselves.
    alter table agent_notes add column if not exists search tsvector
        generated always as (to_tsvector('simple'::regconfig, coalesce(content, ''))) stored;
exception
    when duplicate_column then null;
end
$$;

create index if not exists agent_notes_search_idx on agent_notes using gin (search);

create or replace function cosine_similarity(a double precision[], b double precision[])
returns double precision language sql immutable as $$
    select case
        when a is null or b is null or array_length(a, 1) is distinct from array_length(b, 1) then null
        else (
            select sum(x * y) / nullif(sqrt(sum(x * x)) * sqrt(sum(y * y)), 0)
            from unnest(a, b) as pairs(x, y)
        )
    end
$$;
