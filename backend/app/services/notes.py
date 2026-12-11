"""The shop's remembered facts: append-only rows, retired by id, found by meaning and by words.

A note is knowledge, never a transaction. Nothing here touches stock, money, a price or a supplier;
those have their own ledgers, and `tools.py` says so to the model in as many words. What lives here
is what the owner chose to tell the shop to remember — a supplier's habit, where a thing is kept,
a rule she works by.

Two writers, one reader, and the reader is what makes it feel alive:

- `remember` adds a row. A fact that contradicts an older one is a *new* row; the old one is only
  retired by `forget`, so the log of what the shop once believed survives a wrong memory.
- `recall` ranks active notes by a blend of meaning (embedding cosine) and words (tsvector rank).
  Either half can be missing and it still ranks: no embedding gives words alone, no matching words
  gives meaning alone. Every language the owner speaks is handled the same way — the words go in as
  they are, and the model that turns them into vectors was trained on all of them.
"""

from __future__ import annotations

import logging
import statistics
import unicodedata
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import AgentNote
from app.providers.embeddings import Embedder, get_embedder
from app.services.errors import NoteNotFound

logger = logging.getLogger(__name__)

# How the two halves are fused: reciprocal rank fusion. Each half ranks the candidates on its own,
# and a note scores by where it sits in each ranking — so a cosine that lives entirely in 0.78–0.87
# and a ts_rank that lives in 0.0–0.08 are compared by order, not by magnitude. No constant here is
# tied to a model, a language or a corpus size.
RRF_K = 10.0

# How far behind the best cosine still counts as "about the same thing". A small multilingual model
# keeps related texts inside a band about this wide, so a note more than this below the best one is
# not an answer at all — it is the nearest of the irrelevant.
SEMANTIC_FLOOR = 0.06

# Cosine scores are compressed: on this embedder an unrelated note still sits within a few points of
# the best one, which is how "where did I keep the spare bulbs" came back as every note the shop had.
# So the floor is measured against the shop's own spread — a note has to be a real outlier, not just
# the runner-up — instead of against a fixed distance from the best.
SEMANTIC_SIGMA = 1.5

# How far behind the best note still counts as "about the same thing", as a fraction of the best
# fused score. Keeps a shop of hundreds of notes from answering every question with something.
KEEP_RATIO = 0.55

_RECALL_COLUMNS = """
    select id, content, tags, created_at,
           coalesce(cosine_similarity(embedding, :vector), 0) as semantic,
           {keyword} as keyword
      from agent_notes
     where shop_id = :shop_id
       and status = 'active'
"""

_RECALL_SQL = text(_RECALL_COLUMNS.format(keyword="ts_rank_cd(search, :tsquery)"))

# A question with no words in it ("?" or an emoji) has no tsquery to rank with, and an empty
# tsquery is a syntax error in Postgres, not zero: that turn is ranked by meaning alone.
_RECALL_SQL_BY_MEANING = text(_RECALL_COLUMNS.format(keyword="0.0"))


# Words every question carries and no note answers. "Where did I keep the spare padlock keys?"
# matched a note about a scale because both hold "the": a stopword is not a topic.
_STOPWORDS = {
    # English
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "am", "do", "did", "does",
    "i", "me", "my", "we", "our", "you", "your", "it", "its", "of", "to", "in", "on", "at",
    "for", "with", "about", "and", "or", "but", "what", "which", "who", "where", "when", "how",
    "that", "this", "there", "here", "have", "has", "had", "can", "could", "will", "would",
    "should", "any", "some", "please", "tell", "said", "say", "know", "remember", "noted",
    # Hindi / Marathi (both scripts of the everyday words)
    "ka", "ki", "ke", "ko", "se", "mein", "me", "hai", "hain", "tha", "thi", "the", "ho",
    "kya", "kaun", "kahan", "kab", "kaise", "aur", "ya", "par", "bhi", "toh", "to", "jo",
    "क्या", "कौन", "कहां", "कहाँ", "कब", "कैसे", "का", "की", "के", "को", "से", "में", "मे",
    "है", "हैं", "था", "थी", "थे", "हो", "और", "या", "पर", "भी", "तो", "जो", "कुछ", "बताओ",
    "काय", "कोण", "कुठे", "केव्हा", "कसे", "आणि", "किंवा", "मध्ये", "आहे", "आहेत", "होते",
}


def _tsquery(query: str) -> str:
    """Every content word OR-ed, in the language it was said in.

    `plainto_tsquery` joins the words with AND, so "aata kaun deta hai" matched nothing at all. The
    words are split on whitespace and punctuation — a combining mark stays inside its word, so
    Devanagari, Marathi and Latin all keep whole words — and each is quoted so a stray operator
    cannot change the meaning. A word every question carries ("the", "kya", "में") is not a topic:
    OR-ed in, it matches every note that happens to hold it, so stopwords are dropped first.
    """
    words = [word for word in _words(query) if word.casefold() not in _STOPWORDS]
    if not words:
        return ""
    return " | ".join(f"'{word}'" for word in words)


def _words(text: str) -> list[str]:
    """The words of a query in any script: letters and digits, plus the marks that sit inside a word.

    Devanagari and the other Indic scripts write a vowel as a combining mark after the consonant, so
    splitting on "anything that is not a letter" cuts आटा into आट, क, न. A mark (Unicode category M)
    belongs to the word it follows; whitespace and punctuation end it.
    """
    words: list[str] = []
    current: list[str] = []
    for character in text or "":
        if character.isalnum() or unicodedata.category(character).startswith("M"):
            current.append(character)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return words


