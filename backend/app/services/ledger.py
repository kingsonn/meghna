"""Money moves as the book keeps them: one balanced pair in `ledger_entries` per business write.

Accounts follow `meghna_post_ledger` in `0007_engine.sql`, the function the SQL confirm paths use:
a sale debits the till or the customer's khata and credits `sales`; a khata payment debits the till
and credits `customer_khata`. Amounts are always positive integer paise on both sides.
"""

import logging
import uuid

from sqlalchemy.orm import Session

from app.models import Customer, KhataEntry, LedgerEntry

logger = logging.getLogger(__name__)


def post(
    db: Session,
    *,
    shop_id: int,
    debit_account: str,
    credit_account: str,
    amount_paise: int,
    memo: str,
    ref_type: str | None = None,
    ref_id: int | None = None,
    key: str | None = None,
) -> uuid.UUID:
    """Write the debit row and the credit row of one balanced pair. Caller owns the transaction."""
    if amount_paise <= 0:
        raise ValueError("A ledger pair needs a positive amount")
    group = uuid.uuid4()
    db.add(
        LedgerEntry(
            shop_id=shop_id,
            entry_group=group,
            account=debit_account,
            debit_paise=amount_paise,
            memo=memo,
            ref_type=ref_type,
            ref_id=ref_id,
            idempotency_key=f"{key}.dr" if key else None,
        )
    )
    db.add(
        LedgerEntry(
            shop_id=shop_id,
            entry_group=group,
            account=credit_account,
            credit_paise=amount_paise,
            memo=memo,
            ref_type=ref_type,
            ref_id=ref_id,
            idempotency_key=f"{key}.cr" if key else None,
        )
    )
    logger.info(
        "ledger posted shop=%s %s -> %s amount_paise=%s ref=%s/%s",
        shop_id,
        debit_account,
        credit_account,
        amount_paise,
        ref_type,
        ref_id,
    )
    return group


def charge_khata(
    db: Session,
    *,
    shop_id: int,
    customer: Customer,
    amount_paise: int,
    note: str,
    transcript: str = "",
    sale_id: int | None = None,
) -> KhataEntry:
    """Add to what the customer owes. `customers.credit_paise` stays as a mirror for old readers."""
    if amount_paise <= 0:
        raise ValueError("A khata charge needs a positive amount")
    entry = KhataEntry(
        shop_id=shop_id,
        customer_id=customer.id,
        entry_type="charge",
        amount_paise=amount_paise,
        note=note,
        transcript=transcript[:500],
        sale_id=sale_id,
    )
    db.add(entry)
    customer.credit_paise += amount_paise
    return entry


def pay_khata(
    db: Session,
    *,
    shop_id: int,
    customer: Customer,
    amount_paise: int,
    note: str,
    transcript: str = "",
) -> KhataEntry:
    """Take a payment off the khata. `customers.credit_paise` stays as a mirror for old readers."""
    if amount_paise <= 0:
        raise ValueError("A khata payment needs a positive amount")
    entry = KhataEntry(
        shop_id=shop_id,
        customer_id=customer.id,
        entry_type="payment",
        amount_paise=amount_paise,
        note=note,
        transcript=transcript[:500],
    )
    db.add(entry)
    customer.credit_paise -= amount_paise
    return entry
