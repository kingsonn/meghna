"""Analytics service: read-only aggregates for the ledger strip and the shop_info tool."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, joinedload

from app.models import Customer, KhataEntry, Product, Purchase, Sale, SaleHeader
from app.schemas import (
    DashboardLowStock,
    DashboardResponse,
    DashboardTopProduct,
    ExpiringOut,
    OrderItemOut,
    OrderOut,
    ReorderOut,
    SaleOut,
    TodaySummary,
)
from app.services import insights, orders as order_service


def _start_of_today() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _credit_given_since(db: Session, shop_id: int, since: datetime) -> int:
    """What went on the khata since `since`: the charges are the only place credit is written.

    A bill closed fully on khata, the unpaid rest of a part-cash bill and a plain "put it on the
    khata" each write exactly one charge row (`services/sales.py`, `services/ledger.py`), so
    counting charges counts every rupee once — a `payment_mode = 'credit'` bill is already one.
    """
    return int(
        db.scalar(
            select(func.coalesce(func.sum(KhataEntry.amount_paise), 0))
            .select_from(KhataEntry)
            .join(Customer, Customer.id == KhataEntry.customer_id)
            .where(
                KhataEntry.shop_id == shop_id,
                KhataEntry.entry_type == "charge",
                KhataEntry.created_at >= since,
            )
        )
        or 0
    )


def _summary_since(db: Session, shop_id: int, since: datetime) -> TodaySummary:
    """Bills, money and the cash/UPI/credit split over one window, all from the same start."""
    bills, total = db.execute(
        select(func.count(func.distinct(Sale.sale_id)), func.coalesce(func.sum(Sale.total_paise), 0)).where(
            Sale.shop_id == shop_id, Sale.created_at >= since
        )
    ).one()
    by_mode = {
        mode: int(db.scalar(
            select(func.coalesce(func.sum(Sale.total_paise), 0)).where(
                Sale.shop_id == shop_id, Sale.created_at >= since, Sale.payment_mode == mode
            )
        ) or 0)
        for mode in ("cash", "upi")
    }
    # Part of a bill can go on the khata while the bill itself is marked cash: that part never
    # reached the till, so what was actually taken is the bill minus the charge it carries.
    on_book = {
        mode: int(db.scalar(
            select(func.coalesce(func.sum(KhataEntry.amount_paise), 0))
            .select_from(KhataEntry)
            .join(SaleHeader, SaleHeader.id == KhataEntry.sale_id)
            .where(
                SaleHeader.shop_id == shop_id,
                SaleHeader.created_at >= since,
                SaleHeader.payment_mode == mode,
            )
        ) or 0)
        for mode in ("cash", "upi")
    }
    return TodaySummary(
        count=int(bills),
        total_paise=int(total),
        cash_paise=max(0, by_mode["cash"] - on_book["cash"]),
        upi_paise=max(0, by_mode["upi"] - on_book["upi"]),
        credit_paise=_credit_given_since(db, shop_id, since),
    )


def today_summary(db: Session, shop_id: int) -> TodaySummary:
    return _summary_since(db, shop_id, _start_of_today())


def week_summary(db: Session, shop_id: int) -> TodaySummary:
    return _summary_since(db, shop_id, _start_of_today() - timedelta(days=6))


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


def period_start(period: str) -> datetime | None:
    """The start of a reporting window; None means today, the service's own default."""
    if period == "week":
        return _start_of_today() - timedelta(days=6)
    return None


def item_sales(
    db: Session,
    shop_id: int,
    *,
    since: datetime | None = None,
    product_id: int | None = None,
    limit: int = 5,
) -> list[dict[str, object]]:
    """What went out of the shop, per product: the answer to "how many did we sell today?"."""
    starts = since or _start_of_today()
    quantity = func.coalesce(func.sum(Sale.quantity), 0)
    amount = func.coalesce(func.sum(Sale.total_paise), 0)
    query = select(Product.id, Product.name, Product.unit, quantity, amount).join(
        Sale, Sale.product_id == Product.id
    ).where(Sale.shop_id == shop_id, Sale.created_at >= starts)
    if product_id is not None:
        query = query.where(Sale.product_id == product_id)
    query = query.group_by(Product.id, Product.name, Product.unit).order_by(quantity.desc(), Product.name)
    return [
        {"product_id": int(pid), "product_name": name, "unit": unit, "quantity": int(qty), "total_paise": int(paid)}
        for pid, name, unit, qty, paid in db.execute(query.limit(limit)).all()
    ]


