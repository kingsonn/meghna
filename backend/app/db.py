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


def apply_schema() -> None:
    """Apply supabase/migrations/0001_init.sql. Statements are plain DDL, so a split is safe."""
    lines = [
        line for line in SCHEMA_PATH.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")
    ]
    statements = [part.strip() for part in "\n".join(lines).split(";")]
    with engine.begin() as conn:
        for statement in statements:
            if statement:
                conn.execute(text(statement))
    logger.info("schema applied from %s", SCHEMA_PATH)
