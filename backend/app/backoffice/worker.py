"""Layer 3, the worker: read the outbox, run the workflow, record what happened.

One claim per event (`FOR UPDATE SKIP LOCKED`) so two workers never run the same event twice, and a
retry counter so one poisoned event cannot stop the queue: after three attempts it is parked with
its error stored, and the rest of the night's events go through.

Run it with `python3 -m app.backoffice.worker` (long-lived) or `--once` from a cron.
"""

import argparse
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backoffice import graph
from app.backoffice.workflows import WorkflowContext
from app.config import get_settings
from app.db import SessionLocal
from app.models import Event, Product, PurchaseOrder, PurchaseOrderItem, Shop, WorkflowRun
from app.services import supplier_replies

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
IDLE_SLEEP_SECONDS = 20

# Which workflow wakes on which outbox event. Tool names come from the live turn; `supplier_delivery`
# and `daily_brief` come from the services and the schedule.
ROUTING: dict[str, str] = {
    "record_sale": "stock_watch",
    "record_basket_sale": "stock_watch",
    "update_stock": "stock_watch",
    "record_purchase": "stock_watch",
    "deliver_order": "stock_watch",
    "setup_add_stock": "stock_watch",
    "record_credit_payment": "khata_reminder",
    "supplier_delivery": "delivery_check",
    "daily_brief": "morning_brief",
    "supplier_reply": "supplier_reply_check",
}


