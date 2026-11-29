"""Layer 2, part three: the write-once guard and the outbox.

`run_once` is what makes a spoken "yes" safe to hear twice: phone audio retries, a doubled wake
word, a user tapping twice. The key is the proposal id, so the second "yes" for the same read-back
can never post the same sale, payment or delivery again.

The outbox (`emit`) is written in the same request as the domain change, and the back office reads
it later. Nothing in the live turn ever waits for a workflow.
"""

import json
import logging
from collections.abc import Callable
from typing import Any, TypeVar

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Event, IdempotencyKey
from app.services.errors import MeghnaError

logger = logging.getLogger(__name__)

T = TypeVar("T")


class WriteInFlight(MeghnaError):
    """A previous attempt holds the key but never stored a result: refuse rather than double-write."""

    code = "write_in_flight"


def run_once(db: Session, *, shop_id: int, key: str, scope: str, action: Callable[[], T]) -> tuple[T | None, bool]:
    """Run `action` at most once per (shop, key, scope). Returns (result, replayed)."""
    existing = db.execute(
        select(IdempotencyKey).where(IdempotencyKey.shop_id == shop_id, IdempotencyKey.key == key)
    ).scalar_one_or_none()
    if existing is not None:
        if existing.response is None:
            logger.warning("idempotency key %s held with no stored result", key)
            raise WriteInFlight("This change is already being applied")
        return existing.response, True

    try:
        db.add(IdempotencyKey(shop_id=shop_id, key=key, scope=scope, response=None))
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.execute(
            select(IdempotencyKey).where(IdempotencyKey.shop_id == shop_id, IdempotencyKey.key == key)
        ).scalar_one()
        return row.response, True

    try:
        result = action()
    except Exception:
        # The action failed as a whole: free the key so the owner can say "haan" again.
        db.rollback()
        db.execute(delete(IdempotencyKey).where(IdempotencyKey.shop_id == shop_id, IdempotencyKey.key == key))
        db.commit()
        raise

    stored = result.model_dump(mode="json") if hasattr(result, "model_dump") else result
    db.execute(
        update(IdempotencyKey)
        .where(IdempotencyKey.shop_id == shop_id, IdempotencyKey.key == key)
        .values(response=json.loads(json.dumps(stored, default=str)))
    )
    db.commit()
    return result, False


def emit(db: Session, *, shop_id: int, event_type: str, payload: dict[str, Any]) -> Event:
    """Add one outbox row. The caller's commit is the transaction boundary."""
    row = Event(shop_id=shop_id, event_type=event_type, payload=payload)
    db.add(row)
    return row
