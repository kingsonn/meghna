"""HTTP surface. The browser only ever sees this API — never the database or a provider key."""

import json
import logging
import time
from contextvars import ContextVar
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, WebSocket
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import dbcheck, messages
from app.api import auth
from app.backoffice import inbox as backoffice
from app.backoffice import worker
from app.config import Settings, get_settings
from app.db import get_db, retry_once, SessionLocal
from app.engine.idempotency import emit
from app.models import PurchaseOrder, Shop, Supplier
from app.orchestrator.orchestrator import Orchestrator, pin_language
from app.orchestrator.session_manager import PendingIntent, SessionNotFound, SessionStore
from app.providers.registry import Providers
from app.providers.whatsapp import WhatsAppClient, parse_webhook
from app.schemas import (
    AuditEntryOut,
    DashboardResponse,
    InboxAnswer,
    InboxItem,
    InboxResult,
    LedgerResponse,
    MetaResponse,
    OrderItemOut,
    OrderOut,
    RoutingResponse,
    SessionResponse,
    ShopContext,
    SpeechRequest,
    TurnResponse,
    WorkerTick,
    language_of,
)
from app.routing import router as routing_router
from app.services import (
    analytics,
    audit,
    devices,
    inventory,
    lifecycle,
    orders as order_service,
    owners,
    reply_templates,
    shops,
    supplier_channel,
)
from app.services.errors import MeghnaError, ProviderError, ShopNotFound
from app.voice.serializer import Connections

logger = logging.getLogger(__name__)

router = APIRouter()

# Words that mean the turn is about something the camera has to look at. Every other turn skips the
# vision model entirely, which is where a second of the round trip used to go.
SIGHT_WORDS = (
    "bill", "invoice", "receipt", "photo", "picture", "camera", "parcel", "packet", "carton", "label",
    "what is this", "what's this", "this one", "look", "show", "see", "scan",
    "बिल", "बील", "तस्वीर", "फोटो", "देखो", "दिखाओ", "देख", "ये क्या", "यह क्या", "स्कैन",
    "बिल", "बील", "पावती", "फोटो", "पहा", "दाखव", "हे काय", "काय आहे", "स्कॅन",
)


# Process-wide singletons, created in app.main's lifespan.
orchestrator: Orchestrator | None = None
sessions: SessionStore | None = None
providers: Providers | None = None

# The browser's id for this request, set by the middleware in app.main and read by current_shop.
DEVICE_ID: ContextVar[str | None] = ContextVar("device_id", default=None)
# The session cookie's token, set by the same middleware. It proves which owner is asking; the
# device id alone only says which phone it is.
SESSION_TOKEN: ContextVar[str | None] = ContextVar("session_token", default=None)
# Open voice sockets per shop. A phone that reconnects twice must not run two pipelines.
VOICE_CONNECTIONS = Connections()


def _store() -> SessionStore:
    if sessions is None:
        raise HTTPException(status_code=503, detail="Session store is not ready")
    return sessions


def _engine_orchestrator() -> Orchestrator:
    if orchestrator is None:
        raise HTTPException(status_code=503, detail="Orchestrator is not ready")
    return orchestrator


def current_shop(db: Session, settings: Settings) -> Shop:
    """The only place a request is bound to a shop. shop_id never comes from the client.

    In order: the owner's session cookie (checked against `auth_sessions`), then a phone bound to a
    shop by a login, then the configured demo shop for a request that carries neither (curl, tests,
    the seeded demo). An unregistered phone is refused rather than given an empty shop.
    """
    shop_id = auth.session_shop_id(db, SESSION_TOKEN.get())
    if shop_id is not None:
        shop = db.get(Shop, shop_id)
        if shop is not None:
            return shop
    device_id = DEVICE_ID.get()
    if device_id:
        try:
            return devices.resolve(db, device_id)
        except ShopNotFound as exc:
            raise HTTPException(
                status_code=401,
                detail={"ok": False, "error": {"code": "auth_required", "message": exc.message}},
            ) from exc
    try:
        return shops.get_by_slug(db, settings.demo_shop_slug)
    except ShopNotFound as exc:
        logger.error("demo shop missing: %s", exc.message)
        raise HTTPException(status_code=503, detail="Shop is not set up. Run: python -m app.seed") from exc