def _embed_passages(embedder: Embedder, texts: list[str]) -> list[list[float] | None]:
    try:
        return embedder.embed_passages(texts)
    except Exception as exc:  # noqa: BLE001 - a note is still worth storing without a vector
        logger.warning("embedding a note failed, keeping its words: %s", exc)
        return [None] * len(texts)


def remember(
    db: Session,
    shop_id: int,
    content: str,
    *,
    tags: list[str] | None = None,
    embedder: Embedder | None = None,
) -> AgentNote:
    """Add one fact. No read-back and no confirmation: a note changes nothing but what is known."""
    clean = " ".join((content or "").split())
    if not clean:
        raise NoteNotFound("there is nothing in that note to remember")
    # The same fact said twice is one fact: a "haan" after the save re-calls the tool with the same
    # words, and the shop should not end up holding it twice. The row already there is the answer.
    for note in db.scalars(
        select(AgentNote).where(AgentNote.shop_id == shop_id, AgentNote.status == "active")
    ):
        if " ".join(note.content.split()).casefold() == clean.casefold():
            return note
    embedder = embedder or get_embedder()
    vector = _embed_passages(embedder, [clean])[0]
    note = AgentNote(
        shop_id=shop_id,
        content=clean,
        tags=[tag.strip() for tag in (tags or []) if tag and tag.strip()][:8],
        embedding=[float(value) for value in vector] if vector else None,
    )
    db.add(note)
    db.commit()
    db.refresh(note)
    return note


def recall(
    db: Session,
    shop_id: int,
    query: str,
    *,
    limit: int = 5,
    embedder: Embedder | None = None,
) -> list[dict[str, Any]]:
    """Active notes ranked by meaning and by words, best first.

    An empty query is every recent note, which is what "what do you remember" means.
    """
    embedder = embedder or get_embedder()
    vector = None
    terms = " ".join((query or "").split())
    if terms:
        try:
            vector = embedder.embed_query(terms)
        except Exception as exc:  # noqa: BLE001 - words still answer when the model does not
            logger.warning("embedding the query failed, recall uses words only: %s", exc)
    words = _tsquery(terms)
    rows = db.execute(
        _RECALL_SQL if words else _RECALL_SQL_BY_MEANING,
        {"shop_id": shop_id, "tsquery": words or "", "vector": vector},
    ).mappings()
    scored = [
        {
            "id": row["id"],
            "content": row["content"],
            "tags": list(row["tags"] or []),
            "created_at": row["created_at"],
            "semantic": float(row["semantic"] or 0.0),
            "keyword": float(row["keyword"] or 0.0),
        }
        for row in rows
    ]
    if not scored:
        if terms:
            # A question the shop has no answer for: worth knowing, because it is either a fact
            # nobody remembered to save or a search the notes cannot reach.
            logger.info("recall found no note for %r in shop %s", terms, shop_id)
        return []
    if not terms:
        # Nothing asked: the newest facts are the answer, not the best-scoring ones.
        scored.sort(key=lambda row: row["created_at"], reverse=True)
        return [{**row, "score": 0.0} for row in scored[:limit]]

    top_semantic = max(row["semantic"] for row in scored)
    keyword_top = max(row["keyword"] for row in scored)

    by_semantic = sorted(scored, key=lambda row: row["semantic"], reverse=True)
    by_keyword = sorted(scored, key=lambda row: row["keyword"], reverse=True)
    for rank, row in enumerate(by_semantic):
        row["score"] = 1.0 / (RRF_K + rank)
    for rank, row in enumerate(by_keyword):
        row["score"] += 1.0 / (RRF_K + rank)

    # A note is a candidate only if it touched a word or really is nearest by meaning. Without this
    # every note gets a rank in both lists and so a fused score, and a question the shop never
    # answered would come back with the least-unrelated note as if it were the answer. The meaning
    # cut is the shop's own spread: the best note has to stand clear of the pack, not merely lead it.
    semantic_values = [row["semantic"] for row in scored]
    spread = statistics.pstdev(semantic_values) if len(semantic_values) > 1 else 0.0
    cutoff = max(top_semantic - SEMANTIC_FLOOR, statistics.fmean(semantic_values) + SEMANTIC_SIGMA * spread)
    scored = [row for row in scored if row["keyword"] > 0 or row["semantic"] >= cutoff]
    scored.sort(key=lambda row: (row["score"], row["created_at"]), reverse=True)
    return [{**row, "matched_words": row["keyword"] > 0} for row in scored[:limit]]


def word_hits(content: str, asked: str) -> int:
    """How many distinct words of the question this note actually carries.

    The ranking treats a hit on "the" the same as a hit on "timing"; choosing between two notes the
    owner offered needs the count, not the weight, so the note that shares more of her words wins.
    """
    words = {word.lower() for word in _words(asked) if len(word) > 1 and word.casefold() not in _STOPWORDS}
    text = content.lower()
    return sum(1 for word in words if word in text)


def forget(db: Session, shop_id: int, note_id: int) -> AgentNote:
    note = db.get(AgentNote, note_id)
    if note is None or note.shop_id != shop_id or note.status != "active":
        raise NoteNotFound("that note is not on the list any more")
    note.status = "deleted"
    note.deleted_at = func.now()
    db.commit()
    db.refresh(note)
    return note


def get(db: Session, shop_id: int, note_id: int) -> AgentNote | None:
    note = db.get(AgentNote, note_id)
    return note if note is not None and note.shop_id == shop_id and note.status == "active" else None


def active_count(db: Session, shop_id: int) -> int:
    return int(
        db.scalar(
            select(func.count(AgentNote.id)).where(
                AgentNote.shop_id == shop_id, AgentNote.status == "active"
            )
        )
        or 0
    )
