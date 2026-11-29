"""Sales service: the only code path that writes a sale. Totals are computed here, in paise.

A sale is one `sales` header (the customer's cart) plus one `sale_items` row per product, with the
unit price locked at the moment it is written. Stock lives in `inventory`; `products.stock_qty` is a
mirror maintained by a trigger, so nothing here writes it.
"""

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Customer, Product, Sale, SaleHeader, SaleItem, Shop
from app.services import inventory, ledger
from app.services.errors import CustomerRequired, InsufficientStock, InvalidQuantity

logger = logging.getLogger(__name__)

PAYMENT_MODES = ("cash", "upi", "credit")


def compute_total_paise(unit_price_paise: int, quantity: int) -> int:
    """Single source of truth for a sale total. Integer arithmetic only."""
    if quantity <= 0:
        raise InvalidQuantity("Quantity must be a positive whole number")
    if unit_price_paise <= 0:
        raise InvalidQuantity("Unit price must be positive")
    return unit_price_paise * quantity


def _merge_lines(lines: list[tuple[Product, int]]) -> list[tuple[Product, int]]:
    """One line per product, in first-seen order: a cart cannot hold the same product twice."""
    merged: dict[int, list] = {}
    for product, quantity in lines:
        compute_total_paise(product.price_paise, quantity)
        if product.id in merged:
            merged[product.id][1] += quantity
        else:
            merged[product.id] = [product, quantity]
    return [(product, quantity) for product, quantity in merged.values()]


def _lines_of(db: Session, header: SaleHeader) -> list[Sale]:
    return list(
        db.scalars(select(Sale).where(Sale.sale_id == header.id).order_by(Sale.id)).all()
    )


def _post_sale_ledger(
    db: Session,
    *,
    shop_id: int,
    sale_id: int,
    total_paise: int,
    payment_mode: str,
    extra_credit_paise: int = 0,
) -> None:
    """Debit the till (or the customer's khata) and credit sales, one balanced pair per move."""
    paid_to = "customer_khata" if payment_mode == "credit" else payment_mode
    ledger.post(
        db,
        shop_id=shop_id,
        debit_account=paid_to,
        credit_account="sales",
        amount_paise=total_paise,
        memo="sale",
        ref_type="sale",
        ref_id=sale_id,
    )
    if extra_credit_paise:
        ledger.post(
            db,
            shop_id=shop_id,
            debit_account="customer_khata",
            credit_account="sales",
            amount_paise=extra_credit_paise,
            memo="khata charge on a sale",
            ref_type="sale",
            ref_id=sale_id,
        )


def record_basket(
    db: Session,
    *,
    shop: Shop,
    lines: list[tuple[Product, int]],
    payment_mode: str,
    transcript: str,
    customer: Customer | None = None,
    extra_credit_paise: int = 0,
) -> list[Sale]:
    """A whole basket in one transaction: every stock movement, the cart and the khata charge.

    Nothing is written until every line is validated, so a basket either lands completely or not
    at all: the owner never finds half a sale in the book.
    """
    if payment_mode not in PAYMENT_MODES:
        raise InvalidQuantity(f"Payment mode must be one of {', '.join(PAYMENT_MODES)}")
    if not lines:
        raise InvalidQuantity("A sale needs at least one line")
    on_credit = payment_mode == "credit"
    if (on_credit or extra_credit_paise) and customer is None:
        raise CustomerRequired("A credit sale needs a customer name so the balance has an owner")
    if extra_credit_paise < 0:
        raise InvalidQuantity("A khata charge cannot be negative")

    cart = _merge_lines(lines)
    for product, quantity in cart:
        if product.stock_qty < quantity:
            raise InsufficientStock(f"Only {product.stock_qty} {product.unit} of {product.name} left in stock")

    header = SaleHeader(
        shop_id=shop.id,
        customer_id=customer.id if customer else None,
        status="confirmed",
        payment_mode=payment_mode,
        total_paise=sum(compute_total_paise(product.price_paise, quantity) for product, quantity in cart),
        transcript=transcript[:500],
        confirmed_at=datetime.now(UTC),
    )
    db.add(header)
    db.flush()

    total_paise = header.total_paise
    for product, quantity in cart:
        db.add(
            SaleItem(
                shop_id=shop.id,
                sale_id=header.id,
                product_id=product.id,
                quantity=quantity,
                unit_price_paise=product.price_paise,
            )
        )
        inventory.record_stock(db, product, delta=-quantity, reason="sale", note=f"sale of {product.name}")
    if customer is not None:
        if on_credit:
            ledger.charge_khata(
                db, shop_id=shop.id, customer=customer, amount_paise=total_paise,
                note="credit sale", transcript=transcript, sale_id=header.id,
            )
        if extra_credit_paise:
            ledger.charge_khata(
                db, shop_id=shop.id, customer=customer, amount_paise=extra_credit_paise,
                note="khata charge", transcript=transcript, sale_id=header.id,
            )
    _post_sale_ledger(
        db,
        shop_id=shop.id,
        sale_id=header.id,
        total_paise=total_paise,
        payment_mode=payment_mode,
        extra_credit_paise=extra_credit_paise,
    )
    db.commit()

    rows = _lines_of(db, header)
    logger.info(
        "basket recorded shop=%s sale_id=%s lines=%s total_paise=%s mode=%s extra_credit=%s",
        shop.slug,
        header.id,
        len(rows),
        total_paise,
        payment_mode,
        extra_credit_paise,
    )
    return rows


def record_sale(
    db: Session,
    *,
    shop: Shop,
    product: Product,
    quantity: int,
    payment_mode: str,
    transcript: str,
    customer: Customer | None = None,
) -> Sale:
    """Validate, deduct stock, write the sale, and return its line. One transaction."""
    if payment_mode not in PAYMENT_MODES:
        raise InvalidQuantity(f"Payment mode must be one of {', '.join(PAYMENT_MODES)}")
    if payment_mode == "credit" and customer is None:
        raise CustomerRequired("A credit sale needs a customer name so the balance has an owner")
    total_paise = compute_total_paise(product.price_paise, quantity)
    if product.stock_qty < quantity:
        raise InsufficientStock(f"Only {product.stock_qty} {product.unit} of {product.name} left in stock")

    header = SaleHeader(
        shop_id=shop.id,
        customer_id=customer.id if customer else None,
        status="confirmed",
        payment_mode=payment_mode,
        total_paise=total_paise,
        transcript=transcript[:500],
        confirmed_at=datetime.now(UTC),
    )
    db.add(header)
    db.flush()
    db.add(
        SaleItem(
            shop_id=shop.id,
            sale_id=header.id,
            product_id=product.id,
            quantity=quantity,
            unit_price_paise=product.price_paise,
        )
    )
    inventory.record_stock(db, product, delta=-quantity, reason="sale", note=f"sale of {product.name}")
    if payment_mode == "credit" and customer is not None:
        ledger.charge_khata(
            db, shop_id=shop.id, customer=customer, amount_paise=total_paise,
            note="credit sale", transcript=transcript, sale_id=header.id,
        )
    _post_sale_ledger(
        db, shop_id=shop.id, sale_id=header.id, total_paise=total_paise, payment_mode=payment_mode
    )
    db.commit()

    sale = _lines_of(db, header)[0]
    logger.info(
        "sale recorded id=%s sale_id=%s shop=%s product=%s qty=%s total_paise=%s mode=%s",
        sale.id,
        header.id,
        shop.slug,
        product.name,
        quantity,
        total_paise,
        payment_mode,
    )
    return sale
