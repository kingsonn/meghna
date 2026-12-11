"""Apply the schema and load synthetic kirana demo data. Safe to re-run.

    python -m app.seed           # create schema + demo shop if missing
    python -m app.seed --reset   # delete the demo shop's rows and reload them
"""

import argparse
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal, apply_schema
from app.providers.whatsapp import normalize_phone
from app.models import (
    Customer,
    Inventory,
    KhataEntry,
    Order,
    OrderItem,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    Product,
    ProductAlias,
    Purchase,
    PurchaseItem,
    SaleHeader,
    SaleItem,
    Shop,
    ShopSetup,
    StockMovement,
    Supplier,
    SupplierProduct,
)
from app.services import reply_templates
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
    {"name": "Maggi Noodles", "name_hi": "मैगी", "name_mr": "मॅगी", "unit": "packet", "price_paise": 1400, "stock_qty": 24,
     "aliases": ["maggi", "noodles", "मैगी"]},
    {"name": "Parle-G Biscuits", "name_hi": "पारले जी", "name_mr": "पारले जी", "unit": "packet", "price_paise": 1000, "stock_qty": 36,
     "aliases": ["parle g", "biscuit", "बिस्किट"]},
    {"name": "Coconut Oil", "name_hi": "नारियल तेल", "name_mr": "खोबरेल तेल", "unit": "litre", "price_paise": 21000, "stock_qty": 8,
     "aliases": ["coconut oil", "नारियल तेल"]},
    {"name": "Basmati Rice", "name_hi": "बासमती चावल", "name_mr": "बासमती तांदूळ", "unit": "kg", "price_paise": 11000, "stock_qty": 16},
    {"name": "Chana Dal", "name_hi": "चना दाल", "name_mr": "हरभरा डाळ", "unit": "kg", "price_paise": 12000, "stock_qty": 10},
    {"name": "Turmeric Powder", "name_hi": "हल्दी", "name_mr": "हळद", "unit": "packet", "price_paise": 4000, "stock_qty": 15},
    {"name": "Red Chilli Powder", "name_hi": "लाल मिर्च", "name_mr": "लाल तिखट", "unit": "packet", "price_paise": 4500, "stock_qty": 14},
    {"name": "Detergent Powder", "name_hi": "सर्फ", "name_mr": "सर्फ", "unit": "packet", "price_paise": 6000, "stock_qty": 22,
     "aliases": ["detergent", "surf", "सर्फ"]},
    {"name": "Toothpaste", "name_hi": "टूथपेस्ट", "name_mr": "टूथपेस्ट", "unit": "pc", "price_paise": 9500, "stock_qty": 18},
    {"name": "Matchbox", "name_hi": "माचिस", "name_mr": "आगकाडी", "unit": "pc", "price_paise": 200, "stock_qty": 40},
]

CUSTOMERS: list[dict] = [
    {"name": "Savita Devi", "phone": "98200 11223", "credit_paise": 125000},
    {"name": "Ramesh Yadav", "phone": "99300 44556", "credit_paise": 48000},
    {"name": "Fatima Bi", "phone": "98670 77889", "credit_paise": 0},
]

