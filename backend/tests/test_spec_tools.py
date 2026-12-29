"""The spec's per-mode tool surface: aliases, cart, global tools, suppliers, supplier orders, inbox.

These drive the tools the way the orchestrator does (a ToolContext plus the session state) so the
checks stay fast and speak only to real services and the real database.
"""

import pytest
from sqlalchemy import func, select

from app.api.routes import current_shop
from app.config import get_settings
from app.db import SessionLocal
from app.models import AgentNote, Customer, Product, ProductAlias, PurchaseOrder, SaleHeader, Supplier, SupplierProduct
from app.orchestrator.session_manager import SessionState
from app.orchestrator.tools import (
    AddAliasArgs,
    AddSupplierArgs,
    CartAddArgs,
    DraftOrderArgs,
    EditOrderArgs,
    ForgetArgs,
    LinkSupplierArgs,
    RecallArgs,
    RememberArgs,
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
        assert session.supplier_cart and not session.cart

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
        assert session.supplier_cart == [] and session.cart == []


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


def test_remember_keeps_the_fact_and_moves_nothing_else():
    """A note is knowledge: it must not touch a sale, the khata, stock, a price or a supplier."""
    from app.models import AgentNote, KhataEntry

    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        ctx = _ctx(db, shop, _state())
        before_sales = db.scalar(select(func.count()).select_from(SaleHeader).where(SaleHeader.shop_id == shop.id))
        before_khata = db.scalar(select(func.count()).select_from(KhataEntry).where(KhataEntry.shop_id == shop.id))
        before_suppliers = db.scalar(select(func.count()).select_from(Supplier).where(Supplier.shop_id == shop.id))
        stock = {p.name: p.stock_qty for p in db.scalars(select(Product).where(Product.shop_id == shop.id))}

        result = TOOLS["remember_note"].run(
            ctx, RememberArgs(content="aata Sharma ji se aata hai, Monday delivery", tags=["supplier", "aata"])
        )

        assert result.status == "saved"
        kept = db.scalars(select(AgentNote).where(AgentNote.shop_id == shop.id)).all()
        assert [note.content for note in kept] == ["aata Sharma ji se aata hai, Monday delivery"]
        assert kept[0].status == "active" and kept[0].tags == ["supplier", "aata"]
        assert db.scalar(select(func.count()).select_from(SaleHeader).where(SaleHeader.shop_id == shop.id)) == before_sales
        assert db.scalar(select(func.count()).select_from(KhataEntry).where(KhataEntry.shop_id == shop.id)) == before_khata
        assert db.scalar(select(func.count()).select_from(Supplier).where(Supplier.shop_id == shop.id)) == before_suppliers
        assert {p.name: p.stock_qty for p in db.scalars(select(Product).where(Product.shop_id == shop.id))} == stock


def test_recall_finds_the_note_by_its_words_and_says_what_matched():
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        ctx = _ctx(db, shop, _state())
        TOOLS["remember_note"].run(ctx, RememberArgs(content="doodh Amul se aata hai, chhe baje"))
        TOOLS["remember_note"].run(ctx, RememberArgs(content="aata Sharma ji se aata hai"))

        found = TOOLS["recall_notes"].run(ctx, RecallArgs(query="aata atta flour Sharma"))

        assert found.status == "answer"
        assert found.data["notes"][0]["content"].startswith("aata Sharma")
        assert found.data["notes"][0]["matched_words"], "a word hit must be reported, not just a score"
        assert "Sharma" in found.reply


def test_recall_answers_with_the_one_fact_asked_not_every_note_the_shop_has():
    """A targeted question gets its fact; the other notes are not a list to read out."""
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        ctx = _ctx(db, shop, _state())
        TOOLS["remember_note"].run(
            ctx, RememberArgs(content="spare LED bulbs are in the blue tin above the counter")
        )
        TOOLS["remember_note"].run(ctx, RememberArgs(content="the rice supplier is Sharma ji, Monday delivery"))
        TOOLS["remember_note"].run(ctx, RememberArgs(content="the shutter key stays with the neighbour"))
        TOOLS["remember_note"].run(ctx, RememberArgs(content="gas cylinder booking number is on the wall"))

        found = TOOLS["recall_notes"].run(ctx, RecallArgs(query="where did I keep the spare LED bulbs"))

        assert found.status == "answer"
        notes = found.data["notes"]
        assert len(notes) == 1, notes
        assert "bulbs" in notes[0]["content"]
        assert "Sharma" not in found.reply and "shutter" not in found.reply


def test_recall_on_a_shop_that_knows_nothing_says_so():
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        ctx = _ctx(db, shop, _state())
        found = TOOLS["recall_notes"].run(ctx, RecallArgs(query="bijli ka bill kab aata hai"))
        assert found.status == "answer"
        assert found.data["notes"] == []


def test_forget_named_by_words_retires_one_note_and_keeps_the_sibling():
    from app.models import AgentNote

    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        ctx = _ctx(db, shop, _state())
        TOOLS["remember_note"].run(ctx, RememberArgs(content="dukan subah saat baje khulti hai"))
        TOOLS["remember_note"].run(ctx, RememberArgs(content="aata Sharma ji se aata hai"))

        dropped = TOOLS["forget_note"].run(ctx, ForgetArgs(which="dukan khulne ka samay"))

        assert dropped.status == "saved"
        assert dropped.data["forgotten"]["content"].startswith("dukan subah")
        rows = {note.content: note.status for note in db.scalars(select(AgentNote).where(AgentNote.shop_id == shop.id))}
        assert rows["dukan subah saat baje khulti hai"] == "deleted"
        assert rows["aata Sharma ji se aata hai"] == "active"


def test_forget_that_matches_several_notes_deletes_nothing():
    from app.models import AgentNote

    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        ctx = _ctx(db, shop, _state())
        TOOLS["remember_note"].run(ctx, RememberArgs(content="aata Sharma ji se aata hai"))
        TOOLS["remember_note"].run(ctx, RememberArgs(content="Sharma ji ka phone 9876543210 hai"))

        asked = TOOLS["forget_note"].run(ctx, ForgetArgs(which="Sharma ji"))

        assert asked.status == "answer"
        assert len(asked.data["notes"]) == 2
        assert asked.data["forgotten"] is None
        assert {note.status for note in db.scalars(select(AgentNote).where(AgentNote.shop_id == shop.id))} == {"active"}


def test_recall_survives_a_question_with_no_words_in_it():
    """A model can ask with "?" or an emoji: an empty tsquery is a syntax error, not zero matches."""
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        ctx = _ctx(db, shop, _state())
        TOOLS["remember_note"].run(ctx, RememberArgs(content="aata Sharma ji se aata hai"))
        found = TOOLS["recall_notes"].run(ctx, RecallArgs(query="?"))
        assert found.status == "answer"
        assert [note["content"] for note in found.data["notes"]] == ["aata Sharma ji se aata hai"]


def test_the_keyword_half_matches_any_word_not_every_word():
    """plainto_tsquery ANDs every word, so "aata kaun deta hai" found nothing; the halves are OR-ed.

    A word every question carries ("kaun", "hai", "में") is not a topic and is dropped, so a query
    of nothing but stopwords has no tsquery at all rather than matching every note.
    """
    from app.services.notes import _tsquery

    assert _tsquery("aata kaun deta hai") == "'aata' | 'deta'"
    assert _tsquery("आटा कौन देता है") == "'आटा' | 'देता'"
    assert _tsquery("kaun hai") == ""
    assert _tsquery("?!") == ""


def test_a_yes_that_repeats_the_bill_does_not_add_the_goods_twice():
    """'haan, do kilo aata de do' confirms the bill on the counter; it does not order it again."""
    from app.agent.executor import _restates_a_line

    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        state = _state()
        state.cart = [{"product_id": 1, "product_name": "Atta", "quantity": 2, "unit_price_paise": 3800}]
        ctx = _ctx(db, shop, state)
        atta = inventory.find_product(db, shop.id, "Atta")
        state.cart = [{"product_id": atta.id, "product_name": atta.name, "quantity": 2, "unit_price_paise": atta.price_paise}]

        # The owner says the goods in her own language; the line holds the shelf name.
        assert _restates_a_line(state, ctx, CartAddArgs(product_name="आटा", quantity=2)) is True
        assert _restates_a_line(state, ctx, CartAddArgs(product_name="Atta", quantity=3)) is False


def test_a_parked_write_takes_the_detail_the_readback_asked_for():
    """"haan, nakad de do" answers the question the read-back asked; it does not re-park it.

    Only the missing detail may be filled in. A field the parked call already had, changed, is new
    work and gets its own read-back, so a bill is never rewritten by a stray number.
    """
    from app.orchestrator.tools import answers_parked

    parked = {"payment_mode": None, "customer_name": None}
    assert answers_parked(parked, TakePaymentArgs(payment_mode="cash")) == {"payment_mode": "cash"}
    assert answers_parked({"payment_mode": "cash"}, TakePaymentArgs(payment_mode="cash")) == {"payment_mode": "cash"}
    assert answers_parked({"payment_mode": "cash"}, TakePaymentArgs(payment_mode="credit", customer_name="Savita")) is None


def test_the_same_fact_said_twice_is_one_note():
    """A "haan" after the save re-calls remember_note with the same words: the shop holds it once."""
    from app.services import notes

    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        shop_id = shop.id
        first = notes.remember(db, shop_id, "aata Sharma ji se aata hai")
        again = notes.remember(db, shop_id, "  aata   Sharma ji se aata hai ")

        assert again.id == first.id
        kept = db.scalars(select(AgentNote).where(AgentNote.shop_id == shop_id, AgentNote.status == "active")).all()
        assert [note.content for note in kept].count("aata Sharma ji se aata hai") == 1


def test_order_cannot_replace_a_sale_or_be_billed_as_one():
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        session = _state()
        ctx = _ctx(db, shop, session)
        session.cart = [{"product_name": "Sugar", "quantity": 2, "unit_price_paise": 4400}]
        TOOLS["draft_order"].run(ctx, DraftOrderArgs())
        assert session.supplier_cart
        assert session.cart == [{"product_name": "Sugar", "quantity": 2, "unit_price_paise": 4400}]


@pytest.mark.parametrize("text", ["Half kg sugar", "250 grams sugar", "0.5 kg sugar", "आधा किलो चीनी"])
def test_fractional_sale_does_not_round_up_or_clear_cart(text):
    from app.orchestrator.tools import SmallerUnitRequired
    from app.services import shops

    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        shops.set_open(db, shop, open=True)
        session = _state()
        session.cart = [{"product_name": "Milk", "quantity": 1}]
        ctx = ToolContext(db=db, shop=shop, language="en", transcript=text, session=session)
        with pytest.raises(SmallerUnitRequired):
            TOOLS["start_sale"].run(ctx, StartSaleArgs(product_name="Sugar", quantity=1))
        assert session.cart == [{"product_name": "Milk", "quantity": 1}]
