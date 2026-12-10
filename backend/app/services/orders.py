"""Customer orders taken by voice, and supplier dues paid by voice.

An order is a promise, not a sale: it holds a price snapshot from the list, and stock only
moves when the order is marked delivered. Supplier dues read from purchases minus payments.
"""

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Customer, Order, OrderItem, Product, Purchase, SupplierPayment, Shop
from app.services import inventory
from app.services.errors import (
    InsufficientStock,
    InvalidQuantity,
    OrderNotFound,
    ProductNotFound,
    SupplierNotFound,
    SupplierOverpaid,
)


def _customer(db: Session, shop: Shop, name: str) -> Customer:
    clean = " ".join(name.split())[:80]
    found = db.scalars(select(Customer).where(Customer.shop_id == shop.id, Customer.name.ilike(clean))).first()
    if found is not None:
        return found
    customer = Customer(shop_id=shop.id, name=clean, credit_paise=0)
    db.add(customer)
    db.flush()
    return customer


def place(
    db: Session,
    shop: Shop,
    *,
    customer_name: str,
    product_query: str,
    quantity: int,
    note: str = "",
) -> Order:
    if quantity <= 0:
        raise InvalidQuantity("An order needs at least one item")
    product = inventory.find_product(db, shop.id, product_query)
    customer = _customer(db, shop, customer_name)
    total = product.price_paise * quantity
    order = Order(
        shop_id=shop.id,
        customer_id=customer.id,
        customer_name=customer.name,
        status="placed",
        total_paise=total,
        note=note[:200],
    )
    db.add(order)
    db.flush()
    db.add(
        OrderItem(
            order_id=order.id,
            product_id=product.id,
            quantity=quantity,
            unit_price_paise=product.price_paise,
            line_total_paise=total,
        )
    )
    db.commit()
    db.refresh(order)
    return order


def open_orders(db: Session, shop_id: int, *, limit: int = 10) -> list[Order]:
    return list(
        db.scalars(
            select(Order)
            .where(Order.shop_id == shop_id, Order.status.in_(("placed", "ready")))
            .order_by(Order.created_at.desc())
            .limit(limit)
        )
    )


def find_open(db: Session, shop_id: int, *, customer_name: str = "", order_id: int | None = None) -> Order:
    if order_id is not None:
        order = db.get(Order, order_id)
        if order is None or order.shop_id != shop_id or order.status == "delivered":
            raise OrderNotFound(f"Order {order_id} is not open")
        return order
    clean = customer_name.strip()
    if not clean:
        raise OrderNotFound("Say which customer's order to close")
    rows = open_orders(db, shop_id, limit=50)
    matches = [order for order in rows if clean.lower() in order.customer_name.lower()]
    if not matches:
        raise OrderNotFound(f"No open order for {clean}", name=clean)
    return matches[0]


def deliver(db: Session, shop: Shop, order: Order) -> Order:
    """Mark delivered and take the ordered stock out. Raises InsufficientStock before any write."""
    for item in order.items:
        product = db.get(Product, item.product_id)
        if product is None:
            raise ProductNotFound("Product on this order is no longer on the list")
        if product.stock_qty < item.quantity:
            raise InsufficientStock(f"{product.name} has only {product.stock_qty} {product.unit} left")
    for item in order.items:
        product = db.get(Product, item.product_id)
        inventory.record_stock(
            db,
            product,
            delta=-item.quantity,
            reason="sale",
            note=f"order #{order.id} {order.customer_name}",
        )
    order.status = "delivered"
    order.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(order)
    return order


def supplier_dues(db: Session, shop_id: int) -> list[dict]:
    billed = {
        row.supplier_name: int(row.total or 0)
        for row in db.execute(
            select(Purchase.supplier_name, func.sum(Purchase.total_paise).label("total"))
            .where(Purchase.shop_id == shop_id, Purchase.supplier_name != "")
            .group_by(Purchase.supplier_name)
        )
    }
    paid = {
        row.supplier_name: int(row.total or 0)
        for row in db.execute(
            select(SupplierPayment.supplier_name, func.sum(SupplierPayment.amount_paise).label("total"))
            .where(SupplierPayment.shop_id == shop_id)
            .group_by(SupplierPayment.supplier_name)
        )
    }
    names = set(billed) | set(paid)
    dues = []
    for name in sorted(names):
        due = billed.get(name, 0) - paid.get(name, 0)
        dues.append({"supplier": name, "billed_paise": billed.get(name, 0), "paid_paise": paid.get(name, 0), "due_paise": due})
    return dues


def pay_supplier(db: Session, shop: Shop, *, supplier_name: str, amount_paise: int) -> tuple[SupplierPayment, int]:
    """Pay a supplier. Never pays more than the bill; returns (payment, remaining due)."""
    if amount_paise <= 0:
        raise InvalidQuantity("Payment must be greater than zero")
    clean = supplier_name.strip()
    dues = {row["supplier"].lower(): row for row in supplier_dues(db, shop.id)}
    match = next((row for key, row in dues.items() if clean.lower() and (clean.lower() in key or key in clean.lower())), None)
    if match is None:
        raise SupplierNotFound(f"No bill from {clean}", name=clean)
    due = match["due_paise"]
    if due <= 0:
        raise SupplierOverpaid(f"{match['supplier']} is already settled", supplier=match["supplier"], due_paise=0)
    if amount_paise > due:
        raise SupplierOverpaid(
            f"{match['supplier']} ka bill {due} paise bacha hai",
            supplier=match["supplier"],
            due_paise=due,
        )
    payment = SupplierPayment(
        shop_id=shop.id,
        supplier_name=match["supplier"],
        amount_paise=amount_paise,
        note="voice",
    )
    db.add(payment)
    db.flush()
    # Every money move posts one balanced pair; a supplier payment is supplier_khata -> till.
    from app.services import ledger

    ledger.post(
        db,
        shop_id=shop.id,
        debit_account="supplier_khata",
        credit_account="cash",
        amount_paise=amount_paise,
        memo=f"{match['supplier']} ko diya",
        ref_type="supplier_payment",
        ref_id=payment.id,
        key=f"supplier_payment:{payment.id}",
    )
    db.commit()
    db.refresh(payment)
    return payment, due - amount_paise
