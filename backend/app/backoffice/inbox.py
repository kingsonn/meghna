"""Layer 3, the inbox: what the back office wants to do, and the owner's answer.

A proposal written by a workflow waits here. Approving it runs one action, once (the idempotency
key is the proposal id), and closes the workflow run that asked. Rejecting stores that no, so the
same question is not asked again for the same facts.

The owner can answer by voice too: `load_into_session` parks a back-office proposal on a live
session, and the conductor's normal "haan" path resolves it.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.engine import proposals as proposal_store
from app.engine.idempotency import run_once
from app.models import AuditLog, Product, Proposal, Shop, Supplier, WorkflowRun
from app.services import supplier_channel, supplier_orders
from app.services.errors import MeghnaError

logger = logging.getLogger(__name__)


class InboxItemNotFound(MeghnaError):
    code = "inbox_item_not_found"


class InboxActionUnknown(MeghnaError):
    code = "inbox_action_unknown"


def list_inbox(db: Session, shop_id: int, *, limit: int = 20, unread_only: bool = False) -> list[dict]:
    rows = proposal_store.pending_for_shop(db, shop_id, source="backoffice")
    if unread_only:
        rows = [row for row in rows if row.announced_at is None]
    return [
        {
            "id": str(row.id),
            "action": row.action,
            "prompt": row.reply,
            "arguments": row.arguments,
            "workflow_thread_id": row.workflow_thread_id,
            "created_at": row.created_at.isoformat(),
            "expires_at": row.expires_at.isoformat(),
        }
        for row in rows[:limit]
    ]


def count_inbox(db: Session, shop_id: int) -> int:
    """How many supplier messages still wait for an answer, read out or not."""
    return len(proposal_store.pending_for_shop(db, shop_id, source="backoffice"))


def take_fresh(db: Session, shop_id: int, *, limit: int = 1) -> list[dict]:
    """The oldest messages not yet read out, marked read as they are handed over.

    A supplier message is spoken once. Saying its number or listing it does not make it answer
    itself, so it still counts as waiting until the owner answers it, but it is never read again.
    """
    rows = [
        row
        for row in proposal_store.pending_for_shop(db, shop_id, source="backoffice")
        if row.announced_at is None
    ][:limit]
    now = datetime.now(timezone.utc)
    items = []
    for row in rows:
        row.announced_at = now
        items.append({"id": str(row.id), "prompt": row.reply, "action": row.action})
    if rows:
        db.commit()
    return items


def last_heard(db: Session, shop_id: int):
    """The message whose text the owner heard most recently, so a bare "haan" answers that one."""
    rows = [
        row
        for row in proposal_store.pending_for_shop(db, shop_id, source="backoffice")
        if row.announced_at is not None
    ]
    if not rows:
        return None
    return max(rows, key=lambda row: row.announced_at)


def load_into_session(db: Session, shop_id: int, proposal_id: str):
    """Park an inbox item on the live session so the next spoken "haan" answers it."""
    row = proposal_store.get(db, shop_id, proposal_id)
    if row is None or row.source != "backoffice" or row.status != "pending":
        raise InboxItemNotFound("That suggestion is no longer waiting")
    return row


def _approve_supplier_order(db: Session, shop: Shop, row: Proposal) -> dict:
    """Send the order the supplier and the shop already agreed on. One action, one dispatch."""
    supplier = db.get(Supplier, int(row.arguments.get("supplier_id", 0)))
    if supplier is None or supplier.shop_id != shop.id:
        raise InboxItemNotFound("The supplier on this order no longer exists")
    lines = []
    for line in row.arguments.get("lines", []):
        product = db.get(Product, int(line["product_id"]))
        if product is None:
            continue
        lines.append((product, int(line["quantity"]), int(line["unit_cost_paise"])))
    order = supplier_orders.create_draft(
        db, shop, supplier=supplier, lines=lines, note=row.reply[:200], idempotency_key=str(row.id)
    )
    supplier_channel.dispatch_order(db, shop=shop, order=order)
    _audit(
        db,
        shop,
        action="supplier_order_sent",
        summary=f"purchase order {order.id} to {supplier.name}",
        payload={
            "purchase_order_id": order.id,
            "supplier_id": supplier.id,
            "total_paise": order.total_paise,
            "dispatch_status": order.dispatch_status,
        },
    )
    return {
        "purchase_order_id": order.id,
        "supplier": supplier.name,
        "total_paise": order.total_paise,
        "dispatch_status": order.dispatch_status,
    }


def _approve_supplier_message(db: Session, shop: Shop, row: Proposal) -> dict:
    _audit(db, shop, action="supplier_message", summary=row.reply[:200], payload=row.arguments)
    return {"message_id": row.arguments.get("message_id"), "supplier": row.arguments.get("supplier")}


def _approve_supplier_bill(db: Session, shop: Shop, row: Proposal) -> dict:
    """The owner has read the bill; it waits for the goods, and the delivery closes it."""
    from app.models import SupplierInvoice

    invoice = db.get(SupplierInvoice, int(row.arguments.get("invoice_id", 0) or 0))
    if invoice is None or invoice.shop_id != shop.id:
        raise InboxItemNotFound("That bill is gone")
    _audit(
        db,
        shop,
        action="supplier_bill_seen",
        summary=f"bill #{invoice.id} from {row.arguments.get('supplier')}",
        payload={"invoice_id": invoice.id, "total_paise": invoice.total_paise},
    )
    return {"invoice_id": invoice.id, "total_paise": invoice.total_paise, "status": invoice.status}


def _acknowledge(db: Session, shop: Shop, row: Proposal) -> dict:
    _audit(db, shop, action=row.action or "acknowledged", summary=row.reply[:200], payload=row.arguments)
    return {"acknowledged": True}


ACTIONS = {
    "supplier_message": _approve_supplier_message,
    "supplier_bill": _approve_supplier_bill,
    "place_supplier_order": _approve_supplier_order,
    "confirm_supplier_reply": _acknowledge,
}


def _audit(db: Session, shop: Shop, *, action: str, summary: str, payload: dict) -> None:
    db.add(
        AuditLog(
            shop_id=shop.id,
            tool="backoffice",
            status="saved",
            summary=summary,
            transcript="",
            actor="backoffice",
            action=action,
            after_state=payload,
        )
    )
    db.commit()


def answer(db: Session, shop: Shop, proposal_id: str, *, approve: bool, note: str = "") -> dict:
    row = proposal_store.get(db, shop.id, proposal_id)
    if row is None or row.source != "backoffice":
        raise InboxItemNotFound("That suggestion is no longer waiting")
    if row.status != "pending":
        return {"status": row.status, "proposal_id": str(row.id), "result": row.result}
    if row.expires_at <= datetime.now(timezone.utc):
        proposal_store.resolve(db, row, "expired")
        return {"status": "expired", "proposal_id": str(row.id)}

    run = db.get(WorkflowRun, row.workflow_thread_id) if row.workflow_thread_id else None

    if not approve:
        proposal_store.resolve(db, row, "rejected")
        _close_run(db, run, step="rejected_by_owner")
        return {"status": "rejected", "proposal_id": str(row.id)}

    handler = ACTIONS.get(row.action)
    if handler is None:
        raise InboxActionUnknown(row.action)
    result, replayed = run_once(
        db,
        shop_id=shop.id,
        key=str(row.id),
        scope=row.action,
        action=lambda: handler(db, shop, row),
    )
    proposal_store.resolve(db, row, "confirmed", result if isinstance(result, dict) else None)
    _close_run(db, run, step="answered", status="done")
    logger.info("inbox %s approved (%s) replayed=%s", row.id, row.action, replayed)
    return {"status": "confirmed", "proposal_id": str(row.id), "result": result, "replayed": replayed}


def _close_run(db: Session, run: WorkflowRun | None, *, step: str, status: str = "done") -> None:
    if run is None:
        return
    run.step = step
    run.status = status
    run.updated_at = datetime.now(timezone.utc)
    db.commit()
