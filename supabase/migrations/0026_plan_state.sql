-- The rest of a multi-intent turn: when a write step parks the queue, the steps after it are kept
-- here so "haan" finishes the sentence the owner started instead of dropping the remaining jobs.
-- Same row as the pending intent, so the resume survives a restart, a deploy or another worker.
alter table if exists voice_sessions
    add column if not exists plan_state jsonb;
