-- Recall was answering a targeted question with every note the shop had. Two causes; this is the
-- second. The keyword vector was built with the 'simple' config, so "the", "is", "in" were indexed
-- as words: a question phrased as a sentence matched every English note with ts_rank 0. Nothing.
--
-- The 'english' config drops English stopwords from the document and leaves every other script
-- alone (Devanagari, Marathi and Hinglish words have no stemmer and pass through whole), so a
-- keyword hit now means a word the note actually carries.

alter table agent_notes drop column if exists search;
alter table agent_notes add column search tsvector
    generated always as (to_tsvector('english'::regconfig, coalesce(content, ''))) stored;

create index if not exists agent_notes_search_idx on agent_notes using gin (search);
