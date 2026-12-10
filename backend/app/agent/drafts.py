"""The durable draft: one open row per (shop, kind), parked until a spoken "haan" applies it.

The sale cart already proved the pattern on the live session; this generalises it so a photo's
catalogue batch and a supplier order get the same treatment — survive a restart, be correctable
one line at a time, and never write until the read-back is confirmed.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Draft

KINDS = ("sale", "catalog_batch", "supplier_order", "add_supplier", "delivery_stock_in")


def get_open(db: Session, shop_id: int, kind: str) -> Draft | None:
    if kind not in KINDS:
        raise ValueError(f"unknown draft kind: {kind}")
    row = db.execute(
        select(Draft)
        .where(Draft.shop_id == shop_id, Draft.kind == kind, Draft.status == "open")
        .order_by(Draft.updated_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    return row


def put(
    db: Session,
    shop_id: int,
    kind: str,
    payload: dict,
    created_by: str = "voice",
) -> Draft:
    """Set the open draft's payload, creating the row on first use."""
    row = get_open(db, shop_id, kind)
    if row is None:
        row = Draft(shop_id=shop_id, kind=kind, payload=payload, created_by=created_by)
        db.add(row)
    else:
        row.payload = payload
        if created_by:
            row.created_by = created_by
    db.flush()
    return row


def mark(db: Session, shop_id: int, kind: str, status: str) -> Draft | None:
    """Close a draft as confirmed or cancelled; returns the row so the caller can log it."""
    row = get_open(db, shop_id, kind)
    if row is not None:
        row.status = status
        db.flush()
    return row


def payload_for(db: Session, shop_id: int, kind: str) -> dict:
    row = get_open(db, shop_id, kind)
    return dict(row.payload) if row else {}


def draft_id(db: Session, shop_id: int, kind: str) -> uuid.UUID | None:
    row = get_open(db, shop_id, kind)
    return row.id if row else None
