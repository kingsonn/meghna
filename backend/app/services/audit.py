"""Audit trail: one append-only row per write the voice made, for the plan/confirm loop and the owner."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Shop


def record(db: Session, shop: Shop, *, tool: str, status: str, summary: str, transcript: str = "") -> AuditLog:
    entry = AuditLog(
        shop_id=shop.id,
        tool=tool,
        status=status,
        summary=summary[:400],
        transcript=transcript[:400],
    )
    db.add(entry)
    db.commit()
    return entry


def recent(db: Session, shop_id: int, *, limit: int = 12) -> list[AuditLog]:
    return list(
        db.scalars(
            select(AuditLog).where(AuditLog.shop_id == shop_id).order_by(AuditLog.created_at.desc()).limit(limit)
        )
    )
