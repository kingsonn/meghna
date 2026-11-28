"""Sales service: the only code path that writes a sale row. Totals are computed here, in paise."""

import logging

from sqlalchemy.orm import Session

from app.models import Customer, Product, Sale, Shop
from app.services import inventory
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
    """Validate, deduct stock, write the sale, and return it. One transaction."""
    if payment_mode not in PAYMENT_MODES:
        raise InvalidQuantity(f"Payment mode must be one of {', '.join(PAYMENT_MODES)}")
    if payment_mode == "credit" and customer is None:
        raise CustomerRequired("A credit sale needs a customer name so the balance has an owner")
    total_paise = compute_total_paise(product.price_paise, quantity)
    if product.stock_qty < quantity:
        raise InsufficientStock(f"Only {product.stock_qty} {product.unit} of {product.name} left in stock")

    sale = Sale(
        shop_id=shop.id,
        product_id=product.id,
        customer_id=customer.id if customer else None,
        quantity=quantity,
        unit_price_paise=product.price_paise,
        total_paise=total_paise,
        payment_mode=payment_mode,
        transcript=transcript[:500],
    )
    inventory.record_stock(db, product, delta=-quantity, reason="sale", note=f"sale of {product.name}")
    if payment_mode == "credit" and customer is not None:
        customer.credit_paise += total_paise
    db.add(sale)
    db.commit()
    db.refresh(sale)
    logger.info(
        "sale recorded id=%s shop=%s product=%s qty=%s total_paise=%s mode=%s",
        sale.id,
        shop.slug,
        product.name,
        quantity,
        total_paise,
        payment_mode,
    )
    return sale
