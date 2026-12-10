"""Purchase service: a confirmed supplier invoice becomes stock, with totals computed here.

Every line is matched to a product in the shop before anything is written, so a single unknown
item refuses the whole invoice rather than half-recording it.
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Product, Purchase, PurchaseItem, Shop
from app.services import inventory
from app.services.errors import InvalidQuantity

logger = logging.getLogger(__name__)


def line_total_paise(quantity: int, unit_cost_paise: int) -> int:
    return quantity * unit_cost_paise


def record_purchase(
    db: Session,
    shop: Shop,
    *,
    supplier_name: str,
    invoice_number: str = "",
    lines: list[dict],
    source: str = "invoice",
    commit: bool = True,
) -> Purchase:
    """Write one purchase and its stock movements. The caller has already had the lines confirmed."""
    if source not in ("invoice", "manual"):
        raise InvalidQuantity(f"Unknown purchase source '{source}'")
    if not lines:
        raise InvalidQuantity("A purchase needs at least one line item")

    resolved: list[tuple[Product, int, int]] = []
    total_paise = 0
    for line in lines:
        quantity = int(line["quantity"])
        unit_cost_paise = int(line["unit_cost_paise"])
        if quantity <= 0:
            raise InvalidQuantity("Every line needs a quantity greater than zero")
        if unit_cost_paise <= 0:
            raise InvalidQuantity("Every line needs a unit cost greater than zero")
        product = inventory.find_product(db, shop.id, str(line["product_name"]))
        resolved.append((product, quantity, unit_cost_paise))
        total_paise += line_total_paise(quantity, unit_cost_paise)

    purchase = Purchase(
        shop_id=shop.id,
        supplier_name=(supplier_name or "").strip()[:120],
        invoice_number=(invoice_number or "").strip()[:60],
        source=source,
        total_paise=total_paise,
    )
    db.add(purchase)
    db.flush()
    for product, quantity, unit_cost_paise in resolved:
        db.add(
            PurchaseItem(
                purchase_id=purchase.id,
                product_id=product.id,
                quantity=quantity,
                unit_cost_paise=unit_cost_paise,
                line_total_paise=line_total_paise(quantity, unit_cost_paise),
            )
        )
        inventory.record_stock(
            db,
            product,
            delta=quantity,
            reason="purchase",
            note=f"invoice {purchase.invoice_number}".strip(),
        )
    if commit:
        db.commit()
        db.refresh(purchase)
    else:
        db.flush()
    logger.info(
        "purchase id=%s supplier=%s lines=%s total_paise=%s",
        purchase.id,
        purchase.supplier_name,
        len(resolved),
        total_paise,
    )
    return purchase


def recent(db: Session, shop_id: int, limit: int = 10) -> list[Purchase]:
    return list(
        db.scalars(
            select(Purchase)
            .where(Purchase.shop_id == shop_id)
            .options(joinedload(Purchase.items))
            .order_by(Purchase.created_at.desc(), Purchase.id.desc())
            .limit(limit)
        ).all()
    )
