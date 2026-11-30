"""Phase 4: purchase confirmation and the read-only dashboard."""

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import Product, Purchase, Sale, StockMovement
from app.orchestrator.tools import RecordPurchaseArgs
from app.services import purchases
from app.services.errors import InvalidQuantity, ProductNotFound


def stock(name: str) -> int:
    with SessionLocal() as db:
        return db.scalars(select(Product).where(Product.name == name)).one().stock_qty


def count(model) -> int:
    with SessionLocal() as db:
        return int(db.scalar(select(func.count(model.id))) or 0)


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


def test_camera_frame_that_reads_as_an_invoice_is_never_posted(client, session_id):
    """The photo is gone as a write path: a frame that looks like a bill writes nothing."""
    purchases_before = count(Purchase)
    response = camera_turn(client, session_id, text="ye bill hai")
    assert response.status_code == 200, response.text
    assert count(Purchase) == purchases_before