def _run_for_event(db: Session, event: Event, workflow: str) -> WorkflowRun:
    existing = db.execute(
        select(WorkflowRun).where(WorkflowRun.event_id == event.id, WorkflowRun.workflow == workflow)
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    run = WorkflowRun(shop_id=event.shop_id, workflow=workflow, event_id=event.id, status="running", step="start")
    db.add(run)
    db.commit()
    db.refresh(run)
    run.thread_id = graph.thread_id(run.id)
    db.commit()
    return run


def handle_event(db: Session, event: Event) -> str:
    """Run the workflow for one event. Returns the step it finished on, or 'ignored'."""
    workflow = ROUTING.get(event.event_type)
    if workflow is None:
        return "ignored"
    shop = db.get(Shop, event.shop_id)
    if shop is None:
        return "missing_shop"
    run = _run_for_event(db, event, workflow)
    if run.status in ("done", "failed"):
        return run.status

    try:
        # A run that was left `running` by a restart resumes from its last checkpointed node.
        graph.run_workflow(db, shop=shop, run=run, event=event, workflow=workflow)
    except Exception as exc:  # noqa: BLE001 - one workflow failing must not stop the queue
        db.rollback()
        run = db.get(WorkflowRun, run.id)
        run.attempts = (run.attempts or 0) + 1
        run.last_error = str(exc)[:500]
        run.status = "failed" if run.attempts >= MAX_ATTEMPTS else "running"
        run.updated_at = datetime.now(timezone.utc)
        db.commit()
        logger.exception("workflow %s failed on event %s (attempt %s)", workflow, event.id, run.attempts)
        return "failed"
    return run.step


def tick(db: Session, *, limit: int = 20) -> dict:
    """Drain up to `limit` unhandled events. Safe to call from a cron, a test or two workers."""
    replies = simulate_supplier_replies(db)
    events = list(
        db.execute(
            select(Event)
            .where(Event.published_at.is_(None), Event.attempts < MAX_ATTEMPTS)
            .order_by(Event.id.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).scalars()
    )
    done = failed = ignored = 0
    for event in events:
        step = handle_event(db, event)
        event.attempts = (event.attempts or 0) + 1
        if step == "failed":
            failed += 1
            event.last_error = "workflow failed"
        else:
            ignored += step == "ignored"
            done += step != "ignored"
            event.published_at = datetime.now(timezone.utc)
        db.commit()
    return {"seen": len(events), "done": done, "failed": failed, "ignored": ignored, "replies": replies}


def simulate_supplier_replies(db: Session, *, delay_seconds: int | None = None) -> int:
    """Every sent order gets one simulated supplier reply, `delay_seconds` after it went out."""
    delay = get_settings().supplier_reply_delay_seconds if delay_seconds is None else delay_seconds
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=delay)
    orders = list(
        db.execute(
            select(PurchaseOrder)
            .where(PurchaseOrder.status == "sent", PurchaseOrder.sent_at.is_not(None), PurchaseOrder.sent_at <= cutoff)
            .order_by(PurchaseOrder.id.asc())
        ).scalars()
    )
    if not orders:
        return 0
    answered = {
        int(payload.get("po_id"))
        for payload in db.execute(
            select(Event.payload).where(Event.event_type == "supplier_reply")
        ).scalars()
        if isinstance(payload, dict) and payload.get("po_id") is not None
    }
    created = 0
    for order in orders:
        if order.id in answered:
            continue
        rows = db.execute(
            select(PurchaseOrderItem, Product.name)
            .join(Product, Product.id == PurchaseOrderItem.product_id)
            .where(PurchaseOrderItem.purchase_order_id == order.id)
        ).all()
        lines = [
            {
                "product_id": item.product_id,
                "product_name": name,
                "ordered_qty": item.ordered_qty,
                "unit_cost_paise": item.unit_cost_paise,
            }
            for item, name in rows
        ]
        if not lines:
            continue
        reply = supplier_replies.simulate(order.id, lines)
        db.add(
            Event(
                shop_id=order.shop_id,
                event_type="supplier_reply",
                payload={"po_id": order.id, **reply},
            )
        )
        created += 1
    db.commit()
    return created


def enqueue_daily_brief(db: Session, shop_id: int) -> bool:
    """One morning brief per shop per day, even if the worker restarts ten times."""
    today = datetime.now(timezone.utc).date()
    existing = db.execute(
        select(Event.id).where(
            Event.shop_id == shop_id,
            Event.event_type == "daily_brief",
            Event.created_at >= datetime(today.year, today.month, today.day, tzinfo=timezone.utc),
        )
    ).first()
    if existing is not None:
        return False
    db.add(Event(shop_id=shop_id, event_type="daily_brief", payload={"day": str(today)}))
    db.commit()
    return True


def enqueue_due_briefs(db: Session, *, now: datetime | None = None) -> int:
    """Queue today's brief for every shop, once the brief hour has passed in India time."""
    moment = now or datetime.now(timezone.utc)
    if moment.astimezone(ZoneInfo("Asia/Kolkata")).hour < get_settings().brief_hour_ist:
        return 0
    queued = 0
    for shop in db.execute(select(Shop)).scalars():
        queued += enqueue_daily_brief(db, shop.id)
    return queued


def run_forever(stop: threading.Event, *, interval_seconds: float | None = None) -> None:
    """The API's background thread: queue the brief when due, then drain what happened."""
    interval = max(1.0, get_settings().backoffice_tick_seconds if interval_seconds is None else interval_seconds)
    logger.info("back office thread started, every %ss", interval)
    while not stop.is_set():
        with SessionLocal() as db:
            try:
                queued = enqueue_due_briefs(db)
                result = tick(db)
                if queued or result["seen"]:
                    logger.info("back office: %s briefs=%s", result, queued)
            except Exception:  # noqa: BLE001 - one bad minute must not stop the worker
                db.rollback()
                logger.exception("back office pass failed")
        stop.wait(interval)
    logger.info("back office thread stopped")


def main() -> None:
    parser = argparse.ArgumentParser(description="Meghna back-office worker")
    parser.add_argument("--once", action="store_true", help="drain the queue and exit")
    parser.add_argument("--interval", type=float, default=IDLE_SLEEP_SECONDS)
    parser.add_argument("--morning", action="store_true", help="enqueue today's brief before draining")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    while True:
        with SessionLocal() as db:
            if args.morning:
                for shop in db.execute(select(Shop)).scalars():
                    enqueue_daily_brief(db, shop.id)
            result = tick(db)
            if result["seen"]:
                logger.info("back office: %s", result)
        if args.once:
            return
        time.sleep(max(1.0, args.interval))


if __name__ == "__main__":
    main()
