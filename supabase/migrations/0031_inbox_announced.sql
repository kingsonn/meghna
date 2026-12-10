-- A supplier message is read out to the owner once: `announced_at` is when it was spoken.
-- Pending rows with no stamp are the ones still to be said aloud; the voice turn stamps them.
alter table proposals
    add column if not exists announced_at timestamptz;

-- The announce query is "pending back-office rows, unread, oldest first" on every idle turn.
create index if not exists proposals_unannounced_idx
    on proposals (shop_id, created_at)
    where source = 'backoffice' and status = 'pending' and announced_at is null;
