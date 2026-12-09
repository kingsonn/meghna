"""Startup probe for the database, and a one-line reason when it refuses.

An unreachable or malformed DATABASE_URL used to surface as a 90 second "container is unhealthy"
with nothing in the log to act on. `wait()` probes once before serving and raises with the fix in
the words of the failure, so the container exits visibly instead of answering 500 to every request.
"""

import logging
import time
from urllib.parse import urlsplit

from sqlalchemy import text

from app.config import get_settings
from app.db import engine

logger = logging.getLogger("app.db")


class DatabaseUnavailable(RuntimeError):
    """No connection after every startup attempt; the message names the fix."""


def target(dsn: str) -> str:
    """host:port/database of a DSN, never the credentials."""
    for prefix in ("postgresql+psycopg2://", "postgresql+psycopg://", "postgres://"):
        if dsn.startswith(prefix):
            dsn = "postgresql://" + dsn[len(prefix):]
            break
    try:
        parts = urlsplit(dsn)
        port = parts.port or 5432
    except ValueError:
        return "the configured database"
    return f"{parts.hostname or '?'}:{port}{parts.path or ''}"


def first_line(exc: BaseException | None) -> str:
    lines = str(exc).strip().splitlines() if exc is not None else []
    return lines[0] if lines else type(exc).__name__


_HINTS = (
    (
        "invalid sslmode",
        "the DATABASE_URL value runs into the next .env variable - one variable per line, "
        "with the URL ending at ?sslmode=require",
    ),
    (
        "network is unreachable",
        "that host is IPv6-only and Docker has no IPv6 route - use the Supabase pooler host "
        "(<region>.pooler.supabase.com) instead of db.<ref>.supabase.co",
    ),
    (
        "could not translate host name",
        "the host name does not resolve - check the DSN and this machine's DNS",
    ),
    (
        "password authentication failed",
        "wrong password, or a Supabase pooler user must be postgres.<project-ref>",
    ),
    (
        "tenant/user",
        "this Supabase project does not exist on that pooler - the pooler host must carry the "
        "project's own region (ap-south-1 is aws-0-ap-south-1.pooler.supabase.com) and the user "
        "must be postgres.<project-ref>",
    ),
    (
        "does not exist",
        "that user or database is missing on the server - the bundled compose database is "
        "user meghna, database meghna",
    ),
    ("connection refused", "nothing is listening there - check the port and that the database is up"),
    ("timeout", "the host did not answer in time - check the port is reachable from this machine"),
)


def hint(exc: BaseException | None) -> str:
    message = str(exc).lower()
    for needle, advice in _HINTS:
        if needle in message:
            return advice
    return "check DATABASE_URL: host, port, user, password and ?sslmode=require"


_PERMANENT = (
    "invalid sslmode",
    "password authentication failed",
    "does not exist",
    "could not translate host name",
    "tenant/user",
    "network is unreachable",
)


def permanent(exc: BaseException | None) -> bool:
    """True when retrying cannot help: the DSN or the credentials themselves are wrong."""
    message = str(exc).lower()
    return any(needle in message for needle in _PERMANENT)


def wait(attempts: int = 10, delay: float = 2.0) -> None:
    """Return once `select 1` answers; raise DatabaseUnavailable with the reason after the last try."""
    where = target(get_settings().database_url)
    last: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            with engine.connect() as conn:
                conn.execute(text("select 1"))
            logger.info("database %s answered", where)
            return
        except Exception as exc:  # noqa: BLE001 - a transient failure is retried, the last one is reported
            last = exc
            if permanent(exc):
                break
            if attempt < attempts:
                logger.warning("database %s not ready (%s/%s): %s", where, attempt, attempts, first_line(exc))
                time.sleep(delay)
    raise DatabaseUnavailable(
        f"database {where} is unreachable: {first_line(last)}\n"
        f"  fix: {hint(last)}\n"
        f"  DATABASE_URL comes from .env (one variable per line) or the host environment; "
        f"unset it to use the bundled compose database."
    ) from last
