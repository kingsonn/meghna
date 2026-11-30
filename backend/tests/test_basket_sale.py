"""A basket sale lands whole or not at all: stock, sale rows and the khata in one transaction."""

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Customer, Product, Sale
from app.services import customers, inventory, sales, shops
from app.services.errors import CustomerRequired, InsufficientStock


def _shop(db):
    return shops.get_by_slug(db, get_settings().demo_shop_slug)


def test_two_products_and_a_khata_charge_in_one_transaction():
    with SessionLocal() as db:
        shop = _shop(db)
        rice = inventory.find_product(db, shop.id, "Rice")
        oil = inventory.find_product(db, shop.id, "Sunflower Oil")
        rice_before, oil_before = rice.stock_qty, oil.stock_qty
        customer = customers.get_or_create_customer(db, shop.id, "Ramesh")
        credit_before = customer.credit_paise

        rows = sales.record_basket(
            db,
            shop=shop,
            lines=[(rice, 2), (oil, 3)],
            payment_mode="credit",
            transcript="Ramesh ne do packet chawal aur teen litre tel liya",
            customer=customer,
            extra_credit_paise=20000,
        )

        assert [row.quantity for row in rows] == [2, 3]
        expected = 2 * rice.price_paise + 3 * oil.price_paise  # prices come from the rows, not the transcript
        assert sum(row.total_paise for row in rows) == expected
        db.refresh(rice)
        db.refresh(oil)
        db.refresh(customer)
        assert (rice.stock_qty, oil.stock_qty) == (rice_before - 2, oil_before - 3)
        assert customer.credit_paise == credit_before + expected + 20000

        saved = db.scalars(select(Sale).where(Sale.transcript == "Ramesh ne do packet chawal aur teen litre tel liya")).all()
        assert len(saved) == 2


def test_a_short_stock_line_writes_nothing_at_all():
    with SessionLocal() as db:
        shop = _shop(db)
        sugar = inventory.find_product(db, shop.id, "sugar")
        salt = inventory.find_product(db, shop.id, "salt")
        before = sugar.stock_qty
        with pytest.raises(InsufficientStock):
            sales.record_basket(
                db,
                shop=shop,
                lines=[(sugar, 1), (salt, salt.stock_qty + 50)],
                payment_mode="cash",
                transcript="ek kilo cheeni aur sau kilo namak",
            )
        db.rollback()
        db.refresh(sugar)
        assert sugar.stock_qty == before
        assert db.scalars(select(Sale).where(Sale.transcript == "ek kilo cheeni aur sau kilo namak")).all() == []


def test_credit_needs_a_customer_name():
    with SessionLocal() as db:
        shop = _shop(db)
        sugar = inventory.find_product(db, shop.id, "sugar")
        with pytest.raises(CustomerRequired):
            sales.record_basket(
                db,
                shop=shop,
                lines=[(sugar, 1)],
                payment_mode="credit",
                transcript="ek kilo cheeni udhaar",
            )
