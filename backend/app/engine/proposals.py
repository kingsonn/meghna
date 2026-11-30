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
) -> Proposal:
    """Park a validated call and return its row. Idempotent on (shop, tool, arguments)."""
    stamp = fingerprint(shop_id, tool, arguments)
    existing = db.execute(
        select(Proposal).where(
            Proposal.shop_id == shop_id,
            Proposal.fingerprint == stamp,
            Proposal.status == "pending",
            Proposal.expires_at > _now(),
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.reply = reply or existing.reply
        existing.expires_at = _now() + (ttl or LIVE_TTL)
        db.commit()
        return existing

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
        expires_at=_now() + (ttl or (BACKOFFICE_TTL if source == "backoffice" else LIVE_TTL)),
    )
    db.add(row)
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