@router.get("/health")
def health(db: Annotated[Session, Depends(get_db)]) -> Response:
    try:
        retry_once(db, lambda: db.execute(text("select 1")))
    except SQLAlchemyError as exc:
        where = dbcheck.target(get_settings().database_url)
        logger.error("health: database %s unreachable: %s", where, dbcheck.first_line(exc))
        return JSONResponse(
            status_code=503,
            content={
                "status": "unreachable",
                "database": where,
                "error": dbcheck.first_line(exc),
                "hint": dbcheck.hint(exc),
            },
        )
    return JSONResponse(
        status_code=200,
        content={"status": "ok", "database": dbcheck.target(get_settings().database_url)},
    )


@router.get("/meta", response_model=MetaResponse)
def meta(db: Annotated[Session, Depends(get_db)]) -> MetaResponse:
    settings = get_settings()
    shop = current_shop(db, settings)
    active = providers
    return MetaResponse(
        mode=active.mode if active else "mock",
        reasoning_provider=active.reasoning.name if active else "mock",
        speech_provider=active.speech.name if active else "mock",
        inference_provider=active.inference.name if active else "mock",
        languages=["hi", "mr", "en"],
        shop=ShopContext.model_validate(shop),
        shop_info={
            **shops.info(db, shop),
            # The same three states the voice side reads, so the screen and the shop agree.
            "lifecycle": lifecycle.state(db, shop).value,
        },
        voice_pipeline=(
            "pipecat" if settings.voice_pipeline == "pipecat" and settings.sarvam_api_key else "browser"
        ),
        voice_latency_target_ms=settings.voice_latency_target_ms,
    )


class ClientLogEvent(BaseModel):
    event: str
    detail: dict | None = None
    at: str | None = None


class ClientLogRequest(BaseModel):
    events: list[ClientLogEvent]


@router.post("/client-log", status_code=204)
def client_log(body: ClientLogRequest) -> Response:
    """What the page did, written into this API's own log.

    A phone is where the app breaks and the one place no console can be opened, so the browser posts
    its `[voice]` lines here and they land beside the server's own. Best effort by design: the page
    never waits on it, and the cap is what keeps a looping bug from flooding the log it explains.
    """
    for item in body.events[:40]:
        detail = json.dumps(item.detail or {}, ensure_ascii=False)
        logger.info("client %s %s", item.event[:120], detail[:400])
    return Response(status_code=204)


@router.post("/tts")
def speak(body: SpeechRequest, db: Annotated[Session, Depends(get_db)]) -> Response:
    """Sarvam audio for one reply, so the browser plays the same female voice the socket uses.

    Hot lines come from their stored PCM; anything else is synthesized once. A provider failure is
    a 503 and the client simply leaves the text on screen.
    """
    settings = get_settings()
    cached = reply_templates.audio_for_text(db, body.text, body.language)
    if cached is not None:
        return Response(content=reply_templates.wav_from_pcm(*cached), media_type="audio/wav")
    try:
        pcm, rate = reply_templates.synthesize(body.text, body.language, settings)
    except Exception as exc:  # noqa: BLE001 - any provider fault means "no audio this time"
        logger.warning("tts unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="speech unavailable") from exc
    return Response(content=reply_templates.wav_from_pcm(pcm, rate), media_type="audio/wav")


@router.post("/sessions", response_model=SessionResponse, status_code=201)
def create_session(
    db: Annotated[Session, Depends(get_db)],
    language: str | None = Query(default=None),
) -> SessionResponse:
    settings = get_settings()
    shop = current_shop(db, settings)
    primary = owners.primary_language(db, shop)
    state = _store().create(
        db,
        shop_id=shop.id,
        language=primary
        or language_of(language, fallback=language_of(getattr(shop, "preferred_language", None))),
    )
    return SessionResponse(session_id=state.id, shop=ShopContext.model_validate(shop), language=state.language)


@router.get("/sessions/{session_id}", response_model=SessionResponse)
def read_session(
    session_id: str,
    db: Annotated[Session, Depends(get_db)],
) -> SessionResponse:
    """Resume a conversation after a reload: the browser keeps the id, the server keeps the state."""
    shop = current_shop(db, get_settings())
    try:
        state = _store().get(db, session_id)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="Session not found") from exc
    return SessionResponse(session_id=state.id, shop=ShopContext.model_validate(shop), language=state.language)


