"""Pack sizes: a spoken pack word turned into base units.

"Dozen" is arithmetic and never asks. A loose pack word ("peti", "carton") means a different count
in every shop, so the first time it is heard the owner is asked once, and `product_units` remembers
the answer for that shop.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ProductUnit

DOZEN = 12

_ALIASES: dict[str, str] = {
    "dozen": "dozen", "darjan": "dozen", "darzen": "dozen", "दर्जन": "dozen",
    "peti": "peti", "petti": "peti", "पेटी": "peti",
    "crate": "crate", "carton": "carton", "box": "box", "dabba": "box", "डिब्बा": "box",
    "bag": "bag", "bori": "bag", "बोरी": "bag",
}

# Units a pack can be counted in, so an answer like "12 bottle" keeps "bottle".
COUNT_UNITS = frozenset({"pc", "packet", "bottle", "box", "kg", "g", "litre", "ml", "pouch", "sachet"})


def pack_label(unit: str | None) -> str | None:
    """The canonical pack word, when the unit names a pack rather than a base unit."""
    if not unit:
        return None
    return _ALIASES.get(unit.strip().lower())


def fixed_factor(label: str) -> tuple[int, str] | None:
    """Packs whose count is the same everywhere; None means the shop must be asked once."""
    if label == "dozen":
        return DOZEN, "pc"
    return None


def factor_for(db: Session, shop_id: int, label: str) -> ProductUnit | None:
    return db.scalars(
        select(ProductUnit).where(ProductUnit.shop_id == shop_id, ProductUnit.label == label)
    ).first()


def remember(db: Session, shop_id: int, label: str, base_unit: str, factor: int) -> ProductUnit:
    row = factor_for(db, shop_id, label)
    if row is None:
        row = ProductUnit(shop_id=shop_id, label=label, base_unit=base_unit, factor=factor)
        db.add(row)
    else:
        row.base_unit = base_unit
        row.factor = factor
    db.flush()
    return row


def convert(quantity: int, label: str, factor: int, base_unit: str) -> tuple[int, str]:
    return quantity * factor, base_unit
