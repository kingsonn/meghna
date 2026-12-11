"""The back-office worker: the supplier outbox and inbox, drained from the `events` table.

One claim per event (`FOR UPDATE SKIP LOCKED`) so two workers never read the same message twice, and
a retry counter so a provider having a bad minute cannot stop the queue: after three attempts the
event is parked with its error stored.

This used to run a LangGraph workflow with Postgres checkpoints. It no longer does: there are two
supplier workflows, both restart-safe because their input (a stored message, a saved order) is a
row, and re-running them is a no-op once that row's status has moved on.

Run it with `python3 -m app.backoffice.worker --once` from a cron, or let the API's thread call it.
"""

import argparse
import logging
import threading
import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backoffice.workflows import WORKFLOWS
from app.config import get_settings
from app.db import SessionLocal
from app.models import Event, Shop, WorkflowRun

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
IDLE_SLEEP_SECONDS = 20

# Which supplier workflow wakes on which outbox event. Anything else is not the back office's work.
ROUTING: dict[str, str] = {
    "supplier_message": "supplier_message",
    "supplier_order_confirmed": "supplier_dispatch",
    "supplier_order_retry": "supplier_dispatch",
}

TERMINAL = ("done", "failed")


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
    """Run the supplier workflow for one event. Returns the step it finished on, or 'ignored'."""
    workflow = ROUTING.get(event.event_type)
    if workflow is None:
        return "ignored"
    shop = db.get(Shop, event.shop_id)
    if shop is None:
        return "missing_shop"
    run = _run_for_event(db, event, workflow)
    if run.status in TERMINAL:
        return run.status
    try:
        step = WORKFLOWS[workflow](db, shop, event.payload or {})
    except Exception as exc:  # noqa: BLE001 - one message failing must not stop the queue
        db.rollback()
        run = db.get(WorkflowRun, run.id)
        run.attempts = (run.attempts or 0) + 1
        run.last_error = str(exc)[:500]
        run.status = "failed" if run.attempts >= MAX_ATTEMPTS else "running"
        run.updated_at = datetime.now(timezone.utc)
        db.commit()
        logger.exception("workflow %s failed on event %s (attempt %s)", workflow, event.id, run.attempts)
        return "failed"
    run = db.get(WorkflowRun, run.id)
    run.step = str(step)[:40]
    # An ignored step is a finished run, not a new state: the check constraint on workflow_runs
    # allows only running/waiting/done/failed, and an unwritable status here looped forever.
    run.status = "done"
    run.updated_at = datetime.now(timezone.utc)
    db.commit()
    return str(step)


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


def run_forever(stop: threading.Event, *, interval_seconds: float | None = None) -> None:
    """The API's background thread: drain the supplier queue, nothing else."""
    interval = max(1.0, get_settings().backoffice_tick_seconds if interval_seconds is None else interval_seconds)
    logger.info("back office thread started, every %ss", interval)
    while not stop.is_set():
        with SessionLocal() as db:
            try:
                result = tick(db)
                if result["seen"]:
                    logger.info("back office: %s", result)
            except Exception:  # noqa: BLE001 - one bad minute must not stop the worker
                db.rollback()
                logger.exception("back office pass failed")
        stop.wait(interval)
    logger.info("back office thread stopped")


def main() -> None:
    parser = argparse.ArgumentParser(description="Meghna supplier back-office worker")
    parser.add_argument("--once", action="store_true", help="drain the queue and exit")
    parser.add_argument("--interval", type=float, default=IDLE_SLEEP_SECONDS)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    while True:
        with SessionLocal() as db:
            result = tick(db)
            if result["seen"]:
                logger.info("back office: %s", result)
        if args.once:
            return
        time.sleep(max(1.0, args.interval))


if __name__ == "__main__":
    main()
