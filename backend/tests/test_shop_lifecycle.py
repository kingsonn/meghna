"""The counter's three states, and the close of day that speaks what actually happened.

The states are derived from rows that already decide them (`shop_setup`, the catalogue, `is_open`),
so these tests pin the derivation rather than a stored flag: an empty catalogue can never read as
open, and a closed counter refuses work with a question the next "haan" can answer.
"""

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Shop
from app.services import analytics, inventory, lifecycle, sales, shops
from app.seed import load_empty_shop, reset_demo_data


def _shop(db) -> Shop:
    return shops.get_by_slug(db, get_settings().demo_shop_slug)


@pytest.fixture()
def empty_shop():
    slug = get_settings().demo_shop_slug
    with SessionLocal() as db:
        reset_demo_data(db, slug)
        load_empty_shop(db, slug)
        return slug


def _session(client, language="hi") -> str:
    return client.post("/api/sessions", params={"language": language}).json()["session_id"]


def _turn(client, sid, text, language="hi"):
    return client.post(f"/api/sessions/{sid}/turn", data={"text": text, "language": language}).json()


class _Planner:
    name = "fake"

    def __init__(self, tool, arguments):
        self._tool, self._arguments = tool, arguments

    def plan(self, **_kwargs):
        from app.providers.base import Plan

        return Plan(tool=self._tool, arguments=self._arguments)


def test_an_empty_catalogue_is_not_setup_even_when_the_shop_says_open(empty_shop):
    with SessionLocal() as db:
        shop = _shop(db)
        shops.set_open(db, shop, open=True)
        db.commit()
        assert lifecycle.state(db, shop) is lifecycle.Lifecycle.NOT_SETUP


def test_a_stocked_shop_is_open_then_closed():
    with SessionLocal() as db:
        shop = _shop(db)
        shops.set_open(db, shop, open=True)
        db.commit()
        assert lifecycle.state(db, shop) is lifecycle.Lifecycle.OPEN

        shops.set_open(db, shop, open=False)
        db.commit()
        assert lifecycle.state(db, shop) is lifecycle.Lifecycle.CLOSED


def test_the_lifecycle_is_spoken_by_the_shop_info_tool():
    from app.orchestrator import tools

    with SessionLocal() as db:
        shop = _shop(db)
        shops.set_open(db, shop, open=True)
        db.commit()
        ctx = tools.ToolContext(db=db, shop=shop, language="hi", transcript="dukaan ki haal")
        spec = tools.TOOLS["get_shop_info"]
        result = spec.run(ctx, spec.args_model())
        assert result.data["shop_info"]["lifecycle"] == "OPEN"


def test_a_closed_shop_refuses_a_sale_and_the_next_haan_opens_it(client, monkeypatch):
    from app.api import routes

    with SessionLocal() as db:
        shop = _shop(db)
        shops.set_open(db, shop, open=False)
        db.commit()

    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner("start_sale", {}),
    )
    sid = _session(client)

    refused = _turn(client, sid, "ek chawal laga do")

    assert refused["status"] == "needs_confirmation"
    assert "बंद" in refused["reply"]
    # The reply used to add "'हाँ' कहिए", and her own voice through the speaker did the answering.
    assert "खोल" in refused["reply"], "the refusal offers to open the shop"

    opened = _turn(client, sid, "हाँ")

    assert opened["status"] == "saved"
    with SessionLocal() as db:
        assert _shop(db).is_open is True


