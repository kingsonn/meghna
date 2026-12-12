"""The back office, supplier channel only.

Two things happen here and nothing else:
  * a message the supplier sent is read — text as written, a voice note transcribed, a bill photo
    parsed into lines — translated into the owner's language and parked as one inbox row;
  * a confirmed purchase order that failed to leave is retried until it does, then left alone.

The owner's answer to an inbox row is handled by `app.backoffice.inbox`. There is no schedule, no
morning brief and no reminder loop: the work exists only because a supplier wrote or the shop sent
something.
"""

import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import messages
from app.config import get_settings
from app.engine import proposals as proposal_store
from app.models import Proposal, PurchaseOrder, Shop, Supplier, SupplierInvoice, SupplierMessage
from app.providers import translate as translate_provider
from app.providers.registry import build_speech
from app.providers.whatsapp import WhatsAppClient, normalize_phone
from app.services import supplier_bills, supplier_channel, vision
from app.services.errors import MeghnaError, ProviderError

logger = logging.getLogger(__name__)

BILL_TTL = timedelta(days=30)
MESSAGE_TTL = timedelta(days=2)

DEVANAGARI = set(range(0x0900, 0x0980))


def _has_devanagari(text: str) -> bool:
    return any(ord(char) in DEVANAGARI for char in text or "")


def _translate_for_owner(text: str, language: str) -> str:
    """The message in the owner's language, or the original when translation cannot help."""
    if not text.strip():
        return ""
    if language in ("hi", "mr") and _has_devanagari(text):
        return text
    translated = translate_provider.translate(text, target=language)
    return translated or text


def _client() -> WhatsAppClient:
    settings = get_settings()
    return WhatsAppClient(
        token=settings.whatsapp_token,
        phone_number_id=settings.whatsapp_phone_number_id,
        api_version=settings.whatsapp_api_version,
        app_secret=settings.whatsapp_app_secret,
        timeout=settings.whatsapp_timeout_seconds,
    )


def _park_message(
    db: Session,
    *,
    shop: Shop,
    supplier: Supplier,
    message: SupplierMessage,
    body: str,
    action: str = "supplier_message",
    arguments: dict | None = None,
    ttl: timedelta = MESSAGE_TTL,
) -> Proposal:
    return proposal_store.create(
        db,
        shop_id=shop.id,
        session_id=None,
        tool="supplier_message",
        arguments=arguments or {"message_id": message.id, "supplier": supplier.name},
        reply=body,
        source="backoffice",
        action=action,
        ttl=ttl,
        supplier_id=supplier.id,
        source_ref=f"supplier_message:{message.id}",
    )


def process_supplier_message(db: Session, shop: Shop, payload: dict) -> str:
    """Read one stored inbound message and park what it means. Idempotent on the message status."""
    message_id = int(payload.get("message_id") or 0)
    message = db.get(SupplierMessage, message_id)
    if message is None or message.shop_id != shop.id or message.direction != "in":
        return "ignored"
    if message.status not in ("received", "needs_review"):
        return "ignored"
    supplier = db.get(Supplier, message.supplier_id) if message.supplier_id else None
    if supplier is None:
        return "ignored"
    message.status = "processing"
    db.commit()

    language = shop.preferred_language or "hi"
    try:
        if message.kind == "audio" and message.media_id:
            return _read_voice_note(db, shop, supplier, message, language)
        if message.kind in ("image", "document") and message.media_id:
            return _read_bill(db, shop, supplier, message, language)
        return _read_text(db, shop, supplier, message, language)
    except (ProviderError, MeghnaError) as exc:
        db.rollback()
        message = db.get(SupplierMessage, message_id)
        message.status = "needs_review"
        message.error = str(exc)[:500]
        db.commit()
        parked = _park_message(
            db,
            shop=shop,
            supplier=supplier,
            message=message,
            body=messages.supplier_unread(supplier=supplier.name, language=language),
            arguments={"message_id": message.id, "supplier": supplier.name, "needs_review": True},
        )
        message.proposal_id = parked.id
        db.commit()
        logger.warning("supplier message %s could not be read: %s", message.id, exc)
        return "needs_review"


