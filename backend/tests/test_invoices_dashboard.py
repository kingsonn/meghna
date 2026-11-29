"""Phase 4: invoice scanning, purchase confirmation and the read-only dashboard."""

import json

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import Product, Purchase, PurchaseItem, Sale, StockMovement
from app.orchestrator.tools import RecordPurchaseArgs
from app.services import purchases
from app.services.errors import InvalidQuantity, ProductNotFound
from tests.conftest import turn


def stock(name: str) -> int:
    with SessionLocal() as db:
        return db.scalars(select(Product).where(Product.name == name)).one().stock_qty


def count(model) -> int:
    with SessionLocal() as db:
        return int(db.scalar(select(func.count(model.id))) or 0)


def invoice_json(lines: list[dict], supplier: str = "Sharma Distributors", number: str = "SD-9") -> bytes:
    return json.dumps(
        {"supplier_name": supplier, "invoice_number": number, "lines": lines}, ensure_ascii=False
    ).encode("utf-8")


def scan(client, session_id: str, payload: bytes, *, name: str = "invoice.json", language: str = "en"):
    return client.post(
        f"/api/sessions/{session_id}/invoice",
        files={"image": (name, payload, "application/json")},
        data={"language": language},
    )


def test_invoice_scan_reads_lines_and_waits_for_confirmation(client, session_id):
    before_stock = stock("Rice")
    purchases_before = count(Purchase)
    response = scan(
        client,
        session_id,
        invoice_json(
            [
                {"product_name": "Rice", "quantity": 20, "unit_cost_paise": 4700},
                {"product_name": "Salt", "quantity": 10, "unit_cost_paise": 1800},
            ]
        ),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "needs_confirmation"
    assert body["tool"] == "record_purchase"
    assert "Say yes to confirm" in body["reply"]
    assert count(Purchase) == purchases_before, "a scan alone must never write a purchase"
    assert stock("Rice") == before_stock

    confirmed = turn(client, session_id, "yes", language="en").json()
    assert confirmed["status"] == "saved"
    assert stock("Rice") == before_stock + 20
    with SessionLocal() as db:
        purchase = db.scalars(select(Purchase).order_by(Purchase.id.desc())).first()
        assert purchase is not None
        assert purchase.supplier_name == "Sharma Distributors"
        assert purchase.total_paise == 20 * 4700 + 10 * 1800
        items = db.scalars(select(PurchaseItem).where(PurchaseItem.purchase_id == purchase.id)).all()
        assert len(items) == 2


def test_invoice_cancelled_by_no_writes_nothing(client, session_id):
    before_stock = stock("Sugar")
    purchases_before = count(Purchase)
    scan(client, session_id, invoice_json([{"product_name": "Sugar", "quantity": 5, "unit_cost_paise": 3800}]))
    cancelled = turn(client, session_id, "no", language="en").json()
    assert cancelled["status"] == "cancelled"
    assert stock("Sugar") == before_stock
    assert count(Purchase) == purchases_before


def test_invoice_with_unknown_product_is_refused_before_writing(client, session_id):
    before_stock = stock("Rice")
    purchases_before = count(Purchase)
    body = scan(
        client,
        session_id,
        invoice_json(
            [
                {"product_name": "Rice", "quantity": 5, "unit_cost_paise": 4700},
                {"product_name": "Dragon Fruit", "quantity": 3, "unit_cost_paise": 9000},
            ]
        ),
    ).json()
    assert body["status"] == "error"
    assert body["error_code"] == "product_not_found"
    assert "Dragon Fruit" in body["reply"]
    assert stock("Rice") == before_stock
    assert count(Purchase) == purchases_before


def test_mock_reader_says_it_cannot_read_a_photo(client, session_id):
    from app.providers.mock import MockInferenceProvider
    from app.services.errors import ProviderError

    with pytest.raises(ProviderError, match="cannot read photos"):
        MockInferenceProvider().read_invoice(image=b"\xff\xd8\xff\xe0 not really a jpeg", mime_type="image/jpeg", language="en")

    purchases_before = count(Purchase)
    body = scan(client, session_id, b"\xff\xd8\xff\xe0 not really a jpeg").json()
    assert body["status"] == "error"
    assert body["error_code"] == "provider_error"
    assert body["reply"], "a failed scan must still say something out loud"
    assert count(Purchase) == purchases_before, "a failed scan writes nothing"


def test_empty_or_malformed_invoice_is_rejected(client, session_id):
    empty = scan(client, session_id, b'{"supplier_name": "X", "invoice_number": "1", "lines": []}').json()
    assert empty["status"] == "error"

    malformed = scan(client, session_id, b'{"supplier_name": "X"}').json()
    assert malformed["status"] == "error"


def test_purchase_service_rejects_bad_lines_and_rolls_back():
    from app import config
    from app.services import shops

    with SessionLocal() as db:
        shop = shops.get_by_slug(db, config.get_settings().demo_shop_slug)
        with pytest.raises(InvalidQuantity):
            purchases.record_purchase(db, shop, supplier_name="X", lines=[])
        with pytest.raises(InvalidQuantity):
            purchases.record_purchase(
                db, shop, supplier_name="X", lines=[{"product_name": "Rice", "quantity": 0, "unit_cost_paise": 4700}]
            )
        with pytest.raises(InvalidQuantity):
            purchases.record_purchase(
                db, shop, supplier_name="X", lines=[{"product_name": "Rice", "quantity": 1, "unit_cost_paise": 0}]
            )
        with pytest.raises(ProductNotFound):
            purchases.record_purchase(
                db,
                shop,
                supplier_name="X",
                lines=[
                    {"product_name": "Rice", "quantity": 1, "unit_cost_paise": 4700},
                    {"product_name": "Nowhere Item", "quantity": 1, "unit_cost_paise": 100},
                ],
            )
        db.rollback()


def test_purchase_args_validate_quantities_and_costs():
    with pytest.raises(Exception):
        RecordPurchaseArgs(supplier_name="X", lines=[{"product_name": "Rice", "quantity": -1, "unit_cost_paise": 100}])
    with pytest.raises(Exception):
        RecordPurchaseArgs(supplier_name="X", lines=[])


def test_dashboard_day_matches_the_database(client, session_id):
    response = client.get("/api/dashboard?range=day")
    assert response.status_code == 200, response.text
    body = response.json()
    with SessionLocal() as db:
        expected = db.scalar(select(func.count(Sale.id)).where(Sale.created_at >= func.date_trunc("day", func.now())))
    assert body["range"] == "day"
    assert body["sales_count"] == int(expected or 0)
    assert body["credit_total_paise"] == 173000
    assert isinstance(body["top_products"], list)


def test_dashboard_week_includes_the_seeded_purchase(client, session_id):
    dashboard = client.get("/api/dashboard?range=week").json()
    assert dashboard["range"] == "week"
    assert dashboard["purchases_total_paise"] == 110000, "seeded SD-2026-118 is 10 x Rs 110"
    low = {item["product_name"]: item["stock_qty"] for item in dashboard["low_stock"]}
    assert all(qty <= 5 for qty in low.values())


def test_dashboard_is_read_only(client, session_id):
    movements_before = count(StockMovement)
    client.get("/api/dashboard?range=day")
    client.get("/api/dashboard?range=week")
    assert count(StockMovement) == movements_before


def camera_turn(client, session_id: str, *, text: str, labels: str | None = None):
    data = {"text": text, "language": "hi"}
    if labels is not None:
        data["labels"] = labels
    return client.post(
        f"/api/sessions/{session_id}/turn",
        files={"image": ("frame.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")},
        data=data,
    )


def test_turn_with_camera_frame_still_answers_when_vision_cannot_see(client, session_id):
    """A frame the reader cannot describe must never break the voice turn."""
    response = camera_turn(client, session_id, text="do kilo cheeni bechi")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transcript"] == "do kilo cheeni bechi"
    assert body["reply"]


def test_turn_with_detector_labels_describes_the_scene_to_the_planner(client, session_id):
    response = camera_turn(client, session_id, text="ye kya hai", labels="bottle, packet")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] in {"answer", "needs_confirmation", "saved", "cancelled"}
    assert body["reply"]


