"""The back office's own round trip: an event, a tick, an inbox recommendation, an approval."""

from sqlalchemy import func, select, text

from app.config import get_settings
from app.db import SessionLocal
from app.engine import idempotency
from app.models import Product, PurchaseOrder, Supplier, SupplierProduct, WorkflowRun
from app.services import shops


def _shop_id() -> int:
    with SessionLocal() as db:
        return shops.get_by_slug(db, get_settings().demo_shop_slug).id


def _price_and_empty_the_shelf(product_name: str, usual_price_paise: int = 4400) -> tuple[int, int]:
    """Give the product a priced supplier and put it below its reorder floor."""
    shop_id = _shop_id()
    with SessionLocal() as db:
        supplier = Supplier(shop_id=shop_id, name="Sharma Wholesale", phone="9800011122")
        db.add(supplier)
        db.flush()
        product = db.scalars(select(Product).where(Product.name == product_name)).one()
        product.reorder_level = 3
        db.add(
            SupplierProduct(
                shop_id=shop_id,
                supplier_id=supplier.id,
                product_id=product.id,
                usual_price_paise=usual_price_paise,
            )
        )
        db.execute(text("update inventory set qty_on_hand = 1 where product_id = :p"), {"p": product.id})
        db.commit()
        return shop_id, product.id


def _emit_low_stock_event(shop_id: int) -> None:
    with SessionLocal() as db:
        idempotency.emit(db, shop_id=shop_id, event_type="record_sale", payload={"tool": "record_sale"})
        db.commit()


def test_a_low_stock_event_becomes_an_inbox_order_the_owner_approves(client):
    shop_id, _ = _price_and_empty_the_shelf("Sugar")
    _emit_low_stock_event(shop_id)

    tick = client.post("/api/backoffice/tick").json()
    assert tick["failed"] == 0, tick
    assert tick["done"] >= 1, tick

    inbox = client.get("/api/backoffice/inbox").json()
    assert len(inbox) == 1, inbox
    item = inbox[0]
    assert item["action"] == "place_supplier_order"
    assert "Sharma Wholesale" in item["prompt"]
    assert item["arguments"]["lines"][0]["product_name"] == "Sugar"
    assert item["arguments"]["lines"][0]["quantity"] == 5  # floor 3, stock 1: top up to twice the floor
    assert item["arguments"]["total_paise"] == 5 * 4400

    approved = client.post(f"/api/backoffice/inbox/{item['id']}", json={"approve": True}).json()
    assert approved["status"] == "confirmed"
    assert approved["replayed"] is False

    with SessionLocal() as db:
        order = db.scalars(select(PurchaseOrder)).one()
        assert order.supplier_id is not None
        assert order.status == "sent"
        assert client.get("/api/backoffice/inbox").json() == []
        run = db.execute(
            select(WorkflowRun.status, WorkflowRun.step).order_by(WorkflowRun.created_at.desc())
        ).first()
        assert run == ("done", "answered")


def test_a_second_tick_does_not_stack_a_duplicate_recommendation(client):
    shop_id, _ = _price_and_empty_the_shelf("Sugar")
    _emit_low_stock_event(shop_id)

    client.post("/api/backoffice/tick")
    first = client.get("/api/backoffice/inbox").json()
    assert len(first) == 1

    with SessionLocal() as db:
        idempotency.emit(db, shop_id=shop_id, event_type="record_sale", payload={"tool": "record_sale"})
        db.commit()
    tick = client.post("/api/backoffice/tick").json()
    assert tick["failed"] == 0
    assert len(client.get("/api/backoffice/inbox").json()) == 1

    # Answering the same item twice runs the once-write: same order, no second one.
    first_answer = client.post(f"/api/backoffice/inbox/{first[0]['id']}", json={"approve": True}).json()
    second_answer = client.post(f"/api/backoffice/inbox/{first[0]['id']}", json={"approve": True}).json()
    with SessionLocal() as db:
        assert db.scalar(select(func.count(PurchaseOrder.id))) == 1
    assert first_answer["status"] == "confirmed"
    assert second_answer["status"] == "confirmed"
    assert second_answer["result"] == first_answer["result"]