def low_stock_items(db: Session, shop_id: int, threshold: int = 5, limit: int = 5) -> list[dict[str, object]]:
    """Which items are low, not only how many: the owner has to know what to order."""
    rows = db.execute(
        select(Product.name, Product.unit, Product.stock_qty)
        .where(Product.shop_id == shop_id, Product.stock_qty <= threshold)
        .order_by(Product.stock_qty, Product.name)
        .limit(limit)
    ).all()
    return [{"product_name": name, "unit": unit, "quantity": int(qty)} for name, unit, qty in rows]


def low_stock_count(db: Session, shop_id: int, threshold: int = 5) -> int:
    return int(
        db.scalar(
            select(func.count(Product.id)).where(Product.shop_id == shop_id, Product.stock_qty <= threshold)
        )
        or 0
    )


def customer_credit_total(db: Session, shop_id: int) -> int:
    """The khata sum, not the mirror column: the same number `customer_balances` gives."""
    return int(
        db.scalar(
            select(
                func.coalesce(
                    func.sum(
                        case(
                            (KhataEntry.entry_type == "payment", -KhataEntry.amount_paise),
                            else_=KhataEntry.amount_paise,
                        )
                    ),
                    0,
                )
            )
            .select_from(KhataEntry)
            .join(Customer, Customer.id == KhataEntry.customer_id)
            .where(Customer.shop_id == shop_id)
        )
        or 0
    )


def dashboard(db: Session, shop_id: int, *, days: int = 1) -> DashboardResponse:
    """Read-only shop overview for the dashboard panel. `days=1` is today, `days=7` this week."""
    days = max(1, min(days, 31))
    since = _start_of_today() - timedelta(days=days - 1)

    sales_count, sales_total = db.execute(
        select(func.count(Sale.id), func.coalesce(func.sum(Sale.total_paise), 0)).where(
            Sale.shop_id == shop_id, Sale.created_at >= since
        )
    ).one()
    purchases_total = db.scalar(
        select(func.coalesce(func.sum(Purchase.total_paise), 0)).where(
            Purchase.shop_id == shop_id, Purchase.created_at >= since
        )
    )
    top_rows = db.execute(
        select(Product.name, func.sum(Sale.quantity), func.sum(Sale.total_paise))
        .join(Product, Product.id == Sale.product_id)
        .where(Sale.shop_id == shop_id, Sale.created_at >= since)
        .group_by(Product.name)
        .order_by(func.sum(Sale.total_paise).desc(), Product.name)
        .limit(5)
    ).all()
    low_rows = db.scalars(
        select(Product)
        .where(Product.shop_id == shop_id, Product.stock_qty <= 5)
        .order_by(Product.stock_qty, Product.name)
        .limit(5)
    ).all()
    return DashboardResponse(
        range="week" if days > 1 else "day",
        sales_count=int(sales_count),
        sales_total_paise=int(sales_total),
        purchases_total_paise=int(purchases_total or 0),
        credit_total_paise=customer_credit_total(db, shop_id),
        top_products=[
            DashboardTopProduct(product_name=name, quantity=int(quantity), total_paise=int(total))
            for name, quantity, total in top_rows
        ],
        low_stock=[
            DashboardLowStock(product_name=product.name, stock_qty=product.stock_qty, unit=product.unit)
            for product in low_rows
        ],
        orders_open=[
            OrderOut(
                id=order.id,
                customer_name=order.customer_name,
                status=order.status,
                total_paise=order.total_paise,
                created_at=order.created_at,
                items=[
                    OrderItemOut(
                        product_name=item.product.name,
                        quantity=item.quantity,
                        unit=item.product.unit,
                        line_total_paise=item.line_total_paise,
                    )
                    for item in order.items
                ],
            )
            for order in order_service.open_orders(db, shop_id, limit=6)
        ],
        expiring=[ExpiringOut(**row) for row in insights.expiry_report(db, shop_id)],
        reorder=[ReorderOut(**row) for row in insights.reorder_report(db, shop_id)],
        stock_value_paise=insights.stock_value(db, shop_id),
    )
