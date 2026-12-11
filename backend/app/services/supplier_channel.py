"""The supplier channel: who is on the other end, what they sent, and what leaves the shop.

The webhook knows two strings and nothing else: the business number Meta delivered to, and the
sender's number. This module turns those into a shop and a supplier, writes the message once, and
builds the text a purchase order leaves as. It never decides whether an order may be sent — that is
the agent's confirmed `send_order` — and it never posts money.

A supplier we do not know is not a supplier. The sender is dropped with a log line, because a
message from an unknown number can only be a wrong number or a stranger, and answering either one
puts the shop's prices in front of somebody it does not sell to.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PurchaseOrder, Shop, Supplier, SupplierInvoice, SupplierMessage, SupplierProduct
from app.providers.whatsapp import InboundMessage, WhatsAppClient, normalize_phone
from app.services.errors import ProviderError, SupplierNotFound
from app.spoken import name_key

logger = logging.getLogger(__name__)


def find_supplier(db: Session, shop_id: int, phone: str | None) -> Supplier | None:
    clean = normalize_phone(phone)
    if not clean:
        return None
    return (
        db.execute(
            select(Supplier).where(Supplier.shop_id == shop_id, Supplier.whatsapp_phone == clean)
        )
        .scalars()
        .first()
    )


def match_supplier(db: Session, shop_id: int, name: str) -> Supplier:
    """The supplier the owner named, by any part of the name. Ambiguity is an error, not a coin toss."""
    clean = (name or "").strip().lower()
    rows = list(
        db.execute(select(Supplier).where(Supplier.shop_id == shop_id).order_by(Supplier.name)).scalars()
    )
    exact = [row for row in rows if row.name.strip().lower() == clean]
    if len(exact) == 1:
        return exact[0]
    near = [row for row in rows if clean and (clean in row.name.lower() or row.name.lower() in clean)]
    if len(near) == 1:
        return near[0]
    if len(near) > 1:
        raise SupplierNotFound(
            f"'{name}' matches more than one supplier: {', '.join(row.name for row in near)}", name=name
        )
    # "Sharma ji" for "Sharma Distributors": the owner adds a word of address the stored name does
    # not carry, and drops the rest. A word they share is enough to name that supplier — but only
    # when it names one of them, so two suppliers called Sharma are a question, not a guess.
    spoken = [part for part in clean.split() if len(part) >= 3]
    shared = [row for row in rows if any(part in row.name.lower() for part in spoken)]
    if len(shared) == 1:
        return shared[0]
    if len(shared) > 1:
        raise SupplierNotFound(
            f"'{name}' matches more than one supplier: {', '.join(row.name for row in shared)}", name=name
        )
    # The same name in the other script: "शर्मा जी" is "shrm j" and "Sharma Distributors" is
    # "shrm dstrbtrs", so the letters that survive both spellings still name her. Only when that
    # names one supplier — the read-back then says her name, and the answer is where it is corrected.
    keys = [name_key(part) for part in clean.split()]
    same = [row for row in rows if any(key and key in name_key(row.name).split() for key in keys)]
    if len(same) == 1:
        return same[0]
    if len(same) > 1:
        raise SupplierNotFound(
            f"'{name}' matches more than one supplier: {', '.join(row.name for row in same)}", name=name
        )
    raise SupplierNotFound(f"'{name}' is not a supplier", name=name)


def resolve_inbound(db: Session, phone_number_id: str, from_phone: str) -> tuple[Shop, Supplier] | None:
    """Which shop, and which of its suppliers, a webhook message is from.

    One business number per shop is the normal case. While a deployment still has one number for
    every shop, the supplier's own number decides: it belongs to exactly one shop, or the message is
    ambiguous and dropped rather than filed against the wrong shop's books.
    """
    phone = normalize_phone(from_phone)
    if not phone:
        return None
    bound = (
        list(db.execute(select(Shop).where(Shop.whatsapp_phone_number_id == phone_number_id)).scalars())
        if phone_number_id
        else []
    )
    for shop in bound:
        supplier = find_supplier(db, shop.id, phone)
        if supplier is not None:
            return shop, supplier
    if bound:
        logger.info("whatsapp from ...%s is not a supplier of the bound shop(s)", phone[-4:])
        return None

    owners = list(db.execute(select(Supplier).where(Supplier.whatsapp_phone == phone)).scalars())
    shop_ids = {row.shop_id for row in owners}
    if len(shop_ids) != 1:
        logger.info("whatsapp from ...%s matches %s shops; dropped", phone[-4:], len(shop_ids))
        return None
    supplier = owners[0]
    shop = db.get(Shop, supplier.shop_id)
    if shop is None:
        return None
    if phone_number_id and not shop.whatsapp_phone_number_id:
        shop.whatsapp_phone_number_id = phone_number_id
        db.commit()
        logger.info("bound whatsapp number id %s to shop %s", phone_number_id, shop.id)
    return shop, supplier


def record_inbound(
    db: Session, *, shop: Shop, supplier: Supplier, message: InboundMessage
) -> tuple[SupplierMessage, bool]:
    """Store one inbound message. Returns (row, created); a retried webhook returns `created=False`."""
    if message.wa_message_id:
        existing = (
            db.execute(
                select(SupplierMessage).where(
                    SupplierMessage.shop_id == shop.id,
                    SupplierMessage.wa_message_id == message.wa_message_id,
                )
            )
            .scalars()
            .first()
        )
        if existing is not None:
            return existing, False
    row = SupplierMessage(
        shop_id=shop.id,
        supplier_id=supplier.id,
        direction="in",
        kind=message.kind,
        wa_message_id=message.wa_message_id or None,
        from_phone=normalize_phone(message.from_phone),
        body=message.body or "",
        media_id=message.media_id,
        media_mime=message.media_mime,
        status="received",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row, True


def record_outbound(
    db: Session,
    *,
    shop: Shop,
    supplier: Supplier,
    body: str,
    wa_message_id: str = "",
    kind: str = "text",
    status: str = "sent",
    error: str = "",
) -> SupplierMessage:
    row = SupplierMessage(
        shop_id=shop.id,
        supplier_id=supplier.id,
        direction="out",
        kind=kind,
        wa_message_id=wa_message_id or None,
        to_phone=supplier.whatsapp_phone,
        body=body,
        status=status,
        error=error or None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def mark_status(db: Session, wa_message_id: str, status: str, error: str = "") -> bool:
    row = (
        db.execute(select(SupplierMessage).where(SupplierMessage.wa_message_id == wa_message_id))
        .scalars()
        .first()
    )
    if row is None:
        return False
    if status in {"sent", "failed", "ignored"}:
        row.status = status
    if error:
        row.error = error[:500]
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    return True


def order_lines(db: Session, order: PurchaseOrder) -> list[dict]:
    """The order's lines as the supplier will read them: product name (or the typed name), quantity, unit."""
    from app.models import Product, PurchaseOrderItem

    rows = db.execute(
        select(PurchaseOrderItem, Product)
        .outerjoin(Product, Product.id == PurchaseOrderItem.product_id)
        .where(PurchaseOrderItem.purchase_order_id == order.id)
        .order_by(PurchaseOrderItem.id)
    ).all()
    return [
        {
            "name": item.name or (product.name if product is not None else ""),
            "qty": item.ordered_qty,
            "unit": item.unit or (product.unit if product is not None else "") or "",
        }
        for item, product in rows
    ]


