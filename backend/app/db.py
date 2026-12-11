"""Database engine, session dependency and schema application."""

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
import threading

from typing import Callable, TypeVar

from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import SCHEMA_PATH, get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


_settings = get_settings()
# psycopg2's pre_ping costs a round trip on every checkout; over a pooler with ~150 ms RTT that was
# 0.5-0.7 s of a turn. The pool recycles instead, so a server-side timeout is the only way a
# connection goes bad between checkouts.
engine = create_engine(
    _settings.database_url,
    pool_pre_ping=False,
    pool_recycle=_settings.db_pool_recycle_seconds,
    pool_size=_settings.db_pool_size,
    max_overflow=_settings.db_max_overflow,
    future=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

# One turn, one connection: `handle_turn` binds its session for the whole turn and everything that
# runs underneath it (ack audio, router spend, setup state, working memory) reuses it through here.
# Thread-local, not a context var: the turn is one synchronous call on one thread, and FastAPI runs a
# sync dependency and its endpoint on worker threads where a context token cannot be reset.
_bound = threading.local()


def current_session() -> Session | None:
    """The session bound to the turn running on this thread, if any."""
    return getattr(_bound, "db", None)


@contextmanager
def turn_scope(db: Session) -> Iterator[Session]:
    """Bind `db` as this thread's turn session for the duration of the block."""
    previous = getattr(_bound, "db", None)
    _bound.db = db
    try:
        yield db
    finally:
        _bound.db = previous


@contextmanager
def session_scope() -> Iterator[Session]:
    """The turn's session, or a short-lived one owned (and closed) by this block."""
    db = current_session()
    if db is not None:
        yield db
        return
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one transaction scope per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


_DOLLAR_TAG = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")


def _statements(path) -> list[str]:
    """Split one migration file on top-level semicolons.

    Comments, quoted strings, quoted identifiers and dollar-quoted function bodies are walked over,
    so the `;` separating statements inside a `$$ ... $$` body never ends a statement.
    """
    sql = path.read_text(encoding="utf-8")
    statements: list[str] = []
    buffer: list[str] = []
    index, length = 0, len(sql)
    while index < length:
        char = sql[index]
        if sql.startswith("--", index):
            newline = sql.find("\n", index)
            index = length if newline == -1 else newline
            buffer.append("\n")
            continue
        if sql.startswith("/*", index):
            depth, index = 1, index + 2
            while index < length and depth:
                if sql.startswith("/*", index):
                    depth, index = depth + 1, index + 2
                elif sql.startswith("*/", index):
                    depth, index = depth - 1, index + 2
                else:
                    index += 1
            buffer.append(" ")
            continue
        if char in ("'", '"'):
            buffer.append(char)
            index += 1
            while index < length:
                current = sql[index]
                buffer.append(current)
                if current == char:
                    if index + 1 < length and sql[index + 1] == char:
                        buffer.append(sql[index + 1])
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == "$":
            tag = _DOLLAR_TAG.match(sql, index)
            if tag:
                end = sql.find(tag.group(0), tag.end())
                if end != -1:
                    stop = end + len(tag.group(0))
                    buffer.append(sql[index:stop])
                    index = stop
                    continue
        if char == ";":
            statement = "".join(buffer).strip()
            if statement:
                statements.append(statement)
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    trailing = "".join(buffer).strip()
    if trailing:
        statements.append(trailing)
    return statements


T = TypeVar("T")


def retry_once(db: Session, read: Callable[[], T]) -> T:
    """Run one read again if the pooled connection under it was closed while it sat idle.

    The pool is recycled rather than pre-pinged, so a server-side timeout on an idle connection
    reaches the first read as an `OperationalError` and a single lost link failed the whole turn
    (and the health check). SQLAlchemy invalidates the dead connection, so a rollback and one more
    attempt checks out a fresh one. Reads only: a write is never retried, so a dropped link can
    never post a sale twice.
    """
    try:
        return read()
    except OperationalError:
        logger.warning("a pooled connection died, retrying the read once", exc_info=True)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001 - the dead connection is what the rollback trips over
            pass
        return read()


def apply_schema() -> None:
    """Apply the supabase/migrations/*.sql files that have not been applied yet, in order.

    Applied files are recorded in `schema_migrations`, so a file runs once and old files never have
    to stay perfectly re-runnable after a later migration reshapes what they touched. A database
    that predates the ledger but already has `shops` is treated as having 0001-0003 applied, which
    is how this project's history went; everything after that is applied and recorded normally.

    Function bodies are dollar-quoted, so statements are split by walking quotes and comments
    instead of splitting on every `;`.
    """
    paths = sorted(SCHEMA_PATH.parent.glob("*.sql"))
    with engine.begin() as conn:
        conn.execute(text(
            "create table if not exists schema_migrations ("
            " filename text primary key,"
            " applied_at timestamptz not null default now())"
        ))
        applied = set(conn.execute(text("select filename from schema_migrations")).scalars())
        if not applied and conn.execute(text("select to_regclass('public.shops') is not null")).scalar():
            baseline = [path.name for path in paths if path.name < "0004"]
            for name in baseline:
                conn.execute(
                    text("insert into schema_migrations (filename) values (:name) on conflict do nothing"),
                    {"name": name},
                )
            applied.update(baseline)
            logger.info("schema baseline recorded for %s", ", ".join(baseline))
        for path in paths:
            if path.name in applied:
                continue
            for statement in _statements(path):
                conn.execute(text(statement))
            conn.execute(
                text("insert into schema_migrations (filename) values (:name) on conflict do nothing"),
                {"name": path.name},
            )
            logger.info("schema applied from %s", path)
