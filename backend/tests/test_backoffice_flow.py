"""The back office's own round trip: an event, a tick, an inbox recommendation, an approval."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text

from app.backoffice import worker
from app.config import get_settings
from app.db import SessionLocal
from app.engine import idempotency
from app.models import Event, Product, PurchaseOrder, PurchaseOrderItem, Supplier, SupplierProduct, WorkflowRun
from app.services import shops, supplier_orders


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


def _sent_order_for_two_lines() -> tuple[int, PurchaseOrder]:
    shop_id = _shop_id()
    with SessionLocal() as db:
        shop = shops.get_by_slug(db, get_settings().demo_shop_slug)
        supplier = Supplier(shop_id=shop_id, name="Kulkarni Traders", phone="9987012244")
        db.add(supplier)
        db.flush()
        products = db.scalars(select(Product).where(Product.shop_id == shop_id).order_by(Product.id).limit(2)).all()
        order = supplier_orders.create_draft(
            db,
            shop,
            supplier=supplier,
            lines=[(products[0], 5, 3000), (products[1], 4, 2000)],
        )
        supplier_orders.send(db, order)
        return shop_id, order


def _order_lines(order_id: int) -> list[dict]:
    with SessionLocal() as db:
        rows = db.execute(
            select(PurchaseOrderItem, Product.name)
            .join(Product, Product.id == PurchaseOrderItem.product_id)
            .where(PurchaseOrderItem.purchase_order_id == order_id)
            .order_by(PurchaseOrderItem.id)
        ).all()
        return [
            {
                "product_id": item.product_id,
                "product_name": name,
                "ordered_qty": item.ordered_qty,
                "received_qty": item.ordered_qty,
                "unit_cost_paise": item.unit_cost_paise,
                "original_cost_paise": item.unit_cost_paise,
            }
            for item, name in rows
        ]


def _reply_event(shop_id: int, order_id: int, reply: dict) -> None:
    with SessionLocal() as db:
        db.add(Event(shop_id=shop_id, event_type="supplier_reply", payload={"po_id": order_id, **reply}))
        db.commit()


def test_a_sent_order_gets_one_simulated_supplier_reply(client):
    shop_id, order = _sent_order_for_two_lines()
    with SessionLocal() as db:
        db.get(PurchaseOrder, order.id).sent_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
        assert worker.simulate_supplier_replies(db, delay_seconds=0) >= 1
        # A second sweep must not answer the same order twice.
        assert worker.simulate_supplier_replies(db, delay_seconds=0) == 0
    assert client.post("/api/backoffice/tick").json()["failed"] == 0


def test_a_supplier_reply_that_changes_nothing_confirms_the_order(client):
    shop_id, order = _sent_order_for_two_lines()
    _reply_event(shop_id, order.id, {"kind": "accept", "lines": _order_lines(order.id)})

    tick = client.post("/api/backoffice/tick").json()
    assert tick["failed"] == 0, tick
    with SessionLocal() as db:
        assert db.get(PurchaseOrder, order.id).status == "confirmed"
    assert client.get("/api/backoffice/inbox").json() == []


def test_a_short_supplier_reply_waits_in_the_inbox_and_approval_confirms_the_order(client):
    shop_id, order = _sent_order_for_two_lines()
    lines = _order_lines(order.id)
    for line in lines:
        line["received_qty"] = line["ordered_qty"] - 1
    _reply_event(shop_id, order.id, {"kind": "partial", "lines": lines})

    tick = client.post("/api/backoffice/tick").json()
    assert tick["failed"] == 0, tick
    inbox = client.get("/api/backoffice/inbox").json()
    assert len(inbox) == 1, inbox
    assert inbox[0]["action"] == "confirm_supplier_reply"
    assert "Kulkarni Traders" in inbox[0]["prompt"]

    approved = client.post(f"/api/backoffice/inbox/{inbox[0]['id']}", json={"approve": True}).json()
    assert approved["status"] == "confirmed", approved
    with SessionLocal() as db:
        assert db.get(PurchaseOrder, order.id).status == "confirmed"
        assert db.scalar(select(func.sum(PurchaseOrderItem.ordered_qty))) == sum(
            line["received_qty"] for line in lines
        )


def test_a_run_keeps_a_checkpoint_and_its_thread_does_not_redo_the_work(client, monkeypatch):
    """Phase 6: the workflow runs as a LangGraph node chain, checkpointed per node in Postgres."""
    from app.backoffice import graph, workflows

    shop_id, _ = _price_and_empty_the_shelf("Sugar")
    _emit_low_stock_event(shop_id)
    assert client.post("/api/backoffice/tick").json()["done"] >= 1

    with SessionLocal() as db:
        run = db.scalars(select(WorkflowRun).order_by(WorkflowRun.created_at.desc())).first()
        assert run.thread_id == graph.thread_id(run.id)
        written = db.execute(
            text("select count(*) from checkpoints where thread_id = :t"), {"t": run.thread_id}
        ).scalar()
        assert written and written >= 2, written

        # Driving the same thread again resumes it. The graph is already at its end, so the
        # workflow body must not run a second time (that is what a restart gets, not a redo).
        calls = {"n": 0}
        original = workflows.WORKFLOWS[run.workflow]

        def counting(ctx):
            calls["n"] += 1
            return original(ctx)

        monkeypatch.setitem(workflows.WORKFLOWS, run.workflow, counting)
        shop = shops.get_by_slug(db, get_settings().demo_shop_slug)
        graph.run_workflow(db, shop=shop, run=db.get(WorkflowRun, run.id), event=None, workflow=run.workflow)
        assert calls["n"] == 0


def test_the_simulated_supplier_touches_the_biggest_line_and_only_that_line():
    from app.services import supplier_replies

    lines = [
        {"product_id": 1, "product_name": "Rice", "ordered_qty": 2, "unit_cost_paise": 9000},
        {"product_id": 2, "product_name": "Sugar", "ordered_qty": 7, "unit_cost_paise": 4000},
        {"product_id": 3, "product_name": "Salt", "ordered_qty": 3, "unit_cost_paise": 2500},
    ]
    for po_id in range(len(supplier_replies.KINDS) * 3):
        reply = supplier_replies.simulate(po_id, [dict(line) for line in lines])
        changed = [
            sent
            for asked, sent in zip(lines, reply["lines"])
            if (asked["ordered_qty"], asked["unit_cost_paise"])
            != (sent["received_qty"], sent["unit_cost_paise"])
        ]
        kind = supplier_replies.kind_for(po_id)
        if kind == "partial":
            assert len(changed) == 1, (po_id, changed)
            assert changed[0]["product_name"] == "Sugar", (po_id, changed)
            assert changed[0]["received_qty"] == 6, (po_id, changed)
        elif kind == "price_change":
            assert len(changed) == 1, (po_id, changed)
            assert changed[0]["product_name"] == "Rice", (po_id, changed)
        else:
            assert changed == [], (po_id, changed)


def test_the_worker_queues_one_brief_a_day_only_after_the_brief_hour(client):
    from zoneinfo import ZoneInfo

    ist = ZoneInfo("Asia/Kolkata")
    day = datetime.now(ist).replace(hour=4, minute=0, second=0, microsecond=0)
    with SessionLocal() as db:
        assert worker.enqueue_due_briefs(db, now=day) == 0, "no brief before the brief hour"
    later = day.replace(hour=get_settings().brief_hour_ist + 1)
    with SessionLocal() as db:
        assert worker.enqueue_due_briefs(db, now=later) >= 1
        assert worker.enqueue_due_briefs(db, now=later) == 0, "a second pass must not stack a second brief"

    tick = client.post("/api/backoffice/tick").json()
    assert tick["failed"] == 0, tick
    inbox = client.get("/api/backoffice/inbox").json()
    assert [item["action"] for item in inbox] == ["morning_brief"], inbox