@router.post("/sessions/{session_id}/turn", response_model=TurnResponse)
async def turn(
    session_id: str,
    db: Annotated[Session, Depends(get_db)],
    text: Annotated[str | None, Form()] = None,
    language: Annotated[str | None, Form()] = None,
    audio: Annotated[UploadFile | None, File()] = None,
) -> TurnResponse:
    """One spoken turn. Voice or typed text; the camera has its own endpoint (`/camera`)."""
    started = time.monotonic()
    timings: dict[str, int] = {}
    settings = get_settings()
    shop = current_shop(db, settings)
    try:
        state = _store().get(db, session_id)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc

    if pin_language(db, shop, state) is None and language:
        # A shop nobody has claimed (the demo shelf) still takes the screen's word for its language;
        # an owned shop was pinned above, before the microphone is listened to — a Hindi phone must
        # not transcribe an English shop.
        asked = language_of(language, state.language)
        if asked != state.language:
            state.speak_language(asked)

    transcript = (text or "").strip()
    if audio is not None:
        payload = await audio.read()
        if payload:
            active = providers
            if active is None:
                raise HTTPException(status_code=503, detail="Providers are not ready")
            heard_at = time.monotonic()
            try:
                heard = active.speech.transcribe(
                    audio=payload, filename=audio.filename or "turn.webm", language=state.language
                )
                if not transcript and heard.text:
                    transcript = heard.text
                    # Answer in the language actually spoken, not the one the screen was left in.
                    # One odd word is not enough to flip the reply (app/language.next_language).
                    state.hear(transcript, reported=heard.language)
            except ProviderError as exc:
                logger.warning("speech provider failed: %s", exc.message)
                _store().save(db, state)
                return TurnResponse(
                    session_id=state.id,
                    status="error",
                    reply=messages.provider_failed(state.language),
                    transcript="",
                    language=state.language,
                    error_code=exc.code,
                    next="followup",
                )
            timings["speech"] = int((time.monotonic() - heard_at) * 1000)

    if not transcript:
        _store().save(db, state)
        raise HTTPException(status_code=400, detail=messages.empty_transcript(state.language))

    response = _engine_orchestrator().handle_turn(db=db, shop=shop, session=state, transcript=transcript)
    _store().save(db, state)
    timings["total"] = int((time.monotonic() - started) * 1000)
    response.timings = timings
    logger.info(
        "turn session=%s status=%s tool=%s next=%s lang=%s speech_ms=%s total_ms=%s text=%r",
        state.id,
        response.status,
        response.tool,
        response.next,
        state.language,
        timings.get("speech"),
        timings["total"],
        transcript,
    )
    return response


@router.post("/sessions/{session_id}/camera", response_model=TurnResponse)
async def camera_frame(
    session_id: str,
    db: Annotated[Session, Depends(get_db)],
    image: Annotated[UploadFile, File()],
    purpose: Annotated[str, Form()] = "catalog",
    language: Annotated[str | None, Form()] = None,
) -> TurnResponse:
    """A frame for a reply that asked for one (`camera: "catalog"` or `"cash"`).

    Read only: the scan is turned into a parked proposal and spoken back. Nothing reaches the
    database until the owner says yes, exactly like a sale.
    """
    started = time.monotonic()
    settings = get_settings()
    shop = current_shop(db, settings)
    try:
        state = _store().get(db, session_id)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    if pin_language(db, shop, state) is None and language:
        asked = language_of(language, state.language)
        if asked != state.language:
            state.speak_language(asked)
    if purpose not in ("catalog", "shelf", "cash", "supplier_card", "supplier_bill"):
        raise HTTPException(status_code=400, detail="Unknown camera purpose")

    payload = await image.read()
    if not payload:
        raise HTTPException(status_code=400, detail="The camera frame was empty")
    if len(payload) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Camera photos are limited to 8 MB")

    response = _engine_orchestrator().handle_camera(
        db=db,
        shop=shop,
        session=state,
        purpose=purpose,
        image=payload,
        mime_type=image.content_type or "image/jpeg",
    )
    _store().save(db, state)
    response.timings = {"vision": int((time.monotonic() - started) * 1000)}
    logger.info(
        "camera session=%s purpose=%s status=%s tool=%s vision_ms=%s",
        state.id,
        purpose,
        response.status,
        response.tool,
        response.timings["vision"],
    )
    return response


