"""One breath, more than one tool: the queue runs in order, a write parks it, a question resumes it."""

import pytest
from sqlalchemy import select

from app.agent import drafts
from app.api import routes
from app.api.routes import current_shop
from app.config import get_settings
from app.db import SessionLocal
from app.models import Product, VoiceSession
from app.orchestrator.tools import AddAliasArgs, ToolContext, TOOLS
from app.providers.base import Plan, PlanStep
from app.seed import load_demo_data, reset_demo_data


class Scripted:
    """A planner that says exactly what the test told it to — and counts how often it was asked."""

    name = "scripted"

    def __init__(self, plans: list[Plan]) -> None:
        self.plans = list(plans)
        self.asked = 0

    def plan(self, **_kwargs) -> Plan:
        self.asked += 1
        return self.plans.pop(0) if self.plans else Plan(reply="kya karna hai?")


@pytest.fixture()
def stocked_shop():
    slug = get_settings().demo_shop_slug
    with SessionLocal() as db:
        reset_demo_data(db, slug)
        load_demo_data(db, slug)
    return slug


def _turn(client, session_id, text, language="hi"):
    return client.post(f"/api/sessions/{session_id}/turn", data={"text": text, "language": language})


def _stock_of(name: str) -> int:
    with SessionLocal() as db:
        product = db.scalars(select(Product).where(Product.name == name)).first()
        return int(product.stock_qty)


def _script(monkeypatch, plans: list[Plan]) -> Scripted:
    scripted = Scripted(plans)
    monkeypatch.setattr(routes.orchestrator, "reasoning", scripted)
    return scripted


def _ctx(db, shop):
    return ToolContext(db=db, shop=shop, language="hi", transcript="test")


def test_an_ambiguous_product_is_asked_once_and_doosra_wala_answers_it(client, stocked_shop, monkeypatch):
    with SessionLocal() as db:
        shop = current_shop(db, get_settings())
        db.add(Product(shop_id=shop.id, name="Tea Masala", unit="packet", price_paise=5000, stock_qty=5))
        db.flush()
        for name in ("Sugar", "Tea Masala"):
            TOOLS["add_alias"].run(_ctx(db, shop), AddAliasArgs(product_name=name, aliases=["chai"]))
        db.commit()

    scripted = _script(monkeypatch, [Plan(tool="ask_price", arguments={"product_name": "chai"})])
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    asked = _turn(client, session_id, "chai ka kitna hai").json()

    assert asked["status"] == "answer"
    assert "Sugar" in asked["reply"] and "Tea Masala" in asked["reply"]
    with SessionLocal() as db:
        parked = db.get(VoiceSession, session_id).context["pending_clarification"]
        assert parked["candidates"] == ["Sugar", "Tea Masala"]

    picked = _turn(client, session_id, "doosra wala").json()

    assert picked["tool"] == "ask_price"
    assert picked["status"] == "answer"
    assert "50" in picked["reply"], "the second choice's price, not Sugar's"
    assert scripted.asked == 1, "the parked choice answered without a second model call"


def test_the_open_bill_survives_a_lost_session_cart(client, stocked_shop, monkeypatch):
    _script(
        monkeypatch,
        [
            Plan(tool="start_sale", arguments={}),
            Plan(tool="add_item", arguments={"product_name": "Parle-G Biscuits", "quantity": 2}),
            Plan(tool="read_total", arguments={}),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session_id, "naya bill shuru karo")
    _turn(client, session_id, "do Parle-G")
    _turn(client, session_id, "haan")

    with SessionLocal() as db:
        assert drafts.payload_for(db, current_shop(db, get_settings()).id, "sale")["cart"], (
            "the open bill is written to the shop, not only to the session row"
        )
        row = db.get(VoiceSession, session_id)
        row.cart = []  # a deploy or a wiped row loses the session's copy, the shop's copy stays
        db.commit()

    total = _turn(client, session_id, "bill dikhao").json()

    assert total["tool"] == "read_total"
    assert total["data"]["cart"][0]["quantity"] == 2, "the bill came back from the shop's draft"
    assert total["data"]["total_paise"] > 0


def test_an_empty_session_starts_with_an_empty_bill(client, stocked_shop, monkeypatch):
    _script(
        monkeypatch,
        [
            Plan(tool="start_sale", arguments={}),
            Plan(tool="add_item", arguments={"product_name": "Parle-G Biscuits", "quantity": 2}),
        ],
    )
    first = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, first, "naya bill shuru karo")
    _turn(client, first, "do Parle-G")
    _turn(client, first, "haan")

    second = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    with SessionLocal() as db:
        assert db.get(VoiceSession, second).cart == [], "a fresh idle session must not inherit the bill"


