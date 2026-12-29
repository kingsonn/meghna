"""Camera tools and cash-at-the-till: a photo or read-back becomes a proposal, never a write."""

import json

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import ModelUsage, Product, Sale, Supplier
from app.routing.catalog import ModelSpec
from app.services import usage, vision
from app.services.errors import ProviderError
from app.services.vision import CashNote, CashScan, CatalogLine, CatalogScan
from tests.conftest import shut_the_shop, turn


def frame(client, session_id: str, purpose: str, image: bytes = b"\xff\xd8\xff\xe0 shop"):
    return client.post(
        f"/api/sessions/{session_id}/camera",
        files={"image": ("frame.jpg", image, "image/jpeg")},
        data={"purpose": purpose, "language": "en"},
    )


def stock(name: str) -> int:
    with SessionLocal() as db:
        return db.scalars(select(Product).where(Product.name == name)).one().stock_qty


def sales_count() -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(Sale)) or 0


def fake_scan(monkeypatch, result):
    seen: list[str] = []

    def scan(_db, *, purpose, image, mime_type, shop_id=None):
        seen.append(purpose)
        return result

    monkeypatch.setattr(vision, "scan", scan)
    return seen


def test_catalog_photo_becomes_one_batch_the_owner_approves(client, session_id, monkeypatch):
    shut_the_shop()
    fake_scan(
        monkeypatch,
        CatalogScan(supplier_name="Sharma Distributors", items=[CatalogLine(product_name="Rice", quantity=20)]),
    )
    before = stock("Rice")
    response = frame(client, session_id, "catalog")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "needs_confirmation", body
    assert body["tool"] == "add_catalog_batch"
    assert "Rice 20" in body["reply"]
    assert stock("Rice") == before, "a photo alone must never move stock"

    confirmed = turn(client, session_id, "haan").json()
    assert confirmed["status"] == "saved", confirmed
    assert stock("Rice") == before + 20


def test_catalog_photo_skips_names_that_are_not_in_the_catalogue(client, session_id, monkeypatch):
    shut_the_shop()
    fake_scan(
        monkeypatch,
        CatalogScan(
            supplier_name="",
            items=[
                CatalogLine(product_name="Rice", quantity=4),
                CatalogLine(product_name="Dragon Fruit", quantity=2),
            ],
        ),
    )
    before = stock("Rice")
    body = frame(client, session_id, "catalog").json()
    assert body["status"] == "needs_confirmation"
    assert "Dragon Fruit" in body["reply"], "unknown names are spoken, never guessed"

    turn(client, session_id, "haan")
    assert stock("Rice") == before + 4


def test_empty_shelf_photo_writes_nothing(client, session_id, monkeypatch):
    before = stock("Rice")

    def blind(_db, **_kwargs):
        raise ProviderError("nothing readable in that photo")

    monkeypatch.setattr(vision, "scan", blind)
    body = frame(client, session_id, "catalog").json()
    assert body["status"] == "error"
    assert body["error_code"] == "provider_error"
    assert stock("Rice") == before


def test_cash_photo_counts_notes_and_speaks_the_change(client, session_id, monkeypatch):
    turn(client, session_id, "do kilo cheeni bechi")
    with SessionLocal() as db:
        total = db.scalars(select(Product).where(Product.name == "Sugar")).one().price_paise * 2
    fake_scan(monkeypatch, CashScan(notes=[CashNote(denomination_paise=10000, count=1)]))
    before = sales_count()
    body = frame(client, session_id, "cash").json()
    assert body["status"] == "needs_confirmation", body
    assert body["tool"] == "take_payment"
    assert body["data"]["cash_total_paise"] == 10000
    assert body["data"]["change_paise"] == 10000 - total
    assert sales_count() == before, "counting notes never saves the bill"

    confirmed = turn(client, session_id, "haan").json()
    assert confirmed["status"] == "saved", confirmed
    with SessionLocal() as db:
        sale = db.scalars(select(Sale).order_by(Sale.id.desc())).first()
        assert sale.payment_mode == "cash"


def test_cash_photo_that_is_short_asks_for_the_rest_and_saves_nothing(client, session_id, monkeypatch):
    turn(client, session_id, "do kilo cheeni bechi")
    fake_scan(monkeypatch, CashScan(notes=[CashNote(denomination_paise=5000, count=1)]))
    before = sales_count()
    body = frame(client, session_id, "cash").json()
    assert body["status"] == "answer", body
    assert body["error_code"] == "cash_short"
    assert sales_count() == before


