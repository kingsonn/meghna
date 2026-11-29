"""HTTP surface. The browser only ever sees this API — never the database or a provider key."""

import logging
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import messages
from app.backoffice import inbox as backoffice
from app.backoffice import worker
from app.config import Settings, get_settings
from app.db import get_db
from app.models import Shop
from app.orchestrator.orchestrator import Orchestrator, language_of
from app.orchestrator.session_manager import PendingIntent, SessionNotFound, SessionState, SessionStore
from app.orchestrator.tools import TOOLS, RecordPurchaseArgs, ToolContext
from app.providers.registry import Providers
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
    TurnResponse,
    WorkerTick,
)
from app.routing import router as routing_router
from app.services import analytics, audit, inventory, orders as order_service, shops
from app.services.errors import MeghnaError, ProviderError, ShopNotFound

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


def wants_sight(text: str) -> bool:
    lowered = " ".join(text.lower().split())
    return any(word in lowered for word in SIGHT_WORDS)


# Process-wide singletons, created in app.main's lifespan.
orchestrator: Orchestrator | None = None
sessions: SessionStore | None = None
providers: Providers | None = None


def _store() -> SessionStore:
    if sessions is None:
        raise HTTPException(status_code=503, detail="Session store is not ready")
    return sessions


def _engine_orchestrator() -> Orchestrator:
    if orchestrator is None:
        raise HTTPException(status_code=503, detail="Orchestrator is not ready")
    return orchestrator


def current_shop(db: Session, settings: Settings) -> Shop:
    """The only place a request is bound to a shop. shop_id never comes from the client."""
    try:
        return shops.get_by_slug(db, settings.demo_shop_slug)
    except ShopNotFound as exc:
        logger.error("demo shop missing: %s", exc.message)
        raise HTTPException(status_code=503, detail="Shop is not set up. Run: python -m app.seed") from exc


@router.get("/health")
def health(db: Annotated[Session, Depends(get_db)]) -> dict:
    db.execute(text("select 1"))
    return {"status": "ok"}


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
        shop_info=shops.info(db, shop),
    )


