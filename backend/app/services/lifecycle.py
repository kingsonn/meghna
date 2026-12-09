"""The shop's own state, derived in one place.

Three states, never a fourth copy of the truth: `NOT_SETUP` while the catalogue is empty,
`OPEN` while the counter sells, `CLOSED` after "dukaan band". The inputs stay where they already
live (`shop_setup.status`, the product count, `shops.is_open`), so no migration can drift from them.

The day totals are derived too, from the sale and khata rows written since `shops.opened_at`. A
close of day therefore speaks what actually happened, even if a turn crashed, a close was missed or
the owner reopened the counter in between.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import KhataEntry, SaleHeader, Shop
from app.services import setup, shops


class Lifecycle(str, Enum):
    """What the shop may do right now. Spoken as-is in `setup_status` and `get_shop_info`."""

    NOT_SETUP = "NOT_SETUP"
    OPEN = "OPEN"
    CLOSED = "CLOSED"


@dataclass(frozen=True)
class DayTotals:
    """One counter day or shift, in integer paise. Empty fields are numbers, never None."""

    sales_count: int = 0
    total_paise: int = 0
    cash_paise: int = 0
    upi_paise: int = 0
    credit_paise: int = 0
    khata_paid_paise: int = 0
    opened_at: datetime | None = None

    @property
    def has_sales(self) -> bool:
        return self.sales_count > 0


def state(db: Session, shop: Shop) -> Lifecycle:
    """`NOT_SETUP` wins over the counter flag: an empty shop cannot sell even if it says open."""
    if setup.needs_setup(db, shop):
        return Lifecycle.NOT_SETUP
    return Lifecycle.OPEN if shops.is_open(shop) else Lifecycle.CLOSED


def day_totals(db: Session, shop: Shop) -> DayTotals:
    """Sales and khata payments since the counter opened (today, when it was never opened)."""
    opened_at = shop.opened_at or datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    rows = db.execute(
        select(
            SaleHeader.payment_mode,
            func.count(SaleHeader.id),
            func.coalesce(func.sum(SaleHeader.total_paise), 0),
        )
        .where(
            SaleHeader.shop_id == shop.id,
            SaleHeader.status == "confirmed",
            SaleHeader.created_at >= opened_at,
        )
        .group_by(SaleHeader.payment_mode)
    ).all()
    by_mode = {mode: (int(count), int(total)) for mode, count, total in rows}
    count = sum(entry[0] for entry in by_mode.values())
    total = sum(entry[1] for entry in by_mode.values())
    cash = by_mode.get("cash", (0, 0))[1]
    upi = by_mode.get("upi", (0, 0))[1]
    credit = by_mode.get("credit", (0, 0))[1]
    paid = db.scalar(
        select(func.coalesce(func.sum(KhataEntry.amount_paise), 0)).where(
            KhataEntry.shop_id == shop.id,
            KhataEntry.entry_type == "payment",
            KhataEntry.created_at >= opened_at,
        )
    )
    return DayTotals(
        sales_count=count,
        total_paise=total,
        cash_paise=cash,
        upi_paise=upi,
        credit_paise=credit,
        khata_paid_paise=int(paid or 0),
        opened_at=opened_at,
    )
