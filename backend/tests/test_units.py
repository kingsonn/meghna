"""Pack sizes: the arithmetic the shop already knows, and one question for what it does not.

A sale must never guess a pack: "2 dozen" is 24 pieces everywhere, "2 kilo" is 2000 grams only when
the product is kept in grams, and an unknown word ("peti") is asked once and then remembered.
"""

from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Product, ProductUnit, Shop
from app.services import inventory, shops, units


def _shop(db) -> Shop:
    return shops.get_by_slug(db, get_settings().demo_shop_slug)


def _session(client, language="hi") -> str:
    return client.post("/api/sessions", params={"language": language}).json()["session_id"]


def _turn(client, sid, text, language="hi"):
    return client.post(f"/api/sessions/{sid}/turn", data={"text": text, "language": language}).json()


def _start_sale(client, sid):
    from app.api import routes

    routes.orchestrator.reasoning = _Planner("start_sale", {})
    started = _turn(client, sid, "naya bill shuru karo")
    assert started["status"] == "answer", started


def _countable_product(db, shop, *, need: int):
    """A product sold by the piece, with enough on the shelf for the pack being tested."""
    return db.scalars(
        select(Product)
        .where(Product.shop_id == shop.id, Product.unit == "pc", Product.stock_qty >= need)
        .order_by(Product.id)
    ).first()


class _Planner:
    name = "fake"

    def __init__(self, tool, arguments):
        self._tool, self._arguments = tool, arguments

    def plan(self, **_kwargs):
        from app.providers.base import Plan

        return Plan(tool=self._tool, arguments=self._arguments)


def test_fixed_packs_are_arithmetic():
    assert units.fixed_factor("dozen") == (12, "pc")
    assert units.fixed_factor("half_dozen") == (6, "pc")
    assert units.fixed_factor("peti") is None


def test_weights_convert_only_against_the_smaller_base_unit():
    assert units.to_base(2, "kilo", "g") == (2000, "g")
    assert units.to_base(2, "kg", "g") == (2000, "g")
    assert units.to_base(2, "kilo", "kg") is None
    assert units.to_base(1, "litre", "ml") == (1000, "ml")
    assert units.to_base(1, "bottle", "pc") is None


def test_two_dozen_adds_twenty_four_and_takes_twenty_four_off_the_shelf(client, monkeypatch):
    from app.api import routes

    with SessionLocal() as db:
        shop = _shop(db)
        shops.set_open(db, shop, open=True)
        soap = _countable_product(db, shop, need=24)
        before, pid, name = soap.stock_qty, soap.id, soap.name
        db.commit()

    sid = _session(client)
    _start_sale(client, sid)
    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner("add_item", {"product_name": name, "quantity": 2}),
    )

    added = _turn(client, sid, f"2 dozen {name} laga do")

    assert added["status"] == "answer"
    assert added["data"]["cart"][0]["quantity"] == 24

    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner("take_payment", {"payment_mode": "cash"}),
    )
    paid = _turn(client, sid, "cash")
    assert paid["status"] == "needs_confirmation"

    confirmed = _turn(client, sid, "haan")
    assert confirmed["status"] == "saved"
    assert confirmed["data"]["basket"]["lines"][0]["quantity"] == 24

    with SessionLocal() as db:
        soap = db.scalars(select(Product).where(Product.id == pid)).one()
        assert soap.stock_qty == before - 24


def test_an_unknown_pack_word_is_asked_once_and_remembered(client, monkeypatch):
    from app.api import routes

    with SessionLocal() as db:
        shop = _shop(db)
        shops.set_open(db, shop, open=True)
        product = _countable_product(db, shop, need=24)
        name = product.name
        db.commit()

    sid = _session(client)
    _start_sale(client, sid)
    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner("add_item", {"product_name": name, "quantity": 2}),
    )

    asked = _turn(client, sid, f"2 peti {name} laga do")

    assert asked["status"] == "answer"
    assert "peti" in asked["reply"]
    assert "कितने" in asked["reply"]

    added = _turn(client, sid, "12")

    assert added["status"] == "answer"
    assert added["data"]["cart"][0]["quantity"] == 24, "two crates of twelve are twenty-four pieces"
    with SessionLocal() as db:
        row = db.scalars(
            select(ProductUnit).where(ProductUnit.shop_id == _shop(db).id, ProductUnit.label == "peti")
        ).one()
        assert row.factor == 12
        assert row.base_unit == "pc"
