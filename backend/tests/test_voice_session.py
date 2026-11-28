"""End-to-end checks for the one working voice-session path."""

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import Product, Sale
from app.orchestrator.tools import RecordSaleArgs
from tests.conftest import turn


def sale_count() -> int:
    with SessionLocal() as db:
        return int(db.scalar(select(func.count(Sale.id))) or 0)


def product_price(name: str) -> int:
    with SessionLocal() as db:
        return int(db.scalars(select(Product).where(Product.name == name)).one().price_paise)


def test_meta_reports_mock_mode_without_keys(client):
    body = client.get("/api/meta").json()
    assert body["mode"] == "mock"
    assert body["reasoning_provider"] == "mock"
    assert body["shop"]["name"] == "Meghna Kirana Store"
    assert body["languages"] == ["hi", "mr", "en"]
    assert body["shop_info"]["product_count"] == 10


def test_shop_info_tool_answers_from_the_database(client, session_id):
    before = sale_count()
    response = turn(client, session_id, "aaj ka hisaab batao", language="hi")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "answer"
    assert body["tool"] == "get_shop_info"
    assert "Meghna Kirana Store" in body["reply"]
    assert "₹" in body["reply"]
    assert sale_count() == before, "a read-only tool must not write"


def test_sale_needs_confirmation_then_persists(client, session_id):
    price = product_price("Sugar")
    before = sale_count()

    read_back = turn(client, session_id, "do kilo cheeni bech di", language="hi").json()
    assert read_back["status"] == "needs_confirmation"
    assert read_back["tool"] == "record_sale"
    assert "चीनी" in read_back["reply"] or "Sugar" in read_back["reply"]
    assert sale_count() == before, "nothing may be written before the worker confirms"

    confirmed = turn(client, session_id, "haan", language="hi").json()
    assert confirmed["status"] == "saved"
    assert confirmed["data"]["sale"]["quantity"] == 2
    assert confirmed["data"]["sale"]["total_paise"] == price * 2
    assert sale_count() == before + 1

    ledger = client.get("/api/ledger").json()
    newest = ledger["recent"][0]
    assert newest["product_name"] == "Sugar"
    assert newest["quantity"] == 2
    assert newest["total_paise"] == price * 2
    assert ledger["today"]["count"] == 1
    assert ledger["today"]["total_paise"] == price * 2


def test_declining_writes_nothing(client, session_id):
    before = sale_count()
    turn(client, session_id, "ek sabun bech di", language="hi")
    cancelled = turn(client, session_id, "nahi", language="hi").json()
    assert cancelled["status"] == "cancelled"
    assert sale_count() == before


def test_sale_reduces_stock(client, session_id):
    with SessionLocal() as db:
        start = db.scalars(select(Product).where(Product.name == "Bath Soap")).one().stock_qty
    turn(client, session_id, "do sabun bech di", language="hi")
    turn(client, session_id, "haan", language="hi")
    with SessionLocal() as db:
        now = db.scalars(select(Product).where(Product.name == "Bath Soap")).one().stock_qty
    assert now == start - 2


def test_unknown_product_is_rejected_before_any_write(client, session_id):
    before = sale_count()
    response = turn(client, session_id, "do kilo gold biscuit bech di", language="hi").json()
    assert response["status"] == "error"
    assert response["error_code"] == "product_not_found"
    assert sale_count() == before


def test_total_comes_from_the_database_not_the_model(client, session_id):
    turn(client, session_id, "teen kilo chawal bech di upi", language="hi")
    saved = turn(client, session_id, "haan", language="hi").json()
    assert saved["data"]["sale"]["unit_price_paise"] == product_price("Rice")
    assert saved["data"]["sale"]["payment_mode"] == "upi"


def test_english_and_marathi_turns(client, session_id):
    english = turn(client, session_id, "sold one tea leaves", language="en").json()
    assert english["status"] == "needs_confirmation"
    assert "yes" in english["reply"].lower()

    marathi = turn(client, session_id, "दोन साबुन विकले", language="mr").json()
    assert marathi["status"] in ("needs_confirmation", "saved")
    assert marathi["language"] == "mr"


def test_empty_transcript_is_a_400(client, session_id):
    response = client.post(f"/api/sessions/{session_id}/turn", data={"text": "   ", "language": "hi"})
    assert response.status_code == 400


def test_unknown_session_is_a_404(client):
    response = client.post("/api/sessions/deadbeef/turn", data={"text": "haan", "language": "hi"})
    assert response.status_code == 404


def test_argument_validation_rejects_zero_quantity():
    import pytest

    with pytest.raises(ValueError):
        RecordSaleArgs(product_name="Sugar", quantity=0)
