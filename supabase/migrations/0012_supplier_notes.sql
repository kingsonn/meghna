-- Meghna 0012: a supplier keeps notes the owner said out loud ("Gupta ji Monday aate hain").
--
-- The spec's data model has suppliers: name, phone, notes. `0001` created only the first two, so
-- `add_supplier`/`update_supplier` had nowhere to put the note. Empty string, not null, so the
-- tools' `notes.strip()` and the model's non-optional column agree.

alter table suppliers add column if not exists notes text not null default '';