@router.get("/dashboard", response_model=DashboardResponse)
def dashboard(
    db: Annotated[Session, Depends(get_db)],
    range: Literal["day", "week"] = Query(default="day"),
) -> DashboardResponse:
    """Read-only shop overview. Day is the current UTC day; week is today plus the six before."""
    settings = get_settings()
    shop = current_shop(db, settings)
    return analytics.dashboard(db, shop.id, days=7 if range == "week" else 1)


@router.get("/ledger", response_model=LedgerResponse)
def ledger(
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=8, ge=1, le=50),
) -> LedgerResponse:
    settings = get_settings()
    shop = current_shop(db, settings)
    return LedgerResponse(
        shop=ShopContext.model_validate(shop),
        today=analytics.today_summary(db, shop.id),
        recent=analytics.recent_sales(db, shop.id, limit=limit),
    )


@router.get("/products")
def products(db: Annotated[Session, Depends(get_db)]) -> list[dict]:
    """Read-only product list: what the voice assistant can understand today."""
    settings = get_settings()
    shop = current_shop(db, settings)
    return [product.model_dump() for product in inventory.list_products(db, shop.id)]


@router.get("/orders", response_model=list[OrderOut])
def orders(db: Annotated[Session, Depends(get_db)]) -> list[OrderOut]:
    """Read-only open orders, newest first, with their price snapshot."""
    shop = current_shop(db, get_settings())
    return [
        OrderOut(
            id=order.id,
            customer_name=order.customer_name,
            status=order.status,
            total_paise=order.total_paise,
            created_at=order.created_at,
            items=[
                OrderItemOut(
                    product_name=item.product.name,
                    quantity=item.quantity,
                    unit=item.product.unit,
                    line_total_paise=item.line_total_paise,
                )
                for item in order.items
            ],
        )
        for order in order_service.open_orders(db, shop.id, limit=20)
    ]


@router.get("/audit", response_model=list[AuditEntryOut])
def audit_trail(
    db: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=10, ge=1, le=50),
) -> list[AuditEntryOut]:
    """Every write the voice made, newest first. Read-only."""
    shop = current_shop(db, get_settings())
    return [AuditEntryOut.model_validate(row) for row in audit.recent(db, shop.id, limit=limit)]


@router.get("/routing", response_model=RoutingResponse)
def routing(db: Annotated[Session, Depends(get_db)]) -> RoutingResponse:
    """Free-tier model budgets, the routing plan and the last calls, for the Models panel."""
    return routing_router.report(db, get_settings())


__all__ = ["router", "orchestrator", "sessions", "providers"]


@router.get("/backoffice/inbox", response_model=list[InboxItem])
def backoffice_inbox(db: Annotated[Session, Depends(get_db)]) -> list[InboxItem]:
    """What the back office has noticed and is waiting on the owner to approve."""
    shop = current_shop(db, get_settings())
    return [InboxItem(**item) for item in backoffice.list_inbox(db, shop.id)]


@router.post("/backoffice/inbox/{proposal_id}", response_model=InboxResult)
def backoffice_answer(
    proposal_id: str,
    body: InboxAnswer,
    db: Annotated[Session, Depends(get_db)],
) -> InboxResult:
    """Approve or reject one recommendation. Safe to call twice: the action runs once."""
    shop = current_shop(db, get_settings())
    try:
        result = backoffice.answer(db, shop, proposal_id, approve=body.approve, note=body.note)
    except MeghnaError as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    return InboxResult(**result)


@router.post("/backoffice/tick", response_model=WorkerTick)
def backoffice_tick(db: Annotated[Session, Depends(get_db)], limit: int = Query(default=20, ge=1, le=100)) -> WorkerTick:
    """Drain the outbox now. The worker runs this on a loop; cron and tests call it directly."""
    return WorkerTick(**worker.tick(db, limit=limit))


