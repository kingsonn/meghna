"""The parked read-back: one row per pending call, refreshed rather than duplicated."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text

from app.config import get_settings
from app.db import SessionLocal
from app.engine import proposals as proposal_store
from app.models import Proposal
from app.services import shops


def _shop_id(db) -> int:
    return shops.get_by_slug(db, get_settings().demo_shop_slug).id


def _pending_count(db, shop_id: int, stamp: str) -> int:
    return db.scalar(
        select(func.count(Proposal.id)).where(
            Proposal.shop_id == shop_id,
            Proposal.fingerprint == stamp,
            Proposal.status == "pending",
        )
    )


def test_a_read_back_that_expired_before_the_sweep_is_reused_not_duplicated():
    """Production shape: the shelf life ran out, nothing swept it, and the owner says it again.

    `proposals_pending_uidx` still holds the old row, so a second insert cannot land — the parked
    call has to be the same row, refreshed.
    """
    with SessionLocal() as db:
        shop_id = _shop_id(db)
        first = proposal_store.create(
            db,
            shop_id=shop_id,
            session_id="old-session",
            tool="close_shop",
            arguments={},
            reply="dukaan band kar doon?",
        )
        stamp = first.fingerprint
        db.execute(
            text("update proposals set expires_at = :past where id = :id"),
            {"past": datetime.now(timezone.utc) - timedelta(minutes=10), "id": first.id},
        )
        db.commit()

        again = proposal_store.create(
            db,
            shop_id=shop_id,
            session_id="new-session",
            tool="close_shop",
            arguments={},
            reply="dukaan band kar doon?",
        )

        assert again.id == first.id
        assert again.status == "pending"
        assert again.session_id == "new-session"
        assert again.expires_at > datetime.now(timezone.utc)
        assert _pending_count(db, shop_id, stamp) == 1


def test_a_read_back_that_was_already_answered_gets_a_fresh_row():
    """The unique index only covers pending rows: a confirmed one must not be revived by a reuse."""
    with SessionLocal() as db:
        shop_id = _shop_id(db)
        first = proposal_store.create(
            db,
            shop_id=shop_id,
            session_id="s1",
            tool="close_shop",
            arguments={},
            reply="dukaan band kar doon?",
        )
        proposal_store.resolve(db, first, "confirmed")

        again = proposal_store.create(
            db,
            shop_id=shop_id,
            session_id="s1",
            tool="close_shop",
            arguments={},
            reply="dukaan band kar doon?",
        )

        assert again.id != first.id
        assert db.get(Proposal, first.id).status == "confirmed"
        assert _pending_count(db, shop_id, again.fingerprint) == 1
