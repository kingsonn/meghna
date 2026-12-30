"""The ten setup scenarios, end to end: voice, camera, slots, packs, and the counter itself.

The planner is the offline mock except where a scenario needs a specific tool call, in which case a
tiny fake model returns that call — the orchestrator, tools and services under test stay real.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.agent import slots
from app.config import get_settings
from app.db import SessionLocal
from app.memory import WorkingMemory, reset_memory, working_memory
from app.models import Product, ProductUnit, Shop, ShopSetup
from app.seed import load_empty_shop, reset_demo_data
from app.services import setup, shops, vision


@pytest.fixture()
def empty_shop():
    slug = get_settings().demo_shop_slug
    with SessionLocal() as db:
        reset_demo_data(db, slug)
        load_empty_shop(db, slug)
        return slug


@pytest.fixture()
def scratchpad():
    reset_memory(WorkingMemory(url=""))
    yield working_memory()
    reset_memory(None)


def _shop(db) -> Shop:
    return db.scalars(select(Shop).where(Shop.slug == get_settings().demo_shop_slug)).one()


def _session(client, language="hi") -> str:
    return client.post("/api/sessions", params={"language": language}).json()["session_id"]


def _turn(client, sid, text, language="hi"):
    return client.post(f"/api/sessions/{sid}/turn", data={"text": text, "language": language}).json()


class _Planner:
    """A model that returns exactly one plan, so a scenario can pin the tool call."""

    name = "fake"

    def __init__(self, tool, arguments, reply=""):
        self._tool, self._arguments, self._reply = tool, arguments, reply

    def plan(self, **_kwargs):
        from app.providers.base import Plan

        return Plan(tool=self._tool, arguments=self._arguments, reply=self._reply)


def _seed_queue(lines, language="hi") -> None:
    with SessionLocal() as db:
        shop = _shop(db)
        slots.merge(db, shop.id, lines, source="voice")
        slots.ask_next(db, shop.id, language)
        db.commit()


# 1. Morning greeting ---------------------------------------------------------


def test_morning_greeting_hands_over_to_the_setup_script(client, empty_shop, scratchpad):
    sid = _session(client)

    body = _turn(client, sid, "Good morning Tara, aaj kya haal hai? Chalo dukaan shuru karte hain.")

    assert body["status"] == "answer"
    assert body["data"]["setup"]["status"] == "pending"
    assert any(word in body["reply"] for word in ("सामान", "नाम", "बताइए"))


# 2. "Yeh sab samaan" --------------------------------------------------------


def test_bulk_words_ask_camera_or_voice_before_anything_is_written(client, empty_shop, scratchpad):
    sid = _session(client)

    first = _turn(client, sid, "yeh sab samaan stock mein daal do")

    assert first["status"] == "answer"
    assert first["data"]["camera_choice"] is True
    assert "फोटो" in first["reply"] and "बोल" in first["reply"]
    with SessionLocal() as db:
        assert db.scalar(select(Product.id)) is None
        assert slots.load(db, _shop(db).id)["items"] == []

    routed = _turn(client, sid, "camera se dekh lo")
    assert routed["data"]["camera"] == "catalog"


# 3. Marathi shelf photo -----------------------------------------------------


def test_a_shelf_photo_feeds_the_queue_and_never_the_catalogue(
    client, empty_shop, scratchpad, monkeypatch
):
    def fake_scan(db, *, purpose, image, mime_type, shop_id=None):
        assert purpose == "shelf"
        return vision.CatalogScan(
            items=[
                vision.CatalogLine(product_name="atta", quantity=5, unit_label="kg", mrp_paise=0),
                vision.CatalogLine(product_name="sugar", quantity=2, unit_label="kg", mrp_paise=4800),
            ]
        )

    monkeypatch.setattr(vision, "scan", fake_scan)
    sid = _session(client, "mr")

    body = client.post(
        f"/api/sessions/{sid}/camera",
        data={"purpose": "shelf"},
        files={"image": ("shelf.jpg", b"jpeg-bytes", "image/jpeg")},
    ).json()

    assert body["status"] == "answer"
    assert "एम आर पी" in body["reply"]
    with SessionLocal() as db:
        payload = slots.load(db, _shop(db).id)
        assert [item["name"] for item in payload["items"]] == ["atta", "sugar"]
        assert payload["items"][1]["price_paise"] == 0
        assert db.scalar(select(Product.id)) is None


def _photo(client, sid, monkeypatch, items):
    monkeypatch.setattr(vision, "scan", lambda *a, **kw: vision.CatalogScan(items=items))
    return client.post(
        f"/api/sessions/{sid}/camera", data={"purpose": "catalog"},
        files={"image": ("shelf.jpg", b"jpeg-bytes", "image/jpeg")},
    ).json()


def test_photo_asks_owner_even_for_printed_prices(client, empty_shop, scratchpad, monkeypatch):
    sid = _session(client, "en")
    scan = _photo(client, sid, monkeypatch, [
        {"product_name": "Tea"}, {"product_name": "Salt", "mrp_paise": 2000},
        {"product_name": "Soap"}, {"product_name": "Milk"},
    ])
    assert "Tea" in scan["reply"] and "Soap" not in scan["reply"] and "of 4" not in scan["reply"]
    for invalid in ("0", "100001", "20, 30, 40, 50, 60", "20, 0, 30"):
        retry = _turn(client, sid, invalid, "en")
        assert retry["status"] == "answer"
        assert retry["data"]["setup"]["queued_items"][0]["price_paise"] == 0
    salt = _turn(client, sid, "₹25.50", "en")
    assert "Salt" in salt["reply"] and "of 4" not in salt["reply"]
    soap = _turn(client, sid, "MRP 19", "en")
    assert "Soap" in soap["reply"] and "of 4" not in soap["reply"]
    next_turn = _turn(client, sid, "30", "en")
    assert "Milk" in next_turn["reply"]
    assert next_turn["data"]["setup"]["queued_items"][0]["price_paise"] == 2550
    assert _turn(client, sid, "30", "en")["status"] == "needs_confirmation"
    with SessionLocal() as db:
        assert db.scalar(select(Product.id)) is None
    assert _turn(client, sid, "yes", "en")["status"] == "saved"
    with SessionLocal() as db:
        assert {p.name: p.price_paise for p in db.scalars(select(Product))} == {
            "Tea": 2550, "Salt": 1900, "Soap": 3000, "Milk": 3000,
        }


def test_large_photo_final_price_and_confirmation(client, empty_shop, scratchpad, monkeypatch):
    sid = _session(client)
    items = [{"product_name": f"Brand {i}", "mrp_paise": 1000} for i in range(11)]
    items[-1]["mrp_paise"] = 0
    _photo(client, sid, monkeypatch, items)
    for i in range(10):
        assert f"Brand {i + 1}" in _turn(client, sid, "१० रुपये")["reply"]
    proposal = _turn(client, sid, "२५ रुपये")
    assert proposal["status"] == "needs_confirmation"
    assert "Brand 10" in proposal["reply"]
    assert _turn(client, sid, "हाँ")["status"] == "saved"
    with SessionLocal() as db:
        assert len(db.scalars(select(Product)).all()) == 11


# 4. Four items, no prices ---------------------------------------------------


def test_every_item_gets_its_own_question_and_nothing_is_dropped(
    client, empty_shop, scratchpad, monkeypatch
):
    from app.api import routes

    plan = _Planner(
        "setup_add_stock",
        {
            "items": [
                {"name": "atta", "quantity": 5, "unit": "kg", "price_paise": 0},
                {"name": "sugar", "quantity": 2, "unit": "kg", "price_paise": 0},
                {"name": "tea", "quantity": 1, "unit": "packet", "price_paise": 0},
                {"name": "salt", "quantity": 1, "unit": "packet", "price_paise": 0},
            ]
        },
    )
    monkeypatch.setattr(routes.orchestrator, "reasoning", plan)
    sid = _session(client)

    first = _turn(client, sid, "atta sugar tea salt stock mein daal do")
    assert first["status"] == "answer"
    assert "atta" in first["reply"] and "sugar" not in first["reply"]
    with SessionLocal() as db:
        assert len(slots.load(db, _shop(db).id)["items"]) == 4
        assert db.scalar(select(Product.id)) is None

    second = _turn(client, sid, "30")
    assert "sugar" in second["reply"] and "tea" not in second["reply"]
    third = _turn(client, sid, "40")
    assert "tea" in third["reply"]
    fourth = _turn(client, sid, "50")
    assert "salt" in fourth["reply"]
    fifth = _turn(client, sid, "60")
    assert fifth["status"] == "needs_confirmation"

    saved = _turn(client, sid, "हाँ")
    assert saved["status"] == "saved"
    with SessionLocal() as db:
        products = {row.name: row for row in db.scalars(select(Product))}
        assert set(products) == {"atta", "sugar", "tea", "salt"}
        assert products["sugar"].price_paise == 4000


# 5. Dozen -------------------------------------------------------------------


def test_ten_dozen_is_answer_arithmetic(client, empty_shop, scratchpad, monkeypatch):
    from app.api import routes

    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner(
            "setup_add_stock",
            {"items": [{"name": "अंडे", "quantity": 10, "unit": "dozen", "price_paise": 700}]},
        ),
    )
    sid = _session(client)

    asked = _turn(client, sid, "10 dozen ande saat rupaye")
    assert asked["status"] == "needs_confirmation"  # no pack question: a dozen is 12
    assert "पेटी" not in asked["reply"]

    saved = _turn(client, sid, "हाँ")
    assert saved["status"] == "saved"
    with SessionLocal() as db:
        eggs = db.scalars(select(Product).where(Product.name == "अंडे")).one()
        assert eggs.stock_qty == 120 and eggs.unit == "pc" and eggs.price_paise == 700


# 6. Peti --------------------------------------------------------------------


def test_a_pack_word_is_asked_once_then_remembered(client, empty_shop, scratchpad, monkeypatch):
    from app.api import routes

    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner(
            "setup_add_stock",
            {"items": [{"name": "Thums Up", "quantity": 2, "unit": "peti", "price_paise": 0}]},
        ),
    )
    sid = _session(client)

    asked_pack = _turn(client, sid, "2 peti Thums Up daal do")
    assert asked_pack["status"] == "answer"
    assert "peti" in asked_pack["reply"]

    asked_price = _turn(client, sid, "12 bottle")
    assert "दाम" in asked_price["reply"] or "rate" in asked_price["reply"].lower()

    read_back = _turn(client, sid, "20")
    assert read_back["status"] == "needs_confirmation"
    _turn(client, sid, "हाँ")

    with SessionLocal() as db:
        shop = _shop(db)
        row = db.scalars(select(ProductUnit).where(ProductUnit.shop_id == shop.id)).one()
        assert (row.label, row.base_unit, row.factor) == ("peti", "bottle", 12)
        assert db.scalars(select(Product).where(Product.name == "Thums Up")).one().stock_qty == 24

    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner(
            "setup_add_stock",
            {"items": [{"name": "Thums Up", "quantity": 2, "unit": "peti", "price_paise": 2000}]},
        ),
    )
    second = _turn(client, sid, "2 peti Thums Up bees rupaye")
    assert second["status"] == "needs_confirmation"
    assert "peti में" not in second["reply"]  # learned: no second question


# 7. Corrections -------------------------------------------------------------


def test_rate_edit_and_drop_touch_the_draft_not_the_catalogue(client, empty_shop, scratchpad):
    _seed_queue(
        [
            {"name": "atta", "quantity": 5, "unit": "kg", "price_paise": 3000},
            {"name": "biscuit", "quantity": 1, "unit": "packet", "price_paise": 0},
        ]
    )
    sid = _session(client)

    priced = _turn(client, sid, "doosre wale ka rate 25")
    assert "biscuit" in priced["reply"]
    with SessionLocal() as db:
        payload = slots.load(db, _shop(db).id)
        assert payload["items"][1]["price_paise"] == 2500

    dropped = _turn(client, sid, "biscuit hata do")
    assert "biscuit" in dropped["reply"]
    with SessionLocal() as db:
        payload = slots.load(db, _shop(db).id)
        assert [item["name"] for item in payload["items"]] == ["atta"]
        assert db.scalar(select(Product.id)) is None


# 8. A question mid-setup ----------------------------------------------------


def test_a_question_is_answered_and_the_queue_question_rides_along(client, empty_shop, scratchpad):
    _seed_queue([{"name": "atta", "quantity": 0, "unit": "pc", "price_paise": 0}])
    sid = _session(client)

    filled = _turn(client, sid, "30 packet")
    assert "दाम" in filled["reply"] or "rate" in filled["reply"].lower()
    with SessionLocal() as db:
        item = slots.load(db, _shop(db).id)["items"][0]
        assert (item["quantity"], item["unit"]) == (30, "packet")

    answered = _turn(client, sid, "cricket ka score kya hai")
    assert answered["status"] == "answer"
    assert "atta" in answered["reply"]  # the open slot is still asked
    with SessionLocal() as db:
        assert slots.load(db, _shop(db).id)["items"][0]["price_paise"] == 0


def test_a_price_turn_asks_the_queue_and_never_to_start_the_shop(
    client, empty_shop, scratchpad, monkeypatch
):
    """The exact complaint: "add 3 notebooks and 50 pens" read every answer as "start the shop"."""
    from app import messages
    from app.api import routes

    monkeypatch.setattr(
        routes.orchestrator,
        "reasoning",
        _Planner(
            "setup_add_stock",
            {
                "items": [
                    {"name": "notebook", "quantity": 3, "unit": "pc", "price_paise": 0},
                    {"name": "pen", "quantity": 50, "unit": "pc", "price_paise": 0},
                ]
            },
            # The old prompt handed every mid-queue turn this line as `next_step`, so the model said it.
            reply=messages.setup_needs_stock("hi"),
        ),
    )
    sid = _session(client)

    first = _turn(client, sid, "teen notebook aur pachaas pen stock mein daal do")
    second = _turn(client, sid, "25 rupaye")
    third = _turn(client, sid, "2 rupaye")

    for body in (first, second):
        assert "शुरू कर" not in body["reply"], "the queue is mid-collection, not a reason to open the shop"
        assert body["reply"].count("?") == 1, "one question at a time, not the open slot after a lecture"
    assert "notebook" in first["reply"]
    assert "pen" in second["reply"]
    assert third["status"] == "needs_confirmation"


def test_the_queue_status_reads_the_list_by_name_and_counts_only_when_asked(
    client, empty_shop, scratchpad, monkeypatch
):
    from app.api import routes

    _seed_queue(
        [
            {"name": "notebook", "quantity": 3, "unit": "pc", "price_paise": 0},
            {"name": "pen", "quantity": 50, "unit": "pc", "price_paise": 200},
        ]
    )
    monkeypatch.setattr(routes.orchestrator, "reasoning", _Planner("setup_status", {}))
    sid = _session(client)

    body = _turn(client, sid, "mere paas kya kya hai?")
    assert "notebook" in body["reply"] and "pen" in body["reply"]
    assert "सामान हैं" not in body["reply"], "two queued lines are not two items of stock"

    counted = _turn(client, sid, "kitne item hain?")
    assert "दो सामान" in counted["reply"]


# 9. Closing with an unfinished draft ---------------------------------------


def test_closing_warns_about_the_draft_and_waits_for_yes(client, empty_shop, scratchpad):
    _seed_queue([{"name": "atta", "quantity": 5, "unit": "kg", "price_paise": 3000}])
    # A new shop is born closed now, so the shop this test closes is opened first: the case it covers
    # is an open counter with an unfinished draft, not the birth state.
    with SessionLocal() as db:
        shops.set_open(db, _shop(db), open=True)
        db.commit()
    sid = _session(client)

    warned = _turn(client, sid, "dukaan band kar do")
    assert warned["status"] == "needs_confirmation"
    assert "बंद" in warned["reply"] and "सामान" in warned["reply"]
    with SessionLocal() as db:
        assert _shop(db).is_open is True

    closed = _turn(client, sid, "हाँ")
    assert closed["status"] == "saved"
    with SessionLocal() as db:
        assert _shop(db).is_open is False


# 10. Save and open in one turn ---------------------------------------------


def test_save_and_open_commits_the_batch_and_opens_the_counter(client, empty_shop, scratchpad):
    _seed_queue(
        [
            {"name": "atta", "quantity": 5, "unit": "kg", "price_paise": 3000},
            {"name": "sugar", "quantity": 2, "unit": "kg", "price_paise": 4200},
        ]
    )
    sid = _session(client)

    body = _turn(client, sid, "save kar do aur dukaan chalu kar do")

    # Two writes in one sentence are read back and wait for the owner's yes, never written off a word.
    assert body["status"] == "needs_confirmation"
    with SessionLocal() as db:
        assert not db.scalars(select(Product)).all(), "the read-back wrote nothing"

    saved = _turn(client, sid, "हाँ")
    assert saved["status"] == "saved"
    with SessionLocal() as db:
        shop = _shop(db)
        assert {row.name for row in db.scalars(select(Product))} == {"atta", "sugar"}
        assert setup.current(db, shop).status == "ready"
        assert shop.is_open is True


# The model call itself ------------------------------------------------------


def test_shelf_scan_calls_the_vision_model_with_the_price_schema(monkeypatch):
    """The app, not the photo, decides what the model is asked: price schema, mime, deployment."""
    captured: dict = {}

    class Recorder:
        model = "vision"

        def read_structured(self, **kwargs):
            captured.update(kwargs)
            return (
                '{"items":[{"product_name":"atta","quantity":5,"unit_label":"kg","mrp_paise":4500}]}',
                120,
                30,
            )

    spec = SimpleNamespace(provider="azure", model="vision", key="azure:vision")
    monkeypatch.setattr(vision.router, "available", lambda db, task, settings=None: [spec])
    monkeypatch.setattr(vision, "_CLIENTS", {"azure": lambda settings, spec: Recorder()})

    with SessionLocal() as db:
        scan = vision.scan(db, purpose="shelf", image=b"jpeg-bytes", mime_type="image/jpeg")

    assert scan.items[0].mrp_paise == 4500
    assert captured["mime_type"] == "image/jpeg"
    assert "mrp_paise" in str(captured["schema"])
    assert "price" in captured["instruction"].lower()


def test_every_shelf_photo_needs_a_visible_price_or_a_zero(monkeypatch):
    """A missing price must arrive as 0, never as a guessed number."""
    line = vision.CatalogLine(product_name="atta", quantity=5, unit_label="kg")
    assert line.mrp_paise == 0


# 11. What the model said versus what the words say ---------------------------


def test_a_stock_line_the_model_only_talked_about_is_still_queued(client, empty_shop, scratchpad, monkeypatch):
    """The planner answers with talk; the line still reaches the queue instead of being lost."""
    from app.api import routes

    monkeypatch.setattr(routes.orchestrator, "reasoning", _Planner(None, {}))
    sid = _session(client)

    body = _turn(client, sid, "दो किलो चीनी, नब्बे रुपये किलो")

    assert body["status"] in ("answer", "needs_confirmation")
    with SessionLocal() as db:
        queued = slots.load(db, _shop(db).id)["items"]
    assert [(item["name"], item["quantity"], item["unit"], item["price_paise"]) for item in queued] == [
        ("चीनी", 2, "kg", 9000)
    ]


def test_a_new_line_after_a_read_back_is_queued_not_confirmed(client, empty_shop, scratchpad, monkeypatch):
    """A stock line is never just a "haan": the parked batch waits and the new line joins the queue."""
    from app.api import routes

    monkeypatch.setattr(routes.orchestrator, "reasoning", _Planner(None, {}))
    sid = _session(client)

    first = _turn(client, sid, "दो किलो चीनी, नब्बे रुपये किलो")
    assert first["status"] == "needs_confirmation"

    second = _turn(client, sid, "चालीस किलो आटा, अठारह रुपये किलो")

    assert second["status"] == "needs_confirmation"
    with SessionLocal() as db:
        queued = {item["name"]: item for item in slots.load(db, _shop(db).id)["items"]}
        assert db.scalars(select(Product).where(Product.shop_id == _shop(db).id)).all() == []
    assert set(queued) == {"चीनी", "आटा"}
    assert queued["आटा"]["quantity"] == 40 and queued["आटा"]["price_paise"] == 1800


@pytest.mark.parametrize(("language", "prices"), [
    ("hi", "बीस और तीस रुपये"),
    ("mr", "वीस आणि तीस रुपये"),
    ("en", "twenty and thirty rupees"),
])
def test_photo_spoken_price_lists_resume_and_repeat(client, empty_shop, scratchpad, monkeypatch, language, prices):
    sid = _session(client, language)
    _photo(client, sid, monkeypatch, [{"product_name": name} for name in ("Tea", "Soap", "Milk", "Jam")])
    response = _turn(client, sid, prices, language)
    assert "Milk" in response["reply"] and "Jam" not in response["reply"]
    sid = _session(client, language)
    assert "Jam" in _turn(client, sid, "30", language)["reply"]
    assert _turn(client, sid, "30", language)["status"] == "needs_confirmation"
    with SessionLocal() as db:
        assert [line["price_paise"] for line in slots.load(db, _shop(db).id)["items"]] == [2000, 3000, 3000, 3000]


def test_incomplete_photo_cannot_be_finished(client, empty_shop, scratchpad, monkeypatch):
    sid = _session(client)
    _photo(client, sid, monkeypatch, [{"product_name": "Tea", "mrp_paise": 2500}, {"product_name": "Soap"}])
    _turn(client, sid, "25")
    reply = _turn(client, sid, "bas save karo aur dukaan khol do")
    assert reply["status"] == "answer" and "Soap" in reply["reply"]
    with SessionLocal() as db:
        assert db.scalar(select(Product.id)) is None


def test_failed_second_product_rolls_back_first(empty_shop, scratchpad):
    from app.services.errors import InvalidQuantity

    with SessionLocal() as db:
        shop = _shop(db)
        with pytest.raises(InvalidQuantity):
            setup.add_stock(db, shop, [
                {"name": "Tea", "quantity": 2, "price_paise": 2000},
                {"name": "Milk", "quantity": 1, "price_paise": -1},
            ], "en")
        db.rollback()
    with SessionLocal() as db:
        assert db.scalar(select(Product.id)) is None


def test_draft_edit_is_saved_with_an_attached_row(empty_shop):
    from app.agent import drafts

    _seed_queue([{"name": "Tea", "quantity": 2, "price_paise": 2000}])
    with SessionLocal() as db:
        shop = _shop(db)
        row = drafts.get_open(db, shop.id, slots.KIND)
        slots.edit(db, shop.id, "tea rate 30", "en")
        db.commit()
        db.refresh(row)
        assert row.payload["items"][0]["price_paise"] == 3000


def test_new_photo_supersedes_old_readback(client, empty_shop, scratchpad, monkeypatch):
    sid = _session(client, "en")
    first = _photo(client, sid, monkeypatch, [{"product_name": "Tea", "mrp_paise": 2500}])
    assert first["status"] == "answer"
    assert _turn(client, sid, "25", "en")["status"] == "needs_confirmation"
    second = _photo(client, sid, monkeypatch, [{"product_name": "Soap"}])
    assert second["status"] == "answer"
    reply = _turn(client, sid, "35", "en")
    assert "Tea" in reply["reply"] and "Soap" in reply["reply"]
    with SessionLocal() as db:
        assert db.scalar(select(Product.id)) is None
    assert _turn(client, sid, "yes", "en")["status"] == "saved"


def test_other_session_price_change_requires_fresh_confirmation(client, empty_shop, scratchpad, monkeypatch):
    sid = _session(client, "en")
    _photo(client, sid, monkeypatch, [{"product_name": "Tea", "mrp_paise": 2500}])
    assert _turn(client, sid, "25", "en")["status"] == "needs_confirmation"
    with SessionLocal() as db:
        slots.edit(db, _shop(db).id, "tea price 35", "en")
        db.commit()
    changed = _turn(client, sid, "yes", "en")
    assert changed["status"] == "needs_confirmation" and "₹35" in changed["reply"]
    with SessionLocal() as db:
        assert db.scalar(select(Product.id)) is None


def test_thousands_separator_is_one_price(client, empty_shop, scratchpad, monkeypatch):
    sid = _session(client, "en")
    _photo(client, sid, monkeypatch, [{"product_name": "Tea"}, {"product_name": "Soap"}])
    reply = _turn(client, sid, "₹1,200", "en")
    assert [line["price_paise"] for line in reply["data"]["setup"]["queued_items"]] == [120000, 0]


def test_price_per_unit_advances_without_losing_quantity(client, empty_shop, scratchpad):
    _seed_queue([{"name": "Sugar", "quantity": 10, "unit": "kg"}, {"name": "Oil", "quantity": 0}])
    sid = _session(client, "en")
    assert "Oil" in _turn(client, sid, "45 rupees a kilo", "en")["reply"]
    _turn(client, sid, "5 litres", "en")
    assert _turn(client, sid, "160 rupees a litre", "en")["status"] == "needs_confirmation"
    with SessionLocal() as db:
        assert [(x["quantity"], x["unit"], x["price_paise"]) for x in slots.load(db, _shop(db).id)["items"]] == [
            (10, "kg", 4500), (5, "litre", 16000)
        ]


def test_unknown_removal_keeps_photo_and_named_edit_targets_poha(client, empty_shop, scratchpad, monkeypatch):
    sid = _session(client)
    _photo(client, sid, monkeypatch, [{"product_name": "Sampann Poha 500 g"}, {"product_name": "Bread"}])
    _turn(client, sid, "मेरा चश्मा भी आ गया है उसमें, उसे हटा दो।")
    _turn(client, sid, "पचास रुपये")
    _turn(client, sid, "अरे नहीं, पोहा का रेट 60 रुपये कर दो।")
    with SessionLocal() as db:
        assert [x["price_paise"] for x in slots.load(db, _shop(db).id)["items"]] == [6000, 0]
    assert _turn(client, sid, "40")["status"] == "needs_confirmation"


def test_camera_choice_works_without_an_open_source_question(client, empty_shop, scratchpad):
    assert _turn(client, _session(client), "कैमरे से दिखाऊंगा।")["camera"] == "catalog"


@pytest.mark.parametrize(("language", "correction", "yes"), [
    ("mr", "दुसऱ्या वस्तूचा एम आर पी ३५ रुपये", "हो"),
    ("hi", "दूसरे का एमआरपी ३५ रुपये", "हाँ"),
    ("en", "second item's MRP 35 rupees", "yes"),
])
def test_correct_misheard_mrp_before_saving(client, empty_shop, scratchpad, monkeypatch, language, correction, yes):
    sid = _session(client, language)
    _photo(client, sid, monkeypatch, [{"product_name": "Tea"}, {"product_name": "Bread"}])
    _turn(client, sid, "40", language)
    assert _turn(client, sid, "30", language)["status"] == "needs_confirmation"
    updated = _turn(client, sid, correction, language)
    assert updated["status"] == "needs_confirmation"
    with SessionLocal() as db:
        assert [x["price_paise"] for x in slots.load(db, _shop(db).id)["items"]] == [4000, 3500]
        assert db.scalar(select(Product.id)) is None
    assert _turn(client, sid, yes, language)["status"] == "saved"


@pytest.mark.parametrize("yes", ["હા.", "हाँ।", "जोड़ दो।", "हो, जोडा त्याला।", "ki jod do"])
def test_setup_confirms_only_the_priced_pair(client, empty_shop, scratchpad, monkeypatch, yes):
    sid = _session(client)
    scan = _photo(client, sid, monkeypatch, [
        {"product_name": "Pen", "quantity": 50}, {"product_name": "Notebook", "quantity": 50},
    ])
    assert "में से" not in scan["reply"]
    retry = _turn(client, sid, "जोड़ दो।")
    assert "Pen" in retry["reply"]
    assert "Notebook" in _turn(client, sid, "10")["reply"]
    assert _turn(client, sid, "40 रुपये।")["status"] == "needs_confirmation"
    assert _turn(client, sid, "Ah.")["status"] == "needs_confirmation"
    with SessionLocal() as db:
        assert db.scalar(select(Product.id)) is None
    assert _turn(client, sid, yes)["status"] == "saved"
    assert _turn(client, sid, "जोड़ दो।")["status"] == "answer"
    with SessionLocal() as db:
        assert not slots.load(db, _shop(db).id)["items"]
        assert [p.stock_qty for p in db.scalars(select(Product))] == [50, 50]
        assert {p.name: p.price_paise for p in db.scalars(select(Product))} == {"Pen": 1000, "Notebook": 4000}


@pytest.mark.parametrize("command, priced", [("कैंसिल कर दो इसको।", False), ("cancel the transaction", True)])
def test_setup_cancel_drops_only_unsaved_batch(client, empty_shop, scratchpad, monkeypatch, command, priced):
    sid = _session(client)
    _photo(client, sid, monkeypatch, [{"product_name": "Pen"}])
    if priced:
        assert _turn(client, sid, "10")["status"] == "needs_confirmation"
    result = _turn(client, sid, command)
    assert result["status"] == "cancelled"
    assert "चालू" not in result["reply"] and "Pen" not in result["reply"]
    _turn(client, sid, "हाँ।")
    with SessionLocal() as db:
        assert not slots.load(db, _shop(db).id)["items"]
        assert db.scalar(select(Product.id)) is None
        assert setup.needs_setup(db, _shop(db))


def test_voice_pair_then_cancel_next_batch(client, empty_shop, scratchpad, monkeypatch):
    from app.api import routes

    monkeypatch.setattr(routes.orchestrator, "reasoning", _Planner(None, {}))
    sid = _session(client)
    first = _turn(client, sid, "50 पीस पेन और 50 पीस नोटबुक भी ऐड करो।")
    assert "पेन" in first["reply"] and "/" not in first["reply"]
    second = _turn(client, sid, "10 रुपये।")
    assert "नोटबुक" in second["reply"] and "/" not in second["reply"]
    assert _turn(client, sid, "40 रुपये।")["status"] == "needs_confirmation"
    assert _turn(client, sid, "जोड़ दो।")["status"] == "saved"
    _photo(client, sid, monkeypatch, [{"product_name": "Tea"}])
    assert _turn(client, sid, "कैंसिल कर दो इसको।")["status"] == "cancelled"
    assert _turn(client, sid, "cancel")["status"] == "answer"
    with SessionLocal() as db:
        assert {p.name: (p.stock_qty, p.price_paise) for p in db.scalars(select(Product))} == {
            "पेन": (50, 1000), "नोटबुक": (50, 4000),
        }
        assert setup.needs_setup(db, _shop(db))


@pytest.mark.parametrize("command", ["नोटबुक हटा दो।", "सारे नोटबुक हटा दो।", "नोटबुक को शून्य कर दो।"])
def test_saved_stock_correction_is_not_a_new_line(client, empty_shop, scratchpad, command):
    sid = _session(client)
    _seed_queue([
        {"name": "नोटबुक", "quantity": 50, "unit": "pc", "price_paise": 15000},
        {"name": "पेन", "quantity": 50, "unit": "pc", "price_paise": 4000},
    ])
    assert _turn(client, sid, "जोड़ दो")["status"] == "needs_confirmation"
    assert _turn(client, sid, "हाँ")["status"] == "saved"
    for query in ("कितने नोटबुक्स हैं सूची में?", "नोटबुक्स कितने हैं हमारे पास?", "सूची में नोटबुक कितने हैं?"):
        count = _turn(client, sid, query)
        assert count["tool"] == "check_stock" and count["data"]["stock"]["quantity"] == 50
        assert "पेन" not in count["reply"]
    assert _turn(client, sid, "पेन के कितने पीस हैं?")["data"]["stock"]["product_name"] == "पेन"
    for phrase in (command, "0.", "Ah.", "नोटबुक को शून्य कर दो।"):
        proposal = _turn(client, sid, phrase)
        assert proposal["status"] == "needs_confirmation" and proposal["tool"] == "adjust_stock"
        assert "नोटबुक" in proposal["reply"]
    assert _turn(client, sid, "कॅन्सल कर दो.")["status"] == "cancelled"
    assert _turn(client, sid, "सूची में नोटबुक कितने हैं?")["data"]["stock"]["quantity"] == 50
    assert _turn(client, sid, "नोटबुक्स को 13 पेइस कर दो।")["status"] == "needs_confirmation"
    assert _turn(client, sid, "हाँ।")["status"] == "saved"
    assert _turn(client, sid, "सूची में नोटबुक कितने हैं?")["data"]["stock"]["quantity"] == 13
    assert _turn(client, sid, command)["status"] == "needs_confirmation"
    assert _turn(client, sid, "હા.")["status"] == "saved"
    with SessionLocal() as db:
        assert {p.name: (p.stock_qty, p.price_paise) for p in db.scalars(select(Product))} == {
            "पेन": (50, 4000), "नोटबुक": (0, 15000),
        }
        assert not slots.load(db, _shop(db).id)["items"]
        assert setup.needs_setup(db, _shop(db))


def test_partial_removal_is_never_a_zero_request():
    from app import spoken

    for phrase in ("पाँच नोटबुक हटा दो", "remove 2 notebooks", "नोटबुक मत हटाओ"):
        assert spoken.setup_count_change(phrase) is None


def test_indian_grouping_and_spoken_ceiling(client, empty_shop, scratchpad, monkeypatch):
    sid = _session(client)
    refused = _turn(client, sid, "20 આઇફોન્સ ₹1,50,000.")
    assert "एक लाख" in refused["reply"]
    _photo(client, sid, monkeypatch, [{"product_name": "Phone"}, {"product_name": "Cover"}])
    assert "एक लाख" in _turn(client, sid, "1,000,000")["reply"]
    refused = _turn(client, sid, "1,50,000।")
    assert refused["status"] == "answer" and "एक लाख" in refused["reply"]
    assert all(not item["price_paise"] for item in refused["data"]["setup"]["queued_items"])
    assert "Cover" in _turn(client, sid, "1,00,000।")["reply"]
    assert _turn(client, sid, "500")["status"] == "needs_confirmation"
    assert _turn(client, sid, "हाँ।")["status"] == "saved"
    with SessionLocal() as db:
        assert {p.name: p.price_paise for p in db.scalars(select(Product))} == {
            "Phone": 10_000_000, "Cover": 50_000,
        }
