"""Layer 2, part two: proposals.

A write is never executed on the turn that heard it. The engine reads the change back, stores the
validated call as one row, and says a fixed sentence: "do kilo cheeni, 120 rupaye, likh doon?" Only
a later "yes" runs the write, and only against that row.

One table, two sources:
  * `source='live'`    the owner's spoken turn, answered on the next turn (2 minute shelf life);
  * `source='backoffice'` a workflow's recommendation in the inbox (3 days, answered whenever).

The fingerprint (shop, tool, canonical arguments) is what a replayed phone turn collides with: a
second identical read-back reuses the pending row instead of creating a twin.
"""

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Proposal

LIVE_TTL = timedelta(minutes=2)
BACKOFFICE_TTL = timedelta(hours=24)


def fingerprint(shop_id: int, tool: str, arguments: dict) -> str:
    canonical = json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(f"{shop_id}:{tool}:{canonical}".encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create(
    db: Session,
    *,
    shop_id: int,
    session_id: str | None,
    tool: str,
    arguments: dict,
    reply: str,
    source: str = "live",
    action: str = "",
    workflow_thread_id: str | None = None,
    ttl: timedelta | None = None,
    supplier_id: int | None = None,
    source_ref: str | None = None,
) -> Proposal:
    """Park a validated call and return its row. Idempotent on (shop, tool, arguments).

    `proposals_pending_uidx` makes a pending row block its own fingerprint whether or not it has
    expired and whether or not `sweep` has caught up with it, so the lookup ignores the expiry: a
    row still pending is reused and refreshed, never inserted beside.
    """
    stamp = fingerprint(shop_id, tool, arguments)
    shelf_life = ttl or (BACKOFFICE_TTL if source == "backoffice" else LIVE_TTL)
    if source_ref:
        # One inbox row per supplier message, whatever it said twice: a Bill that was rejected once is
        # not offered again when the same webhook is reprocessed.
        parked = (
            db.execute(
                select(Proposal).where(Proposal.shop_id == shop_id, Proposal.source_ref == source_ref)
            )
            .scalars()
            .first()
        )
        if parked is not None:
            return parked
    existing = _pending(db, shop_id, stamp)
    if existing is not None:
        return _refresh(
            db, existing, session_id=session_id, reply=reply, ttl=shelf_life,
            action=action or tool, workflow_thread_id=workflow_thread_id,
        )

    row = Proposal(
        id=str(uuid.uuid4()),
        shop_id=shop_id,
        session_id=session_id,
        tool=tool,
        arguments=arguments,
        reply=reply,
        fingerprint=stamp,
        status="pending",
        source=source,
        action=action or tool,
        workflow_thread_id=workflow_thread_id,
        supplier_id=supplier_id,
        source_ref=source_ref,
        expires_at=_now() + shelf_life,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        # Another turn parked the same call between the lookup and the insert: take that row, and
        # leave the session usable (a failed flush otherwise poisons every later query in the turn).
        db.rollback()
        if source_ref:
            parked = (
                db.execute(
                    select(Proposal).where(Proposal.shop_id == shop_id, Proposal.source_ref == source_ref)
                )
                .scalars()
                .first()
            )
            if parked is not None:
                return parked
        twin = _pending(db, shop_id, stamp)
        if twin is None:
            raise
        return _refresh(
            db, twin, session_id=session_id, reply=reply, ttl=shelf_life,
            action=action or tool, workflow_thread_id=workflow_thread_id,
        )
    return row


def _pending(db: Session, shop_id: int, stamp: str) -> Proposal | None:
    return (
        db.execute(
            select(Proposal)
            .where(
                Proposal.shop_id == shop_id,
                Proposal.fingerprint == stamp,
                Proposal.status == "pending",
            )
            .order_by(Proposal.created_at.desc())
        )
        .scalars()
        .first()
    )


def _refresh(
    db: Session,
    row: Proposal,
    *,
    session_id: str | None,
    reply: str,
    ttl: timedelta,
    action: str = "",
    workflow_thread_id: str | None = None,
) -> Proposal:
    """The same call parked again: keep the row, re-point it at this turn and restart its shelf life."""
    row.reply = reply or row.reply
    row.session_id = session_id or row.session_id
    row.action = action or row.action
    row.workflow_thread_id = workflow_thread_id or row.workflow_thread_id
    row.expires_at = _now() + ttl
    db.commit()
    return row


def get(db: Session, shop_id: int, proposal_id: str) -> Proposal | None:
    row = db.get(Proposal, proposal_id)
    if row is None or row.shop_id != shop_id:
        return None
    return row


def is_live(row: Proposal) -> bool:
    return row.status == "pending" and row.expires_at > _now()


def resolve(db: Session, row: Proposal, status: str, result: dict | None = None) -> None:
    if status not in {"confirmed", "rejected", "expired"}:
        raise ValueError(f"unknown proposal status {status}")
    row.status = status
    row.resolved_at = _now()
    if result is not None:
        row.result = result
    db.commit()


def sweep(db: Session, shop_id: int) -> int:
    """Let the read-backs nobody answered fall off the shelf, so a stale "haan" cannot fire."""
    gone = db.execute(
        update(Proposal)
        .where(
            Proposal.shop_id == shop_id,
            Proposal.status == "pending",
            Proposal.expires_at <= _now(),
        )
        .values(status="expired", resolved_at=_now())
    ).rowcount
    db.commit()
    return gone


def pending_for_shop(db: Session, shop_id: int, *, source: str = "live") -> list[Proposal]:
    return list(
        db.execute(
            select(Proposal)
            .where(
                Proposal.shop_id == shop_id,
                Proposal.status == "pending",
                Proposal.source == source,
                Proposal.expires_at > _now(),
            )
            .order_by(Proposal.created_at.asc())
        ).scalars()
    )
