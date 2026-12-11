"""Supplier purchase orders and the delivery that closes them.

The back office proposes an order; the owner approves it; this service writes it. Stock moves only
when a delivery is recorded, and the delivery keeps ordered vs received per line so a short
delivery is a stored fact rather than a thing someone remembers.

Money is integer paise at the supplier's usual price; a line with no known cost never guesses.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Delivery,
    DeliveryItem,
    Product,
    PurchaseItem,
    PurchaseOrder,
    PurchaseOrderItem,
    Shop,
    Supplier,
    SupplierProduct,
)
from app.services import inventory
from app.services.errors import InvalidQuantity, SupplierNotFound

logger = logging.getLogger(__name__)


def supplier_cost(db: Session, shop_id: int, product: Product) -> tuple[Supplier | None, int]:
    """The supplier who sells this product and what they charge. Falls back to the last invoice
    price, because an old invoice is evidence and a guess is not."""
    row = db.execute(
        select(SupplierProduct, Supplier)
        .join(Supplier, Supplier.id == SupplierProduct.supplier_id)
        .where(SupplierProduct.shop_id == shop_id, SupplierProduct.product_id == product.id)
        .order_by(SupplierProduct.updated_at.desc())
        .limit(1)
    ).first()
    if row is not None:
        return row[1], row[0].usual_price_paise
    last = db.execute(
        select(PurchaseItem.unit_cost_paise, PurchaseItem.purchase_id)
        .where(PurchaseItem.product_id == product.id)
        .order_by(PurchaseItem.id.desc())
        .limit(1)
    ).first()
    if last is not None:
        supplier = db.execute(
            select(Supplier)
            .join(PurchaseOrder, PurchaseOrder.supplier_id == Supplier.id)
            .where(PurchaseOrder.shop_id == shop_id)
            .order_by(PurchaseOrder.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        return supplier, last[0]
    return None, 0


def build_lines(db: Session, shop_id: int, wanted: list[dict]) -> tuple[Supplier | None, list[tuple[Product, int, int]]]:
    """Turn "product -> quantity" wishes into order lines with a known cost and one supplier."""
    supplier: Supplier | None = None
    lines: list[tuple[Product, int, int]] = []
    for item in wanted:
        product = inventory.find_product(db, shop_id, str(item["product_name"]), active_only=False)
        if product is None:
            continue
        found_supplier, cost = supplier_cost(db, shop_id, product)
        if found_supplier is None or cost <= 0:
            continue
        if supplier is not None and found_supplier.id != supplier.id:
            continue
        supplier = found_supplier
        lines.append((product, int(item["quantity"]), cost))
    return supplier, lines


def create_draft(
    db: Session,
    shop: Shop,
    *,
    supplier: Supplier,
    lines: list[tuple[Product, int, int]] | list[dict],
    note: str = "",
    idempotency_key: str | None = None,
) -> PurchaseOrder:
    """Write one draft order. A line is either a product tuple or a free name the shelf has not got."""
    rows: list[dict] = []
    for line in lines:
        if isinstance(line, dict):
            rows.append(
                {
                    "product_id": line.get("product_id"),
                    "name": str(line.get("name") or "").strip(),
                    "unit": str(line.get("unit") or "").strip(),
                    "qty": int(line.get("qty") or line.get("quantity") or 0),
                    "cost": int(line.get("cost_paise") or line.get("unit_cost_paise") or 0),
                }
            )
        else:
            product, quantity, cost = line
            rows.append(
                {
                    "product_id": product.id,
                    "name": product.name,
                    "unit": product.unit or "",
                    "qty": int(quantity),
                    "cost": int(cost),
                }
            )
    if not rows:
        raise InvalidQuantity("A purchase order needs at least one line")
    order = PurchaseOrder(
        shop_id=shop.id,
        supplier_id=supplier.id,
        status="draft",
        total_paise=sum(row["qty"] * row["cost"] for row in rows),
        note=note[:200],
        idempotency_key=idempotency_key,
    )
    db.add(order)
    db.flush()
    for row in rows:
        db.add(
            PurchaseOrderItem(
                shop_id=shop.id,
                purchase_order_id=order.id,
                product_id=row["product_id"],
                name=row["name"],
                unit=row["unit"],
                ordered_qty=row["qty"],
                unit_cost_paise=row["cost"],
            )
        )
    db.commit()
    db.refresh(order)
    logger.info("purchase order %s drafted for supplier %s total_paise=%s", order.id, supplier.name, order.total_paise)
    return order


def send(db: Session, order: PurchaseOrder) -> PurchaseOrder:
    """Mark the order as sent to the supplier. The message itself is mocked (no WhatsApp yet), so
    this is the durable record that the order left the shop."""
    if order.status != "draft":
        return order
    order.status = "sent"
    order.sent_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(order)
    return order


def open_orders(db: Session, shop_id: int) -> list[PurchaseOrder]:
    return list(
        db.execute(
            select(PurchaseOrder)
            .where(PurchaseOrder.shop_id == shop_id, PurchaseOrder.status.in_(("draft", "sent", "confirmed")))
            .order_by(PurchaseOrder.id.desc())
        ).scalars()
    )


def receive(
    db: Session,
    shop: Shop,
    order: PurchaseOrder,
    *,
    received: dict[int, int] | None = None,
    note: str = "",
    stock: bool = True,
    commit: bool = True,
) -> Delivery:
    """Record what actually arrived. Missing quantities are stored as the discrepancy, never hidden.

    `stock=False` is for the bill path, where the purchase already moved the stock and this row is
    the delivery record only; counting it twice would double the shelf.
    """
    delivery = Delivery(shop_id=shop.id, purchase_order_id=order.id, note=note[:200])
    db.add(delivery)
    db.flush()
    from app.engine.idempotency import emit

    emit(db, shop_id=shop.id, event_type="supplier_delivery", payload={"delivery_id": delivery.id, "purchase_order_id": order.id})
    items = list(
        db.execute(select(PurchaseOrderItem).where(PurchaseOrderItem.purchase_order_id == order.id)).scalars()
    )
    for item in items:
        got = int((received or {}).get(item.product_id, item.ordered_qty))
        if got < 0:
            raise InvalidQuantity("A delivery cannot receive a negative quantity")
        db.add(
            DeliveryItem(
                shop_id=shop.id,
                delivery_id=delivery.id,
                po_item_id=item.id,
                product_id=item.product_id,
                ordered_qty=item.ordered_qty,
                received_qty=got,
                unit_cost_paise=item.unit_cost_paise,
            )
        )
        if got and stock:
            product = db.get(Product, item.product_id)
            inventory.receive_stock(db, product, quantity=got, note=f"purchase order {order.id}")
    order.status = "delivered"
    order.delivered_at = datetime.now(timezone.utc)
    if commit:
        db.commit()
        db.refresh(delivery)
    else:
        db.flush()
    return delivery


def discrepancies(db: Session, delivery: Delivery) -> list[dict]:
    rows = db.execute(
        select(DeliveryItem, Product.name)
        .join(Product, Product.id == DeliveryItem.product_id)
        .where(DeliveryItem.delivery_id == delivery.id)
    ).all()
    return [
        {"product": name, "ordered": item.ordered_qty, "received": item.received_qty}
        for item, name in rows
        if item.received_qty != item.ordered_qty
    ]


def supplier_by_name(db: Session, shop_id: int, name: str) -> Supplier:
    supplier = db.execute(
        select(Supplier).where(Supplier.shop_id == shop_id, Supplier.name.ilike(name.strip()))
    ).scalar_one_or_none()
    if supplier is None:
        raise SupplierNotFound(name, name=name)
    return supplier