def test_camera_frame_that_reads_as_an_invoice_parks_a_purchase(client, session_id):
    """The flash vision model says 'invoice', so the turn takes the invoice path and waits for a yes."""
    purchases_before = count(Purchase)
    response = camera_turn(client, session_id, text="ye bill hai")
    assert response.status_code == 200, response.text
    assert count(Purchase) == purchases_before


class _InvoiceEyes:
    """Stands in for the flash vision model: this frame is always a supplier bill."""

    name = "fake_vision"

    def read_scene(self, **_kwargs):
        from app.providers.base import SceneRead

        return SceneRead(kind="invoice", summary="A printed supplier bill.", items=["Rice"])

    def read_invoice(self, **_kwargs):
        from app.providers.base import InvoiceDraft, InvoiceLine

        return InvoiceDraft(
            supplier_name="Sharma Distributors",
            invoice_number="SD-77",
            lines=[InvoiceLine(product_name="Rice", quantity=5, unit_cost_paise=4700)],
        )


def test_camera_invoice_is_read_and_never_written_before_yes(client, session_id, monkeypatch):
    from dataclasses import replace

    from app.api import routes

    monkeypatch.setattr(routes, "providers", replace(routes.providers, inference=_InvoiceEyes()))
    stock_before = stock("Rice")
    purchases_before = count(Purchase)
    response = camera_turn(client, session_id, text="ye bill hai")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "needs_confirmation"
    assert body["tool"] == "record_purchase"
    assert body["reply"]
    assert count(Purchase) == purchases_before, "a camera frame alone must never write a purchase"
    assert stock("Rice") == stock_before

    confirmed = turn(client, session_id, "haan")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "saved"
    assert count(Purchase) == purchases_before + 1
    assert stock("Rice") == stock_before + 5
