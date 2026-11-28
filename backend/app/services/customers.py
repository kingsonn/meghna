"""Customer service: name lookup and creation for credit entries."""

import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CreditPayment, Customer
from app.services.errors import CreditOverpaid, CustomerNotFound, InvalidQuantity

logger = logging.getLogger(__name__)


def find_customer(db: Session, shop_id: int, name: str) -> Customer | None:
    cleaned = name.strip()
    if not cleaned:
        return None
    return db.scalars(
        select(Customer).where(Customer.shop_id == shop_id, func.lower(Customer.name) == cleaned.lower())
    ).first()


def get_or_create_customer(db: Session, shop_id: int, name: str) -> Customer:
    existing = find_customer(db, shop_id, name)
    if existing:
        return existing
    customer = Customer(shop_id=shop_id, name=name.strip())
    db.add(customer)
    db.flush()
    logger.info("customer created id=%s shop_id=%s", customer.id, shop_id)
    return customer


def require_customer(db: Session, shop_id: int, name: str) -> Customer:
    """Resolve a spoken customer name. Exact match first, then a unique partial match."""
    cleaned = name.strip()
    exact = find_customer(db, shop_id, cleaned)
    if exact:
        return exact
    if cleaned:
        like = f"%{cleaned.lower()}%"
        matches = db.scalars(
            select(Customer).where(Customer.shop_id == shop_id, func.lower(Customer.name).like(like)).limit(2)
        ).all()
        if len(matches) == 1:
            return matches[0]
    raise CustomerNotFound(cleaned)


def outstanding_paise(db: Session, customer: Customer) -> int:
    return int(customer.credit_paise or 0)


def debtors(db: Session, shop_id: int, limit: int = 5) -> list[Customer]:
    """Customers who still owe money, largest balance first."""
    return list(
        db.scalars(
            select(Customer)
            .where(Customer.shop_id == shop_id, Customer.credit_paise > 0)
            .order_by(Customer.credit_paise.desc(), Customer.name)
            .limit(limit)
        ).all()
    )


def total_credit_paise(db: Session, shop_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(Customer.credit_paise), 0)).where(Customer.shop_id == shop_id)) or 0)


def record_payment(
    db: Session,
    *,
    shop_id: int,
    customer: Customer,
    amount_paise: int,
    transcript: str = "",
) -> tuple[CreditPayment, int]:
    """Apply a payment against outstanding credit. Never lets the balance go below zero."""
    if amount_paise <= 0:
        raise InvalidQuantity("Payment amount must be greater than zero")
    if amount_paise > customer.credit_paise:
        raise CreditOverpaid(
            f"{customer.name} owes {customer.credit_paise} paise; a payment of {amount_paise} is too much",
            customer=customer.name,
            outstanding_paise=customer.credit_paise,
        )
    customer.credit_paise -= amount_paise
    payment = CreditPayment(
        shop_id=shop_id,
        customer_id=customer.id,
        amount_paise=amount_paise,
        transcript=transcript[:500],
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)
    db.refresh(customer)
    logger.info(
        "credit payment id=%s customer=%s amount_paise=%s remaining=%s",
        payment.id,
        customer.id,
        amount_paise,
        customer.credit_paise,
    )
    return payment, int(customer.credit_paise)
