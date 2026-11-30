"""Layer 3: the back-office workflows.

These are not another copy of the conductor. They are independent, slow, deliberate workers that
wake up when something happened (the outbox) or when the clock says so. They read the books, build a
recommendation in the owner's words, and park it as an inbox proposal. The owner answers — by voice
or from the inbox — and only then does anything happen.

Each run is checkpointed in `workflow_runs`: `step` and `state` are written after every transition,
so a worker that dies mid-flight resumes at the step it stored instead of starting over.

    stock_watch      sale / stock event  -> low stock with a known supplier cost -> order proposal
    khata_reminder   khata event        -> who owes what, oldest first -> reminder proposal
    delivery_check   supplier delivery  -> ordered vs received mismatch -> supplier message proposal
    morning_brief    scheduled          -> yesterday in one breath -> inbox item

A workflow with nothing to say writes no proposal and completes; silence is a valid result.
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import messages
from app.engine import proposals as proposal_store
from app.formatting import format_rupees, spoken_rupees
from app.models import (
    Customer,
    Delivery,
    DeliveryItem,
    Event,
    Product,
    Proposal,
    PurchaseOrder,
    Shop,
    Supplier,
    WorkflowRun,
)
from app.services import analytics, customers, insights, supplier_orders, supplier_replies
from app.services.errors import MeghnaError

logger = logging.getLogger(__name__)

REORDER_FLOOR = 5
REMINDER_COOLDOWN_DAYS = 7


@dataclass
class WorkflowContext:
    db: Session
    shop: Shop
    run: WorkflowRun
    event: Event | None = None
    state: dict = field(default_factory=dict)

    def save(self, *, step: str | None = None, status: str | None = None, **state) -> None:
        if step is not None:
            self.run.step = step
        if status is not None:
            self.run.status = status
        self.state.update(state)
        self.run.state = self.state
        self.run.updated_at = datetime.now(timezone.utc)
        self.db.commit()


def _low_stock(db: Session, shop_id: int, limit: int = 6) -> list[dict]:
    rows = db.execute(
        select(Product)
        .where(Product.shop_id == shop_id, Product.is_active.is_(True))
        .order_by(Product.stock_qty.asc(), Product.name.asc())
    ).scalars()
    wanted = []
    for product in rows:
        floor = product.reorder_level or REORDER_FLOOR
        if product.stock_qty > floor:
            continue
        wanted.append(
            {
                "product_name": product.name,
                "stock_qty": product.stock_qty,
                "unit": product.unit,
                "reorder_level": floor,
                # Top the shelf up to twice the floor: a week's worth, never less than one pack.
                "quantity": max(1, floor * 2 - product.stock_qty),
            }
        )
        if len(wanted) >= limit:
            break
    return wanted


def _order_reply(supplier: Supplier, lines: list[dict], total_paise: int) -> tuple[str, str]:
    first = lines[0]
    rest = f" और {len(lines) - 1} और सामान" if len(lines) > 1 else ""
    reply = (
        f"{first['product_name']} {first['quantity']} {first['unit']} कम पड़ रहा है। "
        f"{supplier.name} को {format_rupees(total_paise, 'hi')} का ऑर्डर भेजूँ?{rest}"
    )
    inbox = (
        f"{supplier.name}: " + ", ".join(f"{line['product_name']} x{line['quantity']}" for line in lines)
        + f" — {format_rupees(total_paise, 'hi')}"
    )
    return reply, inbox


def stock_watch(ctx: WorkflowContext) -> None:
    """A write moved stock. If anything is at or below its floor and we know what it costs, ask the
    owner whether to order it."""
    db, shop = ctx.db, ctx.shop
    ctx.save(step="look")
    low = _low_stock(db, shop.id)
    if not low:
        ctx.save(step="quiet", status="done")
        return

    supplier, lines = supplier_orders.build_lines(db, shop.id, low)
    if supplier is None or not lines:
        # No supplier price on file: an order cannot be priced honestly, so nothing is proposed.
        ctx.save(step="no_supplier_cost", status="done", low=low)
        logger.info("shop %s has low stock but no priced supplier lines", shop.id)
        return

    priced = [
        {
            "product_id": product.id,
            "product_name": product.name,
            "quantity": quantity,
            "unit": product.unit,
            "unit_cost_paise": cost,
        }
        for product, quantity, cost in lines
    ]
    total = sum(line["quantity"] * line["unit_cost_paise"] for line in priced)
    spoken, inbox = _order_reply(supplier, priced, total)
    proposal = proposal_store.create(
        db,
        shop_id=shop.id,
        session_id=None,
        tool="place_order",
        arguments={
            "supplier_id": supplier.id,
            "supplier_name": supplier.name,
            "lines": priced,
            "total_paise": total,
        },
        reply=spoken,
        source="backoffice",
        action="place_supplier_order",
        workflow_thread_id=ctx.run.id,
    )
    ctx.save(step="awaiting_owner", status="waiting", proposal_id=proposal.id, inbox=inbox, total_paise=total)
    logger.info("shop %s: supplier order proposal %s for %s", shop.id, proposal.id, supplier.name)


def khata_reminder(ctx: WorkflowContext) -> None:
    """Someone owes money. Suggest one reminder, oldest debt first, never more than once a week."""
    db, shop = ctx.db, ctx.shop
    ctx.save(step="look")
    debtors = customers.debtors(db, shop.id, limit=5)
    if not debtors:
        ctx.save(step="quiet", status="done")
        return

    recent = _reminded_customer_ids(db, shop.id)
    for customer in debtors:
        owed = customers.outstanding_paise(db, customer)
        if owed <= 0 or customer.id in recent:
            continue
        reply = (
            f"{customer.name} जी का {spoken_rupees(owed, 'hi')} बाकी है। "
            f"उन्हें याद दिला दूँ?"
        )
        proposal = proposal_store.create(
            db,
            shop_id=shop.id,
            session_id=None,
            tool="record_credit_payment",
            arguments={"customer_id": customer.id, "customer_name": customer.name, "outstanding_paise": owed},
            reply=reply,
            source="backoffice",
            action="send_khata_reminder",
            workflow_thread_id=ctx.run.id,
        )
        ctx.save(
            step="awaiting_owner",
            status="waiting",
            proposal_id=proposal.id,
            customer_id=customer.id,
            outstanding_paise=owed,
        )
        return
    ctx.save(step="quiet", status="done", reason="reminded_recently")


def _reminded_customer_ids(db: Session, shop_id: int) -> set[int]:
    rows = db.execute(
        text(
            "select (after_state->>'customer_id')::bigint from audit_log "
            "where shop_id = :shop and action = 'khata_reminder' "
            "and created_at > now() - make_interval(days => :days)"
        ),
        {"shop": shop_id, "days": REMINDER_COOLDOWN_DAYS},
    ).all()
    return {int(row[0]) for row in rows if row[0]}


def delivery_check(ctx: WorkflowContext) -> None:
    """A delivery landed. If it is short, say so while the supplier can still fix it."""
    db, shop = ctx.db, ctx.shop
    delivery_id = (ctx.event.payload or {}).get("delivery_id") if ctx.event else ctx.state.get("delivery_id")
    delivery = db.get(Delivery, int(delivery_id)) if delivery_id else None
    if delivery is None or delivery.shop_id != shop.id:
        ctx.save(step="missing_delivery", status="done")
        return
    ctx.save(step="compare", delivery_id=delivery.id)
    gaps = supplier_orders.discrepancies(db, delivery)
    if not gaps:
        ctx.save(step="quiet", status="done")
        return
    order = db.get(PurchaseOrder, delivery.purchase_order_id)
    supplier = db.get(Supplier, order.supplier_id) if order else None
    detail = ", ".join(f"{gap['product']} {gap['ordered']} में से {gap['received']}" for gap in gaps)
    reply = f"{supplier.name if supplier else 'सप्लायर'} ने कम सामान भेजा: {detail}। शिकायत भेजूँ?"
    proposal = proposal_store.create(
        db,
        shop_id=shop.id,
        session_id=None,
        tool="deliver_order",
        arguments={"delivery_id": delivery.id, "gaps": gaps},
        reply=reply,
        source="backoffice",
        action="message_supplier",
        workflow_thread_id=ctx.run.id,
    )
    ctx.save(step="awaiting_owner", status="waiting", proposal_id=proposal.id, gaps=gaps)


def morning_brief(ctx: WorkflowContext) -> None:
    """The first thing the owner hears: what sold, what is running out, who owes."""
    db, shop = ctx.db, ctx.shop
    ctx.save(step="gather")
    today = analytics.today_summary(db, shop.id)
    low = insights.reorder_report(db, shop.id, limit=3)
    owed = analytics.customer_credit_total(db, shop.id)
    parts = []
    if today.count:
        parts.append(f"आज {today.count} बिक्री, {spoken_rupees(today.total_paise, 'hi')}")
    else:
        parts.append("आज अभी कोई बिक्री नहीं")
    if low:
        parts.append("स्टॉक कम: " + ", ".join(row["product"] for row in low))
    if owed:
        parts.append(f"उधार बाकी {spoken_rupees(owed, 'hi')}")
    reply = "। ".join(parts) + "।"
    proposal = proposal_store.create(
        db,
        shop_id=shop.id,
        session_id=None,
        tool="get_shop_info",
        arguments={"brief": {"sales_count": today.count, "total_paise": today.total_paise}},
        reply=reply,
        source="backoffice",
        action="morning_brief",
        workflow_thread_id=ctx.run.id,
    )
    ctx.save(step="delivered", status="waiting", proposal_id=proposal.id)


def supplier_reply_check(ctx: WorkflowContext) -> None:
    """A supplier answered a sent order: confirm it when nothing changed, otherwise ask the owner."""
    db, shop = ctx.db, ctx.shop
    payload = dict(ctx.event.payload or {}) if ctx.event else {}
    order = db.get(PurchaseOrder, int(payload.get("po_id", 0) or 0))
    if order is None or order.shop_id != shop.id:
        ctx.save(step="missing_order", status="done")
        return
    supplier = db.get(Supplier, order.supplier_id)
    supplier_name = supplier.name if supplier is not None else ""
    ctx.save(step="compare", kind=payload.get("kind"))
    differences = supplier_replies.changed(payload)
    if not differences:
        order.status = "confirmed"
        db.commit()
        ctx.save(step="confirmed", status="done", supplier=supplier_name)
        logger.info("shop %s: %s confirmed order %s as asked", shop.id, supplier_name, order.id)
        return

    first = differences[0]
    if first["received_qty"] != first["ordered_qty"]:
        spoken = messages.supplier_reply_short(
            supplier=supplier_name,
            product=first["product_name"],
            ordered=first["ordered_qty"],
            received=first["received_qty"],
            language="hi",
        )
    elif first["unit_cost_paise"] != first["original_cost_paise"]:
        spoken = messages.supplier_price_changed(
            supplier=supplier_name,
            product=first["product_name"],
            old_paise=first["original_cost_paise"],
            new_paise=first["unit_cost_paise"],
            language="hi",
        )
    else:
        spoken = messages.supplier_reply_other(supplier=supplier_name, product=first["product_name"], language="hi")

    proposal = proposal_store.create(
        db,
        shop_id=shop.id,
        session_id=None,
        tool="send_order",
        arguments={
            "po_id": order.id,
            "supplier_name": supplier_name,
            "lines": payload.get("lines", []),
            "kind": payload.get("kind"),
        },
        reply=spoken,
        source="backoffice",
        action="confirm_supplier_reply",
        workflow_thread_id=ctx.run.id,
    )
    ctx.save(step="awaiting_owner", status="waiting", proposal_id=proposal.id, po_id=order.id)
    logger.info("shop %s: supplier reply for order %s needs the owner", shop.id, order.id)


WORKFLOWS = {
    "stock_watch": stock_watch,
    "khata_reminder": khata_reminder,
    "delivery_check": delivery_check,
    "morning_brief": morning_brief,
    "supplier_reply_check": supplier_reply_check,
}