@router.post("/sessions/{session_id}/inbox/{proposal_id}", response_model=SessionResponse)
def load_inbox_item(
    session_id: str,
    proposal_id: str,
    db: Annotated[Session, Depends(get_db)],
) -> SessionResponse:
    """Put a back-office recommendation in front of the live conversation: the next "haan" answers it."""
    settings = get_settings()
    shop = current_shop(db, settings)
    state = _store().get(db, session_id, shop.id)
    try:
        row = backoffice.load_into_session(db, shop.id, proposal_id)
    except MeghnaError as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    state.pending = PendingIntent(
        tool=row.tool,
        arguments=row.arguments,
        proposal=row.reply,
        transcript="",
        proposal_id=str(row.id),
    )
    state.proposal_id = str(row.id)
    state.mode = "INBOX"
    _store().save(db, state)
    return SessionResponse(session_id=state.id, shop=ShopContext.model_validate(shop), language=state.language)


@router.websocket("/voice/ws")
async def voice_socket(websocket: WebSocket, session_id: str, device: str | None = None) -> None:
    """The realtime voice path: PCM up, transcript and speech back down one socket.

    Refused (1013) when the pipeline is switched off or has no Sarvam key, which is the browser's
    signal to keep using Web Speech. A turn inside here runs the same orchestrator as the HTTP turn.
    """
    settings = get_settings()
    store = sessions
    engine = orchestrator
    if settings.voice_pipeline != "pipecat" or not settings.sarvam_api_key or store is None or engine is None:
        # Accept first: closing an unaccepted socket fails the HTTP handshake (403) instead of
        # delivering the 1013 close the browser uses as its "no live voice" signal.
        await websocket.accept()
        await websocket.close(code=1013, reason="voice off")
        return

    token = DEVICE_ID.set(device or None)
    session_token = SESSION_TOKEN.set(websocket.cookies.get("meghna_session"))
    db = SessionLocal()
    try:
        shop = current_shop(db, settings)
        state = store.get(db, session_id)
        shop_id = shop.id
    except (MeghnaError, HTTPException):
        await websocket.accept()
        await websocket.close(code=1008)
        return
    finally:
        db.close()
        DEVICE_ID.reset(token)
        SESSION_TOKEN.reset(session_token)

    from app.voice.pipeline import run_voice_session

    taken, replaced = VOICE_CONNECTIONS.acquire(shop_id, session_id, websocket)
    if replaced is not None:
        # The page this socket belongs to is already gone (a reload, or a tab that was closed): its
        # pipeline must not share the session with the new one, so it is shut before this one starts.
        logger.info("voice socket replaced: shop %s session %s reconnected", shop_id, session_id)
        try:
            await replaced.close(code=4000, reason="replaced")
        except Exception:  # noqa: BLE001 - it may have closed itself between the two lines
            pass
    if not taken:
        await websocket.accept()
        logger.info("voice socket refused: shop %s already has %s open", shop_id, VOICE_CONNECTIONS.count(shop_id))
        # "busy" is the runaway guard: more sockets than one shop can have devices. The browser
        # waits for a slot instead of spending a new session, because its session is still good.
        await websocket.close(code=1013, reason="busy")
        return

    await websocket.accept()
    try:
        await run_voice_session(
            websocket,
            settings=settings,
            session=state,
            shop_id=shop_id,
            store=store,
            orchestrator_factory=lambda: engine,
        )
    except Exception:  # noqa: BLE001 - a dropped socket is normal; the browser falls back
        logger.exception("voice session ended")
    finally:
        VOICE_CONNECTIONS.release(shop_id, session_id, websocket)


# ---- WhatsApp: the supplier channel's door --------------------------------------------------
#
# Meta calls these two URLs. The GET is "Verify and save" in the Meta app dashboard; the POST is
# every message and delivery receipt. Neither runs in the browser: the webhook is the supplier's
# phone talking to the shop, and it is authenticated by Meta's HMAC signature, not by a session.
#
# Put in Meta > WhatsApp > Configuration > Webhook:
#   Callback URL : <public origin>/api/whatsapp/webhook
#   Verify token : the value of WHATSAPP_VERIFY_TOKEN (default `meghna-supplier-inbox`)
# Subscribe to the `messages` field, then send one message from a supplier's phone.