# Who supplies the shop, and at what usual price. A product can come from both houses; the order
# drafter picks the cheaper one, so "order karo" has somebody to send the list to.
SUPPLIERS: list[dict] = [
    {
        "name": "Sharma Distributors",
        "phone": "98220 33445",
        "notes": "Delivers on Mondays",
        "products": {"Tea Leaves": 11000, "Sugar": 4200, "Atta": 3650, "Rice": 5000, "Salt": 2400},
    },
    {
        "name": "Gokhale Wholesale",
        "phone": "99870 12233",
        "notes": "Cash on delivery",
        "products": {
            "Sugar": 4000,
            "Toor Dal": 14000,
            "Sunflower Oil": 15000,
            "Namkeen Mix": 1900,
            "Milk 500ml": 3300,
            "Bath Soap": 4300,
        },
    },
    {
        "name": "Deshmukh Provisions",
        "phone": "97650 88990",
        "notes": "Packed goods, delivers in two days",
        "products": {
            "Maggi Noodles": 1300,
            "Parle-G Biscuits": 950,
            "Detergent Powder": 5800,
            "Toothpaste": 9200,
            "Matchbox": 180,
            "Namkeen Mix": 1850,
        },
    },
]
# Printed dates the owner would read off the packet: days from today.
EXPIRY_DAYS = {"Milk 500ml": 2, "Namkeen Mix": 5}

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
        _mark_ready(db, shop, db.scalar(select(func.count(Product.id)).where(Product.shop_id == shop.id)) or 0)
        logger.info("shop '%s' already seeded; nothing to do", slug)
        return shop

    shop = Shop(
        slug=slug,
        name="Meghna Kirana Store",
        owner_name="Meghna Sharma",
        address="Shop 4, Laxmi Market, Kothrud, Pune 411038",
        currency="INR",
        # The teaching shop arrives with a full shelf and an open counter; only an owner who has not
        # set his shelf up starts closed.
        is_open=True,
    )
    db.add(shop)
    db.flush()

    product_by_name: dict[str, Product] = {}
    today = datetime.now(timezone.utc).date()
    for row in PRODUCTS:
        aliases = list(row.get("aliases", []))
        fields = {key: value for key, value in row.items() if key != "aliases"}
        product = Product(shop_id=shop.id, **fields)
        if row["name"] in EXPIRY_DAYS:
            product.expires_on = today + timedelta(days=EXPIRY_DAYS[row["name"]])
        db.add(product)
        db.flush()
        product_by_name[row["name"]] = product
        spoken_names = dict.fromkeys([row["name_hi"], row["name_mr"], *aliases])
        for spoken_name in spoken_names:
            db.add(ProductAlias(shop_id=shop.id, product_id=product.id, alias=spoken_name))
    customers: dict[str, Customer] = {}
    for row in CUSTOMERS:
        customer = Customer(shop_id=shop.id, **row)
        db.add(customer)
        customers[row["name"]] = customer
    db.flush()
    for row in SUPPLIERS:
        supplier = Supplier(
            shop_id=shop.id,
            name=row["name"],
            phone=row["phone"],
            whatsapp_phone=normalize_phone(row["phone"]),
            notes=row["notes"],
        )
        db.add(supplier)
        db.flush()
        for product_name, usual_price in row["products"].items():
            db.add(
                SupplierProduct(
                    shop_id=shop.id,
                    supplier_id=supplier.id,
                    product_id=product_by_name[product_name].id,
                    usual_price_paise=usual_price,
                )
            )
    for row in CUSTOMERS:
        if row["credit_paise"]:
            db.add(
                KhataEntry(
                    shop_id=shop.id,
                    customer_id=customers[row["name"]].id,
                    entry_type="charge",
                    amount_paise=row["credit_paise"],
                    note="opening balance",
                )
            )

    now = datetime.now(timezone.utc)
    for name, quantity, mode, customer_name, days_ago in HISTORY:
        product = product_by_name[name]
        when = now - timedelta(days=days_ago)
        header = SaleHeader(
            shop_id=shop.id,
            customer_id=customers[customer_name].id if customer_name else None,
            status="confirmed",
            payment_mode=mode,
            total_paise=compute_total_paise(product.price_paise, quantity),
            transcript="demo data",
            created_at=when,
            confirmed_at=when,
        )
        db.add(header)
        db.flush()
        db.add(
            SaleItem(
                shop_id=shop.id,
                sale_id=header.id,
                product_id=product.id,
                quantity=quantity,
                unit_price_paise=product.price_paise,
                created_at=when,
            )
        )
        db.get(Inventory, product.id).qty_on_hand -= quantity
        db.add(
            StockMovement(
                shop_id=shop.id,
                product_id=product.id,
                delta=-quantity,
                reason="sale",
                note="demo data",
                created_at=when,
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
    db.get(Inventory, tea.id).qty_on_hand += tea_qty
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

    # A second supplier bill (older, unpaid) and one open order, so the demo shop opens with a
    # payable and a counter order already on the board.
    sugar = product_by_name["Sugar"]
    gokhale = Purchase(
        shop_id=shop.id,
        supplier_name="Gokhale Wholesale",
        invoice_number="GW-8841",
        source="manual",
        total_paise=line_total_paise(20, 4000),
        created_at=now - timedelta(days=10),
    )
    db.add(gokhale)
    db.flush()
    db.add(
        PurchaseItem(
            purchase_id=gokhale.id,
            product_id=sugar.id,
            quantity=20,
            unit_cost_paise=4000,
            line_total_paise=line_total_paise(20, 4000),
        )
    )
    rice = product_by_name["Rice"]
    order = Order(
        shop_id=shop.id,
        customer_id=customers["Ramesh Yadav"].id,
        customer_name="Ramesh Yadav",
        status="placed",
        total_paise=compute_total_paise(rice.price_paise, 5),
        note="shaam 6 baje",
    )
    db.add(order)
    db.flush()
    db.add(
        OrderItem(
            order_id=order.id,
            product_id=rice.id,
            quantity=5,
            unit_price_paise=rice.price_paise,
            line_total_paise=compute_total_paise(rice.price_paise, 5),
        )
    )
    db.commit()
    _mark_ready(db, shop, len(PRODUCTS))
    logger.info(
        "seeded shop '%s' with %s products, %s sales and %s purchase",
        slug,
        len(PRODUCTS),
        len(HISTORY),
        purchase.invoice_number,
    )
    return shop


def _mark_ready(db: Session, shop: Shop, items: int) -> None:
    """Demo data means the shelf is stocked, so first-run setup is already behind this shop."""
    row = db.get(ShopSetup, shop.id) or ShopSetup(shop_id=shop.id)
    row.status = "ready"
    row.items_count = items
    row.completed_at = row.completed_at or datetime.now(timezone.utc)
    row.summary = f"demo catalogue: {items} items"
    db.add(row)
    db.commit()


def load_empty_shop(db: Session, slug: str) -> Shop:
    """A shop the way a real new owner gets it: no products, and Meghna has to ask for the stock."""
    shop = db.scalars(select(Shop).where(Shop.slug == slug)).first()
    if shop is not None:
        logger.info("shop '%s' already exists; nothing to do", slug)
        return shop
    shop = Shop(
        slug=slug,
        name="Meghna Kirana Store",
        owner_name="Meghna Sharma",
        address="Shop 4, Laxmi Market, Kothrud, Pune 411038",
        currency="INR",
        is_open=False,
    )
    db.add(shop)
    db.flush()
    db.add(ShopSetup(shop_id=shop.id, status="pending", items_count=0))
    db.commit()
    logger.info("created empty shop '%s' (id=%s) waiting for first-run setup", slug, shop.id)
    return shop


def reset_demo_data(db: Session, slug: str) -> None:
    shop = db.scalars(select(Shop).where(Shop.slug == slug)).first()
    if shop is None:
        return
    db.execute(delete(Order).where(Order.shop_id == shop.id))
    db.execute(delete(SaleItem).where(SaleItem.shop_id == shop.id))
    db.execute(delete(SaleHeader).where(SaleHeader.shop_id == shop.id))
    # Purchase history hangs off products and purchase orders with RESTRICT, so it goes first:
    # deliveries, then the order lines, then the orders themselves.
    if db.execute(text("select to_regclass('public.delivery_items') is not null")).scalar():
        db.execute(text("delete from delivery_items where shop_id = :shop_id"), {"shop_id": shop.id})
        db.execute(text("delete from deliveries where shop_id = :shop_id"), {"shop_id": shop.id})
    db.execute(delete(PurchaseOrderItem).where(PurchaseOrderItem.shop_id == shop.id))
    db.execute(delete(PurchaseOrder).where(PurchaseOrder.shop_id == shop.id))
    # Rows written before 0005 moved the per-line table aside; clear them too, or the products they
    # reference cannot be deleted.
    if db.execute(text("select to_regclass('public.sales_legacy') is not null")).scalar():
        db.execute(text("delete from sales_legacy where shop_id = :shop_id"), {"shop_id": shop.id})
    db.execute(delete(Product).where(Product.shop_id == shop.id))
    db.execute(delete(Customer).where(Customer.shop_id == shop.id))
    db.execute(delete(Shop).where(Shop.id == shop.id))
    db.commit()
    logger.info("removed demo shop '%s'", slug)


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply schema and load demo data")
    parser.add_argument("--reset", action="store_true", help="delete and reload the demo shop")
    parser.add_argument(
        "--empty",
        action="store_true",
        help="create the shop with no products and no sales, so the voice has to set the stock up",
    )
    parser.add_argument(
        "--warm-voice",
        action="store_true",
        help="synthesize the fixed reply lines once so they play without waiting for TTS",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

    settings = get_settings()
    apply_schema()
    with SessionLocal() as db:
        if args.reset or args.empty:
            reset_demo_data(db, settings.demo_shop_slug)
        shop = (
            load_empty_shop(db, settings.demo_shop_slug)
            if args.empty
            else load_demo_data(db, settings.demo_shop_slug)
        )
        setup_row = db.get(ShopSetup, shop.id)
        added = reply_templates.seed(db)
        print(
            f"shop ready: {shop.name} (slug={shop.slug}, id={shop.id}, "
            f"setup={setup_row.status if setup_row else 'derived'})"
        )
        print(f"voice templates: {added} new lines")
        if args.warm_voice:
            made = reply_templates.warm(db, settings)
            print(f"voice templates: {made} synthesized")


if __name__ == "__main__":
    main()
