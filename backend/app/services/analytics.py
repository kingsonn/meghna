"""Analytics service: read-only aggregates for the ledger strip and the shop_info tool."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models import Customer, Product, Sale
from app.schemas import SaleOut, TodaySummary


def _start_of_today() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def today_summary(db: Session, shop_id: int) -> TodaySummary:
    row = db.execute(
        select(func.count(Sale.id), func.coalesce(func.sum(Sale.total_paise), 0)).where(
            Sale.shop_id == shop_id, Sale.created_at >= _start_of_today()
        )
    ).one()
    return TodaySummary(count=int(row[0]), total_paise=int(row[1]))


def week_summary(db: Session, shop_id: int) -> TodaySummary:
    since = _start_of_today() - timedelta(days=6)
    row = db.execute(
        select(func.count(Sale.id), func.coalesce(func.sum(Sale.total_paise), 0)).where(
            Sale.shop_id == shop_id, Sale.created_at >= since
        )
    ).one()
    return TodaySummary(count=int(row[0]), total_paise=int(row[1]))


def recent_sales(db: Session, shop_id: int, limit: int = 8) -> list[SaleOut]:
    rows = db.scalars(
        select(Sale)
        .options(joinedload(Sale.product), joinedload(Sale.customer))
        .where(Sale.shop_id == shop_id)
        .order_by(Sale.created_at.desc(), Sale.id.desc())
        .limit(limit)
    ).all()
    return [
        SaleOut(
            id=sale.id,
            product_name=sale.product.name if sale.product else "—",
            quantity=sale.quantity,
            unit=sale.product.unit if sale.product else "",
            unit_price_paise=sale.unit_price_paise,
            total_paise=sale.total_paise,
            payment_mode=sale.payment_mode,
            customer_name=sale.customer.name if sale.customer else None,
            created_at=sale.created_at,
        )
        for sale in rows
    ]


def low_stock_count(db: Session, shop_id: int, threshold: int = 5) -> int:
    return int(
        db.scalar(
            select(func.count(Product.id)).where(Product.shop_id == shop_id, Product.stock_qty <= threshold)
        )
        or 0
    )


def customer_credit_total(db: Session, shop_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(Customer.credit_paise), 0)).where(Customer.shop_id == shop_id)) or 0)