def test_cash_camera_needs_an_open_bill(client, session_id, monkeypatch):
    fake_scan(monkeypatch, CashScan(notes=[CashNote(denomination_paise=10000, count=1)]))
    body = frame(client, session_id, "cash").json()
    assert body["status"] == "error"


def test_the_catalog_ask_points_the_camera_and_says_nothing_else(client, session_id, monkeypatch):
    turn(client, session_id, "naya product list me jodo")
    body = turn(client, session_id, "shelf dikhao").json()
    assert body["camera"] == "catalog", body
    assert body["status"] == "answer"
    assert body["followup"] in (None, ""), body["followup"]


def test_vision_falls_back_to_the_next_model_and_logs_every_attempt(monkeypatch):
    specs = [
        ModelSpec("first", "azure", "gpt-oss-120b", "First", ("vision",), 1.0, 100, 1000, 10, 100, ""),
        ModelSpec("second", "cerebras", "qwen-3.8-27b", "Second", ("vision",), 0.5, 100, 1000, 10, 100, ""),
    ]
    monkeypatch.setattr(vision.router, "available", lambda db, task, settings=None: specs)

    class Broken:
        def read_structured(self, **_kwargs):
            raise ProviderError("quota spent")

    class Working:
        def read_structured(self, **_kwargs):
            return json.dumps({"items": [{"product_name": "Rice", "quantity": 3}]}), 11, 7

    monkeypatch.setattr(
        vision,
        "_CLIENTS",
        {"azure": lambda settings, spec: Broken(), "cerebras": lambda settings, spec: Working()},
    )
    with SessionLocal() as db:
        db.query(ModelUsage).filter(ModelUsage.task == "vision").delete()
        db.commit()
        result = vision.scan(db, purpose="catalog", image=b"jpeg", mime_type="image/jpeg")
        assert result.items[0].product_name == "Rice"
        rows = db.scalars(
            select(ModelUsage).where(ModelUsage.task == "vision").order_by(ModelUsage.id)
        ).all()
    assert [row.provider for row in rows] == ["azure", "cerebras"], "one look per model, then fallback"
    assert [row.ok for row in rows] == [False, True]
    assert rows[-1].tokens_in == 11 and rows[-1].tokens_out == 7


def test_a_camera_read_asks_for_no_reasoning(monkeypatch):
    """An omitted effort means the model's own default, medium: that thinking is the silence the
    owner hears before an item name comes back. The camera now asks for `none` by default."""
    from app.config import Settings
    from app.providers.openai_compat import OpenAICompatibleVisionProvider

    sent: list[dict] = []
    monkeypatch.setattr("app.config.get_settings", lambda: Settings(_env_file=None))
    reader = OpenAICompatibleVisionProvider(
        provider_name="azure",
        base_url="https://example.test/openai/v1",
        api_key="test-key",
        model="gpt-6-luna",
    )

    def fake_chat(payload):
        sent.append(payload)
        return {"choices": [{"message": {"content": '{"items": []}'}}], "usage": {}}

    monkeypatch.setattr(reader, "_chat", fake_chat)
    reader.read_structured(image=b"frame", mime_type="image/jpeg", instruction="read", schema={"type": "object"})

    assert sent[0]["reasoning_effort"] == "none"


def test_an_unreadable_photo_is_not_looked_at_twice_by_the_same_model(monkeypatch):
    """An empty shelf read came back empty again on the retry, five more seconds of the owner's
    time for the same answer. The empty read now moves straight to the next model."""
    specs = [
        ModelSpec("first", "azure", "gpt-oss-120b", "First", ("vision",), 1.0, 100, 1000, 10, 100, ""),
        ModelSpec("second", "cerebras", "qwen-3.8-27b", "Second", ("vision",), 0.5, 100, 1000, 10, 100, ""),
    ]
    monkeypatch.setattr(vision.router, "available", lambda db, task, settings=None: specs)
    seen: list[str] = []

    class Empty:
        def read_structured(self, **_kwargs):
            seen.append("first")
            return json.dumps({"items": []}), 5, 2

    class Working:
        def read_structured(self, **_kwargs):
            seen.append("second")
            return json.dumps({"items": [{"product_name": "Rice", "quantity": 2}]}), 11, 7

    monkeypatch.setattr(
        vision,
        "_CLIENTS",
        {"azure": lambda settings, spec: Empty(), "cerebras": lambda settings, spec: Working()},
    )
    with SessionLocal() as db:
        result = vision.scan(db, purpose="catalog", image=b"jpeg", mime_type="image/jpeg")
    assert seen == ["first", "second"], "one look per model when the photo has nothing on it"
    assert result.items[0].product_name == "Rice"


