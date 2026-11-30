"""First-run setup: an empty shop is helped to a stocked shelf, and only then sells anything."""

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.memory import WorkingMemory, reset_memory, working_memory
from app.models import Product, Shop, ShopSetup
from app.seed import load_empty_shop, reset_demo_data
from app.services import setup


@pytest.fixture()
def empty_shop():
    """The demo shop as a new owner finds it: no products. The autouse reset puts it back."""
    slug = get_settings().demo_shop_slug
    with SessionLocal() as db:
        reset_demo_data(db, slug)
        shop = load_empty_shop(db, slug)
        return shop.slug


@pytest.fixture()
def scratchpad():
    """A fresh in-process scratchpad per test, so Redis from another test cannot leak in."""
    reset_memory(WorkingMemory(url=""))
    yield working_memory()
    reset_memory(None)


def _turn(client, session_id, text, language="hi"):
    return client.post(f"/api/sessions/{session_id}/turn", data={"text": text, "language": language})


def _shop_row() -> tuple[Shop, ShopSetup]:
    with SessionLocal() as db:
        shop = db.scalars(select(Shop).where(Shop.slug == get_settings().demo_shop_slug)).one()
        return shop, setup.current(db, shop)


def test_new_shop_asks_for_stock_before_anything_else(client, empty_shop, scratchpad):
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    body = _turn(client, session, "नमस्ते").json()

    assert body["status"] == "answer"
    assert "सामान" in body["reply"]
    assert body["data"]["setup"]["status"] == "pending"
    _, row = _shop_row()
    assert row.status == "pending" and row.items_count == 0


def test_stock_is_read_back_then_written_on_yes(client, empty_shop, scratchpad):
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session, "नमस्ते")

    proposal = _turn(client, session, "चीनी 20 किलो 44 रुपये, आटा 10 किलो 30 रुपये").json()
    assert proposal["status"] == "needs_confirmation"
    assert "चीनी" in proposal["reply"] and "आटा" in proposal["reply"]
    with SessionLocal() as db:
        assert db.scalar(select(Product.name)) is None  # nothing written before the yes

    saved = _turn(client, session, "हाँ").json()
    assert saved["status"] == "saved"
    assert saved["data"]["items_count"] == 2

    with SessionLocal() as db:
        products = {row.name: row for row in db.scalars(select(Product))}
        assert set(products) == {"चीनी", "आटा"}
        assert products["चीनी"].stock_qty == 20 and products["चीनी"].price_paise == 4400
        assert products["आटा"].unit == "kg"
        shop = db.scalars(select(Shop).where(Shop.slug == get_settings().demo_shop_slug)).one()
        assert setup.current(db, shop).status == "collecting"


def test_scratchpad_keeps_what_was_just_read_back(client, empty_shop, scratchpad):
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session, "नमस्ते")
    _turn(client, session, "दूध 5 पैकेट 34 रुपये")

    _, row = _shop_row()
    remembered = scratchpad.get(setup.draft_key(row.shop_id))
    assert remembered is not None
    assert [line["name"] for line in remembered["lines"]] == ["दूध"]
    assert remembered["lines"][0]["price_paise"] == 3400


def test_shop_opens_only_after_read_back_and_yes(client, empty_shop, scratchpad):
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session, "नमस्ते")
    _turn(client, session, "चीनी 20 किलो 44 रुपये")
    _turn(client, session, "हाँ")

    asked = _turn(client, session, "बस, दुकान शुरू करो").json()
    assert asked["status"] == "needs_confirmation"
    assert "दुकान शुरू कर दूं" in asked["reply"]
    _, row = _shop_row()
    assert row.status == "collecting"

    opened = _turn(client, session, "हाँ").json()
    assert opened["status"] == "saved"
    assert "तैयार" in opened["reply"]
    _, row = _shop_row()
    assert row.status == "ready" and row.items_count == 1 and row.completed_at is not None
    assert scratchpad.get(setup.draft_key(row.shop_id)) is None  # scratchpad cleaned on finish


def test_setup_cannot_open_an_empty_shelf(client, empty_shop, scratchpad):
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session, "नमस्ते")

    body = _turn(client, session, "बस शुरू करो").json()

    assert body["status"] == "answer"
    assert "सामान" in body["reply"]
    _, row = _shop_row()
    assert row.status != "ready"


def test_ready_shop_sells_without_setup_steps(client, scratchpad):
    """The seeded demo shop is past setup: its first turn is bookkeeping, not onboarding."""
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    body = _turn(client, session, "2 किलो चीनी बेच दो").json()

    assert body["status"] == "answer"
    assert body["tool"] == "start_sale"
    assert (body.get("data") or {}).get("setup") is None


