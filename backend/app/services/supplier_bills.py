"""A supplier's bill (parchi): read it, match it to the shelf, and write the delivery it describes.

Three steps, in this order, because each needs the one before it:
  1. `store_invoice` keeps what the vision model read, line by line, before the goods arrive;
  2. `match_items` says which lines are already products and which are new — never silently guessed;
  3. `commit` turns the reconciled lines into a purchase, stock, a supplier rate and one ledger
     pair, in one transaction. A half-written delivery would leave stock that no bill explains.

Cost changes go to `supplier_products` (the supplier's rate), not to the shelf price: the shop
decides what it sells for, and the read-back says so when a cost has overtaken that price.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Product,
    Purchase,
    PurchaseOrder,
    PurchaseOrderItem,
    Shop,
    Supplier,
    SupplierInvoice,
    SupplierProduct,
)
from app.services import catalog, inventory, ledger, purchases, supplier_orders
from app.services.errors import InvalidQuantity, MeghnaError, ProductNotFound

logger = logging.getLogger(__name__)


class RetailPriceNeeded(MeghnaError):
    """A bill line named something the shelf does not have, and a retail price is the owner's call."""

    code = "retail_price_needed"

    def __init__(self, product_name: str, unit_cost_paise: int = 0):
        super().__init__(f"{product_name} is new; what should it sell for?")
        self.product_name = product_name
        self.unit_cost_paise = unit_cost_paise


class InvoiceAlreadyReceived(MeghnaError):
    code = "invoice_received"

    def __init__(self, invoice_id: int):
        super().__init__("this bill was already entered")
        self.invoice_id = invoice_id


def store_invoice(
    db: Session,
    *,
    shop: Shop,
    supplier: Supplier,
    scan,
    message_id: int | None = None,
    raw_text: str = "",
) -> SupplierInvoice:
    """Keep one parsed bill. Re-reading the same message reuses the row instead of adding a twin."""
    existing = None
    if message_id is not None:
        existing = (
            db.execute(select(SupplierInvoice).where(SupplierInvoice.message_id == message_id))
            .scalars()
            .first()
        )
    if existing is not None:
        return existing
    items = []
    for line in scan.items:
        items.append(
            {
                "product_name": line.product_name[:120],
                "quantity": int(line.quantity),
                "unit_label": (line.unit_label or "")[:20],
                "unit_cost_paise": int(line.unit_cost_paise),
                "product_id": None,
            }
        )
    total = int(scan.total_paise) or sum(
        item["quantity"] * item["unit_cost_paise"] for item in items
    )
    invoice = SupplierInvoice(
        shop_id=shop.id,
        supplier_id=supplier.id,
        message_id=message_id,
        items=items,
        total_paise=total,
        status="awaiting_delivery",
        raw_text=(raw_text or "")[:4000],
    )
    db.add(invoice)
    db.commit()
    db.refresh(invoice)
    return invoice


def match_items(db: Session, shop_id: int, items: list[dict]) -> list[dict]:
    """Attach the catalogue product each bill line names, where the name resolves to exactly one."""
    matched = []
    for item in items:
        row = dict(item)
        row.setdefault("product_id", None)
        if row.get("product_id") is None:
            try:
                product = inventory.find_product(db, shop_id, str(row.get("product_name", "")))
            except (ProductNotFound, MeghnaError):
                product = None
            if product is not None:
                row["product_id"] = product.id
                row["matched_name"] = product.name
        matched.append(row)
    return matched


def annotate(db: Session, invoice: SupplierInvoice) -> list[dict]:
    """The bill's lines with today's shelf price, so the owner can see a cost that overtook it."""
    lines = match_items(db, invoice.shop_id, list(invoice.items or []))
    for line in lines:
        product = db.get(Product, line["product_id"]) if line.get("product_id") else None
        line["price_paise"] = product.price_paise if product else 0
        line["unit"] = product.unit if product else (line.get("unit_label") or "")
    return lines


def _po_for_invoice(db: Session, shop: Shop, invoice: SupplierInvoice, supplier: Supplier) -> PurchaseOrder:
    """The order a delivery hangs off. A bill that arrives without one becomes its own order row."""
    if invoice.purchase_order_id:
        order = db.get(PurchaseOrder, invoice.purchase_order_id)
        if order is not None:
            return order
    existing = (
        db.execute(
            select(PurchaseOrder)
            .where(
                PurchaseOrder.shop_id == shop.id,
                PurchaseOrder.supplier_id == supplier.id,
                PurchaseOrder.status.in_(("sent", "confirmed")),
            )
            .order_by(PurchaseOrder.created_at.desc())
        )
        .scalars()
        .first()
    )
    if existing is not None:
        invoice.purchase_order_id = existing.id
        db.flush()
        return existing
    order = PurchaseOrder(
        shop_id=shop.id,
        supplier_id=supplier.id,
        status="sent",
        total_paise=int(invoice.total_paise or 0),
        dispatch_status="skipped",
        note=f"bill #{invoice.id}",
    )
    db.add(order)
    db.flush()
    for line in invoice.items or []:
        if not line.get("product_id"):
            continue
        db.add(
            PurchaseOrderItem(
                shop_id=shop.id,
                purchase_order_id=order.id,
                product_id=int(line["product_id"]),
                ordered_qty=int(line["quantity"]),
                unit_cost_paise=int(line.get("unit_cost_paise") or 0),
            )
        )
    db.flush()
    invoice.purchase_order_id = order.id
    return order