def order_message(*, shop: Shop, supplier: Supplier, order: PurchaseOrder, lines: list[dict]) -> str:
    """The text a purchase order leaves as. Deterministic on purpose: the supplier reads a list."""
    body_lines = [
        f"{index}. {line['name']} — {line['qty']}{(' ' + line['unit']) if line['unit'] else ''}"
        for index, line in enumerate(lines, start=1)
    ]
    rate = (
        f"Anumanit bill ₹{order.total_paise / 100:,.0f}"
        if order.total_paise
        else "Rate bill ke saath bata dijiye"
    )
    return (
        f"Namaste {supplier.name},\n"
        f"{shop.name} se order:\n"
        + "\n".join(body_lines)
        + f"\n\n{rate}. Maal kal tak bhej dijiye.\nDhanyavaad."
    )


def dispatch_order(
    db: Session, *, shop: Shop, order: PurchaseOrder, client: WhatsAppClient | None = None
) -> PurchaseOrder:
    """Send one confirmed order. Never raises: the order's `dispatch_status` carries the outcome.

    The channel is email unless the deployment asks for WhatsApp (`SUPPLIER_CHANNEL=whatsapp`), so
    the WhatsApp path below stays wired for a later move but never runs by default. Email outcomes
    are `sent`, `logged` (no SMTP host yet — the message is in the log) and `failed`.
    """
    supplier = db.get(Supplier, order.supplier_id) if order.supplier_id else None
    if supplier is None:
        order.dispatch_status = "failed"
        db.commit()
        return order

    from app.config import get_settings

    settings = get_settings()
    if settings.supplier_channel != "whatsapp":
        from app.services import mailer

        outcome = mailer.send_order_email(
            shop=shop, supplier=supplier, order=order, lines=order_lines(db, order), settings=settings
        )
        order.dispatch_status = outcome
        if outcome == mailer.SENT:
            order.sent_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(order)
        return order

    if not supplier.whatsapp_phone:
        order.dispatch_status = "skipped"
        db.commit()
        return order
    body = order_message(shop=shop, supplier=supplier, order=order, lines=order_lines(db, order))
    if client is None:
        from app.config import get_settings

        settings = get_settings()
        client = WhatsAppClient(
            token=settings.whatsapp_token,
            phone_number_id=settings.whatsapp_phone_number_id,
            api_version=settings.whatsapp_api_version,
            app_secret=settings.whatsapp_app_secret,
            timeout=settings.whatsapp_timeout_seconds,
        )
    if not client.configured:
        record_outbound(
            db, shop=shop, supplier=supplier, body=body, status="ignored", error="whatsapp not configured"
        )
        order.dispatch_status = "skipped"
        db.commit()
        logger.info("order %s left unsent: whatsapp is not configured", order.id)
        return order
    try:
        wa_message_id = client.send_text(to=supplier.whatsapp_phone, body=body)
    except ProviderError as exc:
        record_outbound(db, shop=shop, supplier=supplier, body=body, status="failed", error=exc.message)
        order.dispatch_status = "failed"
        db.commit()
        logger.warning("order %s failed to send: %s", order.id, exc.message)
        return order
    message = record_outbound(db, shop=shop, supplier=supplier, body=body, wa_message_id=wa_message_id)
    order.whatsapp_message_id = wa_message_id or message.wa_message_id
    order.dispatch_status = "sent"
    db.commit()
    db.refresh(order)
    return order


