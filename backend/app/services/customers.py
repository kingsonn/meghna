"""Customer service: name lookup and creation for credit entries."""

import logging

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import CreditPayment, Customer, KhataEntry
from app.services import ledger
from app.services.errors import CreditOverpaid, CustomerNotFound, InvalidQuantity

logger = logging.getLogger(__name__)

SIMILARITY_FLOOR = 0.4
SIMILARITY_MARGIN = 0.12


def find_customer(db: Session, shop_id: int, name: str) -> Customer | None:
    """Resolve a spoken name: exact, then every spoken word inside the stored name, then trigram.

    "savita" has to find "Savita Devi" — the owner will not say the surname every time — but an
    ambiguous match returns None so the caller can ask instead of charging the wrong khata.
    """
    cleaned = name.strip()
    if not cleaned:
        return None
    lowered = cleaned.lower()
    customers = db.scalars(select(Customer).where(Customer.shop_id == shop_id)).all()
    exact = [c for c in customers if c.name.lower() == lowered]
    if exact:
        return exact[0]

    tokens = [part for part in lowered.split() if len(part) >= 3]
    if tokens:
        contained = [c for c in customers if all(part in c.name.lower() for part in tokens)]
        if len(contained) == 1:
            return contained[0]
        if len(contained) > 1:
            return None

    scored = sorted(
        ((db.scalar(select(func.similarity(Customer.name, cleaned)).where(Customer.id == c.id)) or 0, c)
         for c in customers),
        key=lambda pair: pair[0],
        reverse=True,
    )
    scored = [(score, c) for score, c in scored if score >= SIMILARITY_FLOOR]
    if scored and (len(scored) == 1 or scored[0][0] - scored[1][0] >= SIMILARITY_MARGIN):
        return scored[0][1]
    return None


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
    raise CustomerNotFound(cleaned, name=cleaned or None)


def _balance_expr():
    return func.coalesce(
        func.sum(
            case(
                (KhataEntry.entry_type == "payment", -KhataEntry.amount_paise),
                else_=KhataEntry.amount_paise,
            )
        ),
        0,
    )


def outstanding_paise(db: Session, customer: Customer) -> int:
    """The khata sum, never the mirror column: `customer_balances` in SQL says the same thing."""
    total = db.scalar(
        select(_balance_expr()).where(KhataEntry.customer_id == customer.id)
    )
    return int(total or 0)


def debtors(db: Session, shop_id: int, limit: int = 5) -> list[Customer]:
    """Customers who still owe money, largest balance first."""
    balances = (
        select(KhataEntry.customer_id, _balance_expr().label("balance"))
        .group_by(KhataEntry.customer_id)
        .subquery()
    )
    rows = db.execute(
        select(Customer, balances.c.balance)
        .join(balances, balances.c.customer_id == Customer.id)
        .where(Customer.shop_id == shop_id, balances.c.balance > 0)
        .order_by(balances.c.balance.desc(), Customer.name)
        .limit(limit)
    ).all()
    for customer, balance in rows:
        customer.credit_paise = int(balance)
    return [customer for customer, _ in rows]


def total_credit_paise(db: Session, shop_id: int) -> int:
    total = db.scalar(
        select(_balance_expr())
        .select_from(KhataEntry)
        .join(Customer, Customer.id == KhataEntry.customer_id)
        .where(Customer.shop_id == shop_id)
    )
    return int(total or 0)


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
    owed = outstanding_paise(db, customer)
    if amount_paise > owed:
        raise CreditOverpaid(
            f"{customer.name} owes {owed} paise; a payment of {amount_paise} is too much",
            customer=customer.name,
            outstanding_paise=owed,
        )
    ledger.pay_khata(
        db, shop_id=shop_id, customer=customer, amount_paise=amount_paise,
        note="khata payment", transcript=transcript,
    )
    ledger.post(
        db,
        shop_id=shop_id,
        debit_account="cash",
        credit_account="customer_khata",
        amount_paise=amount_paise,
        memo="khata payment",
        ref_type="credit_payment",
    )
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