def commit(
    db: Session,
    *,
    shop: Shop,
    supplier: Supplier,
    invoice: SupplierInvoice,
    lines: list[dict],
    note: str = "",
) -> dict:
    """Write the delivery the owner confirmed: purchase, stock, supplier rates, one ledger pair.

    `lines` are the received quantities after corrections, each with a real `product_id` and a
    positive `unit_cost_paise`. A new product is created with its retail price before this call, so
    by here every line is a product the shop sells.
    """
    if invoice.status != "awaiting_delivery":
        raise InvoiceAlreadyReceived(invoice.id)
    if not lines:
        raise InvalidQuantity("A delivery needs at least one line")
    resolved: list[dict] = []
    for line in lines:
        product_id = line.get("product_id")
        quantity = int(line.get("quantity") or 0)
        cost = int(line.get("unit_cost_paise") or 0)
        if not product_id:
            raise RetailPriceNeeded(str(line.get("product_name") or ""), cost)
        if quantity <= 0:
            raise InvalidQuantity("Every line needs a quantity greater than zero")
        if cost <= 0:
            raise InvalidQuantity("Every line needs a rate from the bill")
        resolved.append({"product_id": int(product_id), "quantity": quantity, "unit_cost_paise": cost})

    order = _po_for_invoice(db, shop, invoice, supplier)
    total_paise = sum(line["quantity"] * line["unit_cost_paise"] for line in resolved)
    by_id = {row["product_id"]: row for row in resolved}

    purchase_lines = []
    for line in resolved:
        product = db.get(Product, line["product_id"])
        if product is None:
            raise ProductNotFound(f"product {line['product_id']} is gone")
        purchase_lines.append(
            {
                "product_name": product.name,
                "quantity": line["quantity"],
                "unit_cost_paise": line["unit_cost_paise"],
            }
        )
    purchase = purchases.record_purchase(
        db,
        shop,
        supplier_name=supplier.name,
        invoice_number="",
        lines=purchase_lines,
        source="invoice",
        commit=False,
    )
    ledger.post(
        db,
        shop_id=shop.id,
        debit_account="purchases",
        credit_account="supplier_khata",
        amount_paise=total_paise,
        memo=f"{supplier.name} ka bill #{invoice.id}",
        ref_type="supplier_invoice",
        ref_id=invoice.id,
        key=f"supplier_invoice:{invoice.id}",
    )

    received = {line["product_id"]: line["quantity"] for line in resolved}
    supplier_orders.receive(
        db,
        shop,
        order,
        received=received,
        note=note or f"bill #{invoice.id}",
        stock=False,
        commit=False,
    )
    for line in resolved:
        _remember_rate(db, shop_id=shop.id, supplier_id=supplier.id, line=line)

    invoice.status = "received"
    invoice.total_paise = total_paise
    invoice.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(invoice)
    logger.info(
        "supplier invoice received shop=%s supplier=%s lines=%s total_paise=%s",
        shop.id,
        supplier.id,
        len(resolved),
        total_paise,
    )
    return {
        "invoice_id": invoice.id,
        "purchase_id": purchase.id,
        "purchase_order_id": order.id,
        "total_paise": total_paise,
        "lines": len(resolved),
        "supplier": supplier.name,
        "products": [db.get(Product, line["product_id"]).name for line in resolved],
        "by_id": list(by_id),
    }


def _remember_rate(db: Session, *, shop_id: int, supplier_id: int, line: dict) -> None:
    """The rate on this bill is what this supplier charges for this product from now on."""
    row = (
        db.execute(
            select(SupplierProduct).where(
                SupplierProduct.shop_id == shop_id,
                SupplierProduct.supplier_id == supplier_id,
                SupplierProduct.product_id == line["product_id"],
            )
        )
        .scalars()
        .first()
    )
    if row is None:
        db.add(
            SupplierProduct(
                shop_id=shop_id,
                supplier_id=supplier_id,
                product_id=line["product_id"],
                usual_price_paise=line["unit_cost_paise"],
            )
        )
        return
    row.usual_price_paise = line["unit_cost_paise"]
    row.updated_at = datetime.now(timezone.utc)


def create_new_product(
    db: Session, shop: Shop, *, name: str, retail_price_paise: int, unit: str = "pc"
) -> Product:
    """A bill line the shelf never had. The retail price is the owner's, asked one line at a time."""
    return catalog.add_product(
        db, shop, name=name, price_paise=int(retail_price_paise), stock_qty=0, unit=unit or "pc"
    )


def margin_warning(db: Session, shop_id: int, line: dict) -> str:
    """A sentence when the bill's rate has met or passed what the shop sells it for."""
    product = db.get(Product, line["product_id"]) if line.get("product_id") else None
    if product is None or not line.get("unit_cost_paise"):
        return ""
    if line["unit_cost_paise"] >= product.price_paise:
        return (
            f"{product.name}: lagat ₹{line['unit_cost_paise'] / 100:,.0f}, bikri ₹{product.price_paise / 100:,.0f}"
        )
    return ""
