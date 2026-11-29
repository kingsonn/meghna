"""Database engine, session dependency and schema application."""

import logging
from collections.abc import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import SCHEMA_PATH, get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


_settings = get_settings()
engine = create_engine(_settings.database_url, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one transaction scope per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _statements(path) -> list[str]:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def apply_schema() -> None:
    """Apply every supabase/migrations/*.sql in order. Statements are plain DDL, so a split is safe.

    Migrations are additive (`create table if not exists`, `add column if not exists`), so the
    same files run on a fresh Supabase project and on a local database that already has 0001.
    """
    paths = sorted(SCHEMA_PATH.parent.glob("*.sql"))
    with engine.begin() as conn:
        for path in paths:
            for statement in _statements(path):
                conn.execute(text(statement))
            logger.info("schema applied from %s", path)