def _read_text(db: Session, shop: Shop, supplier: Supplier, message: SupplierMessage, language: str) -> str:
    original = (message.body or "").strip()
    if not original:
        message.status = "ignored"
        db.commit()
        return "ignored"
    translated = _translate_for_owner(original, language)
    message.translated = translated
    message.language = language
    body = f"{supplier.name}: {translated}"
    if translated != original:
        body = f"{supplier.name}: {translated}"
    parked = _park_message(db, shop=shop, supplier=supplier, message=message, body=body)
    message.status = "parsed"
    message.proposal_id = parked.id
    message.error = None
    db.commit()
    return "parsed"


def _read_voice_note(
    db: Session, shop: Shop, supplier: Supplier, message: SupplierMessage, language: str
) -> str:
    settings = get_settings()
    audio, mime = _client().fetch_media(message.media_id, max_bytes=settings.whatsapp_media_max_bytes)
    filename = "voice.ogg" if "ogg" in (mime or "") else "voice.m4a"
    transcript = build_speech(settings).transcribe(audio=audio, filename=filename, language=language)
    original = (transcript.text or "").strip()
    if not original:
        raise ProviderError("the voice note had nothing readable in it")
    translated = _translate_for_owner(original, language)
    message.body = original
    message.translated = translated
    message.language = language
    parked = _park_message(
        db,
        shop=shop,
        supplier=supplier,
        message=message,
        body=f"{supplier.name} ka voice note: {translated}",
        arguments={"message_id": message.id, "supplier": supplier.name, "kind": "audio"},
    )
    message.status = "parsed"
    message.proposal_id = parked.id
    db.commit()
    return "parsed"


def _read_bill(db: Session, shop: Shop, supplier: Supplier, message: SupplierMessage, language: str) -> str:
    settings = get_settings()
    image, mime = _client().fetch_media(message.media_id, max_bytes=settings.whatsapp_media_max_bytes)
    if not (mime or "").startswith("image/"):
        raise ProviderError("that file is not a photo of a bill")
    scan = vision.scan(db, purpose="supplier_bill", image=image, mime_type=mime, shop_id=shop.id)
    if not scan.items:
        raise ProviderError("no bill lines were readable")
    invoice = supplier_bills.store_invoice(
        db, shop=shop, supplier=supplier, scan=scan, message_id=message.id, raw_text=message.body or ""
    )
    lines = supplier_bills.match_items(db, shop.id, list(invoice.items or []))
    invoice.items = lines
    db.commit()
    named = sum(1 for line in lines if line.get("product_id"))
    total = invoice.total_paise / 100
    body = (
        f"{supplier.name} ka bill aaya: {len(lines)} item, ₹{total:,.0f}. "
        f"{named} item shelf se mile. Maal aane par milaaunga."
    )
    parked = _park_message(
        db,
        shop=shop,
        supplier=supplier,
        message=message,
        body=body,
        action="supplier_bill",
        arguments={
            "message_id": message.id,
            "invoice_id": invoice.id,
            "supplier": supplier.name,
            "total_paise": invoice.total_paise,
            "lines": len(lines),
        },
        ttl=BILL_TTL,
    )
    message.status = "parsed"
    message.invoice_id = invoice.id
    message.proposal_id = parked.id
    message.translated = body
    message.language = language
    db.commit()
    return "parsed"


def retry_dispatch(db: Session, shop: Shop, payload: dict) -> str:
    """Send one confirmed order that did not leave. Stops retrying once the provider accepts it."""
    order_id = int(payload.get("purchase_order_id") or 0)
    order = db.get(PurchaseOrder, order_id)
    if order is None or order.shop_id != shop.id:
        return "ignored"
    if order.dispatch_status not in ("pending", "failed"):
        return "ignored"
    supplier = db.get(Supplier, order.supplier_id) if order.supplier_id else None
    if supplier is None or not supplier.whatsapp_phone:
        order.dispatch_status = "skipped"
        db.commit()
        return "skipped"
    supplier_channel.dispatch_order(db, shop=shop, order=order, client=_client())
    return order.dispatch_status


WORKFLOWS = {
    "supplier_message": process_supplier_message,
    "supplier_dispatch": retry_dispatch,
}
