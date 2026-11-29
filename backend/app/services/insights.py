"""Insights: what is about to spoil, and what to order again.

Read-only, deterministic, computed from the shop's own rows so the spoken answer can cite numbers.
"""

import math
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Product, Sale
from app.services.catalog import expiring


def expiry_report(db: Session, shop_id: int, *, days: int = 7) -> list[dict]:
    return [
        {
            "product": product.name,
            "days_left": days_left,
            "stock_qty": product.stock_qty,
            "unit": product.unit,
            "expires_on": product.expires_on.isoformat() if product.expires_on else None,
        }
        for product, days_left in expiring(db, shop_id, days=days)
    ]


def reorder_report(db: Session, shop_id: int, *, window_days: int = 7, limit: int = 6) -> list[dict]:
    """Suggest a purchase quantity from the last week's velocity and the stock on the shelf."""
    since = datetime.now(timezone.utc) - timedelta(days=max(1, window_days))
    velocity = {
        int(row.product_id): float(row.qty or 0)
        for row in db.execute(
            select(Sale.product_id, func.sum(Sale.quantity).label("qty"))
            .where(Sale.shop_id == shop_id, Sale.created_at >= since)
            .group_by(Sale.product_id)
        )
    }
    rows = list(db.scalars(select(Product).where(Product.shop_id == shop_id, Product.is_active.is_(True))))
    suggestions = []
    for product in rows:
        per_day = velocity.get(product.id, 0.0) / window_days
        runway_days = product.stock_qty / per_day if per_day > 0 else float("inf")
        if per_day == 0:
            continue
        if runway_days > 3:
            continue
        suggest_qty = max(1, math.ceil(per_day * window_days) - product.stock_qty)
        suggestions.append(
            {
                "product": product.name,
                "stock_qty": product.stock_qty,
                "unit": product.unit,
                "per_day": round(per_day, 1),
                "suggest_qty": suggest_qty,
                "price_paise": product.price_paise,
            }
        )
    suggestions.sort(key=lambda row: (row["stock_qty"], row["product"]))
    return suggestions[:limit]


def stock_value(db: Session, shop_id: int) -> int:
    value = db.scalar(
        select(func.coalesce(func.sum(Product.stock_qty * Product.price_paise), 0)).where(
            Product.shop_id == shop_id, Product.is_active.is_(True)
        )
    )
    return int(value or 0)