@router.post("/sessions", response_model=SessionResponse, status_code=201)
def create_session(
    db: Annotated[Session, Depends(get_db)],
    language: str = Query(default="hi"),
) -> SessionResponse:
    settings = get_settings()
    shop = current_shop(db, settings)
    state = _store().create(db, shop_id=shop.id, language=language_of(language))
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
    labels: Annotated[str | None, Form()] = None,
    audio: Annotated[UploadFile | None, File()] = None,
    image: Annotated[UploadFile | None, File()] = None,
) -> TurnResponse:
    """One spoken turn, optionally with the camera frame that was showing at the time.

    The frame never reaches the database. A flash vision model reads it into one sentence (or, when
    it is a supplier invoice, into line items the shopkeeper still has to confirm), and that sentence
    is the only thing the reasoning model gets to see. The read only runs on a turn that is about
    something visible, because a vision call in front of every spoken command costs a second of
    latency for nothing.
    """
    started = time.monotonic()
    timings: dict[str, int] = {}
    settings = get_settings()
    shop = current_shop(db, settings)
    try:
        state = _store().get(db, session_id)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc

    if language:
        state.language = language_of(language, state.language)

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
                    if heard.language and heard.language != state.language:
                        logger.info("spoken language %s replaces session language %s", heard.language, state.language)
                        state.language = heard.language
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

    scene: str | None = None
    if image is not None and (not transcript or wants_sight(transcript)):
        frame = await image.read()
        if frame:
            if len(frame) > 8 * 1024 * 1024:
                raise HTTPException(status_code=413, detail="Camera frames are limited to 8 MB")
            active = providers
            if active is None:
                raise HTTPException(status_code=503, detail="Providers are not ready")
            hints = [label.strip() for label in (labels or "").split(",") if label.strip()][:8]
            seen_at = time.monotonic()
            try:
                seen = active.inference.read_scene(
                    image=frame,
                    mime_type=image.content_type or "image/jpeg",
                    question=transcript,
                    hints=hints,
                    language=state.language,
                )
            except ProviderError as exc:
                # Seeing is an upgrade, not a requirement: the turn still goes through on voice.
                logger.warning("camera read failed: %s", exc.message)
            else:
                if seen.kind == "invoice":
                    timings["vision"] = int((time.monotonic() - seen_at) * 1000)
                    return _park_invoice(db, shop, state, frame, image.content_type or "image/jpeg")
                scene = seen.summary or None
            timings["vision"] = int((time.monotonic() - seen_at) * 1000)

    if not transcript:
        # Nobody said anything, but the camera did: answer with what the phone saw.
        if scene:
            _store().save(db, state)
            timings["total"] = int((time.monotonic() - started) * 1000)
            return TurnResponse(
                session_id=state.id,
                status="answer",
                reply=scene,
                transcript="",
                language=state.language,
                followup=messages.anything_else(state.language),
                next="followup",
                timings=timings,
            )
        _store().save(db, state)
        raise HTTPException(status_code=400, detail=messages.empty_transcript(state.language))

    response = _engine_orchestrator().handle_turn(
        db=db, shop=shop, session=state, transcript=transcript, scene=scene
    )
    _store().save(db, state)
    timings["total"] = int((time.monotonic() - started) * 1000)
    response.timings = timings
    logger.info(
        "turn session=%s status=%s tool=%s next=%s lang=%s speech_ms=%s vision_ms=%s total_ms=%s text=%r scene=%r",
        state.id,
        response.status,
        response.tool,
        response.next,
        state.language,
        timings.get("speech"),
        timings.get("vision"),
        timings["total"],
        transcript,
        scene,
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


@router.post("/sessions/{session_id}/invoice", response_model=TurnResponse)
async def scan_invoice(
    session_id: str,
    db: Annotated[Session, Depends(get_db)],
    image: Annotated[UploadFile, File()],
    language: Annotated[str | None, Form()] = None,
) -> TurnResponse:
    """Read a supplier invoice photo into a parked purchase, waiting for a spoken yes.

    The image only ever goes to the inference provider. Nothing is written here: the same
    confirmation path as a sale applies, so an invoice is never posted on the photo alone.
    """
    settings = get_settings()
    shop = current_shop(db, settings)
    try:
        state = _store().get(db, session_id)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    if language:
        state.language = language_of(language, state.language)

    payload = await image.read()
    if not payload:
        raise HTTPException(status_code=400, detail=messages.invoice_empty(state.language))
    if len(payload) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Invoice photos are limited to 8 MB")

    return _park_invoice(db, shop, state, payload, image.content_type or "image/jpeg")


def _park_invoice(
    db: Session, shop: Shop, state: SessionState, payload: bytes, mime_type: str
) -> TurnResponse:
    """Read the invoice and park it as a purchase, waiting for the same spoken yes a sale needs."""
    active = providers
    if active is None:
        raise HTTPException(status_code=503, detail="Providers are not ready")
    try:
        draft = active.inference.read_invoice(
            image=payload,
            mime_type=mime_type,
            language=state.language,
        )
    except ProviderError as exc:
        logger.warning("invoice reader failed: %s", exc.message)
        _store().save(db, state)
        return TurnResponse(
            session_id=state.id,
            status="error",
            reply=messages.provider_failed(state.language),
            transcript="",
            language=state.language,
            error_code=exc.code,
        )

    spec = TOOLS["record_purchase"]
    try:
        args = RecordPurchaseArgs.model_validate(
            {
                "supplier_name": draft.supplier_name,
                "invoice_number": draft.invoice_number,
                "lines": [line.model_dump() for line in draft.lines],
            }
        )
        assert spec.preflight is not None
        proposal = spec.preflight(
            ToolContext(db=db, shop=shop, language=state.language, transcript="invoice photo"), args
        )
    except MeghnaError as exc:
        logger.warning("invoice could not be matched to products: %s", exc.message)
        _store().save(db, state)
        return TurnResponse(
            session_id=state.id,
            status="error",
            reply=messages.invoice_unmatched(exc.message, state.language),
            transcript="invoice photo",
            language=state.language,
            error_code=exc.code,
        )

    state.pending = PendingIntent(
        tool="record_purchase",
        arguments=args.model_dump(),
        proposal=proposal,
        transcript="invoice photo",
    )
    _store().save(db, state)
    return TurnResponse(
        session_id=state.id,
        status="needs_confirmation",
        reply=proposal,
        transcript="invoice photo",
        language=state.language,
        tool="record_purchase",
        data={"invoice": draft.model_dump()},
    )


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