def open_invoices(db: Session, shop_id: int, supplier_id: int | None = None) -> list[SupplierInvoice]:
    query = select(SupplierInvoice).where(
        SupplierInvoice.shop_id == shop_id, SupplierInvoice.status == "awaiting_delivery"
    )
    if supplier_id is not None:
        query = query.where(SupplierInvoice.supplier_id == supplier_id)
    return list(db.execute(query.order_by(SupplierInvoice.created_at.asc())).scalars())


def latest_invoice(db: Session, shop_id: int, supplier_id: int) -> SupplierInvoice | None:
    return (
        db.execute(
            select(SupplierInvoice)
            .where(
                SupplierInvoice.shop_id == shop_id,
                SupplierInvoice.supplier_id == supplier_id,
                SupplierInvoice.status == "awaiting_delivery",
            )
            .order_by(SupplierInvoice.created_at.desc())
        )
        .scalars()
        .first()
    )


def usual_price(db: Session, supplier_id: int, product_id: int) -> int:
    """What this supplier last charged, when today's bill carried no rate for the line."""
    row = (
        db.execute(
            select(SupplierProduct).where(
                SupplierProduct.supplier_id == supplier_id, SupplierProduct.product_id == product_id
            )
        )
        .scalars()
        .first()
    )
    return int(row.usual_price_paise or 0) if row else 0