def test_a_two_step_queue_runs_the_first_tool_and_parks_the_write(client, stocked_shop, monkeypatch):
    before = _stock_of("Parle-G Biscuits")
    _script(
        monkeypatch,
        [
            Plan(
                steps=[
                    PlanStep(kind="tool", tool="start_sale", arguments={}),
                    PlanStep(
                        kind="tool",
                        tool="add_item",
                        arguments={"product_name": "Parle-G Biscuits", "quantity": 2},
                    ),
                    PlanStep(kind="tool", tool="take_payment", arguments={"payment_mode": "cash"}),
                ]
            )
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    body = _turn(client, session_id, "do Parle-G bech do, cash").json()

    # The queue ran two steps and then parked the write: nothing is on the book yet.
    assert body["status"] == "needs_confirmation"
    assert body["tool"] == "take_payment"
    assert _stock_of("Parle-G Biscuits") == before

    confirmed = _turn(client, session_id, "haan").json()

    assert confirmed["status"] == "saved"
    assert _stock_of("Parle-G Biscuits") == before - 2


def test_the_answer_to_a_parked_question_fills_the_slot_without_asking_the_model(client, stocked_shop, monkeypatch):
    scripted = _script(
        monkeypatch,
        [
            Plan(steps=[PlanStep(kind="tool", tool="start_sale", arguments={})]),
            # product_name left out: the assistant has to ask which one.
            Plan(steps=[PlanStep(kind="tool", tool="add_item", arguments={"quantity": 2})]),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session_id, "nayi bikri")
    asked = _turn(client, session_id, "do jod do").json()

    assert asked["status"] == "error"
    assert asked["error_code"] == "invalid_arguments"

    resumed = _turn(client, session_id, "Parle-G Biscuits").json()

    assert resumed["status"] == "answer"
    assert scripted.asked == 2, "the parked question is answered by the resume, not by another plan call"
    assert [line["product_name"] for line in resumed["data"]["cart"]] == ["Parle-G Biscuits"]
    assert resumed["data"]["cart"][0]["quantity"] == 2


def test_the_steps_after_a_parked_write_run_when_it_is_confirmed(client, stocked_shop, monkeypatch):
    before = _stock_of("Parle-G Biscuits")
    _script(
        monkeypatch,
        [
            Plan(
                steps=[
                    PlanStep(kind="tool", tool="go_stock", arguments={}),
                    PlanStep(
                        kind="tool",
                        tool="adjust_stock",
                        arguments={"product_name": "Parle-G Biscuits", "quantity": 7, "reason": "count"},
                    ),
                    PlanStep(kind="tool", tool="check_stock", arguments={"product_name": "Parle-G Biscuits"}),
                ]
            )
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    parked = _turn(client, session_id, "Parle-G ka stock 7 hai").json()

    assert parked["status"] == "needs_confirmation"
    assert parked["trace"]["queued"] == 1, "the stock question after the write waits on the row"
    assert _stock_of("Parle-G Biscuits") == before
    with SessionLocal() as db:
        row = db.get(VoiceSession, session_id)
        assert [step["tool"] for step in row.plan_state["steps"]] == ["check_stock"]

    confirmed = _turn(client, session_id, "haan").json()

    assert confirmed["status"] == "saved"
    assert _stock_of("Parle-G Biscuits") == 7
    assert confirmed["tool"] == "check_stock", "the held-back step ran, it was not dropped"
    assert confirmed["trace"]["queued"] == 0
    with SessionLocal() as db:
        assert db.get(VoiceSession, session_id).plan_state is None


def test_a_rejected_write_cancels_the_rest_of_the_sentence(client, stocked_shop, monkeypatch):
    _script(
        monkeypatch,
        [
            Plan(
                steps=[
                    PlanStep(kind="tool", tool="go_stock", arguments={}),
                    PlanStep(
                        kind="tool",
                        tool="adjust_stock",
                        arguments={"product_name": "Parle-G Biscuits", "quantity": 7, "reason": "count"},
                    ),
                    PlanStep(kind="tool", tool="check_stock", arguments={"product_name": "Parle-G Biscuits"}),
                ]
            )
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session_id, "Parle-G ka stock 7 hai")

    cancelled = _turn(client, session_id, "nahi").json()

    assert cancelled["status"] == "cancelled"
    assert cancelled["trace"]["queued"] == 0
    with SessionLocal() as db:
        assert db.get(VoiceSession, session_id).plan_state is None
