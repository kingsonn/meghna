"""Shop service: the single place that resolves which shop a request belongs to."""

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Customer, Product, Shop
from app.schemas import ShopContext
from app.services import analytics
from app.services.errors import ShopNotFound


def get_by_slug(db: Session, slug: str) -> Shop:
    shop = db.scalars(select(Shop).where(Shop.slug == slug)).first()
    if shop is None:
        raise ShopNotFound(f"No shop configured for slug '{slug}'")
    return shop


def to_context(shop: Shop) -> ShopContext:
    return ShopContext.model_validate(shop)


def is_open(shop: Shop) -> bool:
    """A shop created before the lifecycle migration counts as open."""
    return shop.is_open is not False


def set_open(db: Session, shop: Shop, *, open: bool) -> Shop:
    shop.is_open = open
    # The database's clock, the same one `sales.created_at` is stamped with: a sale recorded in the
    # same transaction as the open must not land before the moment the counter opened.
    now = db.scalar(select(func.now())) or datetime.now(timezone.utc)
    if open:
        shop.opened_at = now
    else:
        shop.closed_at = now
    db.flush()
    return shop


def info(db: Session, shop: Shop) -> dict:
    """Read-only overview used by the get_shop_info tool and the client header."""
    today = analytics.today_summary(db, shop.id)
    product_count = int(db.scalar(select(func.count(Product.id)).where(Product.shop_id == shop.id)) or 0)
    customer_count = int(db.scalar(select(func.count(Customer.id)).where(Customer.shop_id == shop.id)) or 0)
    return {
        "name": shop.name,
        "owner_name": shop.owner_name,
        "address": shop.address,
        "product_count": product_count,
        "customer_count": customer_count,
        "today_sales_count": today.count,
        "today_total_paise": today.total_paise,
        "today_cash_paise": today.cash_paise,
        "today_upi_paise": today.upi_paise,
        "today_credit_paise": today.credit_paise,
        "low_stock_count": analytics.low_stock_count(db, shop.id),
        "customer_credit_paise": analytics.customer_credit_total(db, shop.id),
    }
