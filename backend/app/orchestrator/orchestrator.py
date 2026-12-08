"""The central orchestrator: transcript in, validated tool call or spoken answer out.

Order is fixed and intentional:
  1. transcription (speech provider) happens in the route, before this class sees text
  2. a pending proposal is resolved first (yes / no / re-read)
  3. otherwise the reasoning provider proposes a tool call
  4. the tool name must be registered and the arguments must validate against its Pydantic model
  5. tools that write return a spoken read-back and park the validated call; only "yes" executes it

No model ever gets a database handle. Every write goes through app/services.
"""

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import messages, spoken
from app.backoffice import inbox
from app.config import Settings
from app.db import turn_scope
from app.engine import Engine, modes
from app.engine.idempotency import WriteInFlight, emit
from app.memory import working_memory
from app.models import Event, Shop
from app.orchestrator import tools
from app.orchestrator.session_manager import PendingIntent, SessionState
from app.orchestrator.tools import ToolContext, ToolResult
from app.providers.base import Plan, ReasoningProvider, ToolDoc
from app.routing import router as model_router
from app.schemas import Language, NextAction, TurnResponse, TurnStatus
from app.services import audit, setup, shops
from app.services.errors import (
    AmbiguousProduct,
    CashShort,
    CreditOverpaid,
    CustomerNotFound,
    CustomerRequired,
    InsufficientStock,
    InvalidQuantity,
    MeghnaError,
    OrderNotFound,
    ProductNotFound,
    ProviderError,
    SupplierNotFound,
    SupplierOverpaid,
)
from app.services.setup import SetupNeedsStock

logger = logging.getLogger(__name__)

YES_WORDS = ("haan", "han", "ha", "haa", "yes", "yeah", "ok", "okay", "theek", "thik", "sahi", "save",
             "kar do", "kardo", "confirm", "हाँ", "हां", "ठीक", "सही", "हो", "बरोबर", "करा", "जी")
NO_WORDS = ("nahi", "nahin", "no", "cancel", "mat", "radd", "galti", "नहीं", "नाही", "रद्द", "मत")

# Short phrases that mean "put yourself to sleep", not "answer me" and not "cancel".
CLOSING_PHRASES = (
    "band karo", "band kar", "so jao", "so ja", "bas karo", "bas itna", "chalo bye", "bye",
    "goodbye", "thank you", "thanks", "dhanyavad", "no thanks", "that's all", "that is all",
    "kuch nahi chahiye", "aur kuch nahi", "बंद करो", "बंद", "सो जाओ", "बस इतना", "बाय",
    "धन्यवाद", "कुछ नहीं चाहिए", "और कुछ नहीं", "बंद करा", "झोप", "काही नको", "अजून नको", "पुरे",
)


# The name the shopkeeper says to wake the assistant. It is stripped from any turn it slips into, so
# "Meghna, do kilo cheeni" is a sale, not a mention of a person.
WAKE_WORDS = ("meghna", "meghana", "megna", "magana", "मेघना", "मेघ्ना")


def strip_wake_word(text: str) -> str:
    lowered = text.lower()
    for word in WAKE_WORDS:
        at = lowered.find(word)
        if at == -1:
            continue
        # Only a leading name is the wake word; "meghna ka hisaab" inside a sentence is content.
        if lowered[:at].strip(" ,.!?।-") == "":
            return text[at + len(word) :].strip(" ,.!?।-")
    return text


def detect_closing(text: str) -> bool:
    """True when a short utterance is the worker wrapping up, so the assistant should go quiet."""
    cleaned = " ".join(text.lower().split()).strip(" .!?।")
    if not cleaned:
        return False
    return any(phrase in cleaned for phrase in CLOSING_PHRASES)



_PUNCTUATION = {ord(c): " " for c in ".,!?;:\"'`।॥…-–—()[]{}"}


def detect_confirmation(text: str) -> str | None:
    cleaned = " ".join(text.lower().split())
    if not cleaned:
        return None
    # Speech-to-text writes Hindi sentences with a danda ("हाँ।") and often a comma; strip punctuation
    # as separate characters so "हाँ।" still counts as the yes word "हाँ".
    words = set(cleaned.translate(_PUNCTUATION).split())
    if any(word in NO_WORDS for word in words) or spoken.says(cleaned, ("नहीं करो", "नको")):
        return "no"
    if any(word in YES_WORDS for word in words) or spoken.says(cleaned, ("kar do", "हाँ जी")):
        return "yes"
    return None


