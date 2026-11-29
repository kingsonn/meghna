"""Layer 3, the worker: read the outbox, run the workflow, record what happened.

One claim per event (`FOR UPDATE SKIP LOCKED`) so two workers never run the same event twice, and a
retry counter so one poisoned event cannot stop the queue: after three attempts it is parked with
its error stored, and the rest of the night's events go through.

Run it with `python3 -m app.backoffice.worker` (long-lived) or `--once` from a cron.
"""

import argparse
import logging
import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backoffice.workflows import WORKFLOWS, WorkflowContext
from app.db import SessionLocal
from app.models import Event, Shop, WorkflowRun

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

    ctx = WorkflowContext(db=db, shop=shop, run=run, event=event, state=dict(run.state or {}))
    try:
        WORKFLOWS[workflow](ctx)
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
    return {"seen": len(events), "done": done, "failed": failed, "ignored": ignored}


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
