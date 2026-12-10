"""One breath, more than one tool: the queue runs in order, a write parks it, a question resumes it."""

import pytest
from sqlalchemy import select

from app.agent import drafts
from app.api import routes
from app.api.routes import current_shop
from app.config import get_settings
from app.db import SessionLocal
from app.models import Product, PurchaseOrder, Sale, VoiceSession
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
            # "haan" with nothing parked is the planner's turn to read: it answers and does nothing.
            Plan(reply="हाँ, बोलिए।", reading="confirm"),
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


def test_a_command_the_model_only_talked_about_is_planned_again(client, stocked_shop, monkeypatch):
    """A plan that reads the turn as work and calls nothing parks nothing.

    The owner's next "haan" then has nothing to confirm, so the same turn is planned once more with
    the mistake named; the answer the owner hears is what the second call did.
    """
    scripted = _script(
        monkeypatch,
        [
            Plan(reply="Fatima ke udhaar mein do maggi likh di, sahi hai?", reading="command"),
            Plan(tool="get_shop_info", arguments={}, reading="question"),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    body = _turn(client, session_id, "Fatima ko do maggi udhaar likh do").json()

    assert scripted.asked == 2
    assert body["tool"] == "get_shop_info"
    assert "sahi hai" not in body["reply"]


def test_a_question_answered_without_a_tool_is_not_planned_again(client, stocked_shop, monkeypatch):
    """Only a turn that says the owner asked for work earns the second call; an answer is an answer."""
    scripted = _script(
        monkeypatch,
        [Plan(reply="dukaan khuli hai.", reading="question")],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    body = _turn(client, session_id, "dukaan khuli hai?").json()

    assert scripted.asked == 1
    assert body["status"] == "answer"


def test_a_read_answered_before_a_parked_write_is_still_spoken(client, stocked_shop, monkeypatch):
    """ "Make it 25 and tell me how many are left": the count is answered now, the price waits."""
    before = _stock_of("Parle-G Biscuits")
    _script(
        monkeypatch,
        [
            Plan(
                steps=[
                    PlanStep(kind="tool", tool="check_stock", arguments={"product_name": "Parle-G Biscuits"}),
                    PlanStep(
                        kind="tool",
                        tool="set_price",
                        arguments={"product_name": "Parle-G Biscuits", "price_paise": 2500},
                    ),
                ]
            )
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    body = _turn(client, session_id, "Parle-G ka daam 25 karo aur batao kitna bacha hai").json()

    assert body["status"] == "needs_confirmation"
    assert body["tool"] == "set_price"
    assert str(before) in body["reply"], f"the count was left out of the line: {body['reply']!r}"
    assert "25" in body["reply"]

    confirmed = _turn(client, session_id, "haan").json()

    assert confirmed["status"] == "saved"
    with SessionLocal() as db:
        product = db.scalars(select(Product).where(Product.name == "Parle-G Biscuits")).first()
        assert product.price_paise == 2500


def test_a_drafted_order_is_sent_by_the_next_yes(client, stocked_shop, monkeypatch):
    """A draft ends in "send it?"; the send is parked so the owner's "haan" sends it.

    Before this, the yes turn planned send_order afresh, spoke the same read-back again and left the
    order unwritten however many times the owner agreed.
    """
    _script(monkeypatch, [Plan(tool="draft_order", arguments={}, reading="command")])
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    drafted = _turn(client, session_id, "jo stock kam hai wo mangwa do").json()

    assert drafted["status"] == "needs_confirmation"
    assert drafted["tool"] == "send_order"

    sent = _turn(client, session_id, "haan").json()

    assert sent["status"] == "saved"
    with SessionLocal() as db:
        assert db.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id.desc())).first() is not None


def test_a_queue_that_drafts_the_order_parks_the_send_too(client, stocked_shop, monkeypatch):
    """A one-step queue is still a draft: it has asked "send it?", so the send must be parked."""
    _script(
        monkeypatch,
        [
            Plan(steps=[PlanStep(kind="tool", tool="draft_order", arguments={})], reading="command"),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    drafted = _turn(client, session_id, "stock kam hai, order banao").json()

    assert drafted["status"] == "needs_confirmation"
    assert drafted["tool"] == "send_order"

    sent = _turn(client, session_id, "haan bhej do").json()

    assert sent["status"] == "saved"
    with SessionLocal() as db:
        assert db.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id.desc())).first() is not None


def test_the_model_calling_send_order_again_answers_the_parked_read_back(client, stocked_shop, monkeypatch):
    """"haan bhej do" planned as send_order again, with nothing new in the arguments, is the yes."""
    _script(
        monkeypatch,
        [
            Plan(tool="draft_order", arguments={}, reading="command"),
            Plan(tool="send_order", arguments={}, reading="command"),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    drafted = _turn(client, session_id, "jo stock kam hai wo mangwa do").json()
    assert drafted["status"] == "needs_confirmation"

    sent = _turn(client, session_id, "haan bhej do").json()

    assert sent["status"] == "saved"
    with SessionLocal() as db:
        assert db.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id.desc())).first() is not None


def test_a_haan_that_replans_draft_then_send_still_sends(client, stocked_shop, monkeypatch):
    """The model re-planning the whole sentence on "haan" ends on the parked write: it is the yes."""
    _script(
        monkeypatch,
        [
            Plan(
                steps=[
                    PlanStep(kind="tool", tool="draft_order", arguments={}),
                    PlanStep(kind="tool", tool="send_order", arguments={}),
                ],
                reading="command",
            ),
            Plan(
                steps=[
                    PlanStep(kind="tool", tool="draft_order", arguments={}),
                    PlanStep(kind="tool", tool="send_order", arguments={}),
                ],
                reading="command",
            ),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    drafted = _turn(client, session_id, "jo stock kam hai wo mangwa ke bhej do").json()
    assert drafted["status"] == "needs_confirmation"
    assert drafted["tool"] == "send_order"

    sent = _turn(client, session_id, "haan, bhej do").json()

    assert sent["status"] == "saved"
    with SessionLocal() as db:
        assert db.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id.desc())).first() is not None


def test_a_queue_that_prices_before_it_sells_still_prices(client, stocked_shop, monkeypatch):
    """A step before the parked write still runs: the yes answers the write, it does not replace the queue."""
    _script(
        monkeypatch,
        [
            Plan(
                steps=[
                    PlanStep(
                        kind="tool",
                        tool="start_sale",
                        arguments={"product_name": "Sugar", "quantity": 2, "payment_mode": "cash"},
                    )
                ],
                reading="command",
            ),
            Plan(
                steps=[
                    PlanStep(kind="tool", tool="set_price", arguments={"product_name": "Sugar", "price_paise": 4500}),
                    PlanStep(kind="tool", tool="take_payment", arguments={"payment_mode": "cash"}),
                ],
                reading="confirm",
            ),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    asked = _turn(client, session_id, "do kilo cheeni cash me bech do").json()
    assert asked["status"] == "needs_confirmation"
    assert asked["tool"] == "take_payment"

    done = _turn(client, session_id, "haan, 45 rupaye kilo karke bech do").json()

    assert done["status"] == "saved"
    with SessionLocal() as db:
        product = db.execute(select(Product).where(Product.name == "Sugar")).scalar_one()
        assert product.price_paise == 4500
        sale = db.execute(select(Sale).where(Sale.product_id == product.id).order_by(Sale.id.desc())).scalars().first()
        assert sale is not None and sale.unit_price_paise == 4500


def test_a_changed_write_is_read_back_again_instead_of_written(client, stocked_shop, monkeypatch):
    """New arguments on a parked write meant new information: it is spoken back, never applied."""
    _script(
        monkeypatch,
        [
            Plan(tool="draft_order", arguments={}, reading="command"),
            Plan(tool="send_order", arguments={"note": "kal subah bhejna"}, reading="command"),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session_id, "jo stock kam hai wo mangwa do").json()

    again = _turn(client, session_id, "kal subah bhejne ko bol do").json()

    assert again["status"] == "needs_confirmation"
    assert again["tool"] == "send_order"


def test_a_yes_with_nothing_parked_is_read_as_work(client, stocked_shop, monkeypatch):
    """ "usme se ek kilo bech do" answered with the confirm tool, with nothing waiting to confirm.

    The turn is planned once more with that said plainly, so the words become the sale instead of
    the owner hearing "'haan' ya 'nahi' kahiye" to a question they never asked.
    """
    scripted = _script(
        monkeypatch,
        [
            Plan(tool="confirm", arguments={}, reading="command"),
            Plan(tool="get_shop_info", arguments={}, reading="command"),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    body = _turn(client, session_id, "usme se ek kilo bech do").json()

    assert scripted.asked == 2
    assert body["tool"] == "get_shop_info"


def test_a_sale_with_no_product_named_uses_the_one_last_talked_about(client, stocked_shop, monkeypatch):
    """ "ek packet bech do" names no product: the goods are the ones the last turn priced.

    The repair call is told the shop's last product; a call that keeps a different item is left as
    the model planned it.
    """
    scripted = _script(
        monkeypatch,
        [
            Plan(tool="set_price", arguments={"product_name": "Sugar", "price_paise": 4500}, reading="command"),
            Plan(
                tool="start_sale",
                arguments={"items": [{"product_name": "Milk", "quantity": 1}], "payment_mode": "cash"},
                reading="command",
            ),
            Plan(
                tool="start_sale",
                arguments={"items": [{"product_name": "Sugar", "quantity": 1}], "payment_mode": "cash"},
                reading="command",
            ),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    _turn(client, session_id, "cheeni ka daam 45 karo")
    _turn(client, session_id, "haan")
    body = _turn(client, session_id, "ek packet bech do").json()

    assert scripted.asked == 3
    assert "चीनी" in body["reply"] or "Sugar" in body["reply"]


def test_a_queue_that_closes_the_shop_bills_the_counter_once(client, stocked_shop, monkeypatch):
    """A plan of pay-then-close used to write the bill before the owner said yes, and the close
    then found the bill again and wrote it a second time."""
    with SessionLocal() as db:
        open_before = db.scalars(select(Sale)).all()
    _script(
        monkeypatch,
        [
            Plan(
                steps=[
                    PlanStep(
                        kind="tool",
                        tool="add_item",
                        arguments={"product_name": "Parle-G Biscuits", "quantity": 2},
                    ),
                    PlanStep(kind="tool", tool="take_payment", arguments={"payment_mode": "cash"}),
                    PlanStep(kind="tool", tool="close_shop", arguments={}),
                ]
            )
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    body = _turn(client, session_id, "Parle-G bech do aur dukaan band kar do").json()

    assert body["status"] == "needs_confirmation"
    assert body["tool"] == "close_shop"
    with SessionLocal() as db:
        assert len(db.scalars(select(Sale)).all()) == len(open_before)

    confirmed = _turn(client, session_id, "haan").json()

    assert confirmed["status"] == "saved"
    with SessionLocal() as db:
        assert len(db.scalars(select(Sale)).all()) == len(open_before) + 1


def test_yes_and_no_are_offered_only_while_a_read_back_waits(stocked_shop):
    """With nothing parked, `confirm` invites a command to be answered as a yes: "gud bech do"
    came back as confirm and the sale never happened."""
    from app.engine.modes import Mode
    from app.orchestrator.orchestrator import Orchestrator
    from app.orchestrator.session_manager import SessionState

    orchestrator = Orchestrator.__new__(Orchestrator)
    state = SessionState(id="t1", shop_id=1, language="hi")

    idle = {doc.name for doc in orchestrator._docs_for_turn(
        mode=Mode.SALE, session=state, transcript="gud bech do", setup_state=None
    )}
    assert "confirm" not in idle and "reject" not in idle
    assert "start_sale" in idle

    state.pending = object()
    waiting = {doc.name for doc in orchestrator._docs_for_turn(
        mode=Mode.SALE, session=state, transcript="haan", setup_state=None
    )}
    assert "confirm" in waiting and "reject" in waiting



def test_a_note_that_carries_a_phone_number_is_put_to_the_model_as_a_record(client, stocked_shop, monkeypatch):
    """"yaad rakhna Bansal Traders naya supplier hai, number 981..." files the supplier.

    A number filed as knowledge cannot be dialled, so the sentence goes back to the model once —
    and a fact with no number or rate in it is kept exactly as the model planned it.
    """
    scripted = _script(
        monkeypatch,
        [
            Plan(tool="remember_note", arguments={"content": "Bansal Traders naya supplier, 9812345670"}, reading="command"),
            Plan(
                tool="add_supplier",
                arguments={"name": "Bansal Traders", "phone": "9812345670"},
                reading="command",
            ),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    filed = _turn(client, session_id, "yaad rakhna Bansal Traders naya supplier hai, number 9812345670").json()

    assert scripted.asked == 2
    assert filed["tool"] == "add_supplier"
    with SessionLocal() as db:
        from app.models import AgentNote, Supplier

        shop = current_shop(db, get_settings())
        supplier = db.scalars(select(Supplier).where(Supplier.shop_id == shop.id, Supplier.name == "Bansal Traders")).first()
        assert supplier is not None and supplier.phone == "9812345670"
        assert db.scalars(select(AgentNote).where(AgentNote.shop_id == shop.id)).all() == []


def test_a_yes_that_names_the_money_settles_the_open_bill(client, stocked_shop, monkeypatch):
    """"हाँ, नकद दे दो" over a bill just read out is the answer to that bill, not a new question.

    The read-back exists so nothing is written on the model's say-so alone. Here the owner said
    both halves in one breath, so the sale is written now; a bare "nakad" still read-backs.
    """
    before = _stock_of("Parle-G Biscuits")
    _script(
        monkeypatch,
        [
            Plan(
                steps=[
                    PlanStep(kind="tool", tool="start_sale", arguments={}),
                    PlanStep(kind="tool", tool="add_item", arguments={"product_name": "Parle-G Biscuits", "quantity": 2}),
                ],
                reading="command",
            ),
            Plan(tool="take_payment", arguments={"payment_mode": "cash"}, reading="confirm"),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    _turn(client, session_id, "do Parle-G bech do")
    settled = _turn(client, session_id, "haan, nakad de do").json()

    assert settled["status"] == "saved"
    assert _stock_of("Parle-G Biscuits") == before - 2


def test_the_close_speaks_its_line_once(client, stocked_shop, monkeypatch):
    """The confirm turn's own "say" echoed the close acknowledgement word for word, so the owner
    heard the same sentence twice in one breath."""
    _script(
        monkeypatch,
        [
            Plan(steps=[PlanStep(kind="tool", tool="close_shop", arguments={})]),
            Plan(steps=[PlanStep(kind="say", text="दुकान बंद कर दी गई है, कोई खुला बिल नहीं है।")]),
        ],
    )
    session_id = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    first = _turn(client, session_id, "dukaan band kar do").json()
    assert first["status"] == "needs_confirmation"

    confirmed = _turn(client, session_id, "haan").json()

    assert confirmed["status"] == "saved"
    assert "खाता सुरक्षित है" in confirmed["reply"]
    assert "कोई खुला बिल नहीं है" not in confirmed["reply"]
