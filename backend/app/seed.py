"""Apply the schema and load synthetic kirana demo data. Safe to re-run.

    python -m app.seed           # create schema + demo shop if missing
    python -m app.seed --reset   # delete the demo shop's rows and reload them
"""

import argparse
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal, apply_schema
from app.models import Customer, Product, Purchase, PurchaseItem, Sale, Shop, StockMovement
from app.services.purchases import line_total_paise
from app.services.sales import compute_total_paise

logger = logging.getLogger("app.seed")

PRODUCTS: list[dict] = [
    {"name": "Sugar", "name_hi": "चीनी", "name_mr": "साखर", "unit": "kg", "price_paise": 4400, "stock_qty": 40},
    {"name": "Atta", "name_hi": "आटा", "name_mr": "कणिक", "unit": "kg", "price_paise": 3800, "stock_qty": 25},
    {"name": "Toor Dal", "name_hi": "अरहर दाल", "name_mr": "तूर डाळ", "unit": "kg", "price_paise": 14500, "stock_qty": 12},
    {"name": "Milk 500ml", "name_hi": "दूध", "name_mr": "दूध", "unit": "packet", "price_paise": 3400, "stock_qty": 18},
    {"name": "Tea Leaves", "name_hi": "चायपत्ती", "name_mr": "चहा पत्ती", "unit": "packet", "price_paise": 12500, "stock_qty": 9},
    {"name": "Bath Soap", "name_hi": "साबुन", "name_mr": "साबुन", "unit": "pc", "price_paise": 4500, "stock_qty": 30},
    {"name": "Sunflower Oil", "name_hi": "तेल", "name_mr": "तेल", "unit": "litre", "price_paise": 15500, "stock_qty": 14},
    {"name": "Rice", "name_hi": "चावल", "name_mr": "तांदूळ", "unit": "kg", "price_paise": 5200, "stock_qty": 50},
    {"name": "Salt", "name_hi": "नमक", "name_mr": "मीठ", "unit": "kg", "price_paise": 2500, "stock_qty": 20},
    {"name": "Namkeen Mix", "name_hi": "नमकीन", "name_mr": "नमकीन", "unit": "packet", "price_paise": 2000, "stock_qty": 4},
]

CUSTOMERS: list[dict] = [
    {"name": "Savita Devi", "phone": "98200 11223", "credit_paise": 125000},
    {"name": "Ramesh Yadav", "phone": "99300 44556", "credit_paise": 48000},
    {"name": "Fatima Bi", "phone": "98670 77889", "credit_paise": 0},
]

# (product name, quantity, payment mode, customer name, days ago)
HISTORY: list[tuple[str, int, str, str | None, int]] = [
    ("Sugar", 3, "cash", None, 2),
    ("Toor Dal", 1, "upi", None, 2),
    ("Bath Soap", 2, "cash", None, 1),
    ("Milk 500ml", 4, "credit", "Savita Devi", 1),
]


def load_demo_data(db: Session, slug: str) -> Shop:
    shop = db.scalars(select(Shop).where(Shop.slug == slug)).first()
    if shop is not None:
        logger.info("shop '%s' already seeded; nothing to do", slug)
        return shop

    shop = Shop(
        slug=slug,
        name="Meghna Kirana Store",
        owner_name="Meghna Sharma",
        address="Shop 4, Laxmi Market, Kothrud, Pune 411038",
        currency="INR",
    )
    db.add(shop)
    db.flush()

    product_by_name: dict[str, Product] = {}
    for row in PRODUCTS:
        product = Product(shop_id=shop.id, **row)
        db.add(product)
        product_by_name[row["name"]] = product
    customers: dict[str, Customer] = {}
    for row in CUSTOMERS:
        customer = Customer(shop_id=shop.id, **row)
        db.add(customer)
        customers[row["name"]] = customer
    db.flush()

    now = datetime.now(timezone.utc)
    for name, quantity, mode, customer_name, days_ago in HISTORY:
        product = product_by_name[name]
        db.add(
            Sale(
                shop_id=shop.id,
                product_id=product.id,
                customer_id=customers[customer_name].id if customer_name else None,
                quantity=quantity,
                unit_price_paise=product.price_paise,
                total_paise=compute_total_paise(product.price_paise, quantity),
                payment_mode=mode,
                transcript="demo data",
                created_at=now - timedelta(days=days_ago),
            )
        )
        product.stock_qty -= quantity
        db.add(
            StockMovement(
                shop_id=shop.id,
                product_id=product.id,
                delta=-quantity,
                reason="sale",
                note="demo data",
                created_at=now - timedelta(days=days_ago),
            )
        )

    # One supplier invoice two days ago, so the dashboard has a purchase to show and the tea
    # stock it raised is explained by a movement row.
    tea = product_by_name["Tea Leaves"]
    tea_qty, tea_cost = 10, 11000
    purchase = Purchase(
        shop_id=shop.id,
        supplier_name="Sharma Distributors",
        invoice_number="SD-2026-118",
        source="invoice",
        total_paise=line_total_paise(tea_qty, tea_cost),
        created_at=now - timedelta(days=2),
    )
    db.add(purchase)
    db.flush()
    db.add(
        PurchaseItem(
            purchase_id=purchase.id,
            product_id=tea.id,
            quantity=tea_qty,
            unit_cost_paise=tea_cost,
            line_total_paise=line_total_paise(tea_qty, tea_cost),
        )
    )
    tea.stock_qty += tea_qty
    db.add(
        StockMovement(
            shop_id=shop.id,
            product_id=tea.id,
            delta=tea_qty,
            reason="purchase",
            note=f"invoice {purchase.invoice_number}",
            created_at=now - timedelta(days=2),
        )
    )

    db.commit()
    logger.info(
        "seeded shop '%s' with %s products, %s sales and %s purchase",
        slug,
        len(PRODUCTS),
        len(HISTORY),
        purchase.invoice_number,
    )
    return shop


def reset_demo_data(db: Session, slug: str) -> None:
    shop = db.scalars(select(Shop).where(Shop.slug == slug)).first()
    if shop is None:
        return
    db.execute(delete(Sale).where(Sale.shop_id == shop.id))
    db.execute(delete(Product).where(Product.shop_id == shop.id))
    db.execute(delete(Customer).where(Customer.shop_id == shop.id))
    db.execute(delete(Shop).where(Shop.id == shop.id))
    db.commit()
    logger.info("removed demo shop '%s'", slug)


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply schema and load demo data")
    parser.add_argument("--reset", action="store_true", help="delete and reload the demo shop")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

    settings = get_settings()
    apply_schema()
    with SessionLocal() as db:
        if args.reset:
            reset_demo_data(db, settings.demo_shop_slug)
        load_demo_data(db, settings.demo_shop_slug)
        shop = db.scalars(select(Shop).where(Shop.slug == settings.demo_shop_slug)).one()
        print(f"shop ready: {shop.name} (slug={shop.slug}, id={shop.id})")


if __name__ == "__main__":
    main()
