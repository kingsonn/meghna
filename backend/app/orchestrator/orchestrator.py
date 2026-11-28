"""The central orchestrator: transcript in, validated tool call or spoken answer out.

Order is fixed and intentional:
  1. transcription (speech provider) happens in the route, before this class sees text
  2. a pending proposal is resolved first (yes / no / re-read)
  3. otherwise the reasoning provider proposes a tool call
  4. the tool name must be registered and the arguments must validate against its Pydantic model
  5. tools that write return a spoken read-back and park the validated call; only "yes" executes it

No model ever gets a database handle. Every write goes through app/services.
"""

import logging
from typing import Any

from sqlalchemy.orm import Session

from app import messages
from app.config import Settings
from app.models import Shop
from app.orchestrator import tools
from app.orchestrator.session_manager import PendingIntent, SessionState
from app.orchestrator.tools import ToolContext, ToolResult
from app.providers.base import ReasoningProvider, ToolDoc
from app.schemas import Language, TurnResponse, TurnStatus
from app.services import shops
from app.services.errors import (
    CreditOverpaid,
    CustomerNotFound,
    CustomerRequired,
    InsufficientStock,
    InvalidQuantity,
    MeghnaError,
    ProductNotFound,
    ProviderError,
)

logger = logging.getLogger(__name__)

YES_WORDS = ("haan", "han", "ha", "haa", "yes", "yeah", "ok", "okay", "theek", "thik", "sahi", "save",
             "kar do", "kardo", "confirm", "हाँ", "हां", "ठीक", "सही", "हो", "बरोबर", "करा", "जी")
NO_WORDS = ("nahi", "nahin", "no", "cancel", "mat", "radd", "galti", "नहीं", "नाही", "रद्द", "मत")


def detect_confirmation(text: str) -> str | None:
    cleaned = " ".join(text.lower().split())
    if not cleaned:
        return None
    words = set(cleaned.replace("?", "").replace(".", "").replace("!", "").split())
    if any(word in NO_WORDS for word in words) or any(word in cleaned for word in ("नहीं करो", "नको")):
        return "no"
    if any(word in YES_WORDS for word in words) or any(phrase in cleaned for phrase in ("kar do", "हाँ जी")):
        return "yes"
    return None


