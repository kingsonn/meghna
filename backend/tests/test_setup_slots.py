"""The setup queue's two entry points share one grammar: an ordinal means the same in both.

The owner can correct the batch while the queue is idle ("doosre item ka rate 28 karo") or while a
question is open ("rate 30 karo" for the item being asked), and the question says where it sits.
"""

import pytest
from sqlalchemy import select

from app.agent import slots
from app.config import get_settings
from app.db import SessionLocal
from app.models import Product, Shop
from app.seed import load_empty_shop, reset_demo_data


@pytest.fixture()
def empty_shop():
    slug = get_settings().demo_shop_slug
    with SessionLocal() as db:
        reset_demo_data(db, slug)
        load_empty_shop(db, slug)
        return slug


def _shop(db) -> Shop:
    return db.scalars(select(Shop).where(Shop.slug == get_settings().demo_shop_slug)).one()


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


def _seed_queue(lines, language="hi") -> None:
    with SessionLocal() as db:
        shop = _shop(db)
        slots.merge(db, shop.id, lines, source="voice")
        slots.ask_next(db, shop.id, language)
        db.commit()


def _queue() -> list[dict]:
    with SessionLocal() as db:
        return slots.load(db, _shop(db).id)["items"]


def test_an_ordinal_rate_edit_lands_on_the_second_item(client, empty_shop):
    _seed_queue(
        [
            {"name": "atta", "quantity": 5, "unit": "kg", "price_paise": 0},
            {"name": "sugar", "quantity": 2, "unit": "kg", "price_paise": 0},
        ]
    )
    sid = _session(client)

    body = _turn(client, sid, "doosre item ka rate 28 karo")

    assert body["status"] == "answer"
    assert "sugar" in body["reply"]
    assert [item["price_paise"] for item in _queue()] == [0, 2800]


def test_dropping_the_first_item_leaves_the_rest(client, empty_shop):
    _seed_queue(
        [
            {"name": "atta", "quantity": 5, "unit": "kg", "price_paise": 4500},
            {"name": "sugar", "quantity": 2, "unit": "kg", "price_paise": 4800},
        ]
    )
    sid = _session(client)

    body = _turn(client, sid, "pehla wala hata do")

    assert body["status"] == "needs_confirmation", "the batch is complete, so it reads back what will be saved"
    assert [item["name"] for item in _queue()] == ["sugar"]


def test_a_bare_rate_edit_targets_the_item_being_asked(client, empty_shop, monkeypatch):
    from app.api import routes

    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner(
            "setup_add_stock",
            {
                "items": [
                    {"name": "atta", "quantity": 5, "unit": "kg", "price_paise": 4500},
                    {"name": "sugar", "quantity": 2, "unit": "kg", "price_paise": 0},
                ]
            },
        ),
    )
    sid = _session(client)
    asked = _turn(client, sid, "atta aur sugar stock mein daal do")
    assert "sugar" in asked["reply"]

    body = _turn(client, sid, "rate 30 karo")

    assert body["status"] == "needs_confirmation", "both lines are priced now, so it reads the batch back"
    assert [item["price_paise"] for item in _queue()] == [4500, 3000]


def test_questions_name_the_product_without_spoken_fractions(client, empty_shop, monkeypatch):
    from app.api import routes

    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner(
            "setup_add_stock",
            {
                "items": [
                    {"name": "atta", "quantity": 5, "unit": "kg", "price_paise": 0},
                    {"name": "sugar", "quantity": 2, "unit": "kg", "price_paise": 0},
                ]
            },
        ),
    )
    sid = _session(client)

    first = _turn(client, sid, "atta sugar stock mein daal do")

    assert "atta" in first["reply"] and "/" not in first["reply"]

    second = _turn(client, sid, "40")

    assert "sugar" in second["reply"] and "/" not in second["reply"]


def test_the_ordinal_grammar_is_shared(client, empty_shop):
    from app import spoken

    assert spoken.ordinal("doosre item ka rate") == 1
    assert spoken.ordinal("पहला वाला हटा दो") == 0
    assert spoken.ordinal("koi bhi nahi") is None
    with SessionLocal() as db:
        assert db.scalar(select(Product.id)) is None


def test_the_queue_names_every_line_and_the_field_it_is_missing():
    payload = {
        "items": [
            {"name": "notebook", "quantity": 0, "unit": "pc", "price_paise": 0},
            {"name": "pen", "quantity": 50, "unit": "pc", "price_paise": 0},
            {"name": "milk", "quantity": 6, "unit": "packet", "price_paise": 2200},
        ]
    }

    lines = slots.queued_lines(payload)

    assert [(line["name"], line["missing"]) for line in lines] == [
        ("notebook", "quantity"),
        ("pen", "price"),
        ("milk", None),
    ]


def test_the_question_the_queue_is_waiting_on_is_read_without_moving_it():
    payload = {"items": [{"name": "pen", "quantity": 50, "unit": "pc", "price_paise": 0}]}

    question = slots.pending_question(payload, "hi")

    assert "pen" in question
    assert payload.get("ask") is None, "reading the queue's question does not consume it"


def test_one_sentence_prices_one_item_and_drops_another(client, empty_shop):
    _seed_queue(
        [
            {"name": "Biscuit", "quantity": 3, "unit": "packet", "price_paise": 1500},
            {"name": "Soap", "quantity": 10, "unit": "pc", "price_paise": 0},
        ]
    )
    sid = _session(client)

    body = _turn(
        client,
        sid,
        "doosre wale ka rate pachhees rupaye kar do, aur biscuit hata do, woh dukaan mein nahi hai",
    )

    assert body["status"] in ("answer", "needs_confirmation")
    queue = _queue()
    assert [item["name"] for item in queue] == ["Soap"], "the biscuit is dropped, not the second item"
    assert queue[0]["price_paise"] == 2500