class Orchestrator:
    def __init__(self, *, reasoning: ReasoningProvider, settings: Settings) -> None:
        self.reasoning = reasoning
        self.settings = settings
        self.engine = Engine()

    # ---- public API -------------------------------------------------------
    def handle_turn(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        transcript: str,
        scene: str | None = None,
    ) -> TurnResponse:
        """One spoken turn, with the back office folded in when the shop is idle."""
        with turn_scope(db):
            response = self._handle_turn(
                db=db, shop=shop, session=session, transcript=transcript, scene=scene
            )
            session.cart_at = time.time() if session.cart else None
            return self._mention_inbox(db=db, shop=shop, session=session, response=response)

    def handle_camera(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        purpose: str,
        image: bytes,
        mime_type: str,
    ) -> TurnResponse:
        """A photo the previous reply asked for: read it, park a proposal, never write."""
        from app.services import vision

        transcript = f"camera {purpose}"
        try:
            scan = vision.scan(db, purpose=purpose, image=image, mime_type=mime_type, shop_id=shop.id)
        except ProviderError as exc:
            logger.warning("camera %s failed: %s", purpose, exc.message)
            return self._respond(
                session, "error", messages.camera_unclear(purpose, session.language), transcript, exc.code
            )

        ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session)
        if purpose == "cash":
            return self._park_cash(db=db, shop=shop, session=session, ctx=ctx, scan=scan, transcript=transcript)
        return self._park_catalog(db=db, shop=shop, session=session, ctx=ctx, scan=scan, transcript=transcript)

    def _park_cash(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        ctx: ToolContext,
        scan,
        transcript: str,
    ) -> TurnResponse:
        from app.orchestrator.tools import TOOLS
        from app.orchestrator.session_manager import PendingIntent

        total = sum(int(line["unit_price_paise"]) * int(line["quantity"]) for line in session.cart)
        args = TOOLS["take_payment"].args_model(payment_mode="cash", cash_received_paise=scan.total_paise)
        spec = TOOLS["take_payment"]
        try:
            readback = spec.preflight(ctx, args) if spec.preflight else ""
        except MeghnaError as exc:
            return self._error(session, exc, transcript, tool="take_payment")
        row = self.engine.begin(db, shop=shop, session=session, spec=spec, arguments=args.model_dump(), readback=readback)
        session.pending = PendingIntent(
            tool="take_payment",
            arguments=args.model_dump(),
            proposal=readback,
            transcript=transcript,
            proposal_id=row.id,
        )
        return self._respond(
            session,
            "needs_confirmation",
            readback,
            transcript,
            tool="take_payment",
            data={
                "cash": scan.model_dump(),
                "cash_total_paise": scan.total_paise,
                "bill_total_paise": total,
                "change_paise": max(0, scan.total_paise - total),
            },
        )

    def _park_catalog(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        ctx: ToolContext,
        scan,
        transcript: str,
    ) -> TurnResponse:
        from app.orchestrator.tools import TOOLS
        from app.orchestrator.session_manager import PendingIntent

        spec = TOOLS["add_catalog_batch"]
        args = spec.args_model(
            supplier_name=scan.supplier_name,
            items=[line.model_dump() for line in scan.items],
        )
        try:
            readback = spec.preflight(ctx, args) if spec.preflight else ""
        except MeghnaError as exc:
            return self._error(session, exc, transcript, tool=spec.name)
        row = self.engine.begin(db, shop=shop, session=session, spec=spec, arguments=args.model_dump(), readback=readback)
        session.pending = PendingIntent(
            tool=spec.name,
            arguments=args.model_dump(),
            proposal=readback,
            transcript=transcript,
            proposal_id=row.id,
        )
        return self._respond(
            session,
            "needs_confirmation",
            readback,
            transcript,
            tool=spec.name,
            data={"catalog_scan": scan.model_dump()},
        )

    def _handle_turn(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        transcript: str,
        scene: str | None = None,
    ) -> TurnResponse:
        cleaned = strip_wake_word(" ".join(transcript.split()))
        if not cleaned:
            return self._respond(session, "answer", messages.empty_transcript(session.language), cleaned)

        # A bill left open when the owner walked away must not swallow the next customer's order:
        # after the TTL the cart and any unconfirmed read-back are dropped before this turn is read.
        self._expire_cart(session)

        session.remember("user", cleaned, self.settings.max_turn_history)

        # A read-back nobody answered must never fire late. Only a session that holds one can have a
        # stale proposal, so the sweep is skipped on every other turn (it used to be an UPDATE per
        # turn).
        if session.pending is not None:
            self.engine.sweep(db, shop.id)

        if session.pending is not None:
            return self._resolve_pending(db=db, shop=shop, session=session, transcript=cleaned)

        # A shop with an empty catalogue cannot sell anything, so setup comes before every other
        # rule: the owner is walked from "nothing on the shelf" to "ready", and only then does the
        # normal bookkeeping brain answer.
        if setup.needs_setup(db, shop):
            return self._setup_turn(db=db, shop=shop, session=session, transcript=cleaned, scene=scene)

        brief = self._first_brief(db=db, shop=shop, session=session, transcript=cleaned)
        if brief is not None:
            return brief

        verdict = detect_confirmation(cleaned)
        words = len(cleaned.split())
        # "48 kar do" is a new command, not a yes. Only short utterances steer the conversation:
        # "no" / "band karo" puts the assistant to sleep, "haan" wakes it for the next instruction.
        if words <= 5:
            if detect_closing(cleaned) or verdict == "no":
                return self._respond(session, "closed", messages.going_quiet(session.language), cleaned)
            if verdict == "yes":
                return self._respond(
                    session, "answer", messages.listening_again(session.language), cleaned, next_action="command"
                )

        return self._plan_turn(db=db, shop=shop, session=session, transcript=cleaned, scene=scene)

    # ---- internal ---------------------------------------------------------
    def _mention_inbox(self, *, db: Session, shop: Shop, session: SessionState, response: TurnResponse) -> TurnResponse:
        """IDLE answers nod at what waits in the inbox: at most two, the oldest first."""
        if str(session.mode).upper() != "IDLE" or response.status != "answer":
            return response
        items = inbox.list_inbox(db, shop.id, limit=20)
        if not items:
            return response
        mention = messages.inbox_waiting(total=len(items), first=items[0]["prompt"], language=session.language)
        return response.model_copy(
            update={
                "reply": f"{response.reply} {mention}".strip(),
                "data": {**(response.data or {}), "inbox": items[:2]},
            }
        )

    def _first_brief(
        self, *, db: Session, shop: Shop, session: SessionState, transcript: str
    ) -> TurnResponse | None:
        """The first hello of the day is answered with the day's brief, once."""
        if str(session.mode).upper() != "IDLE":
            return None
        if spoken.detect_small_talk(transcript) != "greeting":
            return None
        day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        spoken_already = db.scalar(
            select(Event.id).where(
                Event.shop_id == shop.id,
                Event.event_type == "daily_brief",
                Event.created_at >= day_start,
            )
        )
        if spoken_already is not None:
            return None
        spec = tools.TOOLS["morning_brief"]
        result = spec.run(
            ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session),
            spec.args_model(),
        )
        db.add(
            Event(
                shop_id=shop.id,
                event_type="daily_brief",
                payload={"spoken": True},
                published_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
        return self._respond(session, "answer", result.reply, transcript, tool="morning_brief", data=result.data)

    # A bill idles in the cart this long before it is dropped as abandoned.
    CART_TTL_SECONDS = 10 * 60

    # What the owner's own words say about the money, so the model can never invent a payment mode.
    PAYMENT_WORDS: dict[str, tuple[str, ...]] = {
        "cash": ("cash", "nakad", "नकद", "नगद", "रोख"),
        "upi": ("upi", "gpay", "google pay", "phonepe", "paytm", "online", "card", "यूपीआई"),
        "credit": ("credit", "udhaar", "udhar", "उधार", "उधारी", "khata", "खाता", "बाकी", "baaki"),
    }

    def _expire_cart(self, session: SessionState) -> None:
        """An abandoned bill must not grow the next customer's order, so it is dropped, not resumed."""
        if not session.cart:
            session.cart_at = None
            return
        last = session.cart_at or session.updated_at
        if time.time() - last < self.CART_TTL_SECONDS:
            return
        logger.info(
            "cart expired after %.0f min with %d line(s); next turn starts a fresh bill",
            (time.time() - last) / 60,
            len(session.cart),
        )
        session.cart = []
        session.cart_at = None
        if session.pending is not None and session.pending.tool in {"start_sale", "add_item", "take_payment"}:
            session.pending = None
            session.proposal_id = None
        if session.mode == "SALE":
            session.mode = "IDLE"

    def _heard_payment(self, session: SessionState) -> str | None:
        """The payment method the owner actually said in this bill, most recent first."""
        for turn in reversed(session.history):
            if turn.role != "user":
                continue
            words = turn.text.lower()
            for mode, cues in self.PAYMENT_WORDS.items():
                if any(cue in words for cue in cues):
                    return mode
        return None

    PAYMENT_TOOLS = frozenset({"take_payment", "record_sale", "record_basket_sale"})

    def _missing_payment_details(self, session: SessionState, tool_name: str, args: Any) -> str | None:
        """Money is never guessed: the mode, and the name for credit, must be heard before saving."""
        if tool_name not in self.PAYMENT_TOOLS:
            return None
        heard = self._heard_payment(session)
        if heard is None:
            return messages.ask_payment_mode(session.language)
        if heard == "credit" and not (getattr(args, "customer_name", None) or "").strip():
            return messages.ask_customer_name(session.language)
        args.payment_mode = heard
        return None

    def _setup_turn(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        transcript: str,
        scene: str | None = None,
    ) -> TurnResponse:
        """First-run onboarding: the greeting, the "we're done" guard, then the normal planner."""
        state = setup.context(db, shop, session.language)

        # A greeting is answered like a person answers it — then the shop gets back to business in
        # the same breath. Wording is fixed so a "namaste" never has to wait on a model call.
        small = spoken.detect_small_talk(transcript)
        if small:
            step = state["next_step"] if state["status"] != setup.READY else ""
            return self._respond(
                session,
                "answer",
                messages.small_talk(small, session.language, step),
                transcript,
                data={"setup": state},
                next_action="command",
            )

        # Opening line of the whole product: deterministic so it is instant and always worded right.
        # It is a fallback, not a replacement: the owner's first sentence is often the stock
        # listing itself ("cheeni bees kilo chalees rupaye"), so it must still reach the planner.
        opening = state["opening_question"] if state["items_count"] == 0 and len(session.history) <= 1 else None

        # "bas, shuru karo" is a fixed phrase in a fixed moment: skip the model call and ask for the
        # one confirmation that opens the shop. Anything longer is the owner still listing items.
        if state["items_count"] > 0 and setup.detect_finish(transcript):
            spec = tools.resolve("setup_finish")
            ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session)
            args = tools.SetupFinishArgs()
            try:
                proposal = spec.preflight(ctx, args) if spec.preflight else messages.confirmation_not_understood(session.language)
            except MeghnaError as exc:
                return self._error(session, exc, transcript, tool="setup_finish")
            row = self.engine.begin(
                db, shop=shop, session=session, spec=spec, arguments=args.model_dump(), readback=proposal
            )
            session.pending = PendingIntent(
                tool="setup_finish",
                arguments=args.model_dump(),
                proposal=proposal,
                transcript=transcript,
                proposal_id=row.id,
            )
            return self._respond(
                session, "needs_confirmation", proposal, transcript, tool="setup_finish", data={"setup": state}
            )

        return self._plan_turn(
            db=db,
            shop=shop,
            session=session,
            transcript=transcript,
            scene=scene,
            setup_state=state,
            opening=opening,
        )

    def _docs_for_turn(
        self,
        *,
        mode: "modes.Mode",
        session: SessionState,
        transcript: str,
        setup_state: dict[str, Any] | None,
    ) -> list[ToolDoc]:
        """The tools the planner sees this turn: the selected skills' tools, not the mode mutex.

        Setup keeps the mode gate (the onboarding script must not drift). Otherwise the selector
        picks 1-3 skills from the words; the mode gate still runs at execution time as the
        permission check, but the planner is offered the union of the selected skills' tools, so
        "udhaar likho aur aata mangwao" reaches both tools in one breath.
        """
        all_docs = [ToolDoc(**doc) for doc in tools.tool_docs()]
        if setup_state is not None:
            offered = modes.tools_for(mode, [doc.name for doc in all_docs])
            return [doc for doc in all_docs if doc.name in offered]

        from app.agent.selector import select

        selection = select(transcript, last_skills=tuple(session.last_skills or ()))
        names = {tool for skill in selection.skills for tool in skill.tools}
        session.last_skills = [skill.name for skill in selection.skills]

        # Steer words ride along every turn: confirm/reject belong to whatever was read back last.
        names.update({"confirm", "reject", "help", "back_to_idle"})
        offered = modes.tools_for(mode, [doc.name for doc in all_docs])
        docs = [doc for doc in all_docs if doc.name in names and doc.name in offered]
        return docs or [doc for doc in all_docs if doc.name in offered]

    def _plan_turn(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        transcript: str,
        scene: str | None = None,
        setup_state: dict[str, Any] | None = None,
        opening: str | None = None,
    ) -> TurnResponse:
        mode = modes.Mode.SETUP if setup_state is not None else self.engine.mode(session)
        docs = self._docs_for_turn(
            mode=mode,
            session=session,
            transcript=transcript,
            setup_state=setup_state,
        )
        shop_context = shops.to_context(shop).model_dump()
        shop_context["mode"] = mode.value
        if session.cart:
            shop_context["cart"] = session.cart
        if setup_state is not None:
            shop_context["setup"] = setup_state
        started = time.monotonic()
        # What the camera saw rides along with the words, and only for this plan call: the frame is
        # described, never stored, so a later "yes" is about the proposal, not the picture.
        spoken = f"{transcript}\n\n[what the camera shows: {scene}]" if scene else transcript
        try:
            plan = self.reasoning.plan(
                transcript=spoken,
                language=session.language,
                tools=docs,
                shop_context=shop_context,
                history=session.history[:-1],
                active_skills=list(session.last_skills),
            )
        except ProviderError as exc:
            logger.warning("reasoning provider failed: %s", exc.message)
            self._record_usage(db, shop, transcript, None, started, error_code=getattr(exc, "code", "provider_error"))
            return self._respond(session, "error", messages.provider_failed(session.language), transcript, "provider_error")
        self._record_usage(db, shop, transcript, plan, started)

        if plan.tool is None:
            reply = plan.reply or opening or messages.empty_transcript(session.language)
            return self._respond(session, "answer", reply, transcript, data={"setup": setup_state} if opening else None)

        spec = tools.resolve(plan.tool)
        if spec is None:
            logger.warning("provider proposed unknown tool '%s'", plan.tool)
            reply = plan.reply or messages.generic_failure(session.language)
            return self._respond(session, "answer", reply, transcript)

        # The engine, not the model, decides what this moment may do. A tool outside the mode is
        # declined in words the owner understands, and nothing is written.
        if not self.engine.allows(mode, spec.name):
            logger.info("mode %s refused tool %s", mode.value, spec.name)
            return self._respond(
                session, "answer", self.engine.blocked_reply(mode, session.language), transcript, "mode_blocked", tool=spec.name
            )

        # confirm / reject / help / back_to_idle are not domain tools: they steer the conversation.
        handled = self._global_tool(db=db, shop=shop, session=session, spec=spec, transcript=transcript)
        if handled is not None:
            return handled

        try:
            args = spec.args_model.model_validate(plan.arguments)
        except Exception as exc:  # pydantic ValidationError
            logger.info("rejected arguments for %s: %s", spec.name, exc)
            return self._respond(
                session, "error", messages.unclear_arguments(session.language), transcript, "invalid_arguments", next_action="command"
            )

        ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session)
        try:
            missing = self._missing_payment_details(session, spec.name, args)
            if missing is not None:
                return self._respond(session, "answer", missing, transcript, tool=spec.name)
            if spec.requires_confirmation:
                proposal = spec.preflight(ctx, args) if spec.preflight else messages.confirmation_not_understood(session.language)
                row = self.engine.begin(
                    db, shop=shop, session=session, spec=spec, arguments=args.model_dump(), readback=proposal
                )
                session.pending = PendingIntent(
                    tool=spec.name,
                    arguments=args.model_dump(),
                    proposal=proposal,
                    transcript=transcript,
                    proposal_id=row.id,
                )
                return self._respond(session, "needs_confirmation", proposal, transcript, tool=spec.name)
            result = spec.run(ctx, args)
            chained = self._sale_ready_to_confirm(
                db=db, shop=shop, session=session, spec=spec, result=result, transcript=transcript
            )
            if chained is not None:
                return chained
        except MeghnaError as exc:
            return self._error(session, exc, transcript, tool=spec.name)
        except Exception:
            logger.exception("tool %s crashed", spec.name)
            return self._respond(session, "error", messages.generic_failure(session.language), transcript, "internal_error", tool=spec.name)

        return self._result(db, shop, session, result, transcript, tool=spec.name)

    def _sale_ready_to_confirm(
        self, *, db: Session, shop: Shop, session: SessionState, spec: Any, result: ToolResult, transcript: str
    ) -> TurnResponse | None:
        """Items and payment method said in one breath: park the bill and read it back, so the owner
        only has to say "haan". Nothing is written before that confirmation."""
        if spec.name != "start_sale" or not isinstance(result.data, dict):
            return None
        payment_mode = result.data.get("payment_mode")
        if not result.data.get("cart") or not payment_mode:
            return None
        payment = tools.TOOLS["take_payment"]
        try:
            args = tools.TakePaymentArgs(
                payment_mode=payment_mode, customer_name=result.data.get("customer_name")
            )
            if self._missing_payment_details(session, "take_payment", args) is not None:
                return None
            ctx = ToolContext(
                db=db, shop=shop, language=session.language, transcript=transcript, session=session
            )
            readback = payment.preflight(ctx, args) if payment.preflight else ""
        except MeghnaError:
            # Credit needs a customer name: fall back to the sale reply and ask for the method.
            return None
        row = self.engine.begin(
            db, shop=shop, session=session, spec=payment, arguments=args.model_dump(), readback=readback
        )
        session.pending = PendingIntent(
            tool=payment.name,
            arguments=args.model_dump(),
            proposal=readback,
            transcript=transcript,
            proposal_id=row.id,
        )
        return self._respond(session, "needs_confirmation", f"{result.reply} {readback}", transcript, tool=payment.name)

    def _resolve_pending(self, *, db: Session, shop: Shop, session: SessionState, transcript: str) -> TurnResponse:
        pending = session.pending
        assert pending is not None
        verdict = detect_confirmation(transcript)

        row = self.engine.row(db, shop.id, pending.proposal_id)
        if row is not None and (row.status != "pending" or self.engine.expired(row)):
            # The question fell off the shelf while the owner was away: it must not fire now.
            self.engine.abandon(db, row)
            session.pending = None
            session.proposal_id = None
            session.mode = modes.Mode.IDLE.value
            return self._respond(
                session, "cancelled", messages.proposal_expired(session.language), transcript, tool=pending.tool
            )

        if verdict is None:
            verdict = self._llm_verdict(db=db, shop=shop, session=session, transcript=transcript)
        if verdict is None:
            session.pending = pending
            return self._respond(session, "needs_confirmation", pending.proposal, transcript, tool=pending.tool)
        if verdict == "no":
            self.engine.reject(db, session, session.language)
            return self._respond(session, "cancelled", messages.sale_cancelled(session.language), transcript, tool=pending.tool)

        spec = tools.resolve(pending.tool)
        if spec is None:
            session.pending = None
            return self._respond(session, "error", messages.generic_failure(session.language), transcript, "tool_not_found")
        try:
            result, replayed = self.engine.apply(
                db,
                shop=shop,
                session=session,
                spec=spec,
                arguments=pending.arguments,
                transcript=transcript,
                proposal_id=pending.proposal_id,
            )
        except WriteInFlight:
            self.engine.abandon(db, row)
            session.pending = None
            session.proposal_id = None
            session.mode = modes.Mode.IDLE.value
            return self._respond(session, "answer", messages.already_applied(session.language), transcript, tool=pending.tool)
        except MeghnaError as exc:
            self.engine.abandon(db, row)
            session.pending = None
            session.proposal_id = None
            session.mode = modes.Mode.IDLE.value
            return self._error(session, exc, transcript, tool=pending.tool)
        except Exception:
            logger.exception("confirming %s crashed", pending.tool)
            self.engine.abandon(db, row)
            session.pending = None
            session.proposal_id = None
            session.mode = modes.Mode.IDLE.value
            return self._respond(
                session, "error", messages.generic_failure(session.language), transcript, "internal_error", tool=pending.tool
            )

        if not isinstance(result, ToolResult):
            stored = result or {}
            result = ToolResult(
                reply=stored.get("reply", ""), data=stored.get("data"), status=stored.get("status", "saved")
            )
        self.engine.finish(db, session, row, pending.tool, result)
        return self._result(db, shop, session, result, transcript, tool=pending.tool, replayed=replayed)

    def _global_tool(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        spec: tools.ToolSpec,
        transcript: str,
    ) -> TurnResponse | None:
        """The four tools every mode offers. They steer the conversation rather than write."""
        if spec.name == "confirm":
            if session.pending is not None:
                return self._resolve_pending(db=db, shop=shop, session=session, transcript=transcript)
            if session.mode == modes.Mode.SALE.value and session.cart:
                read = tools.resolve("read_total")
                if read is not None:
                    result = read.run(
                        tools.ToolContext(
                            db=db, shop=shop, language=session.language, transcript=transcript, session=session
                        ),
                        tools.NoArgs(),
                    )
                    return self._result(db, shop, session, result, transcript, tool="read_total")
            return self._respond(
                session, "answer", messages.confirmation_not_understood(session.language), transcript, tool="confirm"
            )
        if spec.name == "reject":
            if session.mode == modes.Mode.INBOX.value:
                result = spec.run(
                    tools.ToolContext(
                        db=db, shop=shop, language=session.language, transcript=transcript, session=session
                    ),
                    tools.InboxItemArgs(),
                )
                return self._result(db, shop, session, result, transcript, tool="reject")
            if session.cart:
                cancelled = tools.resolve("cancel_sale")
                if cancelled is not None:
                    result = cancelled.run(
                        tools.ToolContext(
                            db=db, shop=shop, language=session.language, transcript=transcript, session=session
                        ),
                        tools.NoArgs(),
                    )
                    return self._result(db, shop, session, result, transcript, tool="cancel_sale")
            return self._respond(
                session, "answer", messages.sale_cancelled(session.language), transcript, tool="reject"
            )
        return None

    def _llm_verdict(self, *, db: Session, shop: Shop, session: SessionState, transcript: str) -> str | None:
        """The word lists did not settle a yes or no; ask the model once, and only for that."""
        docs = [
            ToolDoc(name="confirm", description="The owner agrees to what was just read back.", parameters={}),
            ToolDoc(name="reject", description="The owner does not agree, or wants to drop it.", parameters={}),
        ]
        started = time.monotonic()
        try:
            plan = self.reasoning.plan(
                transcript=f"{transcript}\n\n[the assistant just read back: {session.pending.proposal}]"
                if session.pending
                else transcript,
                language=session.language,
                tools=docs,
                shop_context=shops.to_context(shop).model_dump(),
                history=session.history[-2:-1],
            )
        except ProviderError as exc:
            logger.warning("confirmation fallback failed: %s", exc.message)
            self._record_usage(db, shop, transcript, None, started, error_code="provider_error")
            return None
        self._record_usage(db, shop, transcript, plan, started)
        if plan.tool in {"confirm", "reject"}:
            return "yes" if plan.tool == "confirm" else "no"
        return None

    def _error(self, session: SessionState, exc: MeghnaError, transcript: str, *, tool: str | None) -> TurnResponse:
        language = session.language
        if isinstance(exc, AmbiguousProduct):
            return self._respond(
                session, "answer", messages.ambiguous_product(names=exc.names, language=language), transcript, exc.code, tool=tool
            )
        if isinstance(exc, ProductNotFound):
            return self._respond(
                session, "error", messages.product_not_found(exc.query, language), transcript, exc.code, tool=tool
            )
        if isinstance(exc, InsufficientStock):
            return self._respond(
                session,
                "error",
                messages.insufficient_stock(exc.item, exc.have, exc.want, exc.unit, language),
                transcript,
                exc.code,
                tool=tool,
            )
        if isinstance(exc, InvalidQuantity):
            return self._respond(session, "error", messages.invalid_input(language), transcript, exc.code, tool=tool)
        if isinstance(exc, CustomerNotFound):
            return self._respond(
                session, "error", messages.customer_not_found(exc.name, language), transcript, exc.code, tool=tool
            )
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
        if isinstance(exc, CashShort):
            return self._respond(
                session,
                "answer",
                messages.cash_short(
                    total_paise=exc.total_paise,
                    received_paise=exc.received_paise,
                    short_paise=exc.total_paise - exc.received_paise,
                    language=language,
                ),
                transcript,
                exc.code,
                tool=tool,
            )
        if isinstance(exc, OrderNotFound):
            spoken = exc.spoken or messages.order_not_found(exc.name, language)
            return self._respond(session, "error", spoken, transcript, exc.code, tool=tool)
        if isinstance(exc, SupplierNotFound):
            spoken = exc.spoken or messages.supplier_not_found(exc.name, language)
            return self._respond(session, "error", spoken, transcript, exc.code, tool=tool)
        if isinstance(exc, SetupNeedsStock):
            return self._respond(session, "answer", messages.setup_needs_stock(language), transcript, exc.code, tool=tool)
        if isinstance(exc, SupplierOverpaid):
            return self._respond(
                session,
                "error",
                messages.supplier_overpaid(exc.supplier, exc.due_paise, session.language),
                transcript,
                exc.code,
                tool=tool,
            )
        logger.warning("domain error %s: %s", exc.code, exc.message)
        return self._respond(session, "error", messages.generic_failure(language), transcript, exc.code, tool=tool)

    def _result(
        self,
        db: Session,
        shop: Shop,
        session: SessionState,
        result: ToolResult,
        transcript: str,
        *,
        tool: str,
        replayed: bool = False,
    ) -> TurnResponse:
        if result.status == "saved":
            summary = str(result.data.get("summary") or result.reply)[:300]
            try:
                audit.record(db, shop, tool=tool, status="saved", summary=summary, transcript=transcript)
            except Exception:  # the write already happened; a failed audit row must not hide it
                logger.exception("audit write failed for %s", tool)
            if not replayed:
                # The outbox row is part of the same request as the write, so the back office can
                # never see a sale that did not commit, and never miss one that did.
                try:
                    emit(db, shop_id=shop.id, event_type=tool, payload={"tool": tool, "data": result.data or {}})
                    db.commit()
                except Exception:
                    logger.exception("outbox write failed for %s", tool)
                    db.rollback()
        # Setup turns carry their own next question ("what else is on the shelf?"), so the generic
        # "anything else?" would talk over the onboarding script.
        if tool in modes.MODE_ENTRY_TOOLS:
            session.mode = modes.after_tool(self.engine.mode(session), tool).value
        next_action = "command" if (result.data or {}).get("setup") else None
        return self._respond(session, result.status, result.reply, transcript, tool=tool, data=result.data, next_action=next_action)

    def _record_usage(
        self,
        db: Session,
        shop: Shop,
        transcript: str,
        plan: Plan | None,
        started: float,
        error_code: str | None = None,
    ) -> None:
        """Routed turns record themselves; single-provider and mock turns are recorded here."""
        if self.reasoning.name == "routed":
            return
        provider = self.reasoning.name
        model = {
            "azure": self.settings.azure_text_deployment,
            "cerebras": self.settings.cerebras_text_model,
        }.get(provider, "local")
        tokens_in = max(24, (len(transcript) + 600) // 4)
        tokens_out = max(8, len(json.dumps(plan.model_dump(mode="json"))) // 4) if plan else 0
        model_router.record_local_call(
            db,
            provider="mock" if provider == "mock" else provider,
            model=model,
            task="plan",
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=int((time.monotonic() - started) * 1000),
            ok=plan is not None,
            error_code=error_code,
            shop_id=shop.id,
        )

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
        next_action: NextAction | None = None,
    ) -> TurnResponse:
        if status in ("answer", "saved", "cancelled", "closed", "error"):
            session.remember("assistant", reply, self.settings.max_turn_history)
        # Every finished job is followed by "anything else?", so the worker can just say "no" and the
        # assistant stops listening. A pending confirmation asks its own yes/no question, and a turn
        # that already told the worker to speak next does not need a second question.
        followup = (
            messages.anything_else(session.language)
            if status in ("answer", "saved", "cancelled", "error")
            and next_action != "command"
            and not (data or {}).get("camera")
            else None
        )
        if next_action is None:
            next_action = "sleep" if status == "closed" else "followup"
        return TurnResponse(
            session_id=session.id,
            status=status,
            reply=reply,
            transcript=transcript,
            language=session.language,
            tool=tool,
            data=data,
            error_code=error_code,
            followup=followup,
            next=next_action,
            camera=(data or {}).get("camera"),
            trace=self._trace(session, tool=tool, status=status),
        )

    def _trace(self, session: SessionState, *, tool: str | None, status: TurnStatus) -> dict[str, Any]:
        """The short story of the turn, rendered in the app's thinking panel."""
        last = getattr(self.reasoning, "last", None) or {}
        memory = working_memory()
        # A first-run question can be answered from the setup script alone, without a model call.
        model = last.get("model") or ("rules" if self.reasoning.name == "routed" else self.settings.reasoning_provider)
        return {
            "model": model,
            "provider": last.get("provider") or self.reasoning.name,
            "task": last.get("task"),
            "latency_ms": last.get("latency_ms"),
            "fallbacks": last.get("fallbacks") or [],
            "tool": tool or "none",
            "status": status,
            "memory": memory.backend,
            "history": len(session.history),
            "pending": session.pending.tool if session.pending else None,
            "speech": self._speech_name(),
        }

    def _speech_name(self) -> str:
        choice = self.settings.speech_provider
        if choice == "auto":
            return "sarvam" if self.settings.sarvam_api_key else "mock"
        return choice


def language_of(value: str | None, fallback: Language = "hi") -> Language:
    return value if value in ("hi", "mr", "en") else fallback  # type: ignore[return-value]
