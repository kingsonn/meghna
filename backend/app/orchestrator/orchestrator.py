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
import re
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
from app.agent import slots
from app.engine.idempotency import WriteInFlight, emit
from app.memory import working_memory
from app.models import Event, Shop
from app.orchestrator import tools
from app.orchestrator.choice import pick as pick_choice
from app.orchestrator.session_manager import PendingClarification, PendingIntent, SessionState
from app.orchestrator.tools import ToolContext, ToolResult
from app.providers.base import Plan, PlanStep, ReasoningProvider, ToolDoc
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
    ShopClosed,
    SupplierNotFound,
    SupplierOverpaid,
)
from app.services.setup import SetupNeedsStock

logger = logging.getLogger(__name__)

YES_WORDS = ("haan", "han", "ha", "haa", "yes", "yeah", "ok", "okay", "theek", "thik", "sahi", "save",
             "kar do", "kardo", "confirm", "हाँ", "हां", "ठीक", "सही", "हो", "बरोबर", "करा", "जी")
NO_WORDS = ("nahi", "nahin", "no", "cancel", "mat", "radd", "galti", "नहीं", "नाही", "रद्द", "मत")

# Conversation steering, not work: offered in every mode and handled before any tool queue runs.
GLOBAL_TOOL_NAMES = ("confirm", "reject", "help", "back_to_idle")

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


# Naming the shop turns a "band kar do" into the counter's close of day, not the assistant going quiet.
COUNTER_WORDS = ("dukaan", "dukan", "shop", "store", "दुकान", "दुकानदार", "होलसेल")