def test_vision_gives_up_with_a_provider_error_when_every_model_fails(monkeypatch):
    specs = [ModelSpec("only", "azure", "m", "Only", ("vision",), 1.0, 100, 1000, 10, 100, "")]
    monkeypatch.setattr(vision.router, "available", lambda db, task, settings=None: specs)

    class Broken:
        def read_structured(self, **_kwargs):
            raise ProviderError("quota spent")

    monkeypatch.setattr(vision, "_CLIENTS", {"azure": lambda settings, spec: Broken()})
    with SessionLocal() as db, pytest.raises(ProviderError):
        vision.scan(db, purpose="cash", image=b"jpeg", mime_type="image/jpeg")


def test_a_usage_row_for_a_shop_that_is_gone_does_not_fail_the_call():
    """A shop deleted under a live session (a reset, a closed account) made the metrics insert
    raise a foreign-key error, which took the whole turn down with it."""
    with SessionLocal() as db:
        row = usage.record(
            db,
            provider="azure",
            model="gpt-oss-120b",
            task="plan",
            tokens_in=12,
            tokens_out=3,
            credits=0,
            latency_ms=40,
            ok=True,
            shop_id=99_999_999,
        )
    assert row is not None
    assert row.shop_id is None


def test_a_supplier_card_is_read_by_the_camera_and_asked_for_by_voice(client, session_id, monkeypatch):
    """The card read had no way in: no tool asked for the photo, so a supplier's name and number
    could only be typed. The ask names the camera purpose the frame endpoint already accepts."""
    asked = turn(client, session_id, "supplier ka visiting card dekho").json()
    assert asked["status"] == "answer", asked
    assert asked["camera"] == "supplier_card", asked


def test_a_supplier_card_parks_the_name_and_number_then_one_yes_saves_them(client, session_id, monkeypatch):
    """Read, read back, one "haan": the card becomes a supplier with the number the card printed,
    and nothing is written by the photo alone."""
    fake_scan(
        monkeypatch,
        vision.SupplierCard(supplier_name="Verma Traders", phone="+91 98201 12345"),
    )
    body = frame(client, session_id, "supplier_card").json()
    assert body["status"] == "needs_confirmation", body
    assert body["tool"] == "add_supplier", body
    assert "Verma Traders" in body["reply"], body
    with SessionLocal() as db:
        assert db.scalars(select(Supplier).where(Supplier.name == "Verma Traders")).first() is None

    saved = turn(client, session_id, "haan").json()
    assert saved["status"] == "saved", saved
    with SessionLocal() as db:
        row = db.scalars(select(Supplier).where(Supplier.name == "Verma Traders")).one()
        assert row.phone == "+91 98201 12345"
        assert row.whatsapp_phone == "9820112345"


def test_partial_supplier_card_waits_for_digits_and_confirmation(client, session_id, monkeypatch):
    fake_scan(monkeypatch, vision.SupplierCard(supplier_name="Fresh Test Traders"))
    assert frame(client, session_id, "supplier_card").json()["status"] == "answer"
    assert turn(client, session_id, "98201").json()["status"] == "answer"
    proposal = turn(client, session_id, "12345.").json()
    assert proposal["status"] == "needs_confirmation"
    with SessionLocal() as db:
        assert db.scalar(select(Supplier).where(Supplier.name == "Fresh Test Traders")) is None
    assert turn(client, session_id, "haan").json()["status"] == "saved"


def test_number_only_card_waits_for_name_and_confirmation(client, session_id, monkeypatch):
    fake_scan(monkeypatch, vision.SupplierCard(phone="9123456789"))
    assert frame(client, session_id, "supplier_card").json()["status"] == "answer"
    proposal = turn(client, session_id, "Patel Wholesale.").json()
    assert proposal["status"] == "needs_confirmation" and "Patel Wholesale" in proposal["reply"]
    assert turn(client, session_id, "haan").json()["status"] == "saved"