@router.get("/whatsapp/webhook", include_in_schema=False)
def whatsapp_verify(
    mode: Annotated[str | None, Query(alias="hub.mode")] = None,
    token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
    challenge: Annotated[str | None, Query(alias="hub.challenge")] = None,
):
    settings = get_settings()
    expected = settings.whatsapp_verify_token or ""
    if mode == "subscribe" and expected and token == expected:
        return Response(content=challenge or "", media_type="text/plain")
    logger.warning("whatsapp verify refused: mode=%s", mode)
    raise HTTPException(status_code=403, detail="verification failed")


@router.post("/whatsapp/webhook", include_in_schema=False)
async def whatsapp_webhook(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
):
    """Accept a supplier message or a delivery receipt. Always 200 once Meta's signature checks out,
    because a non-200 makes Meta retry the same message for hours."""
    settings = get_settings()
    raw = await request.body()
    client = WhatsAppClient(
        token=settings.whatsapp_token,
        phone_number_id=settings.whatsapp_phone_number_id,
        api_version=settings.whatsapp_api_version,
        app_secret=settings.whatsapp_app_secret,
        timeout=settings.whatsapp_timeout_seconds,
    )
    if not client.signature_ok(raw, request.headers.get("x-hub-signature-256")):
        logger.warning("whatsapp webhook with a bad signature refused")
        raise HTTPException(status_code=403, detail="bad signature")
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="body was not JSON")
    if payload.get("object") != "whatsapp_business_account":
        return {"received": 0, "ignored": 0}
    messages_in, statuses = parse_webhook(payload)
    received = ignored = 0
    for message in messages_in:
        resolved = supplier_channel.resolve_inbound(db, message.phone_number_id, message.from_phone)
        if resolved is None:
            ignored += 1
            continue
        shop, supplier = resolved
        row, created = supplier_channel.record_inbound(db, shop=shop, supplier=supplier, message=message)
        if created:
            emit(db, shop_id=shop.id, event_type="supplier_message", payload={"message_id": row.id})
            db.commit()
            received += 1
    for status in statuses:
        supplier_channel.mark_status(db, status.wa_message_id, status.status, status.error)
    logger.info("whatsapp webhook shop-kept=%s ignored=%s", received, ignored)
    return {"received": received, "ignored": ignored}


class WhatsAppSend(BaseModel):
    supplier_name: str = ""
    purchase_order_id: int | None = None
    text: str = ""


@router.post("/whatsapp", status_code=201)
def whatsapp_send(
    body: WhatsAppSend,
    db: Annotated[Session, Depends(get_db)],
):
    """Send a saved order again, or one plain note, to a supplier. The agent path is `send_order`."""
    settings = get_settings()
    shop = current_shop(db, settings)
    supplier = supplier_channel.match_supplier(db, shop.id, body.supplier_name) if body.supplier_name else None
    if body.purchase_order_id:
        order = db.get(PurchaseOrder, body.purchase_order_id)
        if order is None or order.shop_id != shop.id:
            raise HTTPException(status_code=404, detail="purchase order not found")
        order = supplier_channel.dispatch_order(db, shop=shop, order=order)
        return {"purchase_order_id": order.id, "dispatch_status": order.dispatch_status}
    if supplier is None or not body.text.strip():
        raise HTTPException(status_code=422, detail="supplier_name and text are required")
    client = WhatsAppClient(
        token=settings.whatsapp_token,
        phone_number_id=settings.whatsapp_phone_number_id,
        api_version=settings.whatsapp_api_version,
        app_secret=settings.whatsapp_app_secret,
        timeout=settings.whatsapp_timeout_seconds,
    )
    if not client.configured:
        raise HTTPException(status_code=503, detail="WhatsApp is not configured on this deployment")
    try:
        wa_id = client.send_text(to=supplier.whatsapp_phone or "", body=body.text)
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc
    row = supplier_channel.record_outbound(db, shop=shop, supplier=supplier, body=body.text, wa_message_id=wa_id)
    return {"message_id": row.id, "supplier": supplier.name}
