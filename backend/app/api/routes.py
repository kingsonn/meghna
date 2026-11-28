"""HTTP surface. The browser only ever sees this API — never the database or a provider key."""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import messages
from app.config import Settings, get_settings
from app.db import get_db
from app.models import Shop
from app.orchestrator.orchestrator import Orchestrator, language_of
from app.orchestrator.session_manager import PendingIntent, SessionNotFound, SessionStore
from app.orchestrator.tools import TOOLS, RecordPurchaseArgs, ToolContext
from app.providers.registry import Providers
from app.schemas import (
    DashboardResponse,
    LedgerResponse,
    MetaResponse,
    SessionResponse,
    ShopContext,
    TurnResponse,
)
from app.services import analytics, inventory, shops
from app.services.errors import MeghnaError, ProviderError, ShopNotFound

logger = logging.getLogger(__name__)

router = APIRouter()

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


@router.post("/sessions/{session_id}/turn", response_model=TurnResponse)
async def turn(
    session_id: str,
    db: Annotated[Session, Depends(get_db)],
    text: Annotated[str | None, Form()] = None,
    language: Annotated[str | None, Form()] = None,
    audio: Annotated[UploadFile | None, File()] = None,
) -> TurnResponse:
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
                )

    if not transcript:
        _store().save(db, state)
        raise HTTPException(status_code=400, detail=messages.empty_transcript(state.language))

    response = _engine_orchestrator().handle_turn(db=db, shop=shop, session=state, transcript=transcript)
    _store().save(db, state)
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

    active = providers
    if active is None:
        raise HTTPException(status_code=503, detail="Providers are not ready")
    try:
        draft = active.inference.read_invoice(
            image=payload,
            mime_type=image.content_type or "image/jpeg",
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


__all__ = ["router", "orchestrator", "sessions", "providers"]