def detect_closing(text: str) -> bool:
    """True when a short utterance is the worker wrapping up, so the assistant should go quiet."""
    cleaned = " ".join(text.lower().split()).strip(" .!?।")
    if not cleaned:
        return False
    if any(word in cleaned for word in COUNTER_WORDS):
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
            self._sync_sale_draft(db=db, shop=shop, session=session, response=response)
            return self._mention_inbox(db=db, shop=shop, session=session, response=response)

    def _sync_sale_draft(
        self, *, db: Session, shop: Shop, session: SessionState, response: TurnResponse
    ) -> None:
        """The open bill also lives on the shop, so a lost session row or a second phone keeps it."""
        from app.agent import drafts

        if session.cart:
            drafts.put(db, shop.id, "sale", {"cart": session.cart})
            return
        if response.tool == "take_payment":
            drafts.mark(db, shop.id, "sale", "confirmed")
        elif response.tool in {"cancel_sale", "clear_cart"}:
            drafts.mark(db, shop.id, "sale", "cancelled")

    def _restore_sale_draft(self, *, db: Session, shop: Shop, session: SessionState) -> None:
        """A bill this shop had open comes back when the session lost it, but never a stale one."""
        from app.agent import drafts

        if session.cart or session.mode != modes.Mode.SALE.value:
            return
        row = drafts.get_open(db, shop.id, "sale")
        if row is None:
            return
        updated = row.updated_at.timestamp() if row.updated_at else time.time()
        if time.time() - updated >= self.CART_TTL_SECONDS:
            drafts.mark(db, shop.id, "sale", "expired")
            return
        cart = list((row.payload or {}).get("cart") or [])
        if cart:
            session.cart = cart
            session.cart_at = updated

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
        if setup.needs_setup(db, shop):
            return self._park_setup_scan(db=db, shop=shop, session=session, scan=scan, transcript=transcript)
        return self._park_catalog(db=db, shop=shop, session=session, ctx=ctx, scan=scan, transcript=transcript)

    def _park_setup_scan(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        scan,
        transcript: str,
    ) -> TurnResponse:
        """A shelf photo on an empty shop: the lines join the setup queue, priced or not."""
        from app.agent import slots

        lines = [
            {"name": line.product_name, "quantity": line.quantity, "unit": line.unit_label or "pc",
             "price_paise": int(getattr(line, "mrp_paise", 0) or 0)}
            for line in scan.items
        ]
        payload = slots.merge(db, shop.id, lines, source="camera")
        state = setup.context(db, shop, session.language)
        seen = messages.setup_batch_seen(count=len(payload["items"]), language=session.language)
        return self._slot_reply(
            db=db, shop=shop, session=session, transcript=transcript, state=state, prefix=seen
        )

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
        self._restore_sale_draft(db=db, shop=shop, session=session)
        session.queued = len((session.plan_state or {}).get("steps") or [])

        session.remember("user", cleaned, self.settings.max_turn_history)

        # A read-back nobody answered must never fire late. Only a session that holds one can have a
        # stale proposal, so the sweep is skipped on every other turn (it used to be an UPDATE per
        # turn).
        if session.pending is not None:
            self.engine.sweep(db, shop.id)

        if session.pending is not None:
            # A correction to the setup queue wins over a read-back: "biscuit hata do" edits the
            # line, it does not reject the batch that was just read back.
            if setup.needs_setup(db, shop) and slots.load(db, shop.id)["items"]:
                edited = slots.edit(db, shop.id, cleaned, session.language)
                if edited:
                    self.engine.reject(db, session, session.language)
                    state = setup.context(db, shop, session.language)
                    return self._slot_reply(
                        db=db, shop=shop, session=session, transcript=cleaned, state=state, prefix=edited
                    )
            return self._resolve_pending(db=db, shop=shop, session=session, transcript=cleaned)

        resumed = self._resume_clarification(db=db, shop=shop, session=session, transcript=cleaned)
        if resumed is not None:
            return resumed

        # A shop with an empty catalogue cannot sell anything, so setup comes before every other
        # rule: the owner is walked from "nothing on the shelf" to "ready", and only then does the
        # normal bookkeeping brain answer.
        if setup.needs_setup(db, shop):
            if slots.load(db, shop.id)["items"]:
                # An ordinal correction lands on the queue before an answer is read into the open
                # question: "doosre item ka rate 28 karo" is an edit, not item 2's quantity.
                parked = session.pending_clarification
                edited = slots.edit(
                    db,
                    shop.id,
                    cleaned,
                    session.language,
                    parked_index=(
                        parked.item_index if parked and parked.draft_kind == slots.KIND else None
                    ),
                )
                if edited:
                    session.pending_clarification = None
                    state = setup.context(db, shop, session.language)
                    return self._slot_reply(
                        db=db, shop=shop, session=session, transcript=cleaned, state=state, prefix=edited
                    )
            return self._setup_turn(db=db, shop=shop, session=session, transcript=cleaned, scene=scene)

        brief = self._first_brief(db=db, shop=shop, session=session, transcript=cleaned)
        if brief is not None:
            return brief

        verdict = detect_confirmation(cleaned)
        words = len(cleaned.split())
        # "dukaan band kar do" names the counter: it is a command, even though it holds a yes-word.
        names_counter = any(word in cleaned for word in COUNTER_WORDS)
        # "48 kar do" is a new command, not a yes. Only short utterances steer the conversation:
        # "no" / "band karo" puts the assistant to sleep, "haan" wakes it for the next instruction.
        if words <= 5 and not names_counter:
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

        # One open question is filled by one short answer, with no model call: setup is a script,
        # not a chat, and a blind owner should not wait on a planner to say "bees rupaye".
        payload = slots.load(db, shop.id)
        if slots.pending(payload) is not None:
            handled, _ = slots.answer(db, shop.id, transcript, session.language)
            if handled:
                return self._slot_reply(db=db, shop=shop, session=session, transcript=transcript, state=state)

        # A correction to the queue is a command too: "biscuit hata do", "doosre wale ka rate 25".
        if payload["items"]:
            edited = slots.edit(db, shop.id, transcript, session.language)
            if edited:
                return self._slot_reply(
                    db=db, shop=shop, session=session, transcript=transcript, state=state, prefix=edited
                )

        # A vague "yeh sab samaan daal do" gets one fixed question, then a deterministic route to
        # the camera or back to the planner — never a model deciding how a blind owner will type.
        if payload.get("source_ask"):
            source = slots.source_of(transcript)
            if source is not None:
                payload["source_ask"] = False
                slots.save(db, shop.id, payload)
                if source == "camera":
                    return self._respond(
                        session, "answer", messages.setup_use_camera(session.language), transcript,
                        data={"setup": state, "camera": "catalog"}, next_action="command",
                    )
                return self._respond(
                    session, "answer", messages.setup_ask_by_voice(session.language), transcript,
                    data={"setup": state}, next_action="command",
                )
        if not payload["items"] and slots.wants_source(transcript):
            payload["source_ask"] = True
            slots.save(db, shop.id, payload)
            return self._respond(
                session, "answer", messages.setup_ask_source(session.language), transcript,
                data={"setup": state, "camera_choice": True}, next_action="command",
            )

        # "save kar do aur dukaan chalu kar do" is itself the yes: commit the batch and open the
        # counter in one turn, so the owner never has to remember a second confirmation.
        if slots.complete(payload) and self._wants_commit(transcript):
            return self._commit_setup(db=db, shop=shop, session=session, transcript=transcript, state=state)

        # A close command mid-setup is read back with what is still unfinished, then confirmed.
        if self._wants_close(transcript):
            return self._park_close(db=db, shop=shop, session=session, transcript=transcript, state=state)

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

        response = self._plan_turn(
            db=db,
            shop=shop,
            session=session,
            transcript=transcript,
            scene=scene,
            setup_state=state,
            opening=opening,
        )
        return self._with_slot_question(db=db, shop=shop, session=session, response=response)

    def _slot_reply(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        transcript: str,
        state: dict[str, Any],
        prefix: str | None = None,
    ) -> TurnResponse:
        """Answer from the queue: the next question, or the batch read-back that parks the write."""
        from app.agent import slots
        from app.orchestrator.tools import TOOLS

        payload = slots.load(db, shop.id)
        if not payload["items"]:
            return self._respond(
                session, "answer", messages.setup_needs_stock(session.language), transcript,
                data={"setup": state}, next_action="command",
            )
        if not slots.complete(payload):
            question = slots.ask_next(db, shop.id, session.language)
            text = " ".join(part for part in (prefix, question) if part)
            ask = slots.load(db, shop.id)["ask"]
            if ask:
                # Record whose question is open, so an ordinal ("doosra") or a bare "rate 28 karo"
                # lands on that item whether the queue or the planner answers next.
                session.pending_clarification = PendingClarification(
                    tool="",
                    arguments={},
                    question=text,
                    field=ask["field"],
                    draft_kind=slots.KIND,
                    item_index=ask["item"],
                )
            return self._respond(
                session, "answer", text, transcript, data={"setup": state}, next_action="command"
            )

        priced = slots.priced_items(payload)
        spec = TOOLS["setup_add_stock"]
        args = spec.args_model(items=priced)
        readback = messages.read_back_setup_stock(items=priced, language=session.language)
        row = self.engine.begin(
            db, shop=shop, session=session, spec=spec, arguments=args.model_dump(), readback=readback
        )
        session.pending = PendingIntent(
            tool=spec.name,
            arguments=args.model_dump(),
            proposal=readback,
            transcript=transcript,
            proposal_id=row.id,
        )
        reply = " ".join(part for part in (prefix, readback) if part)
        return self._respond(
            session, "needs_confirmation", reply, transcript, tool=spec.name, data={"setup": state}
        )

    def _with_slot_question(
        self, *, db: Session, shop: Shop, session: SessionState, response: TurnResponse
    ) -> TurnResponse:
        """A question mid-sentence is answered by the planner; the queue's question rides along."""
        from app.agent import slots

        if response.status not in ("answer", "saved"):
            return response
        payload = slots.load(db, shop.id)
        if not payload["items"] or slots.complete(payload):
            return response
        question = slots.ask_next(db, shop.id, session.language)
        if question and question not in response.reply:
            response.reply = f"{response.reply} {question}"
        return response

    @staticmethod
    def _wants_commit(transcript: str) -> bool:
        lowered = transcript.lower()
        if any(word in lowered for word in ("band", "बंद", "बंध")):
            return False
        return setup.detect_finish(transcript) or any(
            word in lowered for word in ("save", "chalu", "shuru", "start", "khol", "finish", "ho gaya", "ready", "सेव")
        )

    @staticmethod
    def _wants_close(transcript: str) -> bool:
        lowered = transcript.lower()
        return any(
            phrase in lowered
            for phrase in ("dukaan band", "dukan band", "shop close", "close the shop", "दुकान बंद", "दुकान बंध")
        )

    def _commit_setup(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        transcript: str,
        state: dict[str, Any],
    ) -> TurnResponse:
        """One explicit command commits the priced queue and opens the counter, atomically enough:
        both writes are audited in this turn, and a crash between them leaves the queue intact."""
        ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session)
        payload = slots.load(db, shop.id)
        priced = slots.priced_items(payload)
        add_spec = tools.TOOLS["setup_add_stock"]
        added = add_spec.run(ctx, add_spec.args_model(items=priced))
        self._record_write(db, shop, session, added, transcript, tool=add_spec.name)
        finish_spec = tools.TOOLS["setup_finish"]
        finished = finish_spec.run(ctx, finish_spec.args_model())
        self._record_write(db, shop, session, finished, transcript, tool=finish_spec.name)
        slots.clear(db, shop.id)
        session.mode = modes.Mode.IDLE.value
        session.pending = None
        session.proposal_id = None
        return self._respond(
            session,
            "saved",
            messages.setup_draft_done(items_count=len(priced), language=session.language),
            transcript,
            tool="setup_finish",
            data={"setup": setup.context(db, shop, session.language)},
        )

    def _offer_open(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        transcript: str,
        refusal: str,
    ) -> TurnResponse:
        """A closed counter asks "shall I open it?" and parks that open, so "haan" is enough."""
        spec = tools.TOOLS["open_shop"]
        row = self.engine.begin(db, shop=shop, session=session, spec=spec, arguments={}, readback=refusal)
        session.pending = PendingIntent(
            tool=spec.name, arguments={}, proposal=refusal, transcript=transcript, proposal_id=row.id
        )
        return self._respond(session, "needs_confirmation", refusal, transcript, tool=spec.name)

    def _park_close(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        transcript: str,
        state: dict[str, Any],
    ) -> TurnResponse:
        ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session)
        spec = tools.TOOLS["close_shop"]
        readback = spec.preflight(ctx, spec.args_model())
        row = self.engine.begin(
            db, shop=shop, session=session, spec=spec, arguments={}, readback=readback
        )
        session.pending = PendingIntent(
            tool=spec.name, arguments={}, proposal=readback, transcript=transcript, proposal_id=row.id
        )
        return self._respond(
            session, "needs_confirmation", readback, transcript, tool=spec.name, data={"setup": state}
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
        resumed = self._resume_clarification(db=db, shop=shop, session=session, transcript=transcript)
        if resumed is not None:
            return resumed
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

        if plan.steps:
            return self._run_steps(
                db=db, shop=shop, session=session, plan=plan, transcript=transcript, mode=mode
            )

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

        return self._run_tool(
            db=db, shop=shop, session=session, spec=spec, arguments=dict(plan.arguments), transcript=transcript
        )

    def _run_tool(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        spec: Any,
        arguments: dict[str, Any],
        transcript: str,
    ) -> TurnResponse:
        """Validate, park a read-back for a write, or run a read — the one path a tool takes."""
        try:
            args = spec.args_model.model_validate(arguments)
        except Exception as exc:  # pydantic ValidationError
            logger.info("rejected arguments for %s: %s", spec.name, exc)
            # Park instead of ending the turn: ask for the first missing field, keep the known args,
            # and retry the same tool when the worker answers.
            field = self._first_missing(spec, arguments)
            question = self._clarification_question(spec, session.language, field)
            session.pending_clarification = PendingClarification(
                tool=spec.name, arguments=dict(arguments), question=question, field=field
            )
            return self._respond(
                session,
                "error",
                question,
                transcript,
                "invalid_arguments",
                tool=spec.name,
                next_action="command",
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
        except tools.SetupNeedsPrice as exc:
            # A missing price is a question, not a failure: the queue has already parked the line.
            return self._respond(session, "answer", exc.message, transcript, tool=spec.name)
        except tools.PackSizeUnknown as exc:
            # One question, then the answer is remembered: "2 peti" needs a count exactly once.
            session.pending_clarification = PendingClarification(
                tool=spec.name,
                arguments={**arguments, "pack": exc.label},
                question=exc.message,
                field="pack_size",
            )
            return self._respond(session, "answer", exc.message, transcript, tool=spec.name)
        except ShopClosed as exc:
            # The refusal ends in a question, so the answer ("haan") must be enough to open the shop.
            return self._offer_open(
                db=db, shop=shop, session=session, transcript=transcript, refusal=exc.message
            )
        except AmbiguousProduct as exc:
            # Two products fit: ask which one, and keep the tool ready so "doosra wala" retries it
            # instead of making the owner repeat the whole sentence.
            fields = spec.args_model.model_fields
            field = next(
                (name for name, value in arguments.items() if value == exc.query and name in fields), None
            ) or next((name for name in ("product_name", "item_name", "customer_name") if name in fields), None)
            if field is not None:
                session.pending_clarification = PendingClarification(
                    tool=spec.name,
                    arguments=dict(arguments),
                    question=messages.ambiguous_product(names=exc.names, language=session.language),
                    field=field,
                    candidates=list(exc.names),
                )
            return self._error(session, exc, transcript, tool=spec.name)
        except MeghnaError as exc:
            return self._error(session, exc, transcript, tool=spec.name)
        except Exception:
            logger.exception("tool %s crashed", spec.name)
            return self._respond(session, "error", messages.generic_failure(session.language), transcript, "internal_error", tool=spec.name)

        return self._result(db, shop, session, result, transcript, tool=spec.name)

    def _first_missing(self, spec: Any, arguments: dict[str, Any]) -> str | None:
        """The single required field left blank, when exactly one is — the one to ask for."""
        blank = [
            name
            for name, info in spec.args_model.model_fields.items()
            if info.is_required() and arguments.get(name) in (None, "", [], {})
        ]
        return blank[0] if len(blank) == 1 else None

    def _clarification_question(self, spec: Any, language: Language, field: str | None = None) -> str:
        """Ask in the skill's own words for that field; never read pydantic's text aloud."""
        if field is not None:
            from app.agent import skills

            skill = skills.TOOLS.get(spec.name)
            ask = (skill.asks.get(spec.name) or {}) if skill else {}
            if ask.get(language):
                return ask[language]
        return messages.unclear_arguments(language)

    def _value_for(self, spec: Any, field: str, transcript: str) -> Any:
        """What the worker just said, read as the type of the empty slot."""
        info = spec.args_model.model_fields.get(field)
        if info is None:
            return None
        text = transcript.strip()
        if not text:
            return None
        if info.annotation is int:
            digits = re.findall(r"\d+", text)
            return int(digits[0]) if digits else None
        if info.annotation is float:
            numbers = re.findall(r"\d+(?:\.\d+)?", text)
            return float(numbers[0]) if numbers else None
        if info.annotation is str:
            return text[:200]
        return None

    def _resume_clarification(
        self, *, db: Session, shop: Shop, session: SessionState, transcript: str
    ) -> TurnResponse | None:
        """The answer to a parked question fills the empty slot and retries the same tool.

        Nothing is written here: the retry goes through the ordinary path, so a write still reads
        itself back and waits for "haan".
        """
        pending = session.pending_clarification
        if pending is None:
            return None
        if pending.draft_kind == slots.KIND:
            # The setup draft owns this answer: `_setup_turn` reads it, and clearing the record here
            # would lose the item the question is about.
            return None
        spec = tools.resolve(pending.tool) if pending.tool else None
        if spec is None or pending.field is None:
            session.pending_clarification = None
            return None
        if pending.candidates:
            # "doosra wala" answers the question the assistant just asked, by place in the list.
            chosen = pick_choice(transcript, pending.candidates)
            if chosen is None:
                return None
            arguments = {**pending.arguments, pending.field: chosen}
            try:
                spec.args_model.model_validate(arguments)
            except Exception:
                return None
            session.pending_clarification = None
            if not self.engine.allows(self.engine.mode(session), spec.name):
                return None
            return self._run_tool(
                db=db, shop=shop, session=session, spec=spec, arguments=arguments, transcript=transcript
            )
        value = self._value_for(spec, pending.field, transcript)
        if value is None:
            return None
        arguments = {**pending.arguments, pending.field: value}
        try:
            spec.args_model.model_validate(arguments)
        except Exception:
            return None
        session.pending_clarification = None
        mode = self.engine.mode(session)
        if not self.engine.allows(mode, spec.name):
            return self._respond(
                session, "answer", self.engine.blocked_reply(mode, session.language), transcript, "mode_blocked", tool=spec.name
            )
        return self._run_tool(
            db=db, shop=shop, session=session, spec=spec, arguments=arguments, transcript=transcript
        )

    def _run_steps(
        self, *, db: Session, shop: Shop, session: SessionState, plan: Plan, transcript: str, mode: modes.Mode
    ) -> TurnResponse:
        """A multi-intent turn: the queue runs in one loop, and a write parks the rest for "haan"."""
        from app.agent.executor import Executor

        queue: list[PlanStep] = []
        current = mode
        for step in plan.steps:
            if step.kind == "tool":
                spec = tools.resolve(step.tool or "")
                if spec is not None and spec.name in GLOBAL_TOOL_NAMES:
                    handled = self._global_tool(db=db, shop=shop, session=session, spec=spec, transcript=transcript)
                    return handled or self._respond(session, "answer", plan.reply or "", transcript)
                if spec is not None and not self.engine.allows(current, spec.name):
                    logger.info("mode %s refused tool %s in a queue", current.value, spec.name)
                    queue.append(PlanStep(kind="say", text=self.engine.blocked_reply(current, session.language)))
                    continue
                # A queue may open a sale and then add to it in one breath: the mode each step is
                # judged in is the one the step before it left behind.
                if spec is not None and spec.name in modes.MODE_ENTRY_TOOLS:
                    current = modes.after_tool(current, spec.name)
            queue.append(step)

        report = Executor(self.engine).run(
            db=db, shop=shop, session=session, plan=Plan(steps=queue), transcript=transcript
        )

        if report.parked and report.pending is not None:
            session.pending = report.pending
            # Keep the jobs that came after the write: "haan" finishes the sentence, it does not
            # drop half of it. The queue lives on the session row, so a reload resumes it too.
            rest = queue[int(report.parked_at or 0) + 1 :]
            session.plan_state = {"steps": [step.model_dump(mode="json") for step in rest]} if rest else None
            session.queued = len(rest)
            return self._respond(
                session, "needs_confirmation", report.spoken, transcript, tool=report.pending.tool
            )

        last = report.outcomes[-1] if report.outcomes else None
        if last is not None and last.kind == "repair" and last.tool:
            spec = tools.resolve(last.tool)
            step = next((s for s in queue if s.tool == last.tool), None)
            if spec is not None and step is not None:
                arguments = dict(step.arguments or {})
                field = self._first_missing(spec, arguments)
                question = self._clarification_question(spec, session.language, field)
                session.pending_clarification = PendingClarification(
                    tool=spec.name, arguments=arguments, question=question, field=field
                )
                return self._respond(
                    session, "error", question, transcript, "invalid_arguments", tool=spec.name, next_action="command"
                )

        wrote = False
        data: dict[str, Any] | None = None
        for outcome in report.outcomes:
            if outcome.kind in {"ran", "asked"} and outcome.data:
                data = outcome.data
            if outcome.kind == "ran" and outcome.tool:
                self._record_write(
                    db,
                    shop,
                    session,
                    ToolResult(reply=outcome.text, data=outcome.data, status=outcome.status),
                    transcript,
                    tool=outcome.tool,
                )
                wrote = wrote or outcome.status == "saved"

        status: TurnStatus = "saved" if wrote else "answer"
        return self._respond(session, status, report.spoken or plan.reply, transcript, tool=last.tool if last else None, data=data)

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
            session.plan_state = None  # the write is gone, so is the rest of the sentence
            session.queued = 0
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
            session.plan_state = None
            session.queued = 0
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
            session.plan_state = None  # the write is gone, so is the rest of the sentence
            session.queued = 0
            return self._respond(session, "answer", messages.already_applied(session.language), transcript, tool=pending.tool)
        except MeghnaError as exc:
            self.engine.abandon(db, row)
            session.pending = None
            session.proposal_id = None
            session.mode = modes.Mode.IDLE.value
            session.plan_state = None  # the write is gone, so is the rest of the sentence
            session.queued = 0
            return self._error(session, exc, transcript, tool=pending.tool)
        except Exception:
            logger.exception("confirming %s crashed", pending.tool)
            self.engine.abandon(db, row)
            session.pending = None
            session.proposal_id = None
            session.mode = modes.Mode.IDLE.value
            session.plan_state = None  # the write is gone, so is the rest of the sentence
            session.queued = 0
            return self._respond(
                session, "error", messages.generic_failure(session.language), transcript, "internal_error", tool=pending.tool
            )

        if not isinstance(result, ToolResult):
            stored = result or {}
            result = ToolResult(
                reply=stored.get("reply", ""), data=stored.get("data"), status=stored.get("status", "saved")
            )
        self.engine.finish(db, session, row, pending.tool, result)
        applied = self._result(db, shop, session, result, transcript, tool=pending.tool, replayed=replayed)
        return self._finish_queue(db=db, shop=shop, session=session, applied=applied, transcript=transcript)

    def _finish_queue(
        self, *, db: Session, shop: Shop, session: SessionState, applied: TurnResponse, transcript: str
    ) -> TurnResponse:
        """The write is done: run the steps it held back, and read back the whole sentence as one."""
        steps = (session.plan_state or {}).get("steps") or []
        session.plan_state = None
        session.queued = 0
        if not steps:
            return applied
        from app.agent.executor import Executor

        report = Executor(self.engine).run(
            db=db, shop=shop, session=session, plan=Plan(steps=[PlanStep(**step) for step in steps]), transcript=transcript
        )
        wrote = False
        for outcome in report.outcomes:
            if outcome.kind == "ran" and outcome.tool:
                self._record_write(
                    db,
                    shop,
                    session,
                    ToolResult(reply=outcome.text, data=outcome.data, status=outcome.status),
                    transcript,
                    tool=outcome.tool,
                )
                wrote = wrote or outcome.status == "saved"
        tail = report.spoken.strip()
        reply = f"{applied.reply} {tail}".strip() if tail else applied.reply
        if report.parked and report.pending is not None:
            rest = steps[int(report.parked_at or 0) + 1 :]
            session.pending = report.pending
            session.plan_state = {"steps": rest} if rest else None
            session.queued = len(rest)
            return self._respond(
                session, "needs_confirmation", reply, transcript, tool=report.pending.tool, data=applied.data
            )
        last = report.outcomes[-1] if report.outcomes else None
        status: TurnStatus = "saved" if (wrote or applied.status == "saved") else "answer"
        return self._respond(
            session,
            status,
            reply,
            transcript,
            tool=last.tool if last is not None else applied.tool,
            data=applied.data,
        )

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
            ToolDoc(name="confirm", description="The owner agrees to what was just read back.", arguments_schema={}),
            ToolDoc(name="reject", description="The owner does not agree, or wants to drop it.", arguments_schema={}),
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
        self._record_write(db, shop, session, result, transcript, tool=tool, replayed=replayed)
        next_action = "command" if (result.data or {}).get("setup") else None
        return self._respond(session, result.status, result.reply, transcript, tool=tool, data=result.data, next_action=next_action)

    def _record_write(
        self,
        db: Session,
        shop: Shop,
        session: SessionState,
        result: ToolResult,
        transcript: str,
        *,
        tool: str,
        replayed: bool = False,
    ) -> None:
        """Audit and outbox one committed write — used by the single-tool path and the queue."""
        if result.status == "saved":
            summary = str((result.data or {}).get("summary") or result.reply)[:300]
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
            "skills": list(session.last_skills),
            "queued": session.queued,
            "speech": self._speech_name(),
        }

    def _speech_name(self) -> str:
        choice = self.settings.speech_provider
        if choice == "auto":
            return "sarvam" if self.settings.sarvam_api_key else "mock"
        return choice


def language_of(value: str | None, fallback: Language = "hi") -> Language:
    return value if value in ("hi", "mr", "en") else fallback  # type: ignore[return-value]