def test_close_of_day_speaks_the_totals_since_the_counter_opened(client, monkeypatch):
    from app.api import routes

    with SessionLocal() as db:
        shop = _shop(db)
        shops.set_open(db, shop, open=True)
        rice = inventory.find_product(db, shop.id, "Rice")
        sales.record_basket(
            db,
            shop=shop,
            lines=[(rice, 2)],
            payment_mode="cash",
            transcript="do packet chawal, cash",
        )
        total = 2 * rice.price_paise
        db.commit()

    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner("close_shop", {}),
    )
    sid = _session(client)

    read_back = _turn(client, sid, "dukaan band kar do")
    assert read_back["status"] == "needs_confirmation"

    closed = _turn(client, sid, "हाँ")

    assert closed["status"] == "saved"
    assert "1 बिक्री" in closed["reply"]
    assert str(total // 100) in closed["reply"]
    with SessionLocal() as db:
        assert _shop(db).is_open is False
        assert lifecycle.day_totals(db, _shop(db)).sales_count == 1


def test_the_day_rollup_counts_khata_charges_apart_from_cash():
    from app.services import customers

    with SessionLocal() as db:
        shop = _shop(db)
        shops.set_open(db, shop, open=True)
        rice = inventory.find_product(db, shop.id, "Rice")
        customer = customers.get_or_create_customer(db, shop.id, "Ramesh")
        sales.record_basket(
            db, shop=shop, lines=[(rice, 1)], payment_mode="cash", transcript="cash wala"
        )
        sales.record_basket(
            db,
            shop=shop,
            lines=[(rice, 1)],
            payment_mode="credit",
            transcript="udhaar wala",
            customer=customer,
        )
        db.commit()

        totals = lifecycle.day_totals(db, shop)

        assert totals.sales_count == 2
        assert totals.cash_paise == rice.price_paise
        assert totals.credit_paise == rice.price_paise
        assert totals.total_paise == 2 * rice.price_paise


def test_the_day_rollup_counts_bills_not_cart_lines():
    with SessionLocal() as db:
        shop = _shop(db)
        shops.set_open(db, shop, open=True)
        rice = inventory.find_product(db, shop.id, "Rice")
        atta = inventory.find_product(db, shop.id, "Atta")
        sales.record_basket(
            db, shop=shop, lines=[(rice, 1), (atta, 2)], payment_mode="cash", transcript="do cheez"
        )
        db.commit()

        totals = analytics.today_summary(db, shop.id)

        assert totals.count == 1
        assert totals.total_paise == rice.price_paise + 2 * atta.price_paise


def test_the_day_rollup_puts_a_part_cash_bill_remainder_in_credit():
    """₹100 cash on a ₹200 bill with Ramesh owing the rest: till ₹100, credit ₹100, once each."""
    from app.services import customers

    with SessionLocal() as db:
        shop = _shop(db)
        shops.set_open(db, shop, open=True)
        rice = inventory.find_product(db, shop.id, "Rice")
        customer = customers.get_or_create_customer(db, shop.id, "Ramesh")
        before = analytics.today_summary(db, shop.id)
        sales.record_basket(
            db,
            shop=shop,
            lines=[(rice, 2)],
            payment_mode="cash",
            customer=customer,
            extra_credit_paise=rice.price_paise,
            transcript="thoda cash thoda udhaar",
        )
        db.commit()

        totals = analytics.today_summary(db, shop.id)
        taken = totals.total_paise - before.total_paise
        cash = totals.cash_paise - before.cash_paise
        credit = totals.credit_paise - before.credit_paise

        assert taken == 2 * rice.price_paise
        assert cash == rice.price_paise
        assert credit == rice.price_paise
        assert cash + credit == taken


def test_closing_with_a_bill_on_the_counter_saves_it_first(client, monkeypatch):
    """A bill rung up before "dukaan band kar do" is money earned, not something to drop on close."""
    from app.api import routes
    from app.providers.base import Plan

    class TwoPlans:
        name = "two-plans"

        def __init__(self) -> None:
            self.plans = [
                Plan(tool="start_sale", arguments={"product_name": "Atta", "quantity": 1}, reply=""),
                Plan(tool="close_shop", arguments={}, reply=""),
            ]

        def plan(self, **_kwargs):
            return self.plans.pop(0) if self.plans else Plan(reply="?")

    monkeypatch.setattr(routes.orchestrator, "reasoning", TwoPlans())
    with SessionLocal() as db:
        shops.set_open(db, _shop(db), open=True)
        db.commit()
    sid = _session(client)

    _turn(client, sid, "ek kilo atta, cash")
    read_back = _turn(client, sid, "dukaan band kar do")

    assert read_back["status"] == "needs_confirmation"
    assert "1" in read_back["reply"]

    closed = _turn(client, sid, "haan")

    assert closed["status"] == "saved"
    with SessionLocal() as db:
        shop = _shop(db)
        assert shop.is_open is False
        assert lifecycle.day_totals(db, shop).sales_count == 1