def test_working_memory_survives_a_restart_of_the_process(tmp_path):
    """Redis is the shared scratchpad: a second instance reads what the first wrote."""
    memory = WorkingMemory(url="redis://localhost:6379/0", ttl_seconds=60)
    assert memory.backend == "redis", (
        "working memory must reach Redis (start it with `mlai-service start redis`); "
        "it fell back to in-process memory, so a restart would lose the setup conversation"
    )

    memory.set("meghna:test:restart", {"lines": [{"name": "चीनी", "quantity": 20}]})
    try:
        assert WorkingMemory().get("meghna:test:restart")["lines"][0]["quantity"] == 20
    finally:
        memory.delete("meghna:test:restart")


def test_working_memory_falls_back_when_redis_is_down():
    memory = WorkingMemory(url="redis://127.0.0.1:6399/0", ttl_seconds=60)
    memory.set("meghna:test:fallback", {"ok": True})
    assert memory.backend == "local"
    assert memory.get("meghna:test:fallback") == {"ok": True}


def test_duplicate_item_tops_up_instead_of_failing(client, empty_shop, scratchpad):
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session, "नमस्ते")
    _turn(client, session, "चीनी 10 किलो 44 रुपये")
    _turn(client, session, "हाँ")

    _turn(client, session, "चीनी 5 किलो 44 रुपये")
    _turn(client, session, "हाँ")

    with SessionLocal() as db:
        sugars = list(db.scalars(select(Product).where(Product.name == "चीनी")))
        assert len(sugars) == 1 and sugars[0].stock_qty == 15


def test_unusable_stock_arguments_are_asked_for_again_not_read_aloud(client, empty_shop, scratchpad, monkeypatch):
    """A model that mangles the tool arguments must not have pydantic's error text spoken to the owner."""
    from app.api import routes
    from app.providers.base import Plan

    class Garbled:
        name = "garbled"

        def plan(self, **kwargs):
            return Plan(tool="setup_add_stock", arguments={"items": "lots of maggi"}, reply="")

    monkeypatch.setattr(routes.orchestrator, "reasoning", Garbled())
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session, "नमस्ते")
    body = _turn(client, session, "मैगी").json()

    assert body["status"] == "error"
    assert body["error_code"] == "invalid_arguments"
    assert "validation error" not in body["reply"].lower()
    assert "SetupStockArgs" not in body["reply"]
    assert "फिर से बताइए" in body["reply"]
    assert body["next"] == "command"
    _, row = _shop_row()
    assert row.status == "pending"


def test_first_sentence_is_stocked_instead_of_being_replaced_by_the_greeting(client, empty_shop, scratchpad):
    """A new owner's first words are usually the stock list itself; the opening line must not eat it."""
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]

    body = _turn(client, session, "चीनी 20 किलो 44 रुपये, आटा 10 किलो 30 रुपये").json()

    assert body["status"] == "needs_confirmation"
    assert body["tool"] == "setup_add_stock"
    _, row = _shop_row()
    assert row.status == "pending" and row.items_count == 0


def test_confirmed_setup_finish_lands_in_idle_not_catalog():
    """Finishing setup must leave the owner free to sell; CATALOG refuses every sale tool."""
    from app.engine.modes import Mode, after_confirmation

    assert after_confirmation(Mode.SETUP, "setup_finish") == Mode.IDLE
    assert after_confirmation(Mode.SETUP, "setup_add_stock") == Mode.SETUP


def test_worked_examples_only_name_tools_the_planner_has():
    """The prompt's examples are what the model copies, so a dead name there becomes an unknown tool."""
    import re

    from app.orchestrator.tools import TOOLS
    from app.providers.prompt import EXAMPLES

    named = {
        name
        for pairs in EXAMPLES.values()
        for _, answer in pairs
        for name in re.findall(r'"tool":\s*(?:null|"([^"]+)")', answer)
        if name
    }
    assert named
    assert named <= set(TOOLS)


def test_hinglish_itna_hi_is_not_taken_for_a_greeting(client, empty_shop, scratchpad):
    """A Hinglish owner says "bas itna hi, shuru karo": the particle "hi" is not the English greeting,
    so the shelf must close and the shop open instead of the intro being repeated for ever."""
    session = client.post("/api/sessions", params={"language": "hi"}).json()["session_id"]
    _turn(client, session, "नमस्ते")
    _turn(client, session, "चीनी 20 किलो 44 रुपये")
    _turn(client, session, "हाँ")

    asked = _turn(client, session, "bas itna hi, dukan shuru karo").json()

    assert asked["status"] == "needs_confirmation"
    assert asked["tool"] == "setup_finish"
    assert "नमस्ते" not in asked["reply"]
