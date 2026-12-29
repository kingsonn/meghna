"""Catalog service: the shop list itself — new products, price changes, hide/show, expiry.

Prices are integer paise and every change is written to price_history, so a spoken
"atta ka rate badal do" can always be traced back later.
"""

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PriceHistory, Product, Shop
from app.services.errors import DuplicateProduct, InvalidQuantity, ProductNotFound
from app.services.inventory import find_product, normalise


def add_product(
    db: Session,
    shop: Shop,
    *,
    name: str,
    price_paise: int,
    stock_qty: int = 0,
    unit: str = "pc",
    expires_on: date | None = None,
    name_hi: str = "",
    name_mr: str = "",
    commit: bool = True,
) -> Product:
    clean = " ".join(name.split())[:120]
    if not clean:
        raise ProductNotFound("A product needs a name")
    if price_paise <= 0:
        raise InvalidQuantity("Price must be greater than zero")
    if stock_qty < 0:
        raise InvalidQuantity("Opening stock cannot be negative")
    existing = db.scalars(select(Product).where(Product.shop_id == shop.id, Product.name.ilike(clean))).first()
    if existing is not None:
        raise DuplicateProduct(f"'{clean}' is already on the list")
    product = Product(
        shop_id=shop.id,
        name=clean,
        unit=(unit or "pc").strip()[:12] or "pc",
        price_paise=price_paise,
        stock_qty=stock_qty,
        expires_on=expires_on,
        name_hi=name_hi,
        name_mr=name_mr,
    )
    db.add(product)
    db.flush()
    db.add(
        PriceHistory(
            shop_id=shop.id,
            product_id=product.id,
            old_price_paise=0,
            new_price_paise=price_paise,
        )
    )
    if commit:
        db.commit()
        db.refresh(product)
    else:
        db.flush()
    return product


def update_price(
    db: Session, shop: Shop, *, product_query: str, price_paise: int, commit: bool = True
) -> tuple[Product, int]:
    """Change a price, keep the old one. Returns (product, old_price_paise)."""
    if price_paise <= 0:
        raise InvalidQuantity("Price must be greater than zero")
    product = find_product(db, shop.id, product_query)
    old = product.price_paise
    if old == price_paise:
        return product, old
    product.price_paise = price_paise
    db.add(
        PriceHistory(
            shop_id=shop.id,
            product_id=product.id,
            old_price_paise=old,
            new_price_paise=price_paise,
        )
    )
    if commit:
        db.commit()
        db.refresh(product)
    else:
        db.flush()
    return product, old


def set_active(db: Session, shop: Shop, *, product_query: str, active: bool) -> Product:
    product = find_product(db, shop.id, product_query, active_only=False)
    product.is_active = active
    db.commit()
    db.refresh(product)
    return product


def list_for_shop(db: Session, shop_id: int, *, include_inactive: bool = False) -> list[Product]:
    query = select(Product).where(Product.shop_id == shop_id)
    if not include_inactive:
        query = query.where(Product.is_active.is_(True))
    return list(db.scalars(query.order_by(Product.name)))


def expiring(db: Session, shop_id: int, *, days: int = 7, limit: int = 8) -> list[tuple[Product, int]]:
    """Products whose printed expiry falls within `days` from today, soonest first."""
    horizon = date.today() + timedelta(days=max(0, days))
    rows = db.scalars(
        select(Product)
        .where(
            Product.shop_id == shop_id,
            Product.is_active.is_(True),
            Product.expires_on.is_not(None),
            Product.expires_on <= horizon,
            Product.stock_qty > 0,
        )
        .order_by(Product.expires_on)
        .limit(limit)
    ).all()
    return [(product, (product.expires_on - date.today()).days) for product in rows]


def suggest_expiry(product_name: str) -> date | None:
    """Deterministic stand-in for a supplier's printed date when the voice did not say one."""
    lowered = normalise(product_name)
    if any(word in lowered for word in ("doodh", "milk", "dahi", "curd", "paneer")):
        return date.today() + timedelta(days=2)
    if any(word in lowered for word in ("bread", "pav", "bun")):
        return date.today() + timedelta(days=3)
    return None
