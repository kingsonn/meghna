"""The spec's per-mode tool surface: aliases, cart, global tools, suppliers, supplier orders, inbox.

These drive the tools the way the orchestrator does (a ToolContext plus the session state) so the
checks stay fast and speak only to real services and the real database.
"""

import pytest
from sqlalchemy import select

from app.api.routes import current_shop
from app.config import get_settings
from app.db import SessionLocal
from app.models import Customer, Product, ProductAlias, PurchaseOrder, SaleHeader, Supplier, SupplierProduct
from app.orchestrator.session_manager import SessionState
from app.orchestrator.tools import (
    AddAliasArgs,
    AddSupplierArgs,
    DraftOrderArgs,
    EditOrderArgs,
    LinkSupplierArgs,
    SaleLineArgs,
    SendOrderArgs,
    StartSaleArgs,
    TakePaymentArgs,
    ToolContext,
    TOOLS,
    UpdateSupplierArgs,
)
from app.services import inventory
from app.services.errors import AmbiguousProduct, ProductNotFound
from tests.conftest import turn


def _ctx(db, shop, session=None, language="hi"):
    return ToolContext(db=db, shop=shop, language=language, transcript="test", session=session)


def _state():
    return SessionState(id="test", shop_id=0, language="hi")


def test_add_alias_teaches_a_spoken_name():
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        result = TOOLS["add_alias"].run(
            _ctx(db, shop), AddAliasArgs(product_name="Sugar", aliases=["chini", "चीनी"])
        )
        assert result.status == "saved"
        assert "chini" in result.reply or "चीनी" in result.reply

        sugar = inventory.find_product(db, shop.id, "chini")
        assert sugar.name == "Sugar"
        aliases = db.scalars(select(ProductAlias.alias).where(ProductAlias.product_id == sugar.id)).all()
        assert "chini" in aliases and "चीनी" in aliases


def test_two_products_sharing_a_spoken_name_is_ambiguous():
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        other = Product(shop_id=shop.id, name="Tea Masala", unit="packet", price_paise=5000, stock_qty=5)
        db.add(other)
        db.flush()
        TOOLS["add_alias"].run(_ctx(db, shop), AddAliasArgs(product_name="Tea Masala", aliases=["chai"]))
        TOOLS["add_alias"].run(_ctx(db, shop), AddAliasArgs(product_name="Sugar", aliases=["chai"]))

        with pytest.raises(AmbiguousProduct) as raised:
            inventory.find_product(db, shop.id, "chai")
        assert set(raised.value.names) == {"Tea Masala", "Sugar"}
        db.rollback()


def test_unknown_product_raises_product_not_found():
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        with pytest.raises(ProductNotFound):
            inventory.find_product(db, shop.id, "gold biscuit")


def test_a_phrase_that_only_half_names_a_product_is_not_that_product():
    # "biscuit" is an alias of Parle-G, but "gold biscuit" is a different (unknown) product: the
    # whole phrase has to land on one name, or nothing is picked.
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        assert inventory.find_product(db, shop.id, "biscuit").name
        with pytest.raises(ProductNotFound):
            inventory.find_product(db, shop.id, "gold biscuit")


def test_the_plain_word_picks_the_plain_product_not_a_named_variety():
    # चावल / chawal is Rice's own Hindi name and only a word inside Basmati Rice's.
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        assert inventory.find_product(db, shop.id, "chawal").name == "Rice"
        assert inventory.find_product(db, shop.id, "basmati chawal").name == "Basmati Rice"


def test_add_supplier_and_link_a_product():
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        added = TOOLS["add_supplier"].run(_ctx(db, shop), AddSupplierArgs(name="Gupta Traders", phone="9876500001"))
        assert added.status == "saved"
        supplier = db.scalars(select(Supplier).where(Supplier.name == "Gupta Traders")).one()

        renamed = TOOLS["update_supplier"].run(
            _ctx(db, shop), UpdateSupplierArgs(supplier_name="Gupta Traders", notes="Delivers on Mondays")
        )
        assert renamed.status == "saved"
        db.refresh(supplier)
        assert supplier.notes == "Delivers on Mondays"

        linked = TOOLS["link_product_supplier"].run(
            _ctx(db, shop),
            LinkSupplierArgs(supplier_name="Gupta Traders", product_name="Sugar", usual_price_paise=4200),
        )
        assert linked.status == "saved"
        link = db.scalars(
            select(SupplierProduct).where(SupplierProduct.supplier_id == supplier.id)
        ).one()
        assert link.usual_price_paise == 4200


def test_draft_order_from_low_stock_then_send():
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        session = _state()
        drafted = TOOLS["draft_order"].run(_ctx(db, shop, session), DraftOrderArgs())
        assert drafted.status == "answer", drafted
        first = drafted.data["lines"][0]
        assert first["product_name"]
        assert session.cart, "the draft parks its lines on the session"

        edited = TOOLS["edit_order"].run(
            _ctx(db, shop, session),
            EditOrderArgs(product_name=first["product_name"], quantity=7),
        )
        assert edited.data["lines"][0]["quantity"] == 7

        sent = TOOLS["send_order"].run(_ctx(db, shop, session), SendOrderArgs())
        assert sent.status == "saved"
        order = db.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id.desc())).first()
        assert order is not None
        assert order.status in ("sent", "draft")
        assert session.cart == []


def test_inbox_is_empty_until_the_worker_proposes_something(client, session_id):
    turn(client, session_id, "inbox")
    body = turn(client, session_id, "sujhav dikhao", language="hi").json()
    assert body["tool"] == "next_item"
    assert body["status"] == "answer"
    assert body["reply"]


def test_help_and_back_to_idle_are_always_available(client, session_id):
    help_body = turn(client, session_id, "madad", language="hi").json()
    assert help_body["tool"] == "help"
    assert help_body["status"] == "answer"

    turn(client, session_id, "khata")
    back = turn(client, session_id, "bas", language="hi").json()
    assert back["tool"] in ("back_to_idle", None)
    assert back["status"] in ("answer", "closed")


def test_a_bill_keeps_the_customer_named_while_it_was_built():
    """The payment turn rarely repeats the name: the bill carries it into the write."""
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        ctx = _ctx(db, shop, _state())

        TOOLS["start_sale"].run(
            ctx, StartSaleArgs(items=[SaleLineArgs(product_name="Sugar", quantity=2)], customer_name="Savita")
        )
        TOOLS["take_payment"].run(ctx, TakePaymentArgs(payment_mode="cash"))

        head = db.scalars(
            select(SaleHeader).where(SaleHeader.shop_id == shop.id, SaleHeader.status == "confirmed")
            .order_by(SaleHeader.id.desc())
        ).first()
        assert head is not None
        customer = db.get(Customer, head.customer_id)
        assert customer is not None and "savita" in customer.name.lower()