class Orchestrator:
    def __init__(self, *, reasoning: ReasoningProvider, settings: Settings) -> None:
        self.reasoning = reasoning
        self.settings = settings

    # ---- public API -------------------------------------------------------
    def handle_turn(self, *, db: Session, shop: Shop, session: SessionState, transcript: str) -> TurnResponse:
        cleaned = " ".join(transcript.split())
        if not cleaned:
            return self._respond(session, "answer", messages.empty_transcript(session.language), cleaned)

        session.remember("user", cleaned, self.settings.max_turn_history)

        if session.pending is not None:
            return self._resolve_pending(db=db, shop=shop, session=session, transcript=cleaned)

        verdict = detect_confirmation(cleaned)
        if verdict is not None:
            return self._respond(session, "answer", messages.nothing_pending(session.language), cleaned)

        return self._plan_turn(db=db, shop=shop, session=session, transcript=cleaned)

    # ---- internal ---------------------------------------------------------
    def _plan_turn(self, *, db: Session, shop: Shop, session: SessionState, transcript: str) -> TurnResponse:
        docs = [ToolDoc(**doc) for doc in tools.tool_docs()]
        try:
            plan = self.reasoning.plan(
                transcript=transcript,
                language=session.language,
                tools=docs,
                shop_context=shops.to_context(shop).model_dump(),
                history=session.history[:-1],
            )
        except ProviderError as exc:
            logger.warning("reasoning provider failed: %s", exc.message)
            return self._respond(session, "error", messages.provider_failed(session.language), transcript, "provider_error")

        if plan.tool is None:
            reply = plan.reply or messages.empty_transcript(session.language)
            return self._respond(session, "answer", reply, transcript)

        spec = tools.resolve(plan.tool)
        if spec is None:
            logger.warning("provider proposed unknown tool '%s'", plan.tool)
            reply = plan.reply or messages.generic_failure(session.language)
            return self._respond(session, "answer", reply, transcript)

        try:
            args = spec.args_model.model_validate(plan.arguments)
        except Exception as exc:  # pydantic ValidationError
            logger.info("rejected arguments for %s: %s", spec.name, exc)
            return self._respond(
                session, "error", messages.invalid_input(str(exc).splitlines()[0], session.language), transcript, "invalid_arguments"
            )

        ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript)
        try:
            if spec.requires_confirmation:
                proposal = spec.preflight(ctx, args) if spec.preflight else messages.confirmation_not_understood(session.language)
                session.pending = PendingIntent(tool=spec.name, arguments=args.model_dump(), proposal=proposal, transcript=transcript)
                return self._respond(session, "needs_confirmation", proposal, transcript, tool=spec.name)
            result = spec.run(ctx, args)
        except MeghnaError as exc:
            return self._error(session, exc, transcript, tool=spec.name)
        except Exception:
            logger.exception("tool %s crashed", spec.name)
            return self._respond(session, "error", messages.generic_failure(session.language), transcript, "internal_error", tool=spec.name)

        return self._result(session, result, transcript, tool=spec.name)

    def _resolve_pending(self, *, db: Session, shop: Shop, session: SessionState, transcript: str) -> TurnResponse:
        pending = session.pending
        assert pending is not None
        verdict = detect_confirmation(transcript)
        if verdict is None:
            session.pending = pending
            return self._respond(session, "needs_confirmation", pending.proposal, transcript, tool=pending.tool)
        if verdict == "no":
            session.pending = None
            return self._respond(session, "cancelled", messages.sale_cancelled(session.language), transcript, tool=pending.tool)

        spec = tools.resolve(pending.tool)
        session.pending = None
        if spec is None:
            return self._respond(session, "error", messages.generic_failure(session.language), transcript, "tool_not_found")
        try:
            args = spec.args_model.model_validate(pending.arguments)
            ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript)
            result = spec.run(ctx, args)
        except MeghnaError as exc:
            return self._error(session, exc, transcript, tool=pending.tool)
        except Exception:
            logger.exception("confirming %s crashed", pending.tool)
            return self._respond(session, "error", messages.generic_failure(session.language), transcript, "internal_error", tool=pending.tool)
        return self._result(session, result, transcript, tool=pending.tool)

    def _error(self, session: SessionState, exc: MeghnaError, transcript: str, *, tool: str | None) -> TurnResponse:
        language = session.language
        if isinstance(exc, ProductNotFound):
            return self._respond(session, "error", messages.product_not_found(exc.message, language), transcript, exc.code, tool=tool)
        if isinstance(exc, InsufficientStock):
            return self._respond(session, "error", messages.insufficient_stock(exc.message, language), transcript, exc.code, tool=tool)
        if isinstance(exc, InvalidQuantity):
            return self._respond(session, "error", messages.invalid_input(exc.message, language), transcript, exc.code, tool=tool)
        if isinstance(exc, CustomerNotFound):
            return self._respond(session, "error", messages.customer_not_found(exc.message, language), transcript, exc.code, tool=tool)
        if isinstance(exc, CreditOverpaid):
            return self._respond(
                session,
                "error",
                messages.credit_overpaid(
                    customer=exc.customer, outstanding_paise=exc.outstanding_paise, language=language
                ),
                transcript,
                exc.code,
                tool=tool,
            )
        if isinstance(exc, CustomerRequired):
            return self._respond(session, "error", messages.credit_needs_customer(language), transcript, exc.code, tool=tool)
        logger.warning("domain error %s: %s", exc.code, exc.message)
        return self._respond(session, "error", messages.generic_failure(language), transcript, exc.code, tool=tool)

    def _result(self, session: SessionState, result: ToolResult, transcript: str, *, tool: str) -> TurnResponse:
        return self._respond(session, result.status, result.reply, transcript, tool=tool, data=result.data)

    def _respond(
        self,
        session: SessionState,
        status: TurnStatus,
        reply: str,
        transcript: str,
        error_code: str | None = None,
        *,
        tool: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> TurnResponse:
        if status in ("answer", "saved", "cancelled", "error"):
            session.remember("assistant", reply, self.settings.max_turn_history)
        return TurnResponse(
            session_id=session.id,
            status=status,
            reply=reply,
            transcript=transcript,
            language=session.language,
            tool=tool,
            data=data,
            error_code=error_code,
        )


def language_of(value: str | None, fallback: Language = "hi") -> Language:
    return value if value in ("hi", "mr", "en") else fallback  # type: ignore[return-value]
