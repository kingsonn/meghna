-- voice_sessions.proposal_id holds proposal id text written by SQLAlchemy
-- (models.py declares String); 0009 created it as uuid, which rejects every insert.
alter table voice_sessions
  alter column proposal_id type varchar using proposal_id::text;
