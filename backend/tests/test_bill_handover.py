"""One bill, one customer: the money words, the cart and the parked step never outlive the bill.

These are the counter bugs the owner hit while testing: a "nakad" that added another line, a
correction to UPI that "cancelled" the sale while the goods stayed in the cart, and the next
customer's order arriving with the last customer's notebook already in it.
"""

import pytest
from sqlalchemy import select

from app.api import routes
from app.config import get_settings
from app.db import SessionLocal
from app.models import Sale, VoiceSession
from app.providers.base import Plan, PlanStep
from app.seed import load_demo_data, reset_demo_data


class Scripted:
    name = "scripted"

    def __init__(self, plans):
        self.plans = list(plans)

    def plan(self, **_kwargs):
        return self.plans.pop(0) if self.plans else Plan(reply="kya karna hai?")


BASELINE = {"sale_id": 0}


@pytest.fixture()
def stocked_shop():
    slug = get_settings().demo_shop_slug
    with SessionLocal() as db:
        reset_demo_data(db, slug)
        load_demo_data(db, slug)
        rows = list(db.execute(select(Sale.sale_id)).scalars())
        BASELINE["sale_id"] = max(rows) if rows else 0
    return slug


def _turn(client, session_id, text, language="hi"):
    return client.post(f"/api/sessions/{session_id}/turn", data={"text": text, "language": language})


def _script(monkeypatch, plans):
    scripted = Scripted(plans)
    monkeypatch.setattr(routes.orchestrator, "reasoning", scripted)
    return scripted


def _session(session_id):
    with SessionLocal() as db:
        row = db.get(VoiceSession, session_id)
        return {
            "mode": row.mode,
            "cart": [(line["product_name"], line["quantity"]) for line in (row.cart or [])],
            "pending": row.context.get("pending"),
            "bill_payment": row.context.get("bill_payment"),
            "bill_customer": row.context.get("bill_customer"),
        }


def _sales():
    """Sales written since the fixture: the demo seed has its own history behind it."""
    with SessionLocal() as db:
        rows = list(
            db.execute(select(Sale).where(Sale.sale_id > BASELINE["sale_id"]).order_by(Sale.sale_id)).scalars()
        )
    seen: dict[int, Sale] = {}
    for row in rows:
        seen.setdefault(row.sale_id, row)
    return list(seen.values())


def _lines(sale_id):
    with SessionLocal() as db:
        rows = db.execute(select(Sale).where(Sale.sale_id == sale_id)).scalars()
        return [(row.product.name, row.quantity) for row in rows]


def _sell_sugar():
    return Plan(
        steps=[
            PlanStep(kind="tool", tool="start_sale", arguments={}),
            PlanStep(kind="tool", tool="add_item", arguments={"product_name": "Sugar", "quantity": 2}),
        ],
        reading="command",
    )


def test_a_money_word_on_an_open_bill_is_a_payment_not_another_line(client, stocked_shop, monkeypatch):
    """"nakad" once re-added the last product because the planner looked for goods in it."""
    _script(
        monkeypatch,
        [
            _sell_sugar(),
            Plan(tool="add_item", arguments={"product_name": "Sugar", "quantity": 2}, reading="command"),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    _turn(client, session_id, "do kilo chini bech do")
    paid = _turn(client, session_id, "nakad").json()

    assert paid["tool"] == "take_payment", paid
    assert _session(session_id)["cart"] == [("Sugar", 2)]


def test_a_correction_to_upi_settles_the_bill_instead_of_cancelling_it(client, stocked_shop, monkeypatch):
    """The owner said "change to UPI" and was told the sale was cancelled — with the bill still open."""
    _script(
        monkeypatch,
        [
            _sell_sugar(),
            Plan(tool="take_payment", arguments={"payment_mode": "cash"}, reading="command"),
            Plan(tool=None, arguments={}, reply="theek hai, transaction cancel kar diya", reading="reject"),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    _turn(client, session_id, "do kilo chini bech do")
    _turn(client, session_id, "nakad")
    settled = _turn(client, session_id, "ye UPI kar do").json()

    assert settled["status"] == "saved", settled
    sales = _sales()
    assert len(sales) == 1
    assert sales[0].payment_mode == "upi"


def test_a_no_on_the_bill_keeps_the_bill_and_writes_nothing(client, stocked_shop, monkeypatch):
    _script(
        monkeypatch,
        [
            _sell_sugar(),
            Plan(tool=None, arguments={}, reply="theek hai, band kar diya", reading="reject"),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    _turn(client, session_id, "do kilo chini bech do")
    declined = _turn(client, session_id, "nahi").json()

    assert declined["status"] == "answer", declined
    assert _sales() == []
    state = _session(session_id)
    assert state["mode"] == "SALE" and state["cart"] == [("Sugar", 2)]


def test_the_next_customer_gets_a_clean_cart(client, stocked_shop, monkeypatch):
    """A finished bill left its cart, customer and parked step behind for the next customer."""
    _script(
        monkeypatch,
        [
            _sell_sugar(),
            # "nakad" is answered on the bill with no model call, so the script has no plan for it.
            Plan(
                steps=[
                    PlanStep(kind="tool", tool="start_sale", arguments={}),
                    PlanStep(kind="tool", tool="add_item", arguments={"product_name": "Bath Soap", "quantity": 3}),
                ],
                reading="command",
            ),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    _turn(client, session_id, "do kilo chini bech do")
    _turn(client, session_id, "nakad")
    saved = _turn(client, session_id, "haan").json()  # a "haan" answers the park, no plan call
    assert saved["status"] == "saved", saved

    after = _session(session_id)
    assert after["cart"] == [] and after["pending"] is None
    assert after["mode"] == "IDLE"
    assert after["bill_payment"] is None and after["bill_customer"] is None

    _turn(client, session_id, "teen sabun bech do")
    assert _session(session_id)["cart"] == [("Bath Soap", 3)]
    assert len(_sales()) == 1


def test_a_saved_bill_is_written_once_even_with_a_step_still_queued(client, stocked_shop, monkeypatch):
    """The read-back was spoken twice and the queue still held a payment step after the save."""
    _script(
        monkeypatch,
        [
            Plan(
                steps=[
                    PlanStep(kind="tool", tool="start_sale", arguments={}),
                    PlanStep(kind="tool", tool="add_item", arguments={"product_name": "Sugar", "quantity": 2}),
                    PlanStep(kind="tool", tool="take_payment", arguments={"payment_mode": "cash"}),
                ],
                reading="command",
            )
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    _turn(client, session_id, "do kilo chini nakad bech do")
    settled = _turn(client, session_id, "haan").json()

    assert settled["status"] == "saved", settled
    assert len(_sales()) == 1
    assert _session(session_id)["pending"] is None


def test_a_payment_mode_is_not_carried_from_the_last_bill(client, stocked_shop, monkeypatch):
    """"nakad" for one customer used to pay the next customer's bill without being asked."""
    _script(monkeypatch, [_sell_sugar(), Plan(tool="take_payment", arguments={"payment_mode": "cash"}, reading="command")])
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    _turn(client, session_id, "do kilo chini bech do")
    _turn(client, session_id, "nakad")
    _turn(client, session_id, "haan")

    assert len(_sales()) == 1
    state = _session(session_id)
    assert state["bill_payment"] is None  # that bill is closed; its mode belongs to it
