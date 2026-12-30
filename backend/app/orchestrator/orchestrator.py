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

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import messages, spoken
from app import formatting
from app.backoffice import inbox
from app.config import Settings
from app.db import turn_scope
from app.engine import Engine, modes
from app.agent import slots
from app import lexicon
from app.engine.idempotency import WriteInFlight, emit
from app.memory import working_memory
from app.models import Event, Shop
from app.orchestrator import tools
from app.orchestrator.choice import pick as pick_choice
from app.orchestrator.session_manager import PendingClarification, PendingIntent, SessionState
from app.orchestrator.tools import TOOLS, ToolContext, ToolResult
from app.providers.base import Plan, PlanStep, ReasoningProvider, ToolDoc
from app.routing import router as model_router
from app.schemas import Language, NextAction, TurnResponse, TurnStatus
from app.services import audit, customers, owners, setup, shops, units
from app.services.errors import (
    AmbiguousProduct,
    CashShort,
    CatalogueLocked,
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

# Conversation steering, not work: offered in every mode and handled before any tool queue runs.
GLOBAL_TOOL_NAMES = ("confirm", "reject", "help", "back_to_idle")

# The supplier inbox tools: a turn that used one has already said what the inbox holds.
INBOX_TOOLS = ("open_inbox", "next_item", "approve", "reject_inbox_item")


# The name the shopkeeper says to wake the assistant. It is stripped from any turn it slips into, so
# "Tara, do kilo cheeni" is a sale, not a mention of a person.
_WAKE = re.compile(
    r"^[\s,.:!?।॥…–—-]*(?:(?:hey|हे)\s+)?(?:taara|tara|तारा)(?=$|[\s,.:!?।॥…–—-])",
    re.IGNORECASE,
)


def strip_wake_word(text: str) -> str:
    """Keep names such as Tarak intact, and preserve Tara as a named customer."""
    match = _WAKE.match(text)
    if not match:
        return text
    rest = text[match.end():]
    if re.match(r"\s+(?:ke|ka|ki|को|के|का|की|च्या|ला|साठी)(?:\s|$)", rest, re.IGNORECASE):
        return text
    return rest.lstrip(" \t,.:!?।॥…–—-")


# Naming the shop turns a "band kar do" into the counter's close of day, not the assistant going quiet.
COUNTER_WORDS = lexicon.phrases("counter")


_PUNCTUATION = {ord(c): " " for c in ".,!?;:\"'`।॥…-–—()[]{}"}


def _unit_family(unit: str | None) -> str:
    """"kilo", "kg" and "kilogram" are one family; "dozen" and "pc" are not."""
    word = (unit or "").strip().lower()
    if not word:
        return ""
    measure = units.measure_factor(word)
    if measure is not None:
        return measure[0]
    label = units.pack_label(word)
    if label:
        return label
    fixed = units.fixed_factor(label or word)
    return fixed[1] if fixed else word


# The literal readers, imported from `app.spoken` so the offline provider and the orchestrator read
# a bare "haan" the same way. The planner is what decides meaning; these only catch a stated word.
detect_closing = spoken.detect_closing
detect_confirmation = spoken.detect_confirmation

# Tools that only mean something while a read-back waits for its answer. Offered with nothing
# parked they invite a command to be answered as a "yes" — "gud bech do" came back as confirm.
ANSWERS_A_READBACK = frozenset({"confirm", "reject"})

# A run of six digits however it is grouped and whatever script it is typed in (Latin "98123 45670",
# Devanagari "९८१२३ ४५६७०"): a phone number, which is a record's detail and not a remembered fact.
_PHONE_LIKE = re.compile(r"(?:\d[\s\-]?){6,}")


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
            pin_language(db, shop, session)
            supplier_number = self._supplier_number_turn(
                db=db, shop=shop, session=session, transcript=transcript
            ) or self._supplier_name_turn(
                db=db, shop=shop, session=session, transcript=transcript
            )
            if supplier_number is not None:
                response = supplier_number
            else:
                response = self._handle_turn(
                    db=db, shop=shop, session=session, transcript=transcript, scene=scene
                )
                if response.status == "answer" and self._supplier_number_waits(db, shop):
                    # The supplier's name is on the table and the number is the one thing missing:
                    # whatever else was asked is answered, then the number question closes the turn.
                    from app.agent import drafts

                    draft = drafts.payload_for(db, shop.id, "add_supplier")
                    ask = messages.supplier_phone_needed(
                        supplier=str(draft.get("name") or ""), language=session.language
                    )
                    if ask not in (response.reply or ""):
                        # The question closes the turn, so nothing follows it: "और कुछ चाहिए?"
                        # under a question is answered "नहीं", and that "नहीं" reads as a refusal.
                        response = response.model_copy(
                            update={"reply": f"{response.reply} {ask}".strip(), "followup": None}
                        )
            # A bill nobody has said how to settle keeps its question on the counter, but only while
            # it is a question: the cart must be a customer bill (an order draft's lines carry the
            # supplier, and an order is not paid by the customer), and a mode said on this breath or
            # already kept for this bill is an answer, not a reason to ask again. The question
            # follows the answer instead of pushing it off the screen.
            lines = session.cart or []
            is_order = any("supplier_id" in line or line.get("supplier_name") for line in lines)
            if (lines and not is_order and session.pending and session.pending.tool == "add_credit"
                    and response.status == "needs_confirmation" and self._heard_payment(session) not in {"cash", "upi"}):
                # A separate khata charge in the same sentence says nothing about how the bill was paid.
                session.turn_payment = session.bill_payment = None
                response = response.model_copy(update={
                    "reply": f"{response.reply} {messages.ask_payment_mode(session.language)}",
                    "followup": None,
                })
            if (lines and not is_order and session.pending and session.pending.tool == "send_order"
                    and self._heard_payment(session) is None):
                # Keep the supplier draft separate until the customer has paid. A cash answer
                # must not confirm a supplier dispatch.
                self.engine.reject(db, session, session.language)
                total = sum(int(line["quantity"]) * int(line["unit_price_paise"]) for line in lines)
                response = self._respond(
                    session, "answer",
                    messages.bill_lines_added(count=len(lines), total_paise=total, language=session.language),
                    transcript, tool="start_sale", data={"cart": lines, "total_paise": total},
                )
            if lines and not is_order and response.status == "answer" and self._heard_payment(session) is None:
                gate = messages.ask_payment_mode(session.language)
                if gate not in (response.reply or ""):
                    # A bill waiting on "cash or UPI?" asks one thing; the ear stays open for that
                    # answer instead of an "anything else?" whose "no" sounds like a cancellation.
                    response = response.model_copy(
                        update={
                            "reply": f"{response.reply} {gate}".strip(),
                            "followup": None,
                            "next_action": "command",
                        }
                    )
            if response.status == "saved" and (response.tool or "") in self.PAYMENT_TOOLS:
                self._close_bill(session)
                if session.supplier_cart and all(line.get("supplier_id") for line in session.supplier_cart):
                    order = self._order_ready_to_send(
                        db=db, shop=shop, session=session, spec=tools.TOOLS["draft_order"],
                        result=ToolResult(reply="", data={"lines": session.supplier_cart}), transcript=transcript,
                    )
                    if order is not None:
                        response = order.model_copy(update={
                            "reply": f"{response.reply} {order.reply}", "data": response.data,
                        })
            if session.cart:
                # The bill keeps the money words it was told; no bill means no mode to remember, so
                # the next customer is never paid with what this one said.
                session.bill_payment = session.turn_payment or session.bill_payment
            else:
                session.bill_payment = None
            session.turn_payment = None
            session.cart_at = time.time() if session.cart else None
            self._sync_sale_draft(db=db, shop=shop, session=session, response=response)
            response = self._offer_held(session=session, response=response)
            return self._mention_inbox(db=db, shop=shop, session=session, response=response)

    def _settle_held(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        applied: TurnResponse,
        transcript: str,
        settled_tool: str,
    ) -> TurnResponse:
        """One "haan" settles the whole breath it answers.

        "2 kg potatoes, 1 kg tomatoes, and 500 in Ramesh's khata" is read back as a bill plus a khata
        entry. The owner says one yes; both are written, instead of the khata being left behind for a
        second yes nobody knows to give.
        """
        held = session.pending_held
        if held and held.tool == settled_tool == "send_order":
            session.pending_held = None
        if held is None or held.proposal_id is None or held.tool == settled_tool:
            return applied
        if held.tool == "send_order":
            # A yes to a separate ledger entry cannot also dispatch an order.
            if not session.supplier_cart or not all(line.get("supplier_id") for line in session.supplier_cart):
                session.pending_held = None
            return applied
        session.pending_held = None
        paid = self._paid_customer(applied) if settled_tool == "record_payment" else ""
        if paid and self._charges_customer(held.tool, held.arguments, paid):
            # The owner said "reduce 700 from his khata" and the payment cleared it; a charge nobody
            # answered then put the same 700 straight back, and his balance never moved.
            logger.info("held %s dropped: the payment settled that khata", held.tool)
            return applied
        spec = tools.resolve(held.tool)
        row = self.engine.row(db, shop.id, held.proposal_id) if spec is not None else None
        if spec is None or row is None or row.status != "pending" or self.engine.expired(row):
            return applied
        try:
            result, _ = self.engine.apply(
                db,
                shop=shop,
                session=session,
                spec=spec,
                arguments=held.arguments,
                transcript=transcript,
                proposal_id=held.proposal_id,
            )
        except MeghnaError as exc:
            self.engine.abandon(db, row)
            logger.info("held %s could not be settled: %s", held.tool, exc)
            return applied
        if not isinstance(result, ToolResult):
            result = ToolResult(reply="", data=None, status="saved")
        self.engine.finish(db, session, row, held.tool, result)
        settled = self._result(db, shop, session, result, transcript, tool=held.tool)
        reply = f"{(applied.reply or '').strip()} {(settled.reply or '').strip()}".strip()
        return applied.model_copy(
            update={"reply": reply, "data": {**(applied.data or {}), **(settled.data or {})}}
        )

    def _offer_held(self, *, session: SessionState, response: TurnResponse) -> TurnResponse:
        """Ask again the read-back the owner talked past, once, right after they talked past it.

        The park was held aside instead of repeated when a new command arrived ("add 200 to Ramesh's
        khata"). After that command is answered, the question they still owe an answer to is asked
        once more, with the draft as it stands now, so a "haan" sends what is on the screen.

        Once is the limit: a read-back that has been talked past a second time is dropped, not asked
        again. Without this every later turn carried the same sentence ("put 700 rupees on John
        Cena's khata") and the first "haan" for something else wrote it.
        """
        held = session.pending_held
        if held is None or session.pending is not None:
            return response
        if response.status not in {"saved", "answer"} or (response.tool or "") in {"send_order", "draft_order"}:
            return response
        session.pending_held = None
        if held.reoffered:
            logger.info("held %s dropped: talked past twice", held.tool)
            return response
        refreshed = self._with_the_current_draft(session=session, pending=held)
        refreshed = refreshed.model_copy(update={"reoffered": True})
        session.pending = refreshed
        session.proposal_id = refreshed.proposal_id
        reply = (response.reply or "").strip()
        if refreshed.proposal and refreshed.proposal not in reply:
            reply = f"{reply} {refreshed.proposal}".strip()
        return response.model_copy(
            update={"reply": reply, "status": "needs_confirmation", "followup": None}
        )

    @staticmethod
    def _paid_customer(applied: TurnResponse) -> str:
        """The customer a saved payment cleared, or "" when this turn was not one."""
        return str(((applied.data or {}).get("credit_payment") or {}).get("customer_name") or "")

    @staticmethod
    def _charges_customer(tool: str, arguments: dict, name: str) -> bool:
        """True for a khata charge on the customer a payment just cleared, in either script."""
        if tool != "add_credit":
            return False
        said = spoken.name_key(str(arguments.get("customer_name") or ""))
        return bool(said) and said == spoken.name_key(name)

    @staticmethod
    def _with_the_current_draft(*, session: SessionState, pending: PendingIntent) -> PendingIntent:
        """An order read-back follows the draft: an edit changed the lines, not the question."""
        if pending.tool not in {"send_order", "draft_order"} or not session.supplier_cart:
            return pending
        lines = [
            f"{line.get('product_name', '')} {formatting.spoken_count(int(line.get('quantity') or 0), session.language)}"
            for line in session.supplier_cart
        ]
        total = sum(int(line.get("unit_price_paise") or 0) * int(line.get("quantity") or 0) for line in session.supplier_cart)
        names = {str(line.get("supplier_name") or "") for line in session.supplier_cart}
        supplier = names.pop() if len(names) == 1 else ""
        return pending.model_copy(
            update={
                "proposal": messages.read_back_draft_order(
                    supplier=supplier, lines=lines, total_paise=total, language=session.language
                )
            }
        )

    @staticmethod
    def _close_bill(session: SessionState) -> None:
        """A paid bill is over: the cart, the customer and the parked step belong to it, not the next.

        Without this the counter kept the finished bill's lines and customer, so the next customer's
        "teen pen" was added to the previous customer's notebook.
        """
        session.cart = []
        session.cart_at = None
        session.bill_customer = None
        session.bill_payment = None
        session.turn_payment = None
        session.pending = None
        session.pending_held = None
        session.proposal_id = None
        session.plan_state = None
        session.queued = 0
        session.mode = "IDLE"

    def _sync_sale_draft(
        self, *, db: Session, shop: Shop, session: SessionState, response: TurnResponse
    ) -> None:
        """The open bill also lives on the shop, so a lost session row or a second phone keeps it."""
        from app.agent import drafts

        if session.cart and any("supplier_id" in line for line in session.cart):
            return
        if session.cart:
            drafts.put(db, shop.id, "sale", {"cart": session.cart})
            return
        # An empty cart is no open bill: whatever emptied it — a payment, a close, a clear — the
        # draft must not survive to be restored and billed a second time.
        if response.tool in {"cancel_sale", "clear_cart"}:
            drafts.mark(db, shop.id, "sale", "cancelled")
        elif response.tool is not None:
            drafts.mark(db, shop.id, "sale", "confirmed")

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
        cart = [line for line in (row.payload or {}).get("cart") or [] if "supplier_id" not in line]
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

        pin_language(db, shop, session)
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
        if purpose == "supplier_card":
            return self._park_supplier_card(db=db, shop=shop, session=session, ctx=ctx, scan=scan, transcript=transcript)
        if purpose == "supplier_bill":
            return self._park_supplier_bill(db=db, shop=shop, session=session, scan=scan, transcript=transcript)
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
        """A photo suggests counts and names. Only the owner sets the price."""
        from app.agent import slots

        lines = [
            {"name": line.product_name, "quantity": line.quantity, "unit": line.unit_label or "pc",
             "price_paise": 0}
            for line in scan.items
        ]
        if session.pending and session.pending.tool in {"setup_add_stock", "setup_finish"}:
            self.engine.reject(db, session, session.language)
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

    def _supplier_number_turn(
        self, *, db: Session, shop: Shop, session: SessionState, transcript: str
    ) -> TurnResponse | None:
        """Half a supplier number was said out loud, or the name is waiting for its number.

        A number read off a slip is often said in two breaths, and the shop is in the middle of one
        job: those digits belong to the supplier being added, so they are read back and the rest is
        asked for digit by digit. Any other turn is answered after the number question, never
        instead of it.
        """
        from app.agent import drafts
        from app.providers.whatsapp import normalize_phone

        draft = drafts.payload_for(db, shop.id, "add_supplier")
        name = str(draft.get("name") or "").strip()
        if not name or draft.get("phone"):
            return None
        said = re.sub(r"[\s.,+\-()]", "", transcript)
        if not said.isdigit():
            return None
        partial = str(draft.get("phone_partial") or "") + said
        if len(partial) < 10:
            drafts.put(db, shop.id, "add_supplier", {**draft, "phone_partial": partial})
            db.commit()
            return self._respond(
                session,
                "answer",
                messages.supplier_number_partial(
                    heard=partial, remaining=10 - len(partial), language=session.language
                ),
                transcript,
                next_action="followup",
            )
        phone = normalize_phone(partial)
        arguments = {"name": name, "phone": phone, "notes": str(draft.get("notes") or "")}
        readback = messages.supplier_readback(supplier=name, phone=phone, language=session.language)
        row = self.engine.begin(
            db, shop=shop, session=session, spec=TOOLS["add_supplier"], arguments=arguments, readback=readback
        )
        session.pending = PendingIntent(
            tool="add_supplier",
            arguments=arguments,
            proposal=readback,
            transcript=transcript,
            proposal_id=row.id,
        )
        return self._respond(session, "needs_confirmation", readback, transcript, tool="add_supplier")

    def _supplier_name_turn(
        self, *, db: Session, shop: Shop, session: SessionState, transcript: str
    ) -> TurnResponse | None:
        """A fuller name said over a parked supplier is the same supplier, said better.

        "Patel" was read back and the owner answered "Patel Wholesale". A parked write refuses a
        changed field (that rule is right for a price), so the shop saved "Patel" — the name it had
        already been told was incomplete. A name that extends the parked one is read back again.
        """
        pending = session.pending
        if pending is None or pending.tool != "add_supplier":
            return None
        name = str((pending.arguments or {}).get("name") or "").strip()
        said = " ".join(transcript.strip(" .।!?").split())
        if not name or not said or len(said.split()) > 5 or any(ch.isdigit() for ch in said):
            return None
        if spoken.is_bare_yes(said) or spoken.detect_confirmation(said) == "no" or said.endswith("?"):
            return None
        if said.lower() == name.lower() or not said.lower().startswith(name.lower()):
            return None
        arguments = {**(pending.arguments or {}), "name": said}
        spec = TOOLS["add_supplier"]
        try:
            spec.args_model.model_validate(arguments)
        except Exception:
            return None
        readback = messages.supplier_readback(
            supplier=said, phone=str(arguments.get("phone") or ""), language=session.language
        )
        row = self.engine.begin(
            db, shop=shop, session=session, spec=spec, arguments=arguments, readback=readback
        )
        session.pending = PendingIntent(
            tool="add_supplier", arguments=arguments, proposal=readback, transcript=transcript, proposal_id=row.id
        )
        return self._respond(session, "needs_confirmation", readback, transcript, tool="add_supplier")

    def _supplier_number_waits(self, db: Session, shop: Shop) -> bool:
        """Whether a supplier's name is on the table with no number to reach them at yet."""
        from app.agent import drafts

        draft = drafts.payload_for(db, shop.id, "add_supplier")
        return bool(str(draft.get("name") or "").strip()) and not draft.get("phone")

    def _park_supplier_card(
        self,
        *,
        db: Session,
        shop: Shop,
        session,
        ctx: ToolContext,
        scan,
        transcript: str,
    ) -> TurnResponse:
        """A visiting card: the strict gate still applies, so no number means no supplier."""
        from app.orchestrator.session_manager import PendingIntent
        from app.orchestrator.tools import TOOLS
        from app.providers.whatsapp import normalize_phone

        name = (scan.supplier_name or scan.firm_name or "").strip()
        phone = (scan.phone or "").strip()
        if not name and not normalize_phone(phone):
            return self._respond(session, "answer", messages.camera_unclear("supplier_card", session.language), transcript)
        if not name or not normalize_phone(phone):
            # Half a card is a question, not a supplier: the half that was read is kept and the other
            # half is asked for, so the next breath ("9820112345", "Patel Wholesale") finishes it
            # instead of the whole card being read out again or the tool refusing a five-digit phone.
            if name:
                wanted, ask = "phone", messages.supplier_phone_needed(supplier=name, language=session.language)
                arguments = {"name": name}
            else:
                wanted, ask = "name", messages.supplier_name_needed(phone=phone, language=session.language)
                arguments = {"phone": normalize_phone(phone) or phone}
            if session.pending_clarification is None:
                session.pending_clarification = PendingClarification(
                    tool="add_supplier",
                    field=wanted,
                    arguments=arguments,
                    question=ask,
                )
            return self._respond(session, "answer", ask, transcript, data={"supplier_card": scan.model_dump()})
        readback = messages.supplier_readback(supplier=name, phone=phone, language=session.language)
        spec = TOOLS["add_supplier"]
        arguments = {"name": name, "phone": phone, "notes": (scan.firm_name or scan.address or "").strip()}
        row = self.engine.begin(
            db, shop=shop, session=session, spec=spec, arguments=arguments, readback=readback
        )
        session.pending = PendingIntent(
            tool="add_supplier",
            arguments=arguments,
            proposal=readback,
            transcript=transcript,
            proposal_id=row.id,
        )
        return self._respond(
            session,
            "needs_confirmation",
            readback,
            transcript,
            tool="add_supplier",
            data={"supplier_scan": scan.model_dump()},
        )

    def _park_supplier_bill(
        self, *, db: Session, shop: Shop, session, scan, transcript: str
    ) -> TurnResponse:
        """A bill photo: kept against the supplier it names; stock moves only when the goods come."""
        from app.services import supplier_bills, supplier_channel
        from app.services.errors import MeghnaError

        try:
            supplier = supplier_channel.match_supplier(db, shop.id, scan.supplier_name)
        except MeghnaError:
            return self._respond(
                session,
                "answer",
                messages.supplier_unknown(language=session.language),
                transcript,
            )
        if not scan.items:
            return self._respond(session, "error", messages.camera_unclear("supplier_bill", session.language), transcript)
        invoice = supplier_bills.store_invoice(db, shop=shop, supplier=supplier, scan=scan)
        lines = supplier_bills.match_items(db, shop.id, list(invoice.items or []))
        invoice.items = lines
        db.commit()
        reply = messages.supplier_bill_waiting(
            supplier=supplier.name, total_paise=invoice.total_paise, language=session.language
        )
        return self._respond(
            session,
            "answer",
            reply,
            transcript,
            data={"invoice_id": invoice.id, "supplier": supplier.name},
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
        heard = " ".join(transcript.split())
        cleaned = strip_wake_word(heard)
        if not cleaned:
            reply = messages.listening_again if heard else messages.empty_transcript
            return self._respond(session, "answer", reply(session.language), heard)

        # A bill left open when the owner walked away must not swallow the next customer's order:
        # after the TTL the cart and any unconfirmed read-back are dropped before this turn is read.
        self._expire_cart(session)
        self._restore_sale_draft(db=db, shop=shop, session=session)
        session.queued = len((session.plan_state or {}).get("steps") or [])

        session.remember("user", cleaned, self.settings.max_turn_history)
        # What the owner said about money on this breath, heard once and kept for this bill only
        # (`bill_payment`). Reset every turn so a mode named three bills ago is never reused.
        # A question is not a statement: "how much khata does Ramesh have?" mentions the khata
        # without putting the open bill on it, and answering it with the mode heard put every such
        # question on credit. Only a turn that is not asking names a mode.
        session.turn_payment = None if self._asks(cleaned) else self._payment_cue(cleaned)

        # A read-back nobody answered must never fire late. Only a session that holds one can have a
        # stale proposal, so the sweep is skipped on every other turn (it used to be an UPDATE per
        # turn).
        if session.pending is not None:
            self.engine.sweep(db, shop.id)

        # With the counter closed, an explicit stock addition is not a sale.
        stock = spoken.closed_stock_request(cleaned) if not shop.is_open and not session.cart else None
        if (stock and not session.pending and not session.supplier_cart
                and not session.pending_clarification and not setup.needs_setup(db, shop)):
            from app.services import inventory

            name, quantity, price = stock
            if price and slots.exceeds_price_limit(price, asking_price=True):
                return self._respond(session, "answer", messages.setup_price_limit(session.language), cleaned)
            try:
                inventory.find_product(db, shop.id, name)
            except ProductNotFound:
                return self._run_tool(
                    db=db, shop=shop, session=session, spec=tools.TOOLS["add_product"],
                    arguments={"product_name": name, "stock_qty": quantity,
                               "price_paise": slots.price_paise(price) if price else None},
                    transcript=cleaned,
                )
            except AmbiguousProduct as exc:
                return self._error(session, exc, cleaned, tool="receive_delivery")
            if not price:
                return self._run_tool(
                    db=db, shop=shop, session=session, spec=tools.TOOLS["receive_delivery"],
                    arguments={"product_name": name, "quantity": quantity}, transcript=cleaned,
                )

        # Keep setup controls out of both the numeric slot reader and the stock planner.
        control = spoken.setup_control(cleaned)
        if (control and (not session.pending or session.pending.tool in {"setup_add_stock", "setup_finish"})
                and setup.needs_setup(db, shop)):
            if session.pending is None:
                queue = slots.load(db, shop.id)
                if not queue["items"] and not queue["source_ask"]:
                    return self._respond(
                        session, "answer", messages.setup_nothing_pending(session.language), cleaned,
                        data={"setup": setup.context(db, shop, session.language)},
                    )
            if control == "cancel":
                from app.agent import drafts

                if session.pending:
                    self.engine.reject(db, session, session.language)
                drafts.mark(db, shop.id, slots.KIND, "cancelled")
                db.commit()
                setup.clear_draft(shop.id)
                session.pending_clarification = None
                session.plan_state = None
                session.queued = 0
                return self._respond(
                    session, "cancelled", messages.setup_cancelled(session.language), cleaned,
                    data={"setup": setup.context(db, shop, session.language)},
                )
            if session.pending is None:
                # No current proposal, so ask for the missing value or read the batch back first.
                return self._slot_reply(
                    db=db, shop=shop, session=session, transcript=cleaned,
                    state=setup.context(db, shop, session.language),
                )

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
            resolved = self._resolve_pending(db=db, shop=shop, session=session, transcript=cleaned)
            if resolved is not None:
                return resolved
            # The sentence was not an answer to the read-back (a shop command, a new stock line, a
            # question). The proposal stays parked and the turn is planned on its own merits.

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

        if (not session.pending and not session.cart and not session.supplier_cart
                and " ".join(cleaned.lower().translate(_PUNCTUATION).split()) in {
                    "सूची में क्या क्या है", "सूची में क्या क्या सामान है", "सूची में क्या है",
                    "लिस्ट में क्या क्या है", "लिस्ट में क्या क्या सामान है", "सामान की सूची सुनाओ",
                    "what is in the inventory", "read my inventory", "यादीत काय काय आहे",
                }):
            items = setup.shelf(db, shop.id, limit=12)
            for item in items:
                item["unit"] = formatting.localised_unit(item["unit"], session.language)
            total = setup.product_count(db, shop.id)
            return self._respond(
                session, "answer",
                messages.shelf_summary(items=items, total=total, language=session.language),
                cleaned, tool="setup_status",
            )

        brief = self._first_brief(db=db, shop=shop, session=session, transcript=cleaned)
        if brief is not None:
            return brief

        # The counter has already asked how the bill was paid and the answer is the whole breath:
        # "यूपीआइ से।" needs no model call. Two model calls that each came back asking the same
        # question is what turned a plain "UPI" into 6–9 s and three tries.
        if session.pending is None and session.cart and self._money_only(cleaned):
            mode = self._payment_cue(cleaned)
            if mode is not None and not any(
                "supplier_id" in line or line.get("supplier_name") for line in session.cart
            ):
                session.turn_payment = mode
                return self._run_tool(
                    db=db,
                    shop=shop,
                    session=session,
                    spec=tools.TOOLS["take_payment"],
                    arguments={
                        "payment_mode": mode,
                        "customer_name": getattr(session, "bill_customer", None) or "",
                    },
                    transcript=cleaned,
                    reading="command",
                )

        # "नकद।" with no bill open names nothing and asks nothing, and planning it matched
        # `read_total`: the owner was told the day's takings as if she had asked for them. A lone
        # money word is not work — say there is no bill instead of guessing one. The khata words are
        # the exception: "khata" alone opens the khata, it does not pay anything.
        if (
            session.pending is None
            and session.pending_held is None
            and session.pending_clarification is None
            and not session.cart
            and self._money_only(cleaned)
            and self._payment_cue(cleaned) not in (None, "credit")
        ):
            return self._respond(session, "answer", messages.no_bill_open(session.language), cleaned)

        # No word list decides this turn before the planner sees it. "haan", "bas", "theek hai" and
        # "dukaan band kar do" reach the planner with the conversation state in front of it, and the
        # reading it returns (`_steer_by_reading`) is what ends the turn or goes quiet.
        return self._plan_turn(db=db, shop=shop, session=session, transcript=cleaned, scene=scene)

    # ---- internal ---------------------------------------------------------
    def _mention_inbox(self, *, db: Session, shop: Shop, session: SessionState, response: TurnResponse) -> TurnResponse:
        """A message that arrived since the last breath is read out once, then never again.

        The inbox is the supplier channel and nothing else, so this only ever speaks a supplier's
        message. A turn that already talked about the inbox (opened it, answered it) is left alone:
        the tool has said what it had to say and has stamped those messages as read.
        """
        if str(session.mode).upper() != "IDLE" or response.status != "answer":
            return response
        if (response.tool or "") in INBOX_TOOLS:
            return response
        fresh = inbox.take_fresh(db, shop.id, limit=2)
        if not fresh:
            return response
        mention = messages.inbox_arrived(new=len(fresh), first=fresh[0]["prompt"], language=session.language)
        return response.model_copy(
            update={
                "reply": f"{response.reply} {mention}".strip(),
                "data": {**(response.data or {}), "inbox": fresh},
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
    # Only words an Indian shop actually says in every language: UPI is UPI in Hindi, Marathi and
    # English. Everything else about understanding the turn comes from the model. Cues of four
    # letters or more are stems: "khate mein" and "udhaari" are the khata, not a new word to learn.
    PAYMENT_WORDS: dict[str, tuple[str, ...]] = {
        "cash": ("cash", "nakad", "नकद", "नगद", "रोख", "कॅश", "कैश"),
        "upi": (
            "upi", "yupi", "gpay", "googlepay", "phonepe", "paytm", "online", "card",
            "यूपीआई", "यूपीआइ", "यूपीआय", "युपीआय", "युपीआइ",
        ),
        "credit": (
            "credit", "udhar", "udhaar", "उधार", "khata", "khate", "खाता", "खाते", "बाकी", "baaki",
        ),
    }

    # The vowel signs and marks that Devanagari writes differently inside the same spoken word.
    # "यूपीआइ" and "यूपीआई" are one word said by two people, and the table heard neither as the
    # other: every "UPI" answer was answered with "how was this paid — cash or UPI?".
    _MARKS = dict.fromkeys(map(ord, "ािीुूृेैोौंःँ़्"), None)
    _FOLDS = str.maketrans({"ी": "ि", "ू": "ु", "ै": "े", "ौ": "ो", "ई": "इ", "ऊ": "उ", "ऐ": "ए", "औ": "ओ"})

    @classmethod
    def _skeleton(cls, word: str) -> str:
        """The word without the vowel signs that change between spellings of the same sound."""
        return word.translate(cls._MARKS).translate(cls._FOLDS)

    @classmethod
    def _cue_hit(cls, word: str, cue: str) -> bool:
        if word == cue:
            return True
        bare, stem = cls._skeleton(word), cls._skeleton(cue)
        if bare == stem:
            return True
        return len(stem) >= 3 and bare.startswith(stem)

    # The first word of a question. A question states no money, whatever noun it carries.
    _QUESTION_WORDS = {
        "what", "which", "who", "where", "when", "how", "why", "kya", "kaun", "kahan", "kab",
        "kaise", "kitna", "kitni", "kitne", "kitne", "क्या", "कौन", "कहाँ", "कहां", "कब", "कैसे",
        "कितना", "कितनी", "कितने", "काय", "कोण", "किती", "कुठे",
    }

    @classmethod
    def _asks(cls, text: str) -> bool:
        """True when the sentence asks and therefore states nothing about the money.

        "Ramesh ka khata kitna hai?" holds the word khata; heard as a payment cue it put the open
        bill on credit without the owner ever saying so.
        """
        if "?" in text:
            return True
        words = re.sub(r"[^a-z\u0900-\u097F\s]", " ", text.lower()).split()
        return bool(words) and words[0] in cls._QUESTION_WORDS

    # Words that carry no goods and no amount: the mode said with them is still only the mode.
    _MODE_FILLER = {
        "paise", "पैसे", "se", "से", "mila", "mile", "mili", "मिला", "मिले", "मिली", "diya", "diye",
        "दिया", "दिए", "di", "दी", "hua", "hui", "हुआ", "हुई", "kiya", "किया", "aaya", "aayi",
        "आया", "आई", "aaye", "आये", "gaya", "गया", "hai", "hain", "है", "हैं", "mein", "में", "me",
        "ko", "को", "ke", "के", "ka", "का", "ki", "की", "from", "by", "through", "the", "please",
        "ji", "जी", "ok", "okay", "payment", "पेमेंट", "money",
    }

    def _money_only(self, text: str) -> bool:
        """True when the turn carries the mode and nothing else: "यूपीआइ से।", "नकद मिला"."""
        if self._asks(text):
            return False
        words = re.sub(r'[.,!?;:।]+', " ", text.lower()).split()
        if not words:
            return False
        cues = [cue for group in self.PAYMENT_WORDS.values() for cue in group]
        for word in words:
            if word in self._MODE_FILLER or any(self._cue_hit(word, cue) for cue in cues):
                continue
            return False
        return True

    def _payment_cue(self, text: str) -> str | None:
        """The money word this one sentence said, if any. Nothing is inferred from the others."""
        # Punctuation is not a word boundary here: "…tomatoes, cash." lost its mode because the cue
        # is matched with spaces around it, so the bill asked again for a mode the owner had said.
        words = re.sub(r'[.,!?;:।]+', " ", text.lower()).split()
        best: tuple[int, str] | None = None
        for mode, cues in self.PAYMENT_WORDS.items():
            for cue in cues:
                for index, word in enumerate(words):
                    if self._cue_hit(word, cue) and (best is None or index < best[0]):
                        best = (index, mode)
        return best[1] if best is not None else None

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
        session.bill_payment = None
        session.bill_customer = None
        if session.pending is not None and session.pending.tool in {"start_sale", "add_item", "take_payment"}:
            session.pending = None
            session.proposal_id = None
        if session.mode == "SALE":
            session.mode = "IDLE"

    def _heard_payment(self, session: SessionState) -> str | None:
        """The payment method said for *this* bill: this breath first, then the bill's own words.

        Scoped to the bill on purpose. Reading the whole session history is how a "nakad" from the
        last customer quietly paid the next one's bill in cash.
        """
        return session.turn_payment or session.bill_payment

    PAYMENT_TOOLS = frozenset({"take_payment", "record_sale", "record_basket_sale"})

    @staticmethod
    def _re_prices_the_bill(session: SessionState, transcript: str) -> bool:
        """Whether a yes turn also states a rate the open bill does not already have."""
        prices = {int(line.get("unit_price_paise") or 0) for line in (getattr(session, "cart", None) or [])}
        if not prices:
            return False
        return any(
            item.price_paise and item.unit and item.price_paise not in prices
            for item in spoken.parse_stock_lines(transcript)
        )

    def _missing_payment_details(self, session: SessionState, tool_name: str, args: Any) -> str | None:
        """Money is never guessed from an older bill, and a bare "haan" is never asked to repeat it.

        Three cases: the owner named a mode for this bill (it wins); they are answering a parked
        payment read-back that already carries one (leave it alone); or nothing was said at all —
        then the question is asked, because the model's default is not evidence of anything.
        """
        if tool_name not in self.PAYMENT_TOOLS:
            return None
        heard = self._heard_payment(session)
        parked_here = session.pending is not None and session.pending.tool == tool_name
        if heard is not None:
            args.payment_mode = heard
        elif parked_here:
            # Answering a payment read-back: the parked arguments already carry the mode the owner
            # heard and is confirming, so this turn must not ask for it again.
            pass
        else:
            return messages.ask_payment_mode(session.language)
        if args.payment_mode == "credit" and not (getattr(args, "customer_name", None) or "").strip():
            named = (getattr(session, "bill_customer", None) or "").strip()
            if named:
                args.customer_name = named
            else:
                return messages.ask_customer_name(session.language)
        return None

    def _payment_only_turn(
        self, *, session: SessionState, plan: Plan, transcript: str, products: list[Any]
    ) -> Plan | None:
        """A breath that only names the money is a payment, never another line on the bill.

        "nakad" once re-added the last product, because the planner looked for goods in a sentence
        that had none. Nothing here is a word list of products: the shop's own catalogue decides
        whether any goods were named, so a real "do kilo chini udhaar" is still a sale.
        """
        cue = session.turn_payment
        if not cue or not session.cart:
            return None
        if plan.tool in self.PAYMENT_TOOLS or any(step.tool in self.PAYMENT_TOOLS for step in plan.steps):
            return None
        if plan.tool not in {"", None, "add_item", "start_sale", "confirm", "reject"}:
            return None
        said = " ".join(transcript.lower().split())
        for row in products:
            for alias in (row.name, row.name_hi, row.name_mr):
                if alias and " ".join(alias.lower().split()) in said:
                    return None
        return plan.model_copy(
            update={
                "tool": "take_payment",
                "steps": [],
                "arguments": {"payment_mode": cue, "customer_name": session.bill_customer or ""},
                "reading": "command",
            }
        )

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

        # A greeting is not a special case any more: the planner reads it from the state it was given
        # (`setup.next_step` is in shop_context) and answers like a person would, then carries on.

        # One open question is filled by one short answer, with no model call — but only when the
        # whole turn is the value asked for ("bees", "24 rupaye kilo"). A sentence that merely holds
        # a number goes to the planner first; this reader is the fallback below, not the gatekeeper.
        payload = slots.load(db, shop.id)
        if slots.exceeds_price_limit(
            transcript, asking_price=(slots.pending(payload) or {}).get("field") == "price"
        ):
            return self._respond(
                session, "answer", messages.setup_price_limit(session.language), transcript,
                data={"setup": state}, next_action="command",
            )
        query = spoken.setup_count_target(transcript)
        if query and not payload["items"] and not session.pending:
            ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session)
            try:
                result = tools.TOOLS["check_stock"].run(ctx, tools.CheckStockArgs(product_name=query))
            except ProductNotFound:
                # Generic questions like "how many items" still belong to setup_status.
                pass
            except MeghnaError as exc:
                return self._error(session, exc, transcript, tool="check_stock")
            else:
                return self._respond(
                    session, "answer", result.reply, transcript, tool="check_stock",
                    data={**result.data, "setup": state},
                )
        # Draft removals belong to slots.edit. Once saved, removing stock is a
        # confirmed count adjustment, never a new line or a deletion of the SKU.
        change = spoken.setup_count_change(transcript)
        if change and not payload["items"] and not session.pending:
            target, quantity = change
            return self._run_tool(
                db=db, shop=shop, session=session, spec=tools.TOOLS["adjust_stock"],
                arguments={"product_name": target, "quantity": quantity, "reason": "count"},
                transcript=transcript,
            )
        queued = len(slots.priced_items(payload))
        # The shelf is the catalogue plus the priced queue: the planner needs both counts to know
        # whether "chalu kar do" is the end of the listing or the middle of it.
        state = {**state, "queued": queued}
        question_open = slots.pending(payload) is not None
        prices = slots.price_reply(db, shop.id, payload, transcript)
        if prices is not None:
            return self._slot_reply(
                db=db, shop=shop, session=session, transcript=transcript, state=state,
                prefix=None if prices else messages.setup_retry_price(session.language),
            )
        if question_open and slots.answer_shaped(transcript):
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
        if not payload["items"] and slots.folded(transcript.rstrip("।")) in {
            "कैमरे से दिखाऊंगा", "कैमरे से दिखाऊँगा", "कैमरा से दिखाता हूँ", "कॅमेऱ्यातून दाखवतो",
            "camera se dikhaunga", "use the camera", "scan the shelf",
        }:
            return self._respond(
                session, "answer", messages.setup_use_camera(session.language), transcript,
                data={"setup": state, "camera": "catalog"}, next_action="command",
            )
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

        # A close command mid-setup is read back with what is still unfinished, then confirmed.
        if self._wants_close(transcript):
            return self._park_close(db=db, shop=shop, session=session, transcript=transcript, state=state)

        # Opening line of the whole product: deterministic so it is instant and always worded right.
        # It is a fallback, not a replacement: the owner's first sentence is often the stock
        # listing itself ("cheeni bees kilo chalees rupaye"), so it must still reach the planner.
        opening = state["opening_question"] if state["items_count"] == 0 and len(session.history) <= 1 else None

        # "bas, shuru karo" is a fixed phrase in a fixed moment: skip the model call and ask for the
        # one confirmation that opens the shop. The proposal carries the priced queue with it, so
        # "save kar do aur dukaan chalu kar do" is read back and written on the owner's "haan".
        if question_open and setup.detect_finish(transcript):
            return self._slot_reply(db=db, shop=shop, session=session, transcript=transcript, state=state)
        if (state["items_count"] > 0 or queued > 0) and setup.detect_finish(transcript):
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
        if response is None:
            # Nothing came back from the planner (a provider that never answered, or a repair that
            # dropped it): say one line and stay in setup instead of returning a 500 to the counter.
            return self._respond(
                session, "answer", messages.unclear_intent(session.language), transcript,
                data={"setup": state},
            )
        # The planner had nothing to say about the open slot: read the answer deterministically rather
        # than leave the owner's "bees" unanswered. A parked write is never overridden here.
        if question_open and session.pending is None:
            still_open = slots.pending(slots.load(db, shop.id)) is not None
            if still_open and slots.answer(db, shop.id, transcript, session.language)[0]:
                return self._slot_reply(db=db, shop=shop, session=session, transcript=transcript, state=state)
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
        # Recover older drafts with out-of-range values before building a proposal.
        # Converting packs can also produce a count above the stock tool's limit.
        repaired = False
        for item in payload["items"]:
            for key, limit in (("quantity", 100_000), ("price_paise", 10_000_000)):
                if not 0 <= int(item.get(key) or 0) <= limit:
                    item[key] = 0
                    repaired = True
        if repaired:
            slots.save(db, shop.id, payload)
            prefix = messages.invalid_input(session.language)
        state = {**state, "queued_items": slots.queued_lines(payload),
                 "queued": len(slots.priced_items(payload)),
                 "next_step": slots.pending_question(payload, session.language) or ""}
        session.pending_clarification = None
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
            reply = self._without_generic_ask(response.reply, session.language)
            response.reply = f"{reply} {question}" if reply else question
        return response

    @staticmethod
    def _without_generic_ask(reply: str, language: str) -> str:
        """Drop the "start the shop" line: mid-queue the answer is the queue's question, not it."""
        for generic in (messages.setup_needs_stock(language), messages.setup_ask_more(language)):
            if generic and generic in reply:
                reply = reply.replace(generic, " ")
        return " ".join(reply.split())

    @staticmethod
    def _wants_close(transcript: str) -> bool:
        lowered = transcript.lower()
        return any(
            phrase in lowered
            for phrase in ("dukaan band", "dukan band", "shop close", "close the shop", "दुकान बंद", "दुकान बंध")
        )

    @staticmethod
    def _wants_open(transcript: str) -> bool:
        lowered = transcript.lower()
        return any(
            phrase in lowered
            for phrase in ("dukaan khol", "dukan khol", "shop open", "open the shop", "dukaan chalu",
                           "dukan chalu", "dukaan shuru", "dukan shuru", "दुकान खोल", "दुकान चालू",
                           "दुकान सुरू", "दुकान शुरू", "दुकान उघड", "dukaan ughad", "shop khol",
                           "open shop", "dukaan kholo", "dukan kholo", "उघडा", "उघड", "ughad")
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
        catalogue: tuple[str, ...] = (),
    ) -> list[ToolDoc]:
        """The tool menu this turn: every skill's tools except setup's, which stay mode-gated.

        Setup keeps the mode gate (the onboarding script must not drift). Every other turn shows the
        whole shop: sales, khata, stock, catalogue, orders. Meaning is the model's job — the selector
        still picks skills for examples and stickiness, but a turn is never refused a tool because no
        trigger word fired, and "Ramesh ne 480 diye" from an idle session reaches record_payment.
        """
        all_docs = [ToolDoc(**doc) for doc in tools.tool_docs()]
        if setup_state is not None:
            offered = modes.tools_for(mode, [doc.name for doc in all_docs])
            return [doc for doc in all_docs if doc.name in offered]

        from app.agent.selector import select

        selection = select(transcript, last_skills=tuple(session.last_skills or ()), product_names=catalogue)
        # Memory is always on the table (its tools are global), so its rules and examples always ride
        # along: a question about what the shop was told is not a trigger word, it is a way of asking.
        session.last_skills = [skill.name for skill in selection.skills]
        if "memory" not in session.last_skills:
            session.last_skills.append("memory")

        from app.agent.skills import ALL

        setup_tools = {tool for skill in ALL if skill.name == "setup" for tool in skill.tools}
        parked = session.pending is not None
        offered = [
            doc
            for doc in all_docs
            if doc.name not in setup_tools and (parked or doc.name not in ANSWERS_A_READBACK)
        ]
        return offered or [doc for doc in all_docs if doc.name in modes.tools_for(mode, [d.name for d in all_docs])]

    def _permits(self, session: SessionState, mode: "modes.Mode", tool: str, *, setup: bool = False) -> bool:
        """Setup keeps the mode table; every other turn may use any skill's tool."""
        if self.engine.allows(mode, tool):
            return True
        if setup:
            return False
        from app.agent.skills import TOOLS as SKILL_TOOLS

        owner = SKILL_TOOLS.get(tool)
        return owner is not None and owner.name != "setup"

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
        shop_context = shops.to_context(shop).model_dump()
        shop_context["mode"] = mode.value
        products: list[Any] = []
        if setup_state is None:
            # The catalogue and the customer book are the model's memory of the shop: with them in
            # front of it, "do kilo cheeni" never turns into "tell me the price" in any language.
            from app.models import Product

            products = db.scalars(
                select(Product).where(Product.shop_id == shop.id, Product.is_active.is_(True)).order_by(Product.name)
            ).all()
            shop_context["products"] = [
                {"name": row.name, "name_hi": row.name_hi, "name_mr": row.name_mr, "unit": row.unit,
                 "price_paise": row.price_paise, "stock_qty": row.stock_qty}
                for row in products
            ][:80]
            # "उसमें से एक किलो" points at the goods the shop touched last, so the newest rows are
            # named as such instead of leaving the owner to repeat the name.
            newest = sorted(products, key=lambda row: row.id, reverse=True)[:3]
            if newest:
                shop_context["just_added"] = [row.name for row in newest]
            # The book, with what each khata owes: "700 now, rest later" needs the balance in front
            # of the model to say what is still owed, and today's moves answer "aaj kis ka chadha".
            shop_context["customers"] = customers.book(db, shop.id)
            # The supplier message just read out, so a bare "haan" answers that one instead of the
            # model guessing which of several messages the owner means.
            heard = inbox.last_heard(db, shop.id)
            if heard is not None:
                shop_context["inbox_just_heard"] = {"id": str(heard.id), "message": heard.reply}
            moves = customers.moves_since(db, shop.id, customers.start_of_today(db))
            if moves:
                shop_context["khata_today"] = moves[:20]
            if session.cart:
                shop_context["open_bill"] = {
                    "lines": [{"product": line["product_name"], "quantity": line["quantity"],
                               "unit_price_paise": line["unit_price_paise"]} for line in session.cart],
                    "total_paise": sum(int(line["unit_price_paise"]) * int(line["quantity"]) for line in session.cart),
                    "customer_name": getattr(session, "bill_customer", None),
                    "payment_mode": None,
                }
            if session.last_product:
                shop_context["last_product"] = session.last_product
        docs = self._docs_for_turn(
            mode=mode,
            session=session,
            transcript=transcript,
            setup_state=setup_state,
            catalogue=tuple(
                alias for item in shop_context.get("products", [])
                for alias in (item["name"], item["name_hi"], item["name_mr"]) if alias
            ),
        )
        if session.supplier_cart:
            shop_context["supplier_order"] = session.supplier_cart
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
            # One failure is the network, not the sentence: the owner's words are still on the table
            # and the queue is untouched, so one more ask costs a second and saves the turn. Only a
            # second failure is said out loud.
            logger.warning("reasoning provider failed (%s); asking once more", exc.message)
            try:
                plan = self.reasoning.plan(
                    transcript=spoken,
                    language=session.language,
                    tools=docs,
                    shop_context=shop_context,
                    history=session.history[:-1],
                    active_skills=list(session.last_skills),
                )
            except ProviderError as again:
                logger.warning("reasoning provider failed twice: %s", again.message)
                self._record_usage(
                    db, shop, transcript, None, started, error_code=getattr(again, "code", "provider_error")
                )
                return self._respond(
                    session, "error", messages.provider_failed(session.language), transcript, "provider_error"
                )
        self._record_usage(db, shop, transcript, plan, started)

        if plan.tool in {"confirm", "reject"} and session.pending is None and not session.cart:
            # "उसमें से एक किलो बेच दो" read as agreement with nothing waiting to be agreed to: the
            # words are work, so one repair call reads them as work before the turn says "yes or no".
            # This runs before the reading steers the turn: a reading of "confirm" would answer first
            # and the repair would never be reached.
            # A bare "haan" or a lone money word carries no goods to read again: the repair call came
            # back with the same verdict and cost 3–6 s (the quick+plan pair in the logs).
            bare = detect_confirmation(transcript) is not None
            if not bare and not self._money_only(transcript):
                repair_started = time.monotonic()
                try:
                    repaired = self.reasoning.plan(
                        transcript=f"{spoken}\n\n[nothing is waiting for a yes: the last job was already"
                        " done. If the owner asked for something, call the tool that does it now.]",
                        language=session.language,
                        tools=docs,
                        shop_context=shop_context,
                        history=session.history[:-1],
                        active_skills=list(session.last_skills),
                    )
                except ProviderError as exc:
                    logger.warning("repair call failed: %s", exc.message)
                else:
                    self._record_usage(db, shop, transcript, repaired, repair_started)
                    if (repaired.tool and repaired.tool not in {"confirm", "reject"}) or repaired.steps:
                        plan = repaired

        # "nakad" / "UPI" on an open bill is the money being handed over, never another line: it is
        # turned into the payment before the reading steers the turn, so a model that read it as a
        # rejection or another item cannot drop the bill instead of settling it.
        payment_turn = self._payment_only_turn(
            session=session, plan=plan, transcript=transcript, products=products
        )
        if payment_turn is not None:
            plan = payment_turn

        # The provider has said what it thinks the turn is. A reading is a decision, not a hint: it
        # is the only place a short "haan"/"nahi"/"bas" is allowed to end the conversation.
        steered = self._steer_by_reading(session=session, plan=plan, transcript=transcript, setup_state=setup_state)
        if steered is not None:
            return steered

        if plan.steps:
            return self._run_steps(
                db=db, shop=shop, session=session, plan=plan, transcript=transcript, mode=mode
            )

        bare = self._product_left_out(plan, transcript, products, session.last_product)
        if bare is not None:
            # "ek bottle" with no product in the sentence: the goods are the last ones the shop was
            # about, and a repair call says so before the bill lands on the wrong item.
            repair_started = time.monotonic()
            try:
                repaired = self.reasoning.plan(
                    transcript=f"{spoken}\n\n[no product is named in that sentence. The shop's last"
                    f" product was {bare}; if this is a sale of it, use {bare}.]",
                    language=session.language,
                    tools=docs,
                    shop_context=shop_context,
                    history=session.history[:-1],
                    active_skills=list(session.last_skills),
                )
            except ProviderError as exc:
                logger.warning("repair call failed: %s", exc.message)
            else:
                self._record_usage(db, shop, transcript, repaired, repair_started)
                kept = [
                    str(item.get("product_name") or "")
                    for item in (repaired.arguments or {}).get("items") or [] if isinstance(item, dict)
                ] or [str((repaired.arguments or {}).get("product_name") or "")]
                if bare in kept:
                    plan = repaired

        named = self._named_customer_left_out(db, shop, plan, transcript)
        if named is not None:
            # The shop's book knows that name and the call dropped it: one repair call, so a bill
            # said aloud for Sunita cannot quietly land on no one's khata.
            repair_started = time.monotonic()
            try:
                repaired = self.reasoning.plan(
                    transcript=f"{spoken}\n\n[the owner named {named} and the call left customer_name"
                    f" empty. If this turn is that person's sale or khata, pass customer_name {named}.]",
                    language=session.language,
                    tools=docs,
                    shop_context=shop_context,
                    history=session.history[:-1],
                    active_skills=list(session.last_skills),
                )
            except ProviderError as exc:
                logger.warning("repair call failed: %s", exc.message)
            else:
                self._record_usage(db, shop, transcript, repaired, repair_started)
                if (repaired.arguments or {}).get("customer_name"):
                    plan = repaired

        record = self._record_left_out(plan, transcript)
        if record is not None and setup_state is not None and setup.detect_finish(transcript):
            # "20 aur baad mein daalunga, save kar do": during setup the save is the job and the note is
            # not, so the repair that would file it as a note is skipped.
            record = None
        if record is not None:
            # "yaad rakhna Bansal Traders naya supplier hai, number 9812345670": the words open with
            # "remember" but carry a record's own detail. A supplier is filed with her number and a
            # product with its rate, so the sentence is put to the model once more before a number
            # lands in a note nothing can dial. A fact with no number or rate is left as it is.
            repair_started = time.monotonic()
            try:
                repaired = self.reasoning.plan(
                    transcript=f"{spoken}\n\n[that sentence carries {record}, and remember_note keeps"
                    " knowledge, never a record. A name with a phone number is add_supplier (she"
                    " sells to the shop) or add_customer (she buys from it); a new item with a rate"
                    " is add_product. If this turn files that record, call its tool; if it is only"
                    " a fact, keep remember_note.]",
                    language=session.language,
                    tools=docs,
                    shop_context=shop_context,
                    history=session.history[:-1],
                    active_skills=list(session.last_skills),
                )
            except ProviderError as exc:
                logger.warning("repair call failed: %s", exc.message)
            else:
                self._record_usage(db, shop, transcript, repaired, repair_started)
                if repaired.tool and repaired.tool not in {"remember_note", *ANSWERS_A_READBACK}:
                    plan = repaired

        if plan.tool is None and setup_state is not None:
            # A stock line is stock whatever the model chose to say about it. The words themselves
            # parse into a name, an amount and a price, so the queue takes them instead of asking
            # the owner to repeat a line the agent heard and did not keep.
            from app import spoken as heard

            heard_lines = heard.parse_stock_lines(transcript)
            if heard_lines:
                plan = plan.model_copy(
                    update={
                        "tool": "setup_add_stock",
                        "reply": "",
                        "arguments": {
                            "items": [
                                {"name": line.name, "quantity": line.quantity,
                                 "unit": line.unit, "price_paise": line.price_paise}
                                for line in heard_lines
                            ]
                        },
                    }
                )

        if plan.tool is None and not plan.steps and setup_state is None and plan.reading == "command":
            # The model read the turn as work and then called nothing: whatever it wrote in "reply"
            # is a claim with no evidence behind it, and the owner's next "haan" finds nothing
            # parked. One repair call, with what went wrong said plainly, is cheaper than a turn
            # that announces the job and does not start it.
            repair_started = time.monotonic()
            try:
                repaired = self.reasoning.plan(
                    transcript=f"{spoken}\n\n[nothing was called for that. If the owner asked for work,"
                    " call the tool now; if they asked a question, call the tool that holds the answer.]",
                    language=session.language,
                    tools=docs,
                    shop_context=shop_context,
                    history=session.history[:-1],
                    active_skills=list(session.last_skills),
                )
            except ProviderError as exc:
                logger.warning("repair call failed: %s", exc.message)
            else:
                self._record_usage(db, shop, transcript, repaired, repair_started)
                if repaired.tool or repaired.steps:
                    plan = repaired

        if plan.tool is None and not plan.steps:
            reply = plan.reply or opening or messages.empty_transcript(session.language)
            return self._respond(session, "answer", reply, transcript, data={"setup": setup_state} if opening else None)

        if plan.steps:
            return self._run_steps(
                db=db, shop=shop, session=session, plan=plan, transcript=transcript, mode=mode
            )

        spec = tools.resolve(plan.tool)
        if spec is None:
            logger.warning("provider proposed unknown tool '%s'", plan.tool)
            reply = plan.reply or messages.generic_failure(session.language)
            return self._respond(session, "answer", reply, transcript)

        # The engine, not the model, decides what this moment may do. A tool neither the mode nor a
        # skill this turn selected owns is declined in words the owner understands, and nothing is
        # written. Setup keeps the strict mode table.
        if not self._permits(session, mode, spec.name, setup=setup_state is not None):
            logger.info("mode %s refused tool %s", mode.value, spec.name)
            return self._respond(
                session, "answer", self.engine.blocked_reply(mode, session.language), transcript, "mode_blocked", tool=spec.name
            )

        # confirm / reject / help / back_to_idle are not domain tools: they steer the conversation.
        handled = self._global_tool(db=db, shop=shop, session=session, spec=spec, transcript=transcript)
        if handled is not None:
            return handled

        # The model reads meaning; the owner's digits win. A number the owner did not say is asked
        # about, never written.
        mismatch = self._literal_mismatch(spec, plan, transcript)
        if mismatch is not None:
            name, heard, said = mismatch
            return self._respond(
                session,
                "answer",
                messages.number_disagreement(name, heard, said, session.language),
                transcript,
                "literal_mismatch",
                tool=spec.name,
                next_action="command",
            )

        return self._run_tool(
            db=db,
            shop=shop,
            session=session,
            spec=spec,
            arguments=dict(plan.arguments),
            transcript=transcript,
            reading=plan.reading or "",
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
        reading: str = "",
    ) -> TurnResponse:
        """Validate, park a read-back for a write, or run a read — the one path a tool takes."""
        if (spec.name == "add_product" and not shop.is_open and arguments.get("product_name")
                and arguments.get("price_paise") in (None, 0, "0", "")):
            question = messages.setup_ask_price(name=arguments["product_name"], language=session.language)
            session.pending_clarification = PendingClarification(
                tool=spec.name, arguments=dict(arguments), question=question, field="price_paise",
            )
            return self._respond(session, "answer", question, transcript, tool=spec.name, next_action="command")
        try:
            args = spec.args_model.model_validate(arguments)
        except Exception as exc:  # pydantic ValidationError
            if spec.name == "setup_add_stock" and isinstance(exc, ValidationError) and any(
                error["type"] == "less_than_equal" and error["loc"][-1:] == ("price_paise",)
                for error in exc.errors()
            ):
                return self._respond(
                    session, "answer", messages.setup_price_limit(session.language), transcript,
                    tool=spec.name, next_action="command",
                )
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
        if spec.name in {"add_product", "set_price", "add_item", "start_sale", "setup_add_stock", "take_payment"}:
            # Remembered before the read-back parks, so the "haan" turn still knows the goods.
            self._remember_product(session, args.model_dump())
        try:
            missing = self._missing_payment_details(session, spec.name, args)
            if missing is not None:
                return self._respond(session, "answer", missing, transcript, tool=spec.name)
            answered = (
                tools.answers_parked(session.pending.arguments, args)
                if spec.requires_confirmation
                and session.pending is not None
                and session.pending.tool == spec.name
                and (reading or "").strip().lower() not in {"reject", "decline", "no", "cancel"}
                else None
            )
            if answered is not None:
                # That write is already on the counter and this turn answers it: the model calling
                # the same tool again is the owner's "haan" in their own words, not a second job,
                # and a detail the read-back asked for ("nakad") rides into the parked arguments.
                # A field the parked call had changed is a new read-back, as before.
                session.pending.arguments = answered
                return self._resolve_pending(db=db, shop=shop, session=session, transcript=transcript)
            if spec.requires_confirmation and not self._settles_on_this_yes(spec, session, transcript, reading):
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
            ) or self._order_ready_to_send(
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
            # A failed flush poisons every later query on this session, so the turn's own bookkeeping
            # (voice session save, hot-reply lookup, TTS cache) would fail behind one bad tool call.
            db.rollback()
            return self._respond(session, "error", messages.generic_failure(session.language), transcript, "internal_error", tool=spec.name)

        return self._result(db, shop, session, result, transcript, tool=spec.name)

    def _settles_on_this_yes(
        self, spec: tools.ToolSpec, session: SessionState, transcript: str, reading: str | None
    ) -> bool:
        """A payment the owner has already agreed to, in the same breath that names the money.

        The read-back exists so nothing is written on the model's say-so alone. "haan, nakad de do"
        over a bill that was just read out has said both halves of that question, and asking again is
        the same question twice; the sale is written now. A bare "nakad" or "UPI" is the answer to
        the mode question, not a yes: it is read back once, and the next "haan" closes it.
        """
        if spec.name != "take_payment" or session.pending is not None or not session.cart:
            return False
        return detect_confirmation(transcript) == "yes"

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
        if field == "phone":
            # A number said out loud, not a sentence around it: ten digits, and a half-said number
            # is no number, so the question is asked again instead of saving five digits.
            digits = re.sub(r"\D", "", text)
            return digits if len(digits) >= 10 else None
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
            if not self._permits(session, self.engine.mode(session), spec.name):
                return None
            return self._run_tool(
                db=db, shop=shop, session=session, spec=spec, arguments=arguments, transcript=transcript
            )
        if spec.name == "add_product" and pending.field == "price_paise":
            if spoken.setup_control(transcript) == "cancel" or detect_confirmation(transcript) == "no":
                session.pending_clarification = None
                return self._respond(session, "cancelled", messages.setup_cancelled(session.language), transcript)
            if slots.exceeds_price_limit(transcript, asking_price=True):
                return self._respond(session, "answer", messages.setup_price_limit(session.language), transcript)
            if not slots.answer_shaped(transcript):
                if spoken.setup_control(transcript):
                    return self._respond(session, "answer", pending.question, transcript, tool=spec.name)
                session.pending_clarification = None
                return None
            value = slots.price_paise(transcript)
            if not value:
                return self._respond(session, "answer", pending.question, transcript, tool=spec.name)
        else:
            value = self._value_for(spec, pending.field, transcript)
        if pending.field == "phone" and spec.name == "add_supplier":
            # A number read off a slip comes in breaths: "98201" then "12345". Keep what was heard
            # and say how many digits are still needed, instead of failing the slot and letting the
            # model guess — that is how a 10-digit number became "looks incomplete" twice in a row.
            said = re.sub(r"[\s.,+\-()]", "", transcript)
            if said.isdigit():
                partial = str((pending.arguments or {}).get("phone_partial") or "") + said
                if len(partial) < 10:
                    pending.arguments = {**pending.arguments, "phone_partial": partial}
                    session.pending_clarification = pending
                    return self._respond(
                        session,
                        "answer",
                        messages.supplier_number_partial(
                            heard=partial, remaining=10 - len(partial), language=session.language
                        ),
                        transcript,
                        next_action="followup",
                        tool="add_supplier",
                    )
                value = partial
        if value is None:
            return None
        if spec.name == "add_supplier" and pending.field == "name":
            if spoken.detect_confirmation(transcript) is not None:
                return self._respond(session, "answer", pending.question, transcript)
            value = value.strip(" .।!?")
        arguments = {**pending.arguments, pending.field: value}
        try:
            spec.args_model.model_validate(arguments)
        except Exception:
            return None
        session.pending_clarification = None
        mode = self.engine.mode(session)
        if not self._permits(session, mode, spec.name):
            return self._respond(
                session, "answer", self.engine.blocked_reply(mode, session.language), transcript, "mode_blocked", tool=spec.name
            )
        if spec.name == "add_supplier" and arguments.get("phone") and arguments.get("name"):
            from app.services.vision import SupplierCard

            return self._park_supplier_card(
                db=db, shop=shop, session=session, transcript=transcript,
                ctx=ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session),
                scan=SupplierCard(supplier_name=arguments["name"], phone=arguments["phone"]),
            )
        return self._run_tool(
            db=db, shop=shop, session=session, spec=spec, arguments=arguments, transcript=transcript
        )

    # ---- reading the turn -------------------------------------------------

    LOW_CONFIDENCE = 0.6

    def _steer_by_reading(
        self, *, session: SessionState, plan: Plan, transcript: str, setup_state: dict[str, Any] | None = None
    ) -> TurnResponse | None:
        """Apply the provider's reading of this turn — the one decision a word list cannot make.

        "theek hai" is agreement after a read-back and nothing at all on its own; "bas" is the end of
        a list or the end of the chat; "nahi, do kilo dena" is a correction, not a rejection. The
        provider says which it heard and the orchestrator only decides what that costs.
        """
        if plan.confidence < self.LOW_CONFIDENCE:
            # A guess is never executed: one question naming the two readings beats a wrong write.
            candidates = [word for word in plan.alternatives if word and word.strip()][:2]
            question = plan.reply or messages.low_confidence(session.language, candidates)
            return self._respond(session, "answer", question, transcript, "low_confidence", next_action="command")

        reading = (plan.reading or "").strip().lower()
        if plan.tool or plan.steps:
            return None
        if not reading:
            # A provider that states no reading (an older model, a scripted planner) is still steered:
            # the deterministic reader is the fallback here, never the authority. When the provider
            # does say what it heard, its reading wins.
            reading = spoken.read_turn(transcript) or ""
        if not reading:
            return None
        if setup_state is not None:
            # Setup is a script with one open question; a bare "haan" there is an answer to it.
            return None
        if reading in {"close", "farewell", "goodbye"}:
            return self._respond(session, "closed", plan.reply or messages.going_quiet(session.language), transcript)
        if reading in {"reject", "decline"}:
            # A "no" while the bill is still on the counter is about the bill, not about the shop.
            # This used to close the session: the read-back stayed standing, nothing was written,
            # and the owner was asked cash/UPI again with the goods still in the cart.
            if session.cart or session.pending is not None or str(session.mode).upper() == "SALE":
                session.pending = None
                session.proposal_id = None
                return self._respond(
                    session, "answer", messages.read_back_dropped(session.language), transcript,
                    "read_back_dropped", next_action="command",
                )
            return self._respond(session, "closed", plan.reply or messages.going_quiet(session.language), transcript)
        if reading == "confirm":
            return self._respond(
                session, "answer", plan.reply or messages.listening_again(session.language), transcript,
                next_action="command",
            )
        return None

    @staticmethod
    def _remember_product(session: SessionState, arguments: dict[str, Any]) -> None:
        """Keep the goods the last call named, so the next "ek bottle" has a product to point at."""
        names: list[str] = []
        single = arguments.get("product_name") or arguments.get("name")
        if isinstance(single, str) and single.strip():
            names.append(single.strip())
        for item in arguments.get("items") or []:
            if isinstance(item, dict):
                name = item.get("product_name") or item.get("name")
                if isinstance(name, str) and name.strip():
                    names.append(name.strip())
        if names:
            session.last_product = names[-1]

    # Goods alone are named here. A payment never needs a product name: filling one in turned
    # "nakad" into a second line of the last product.
    KEEPS_A_NAME = {"start_sale", "add_credit", "record_payment"}

    def _product_left_out(self, plan: Plan, transcript: str, products: list[Any], last_product: str | None) -> str | None:
        """A sale with no product named anywhere in the sentence, while the shop knows the last one.

        Read against the catalogue, so it holds in any language: if none of the shop's own product
        names appears in the turn, whatever item the call picked is a guess, and the goods meant are
        the ones the last turn was about.
        """
        if plan.tool not in {"start_sale", "take_payment", "add_item"} or not last_product:
            return None
        said = transcript.lower()
        for row in products:
            for alias in (row.name, row.name_hi, row.name_mr):
                if alias and alias.lower() in said:
                    return None
        return last_product

    def _named_customer_left_out(self, db: Session, shop: Shop, plan: Plan, transcript: str) -> str | None:
        """A name the shop already knows, spoken this turn, missing from the call.

        Read from the shop's own book, so it holds in every language the owner speaks: the model
        decides what the turn is, and this only checks that the person it named came with it.
        """
        if plan.tool not in self.KEEPS_A_NAME or (plan.arguments or {}).get("customer_name"):
            return None
        said = transcript.lower()
        for row in customers.book(db, shop.id):
            name = str(row.get("name") or "").strip()
            if len(name) >= 3 and name.lower() in said:
                return name
        return None

    def _record_left_out(self, plan: Plan, transcript: str) -> str | None:
        """What in this sentence belongs to a record and not to a kept fact, or None.

        Two shapes, and neither is a word list: a run of six digits or more (a phone number, typed
        in any script) and a price the lexicon can read in whatever language the shop speaks
        ("पचास रुपये किलो"). Either one is a detail only a record tool can keep — remember_note
        holds knowledge, and a number or a rate filed as knowledge cannot be dialled or billed.
        """
        if plan.tool != "remember_note":
            return None
        if _PHONE_LIKE.search(transcript):
            return "a phone number"
        for segment in re.split(r"[,।?;]|\band\b", transcript):
            item = spoken.parse_line(segment)
            if item is not None and item.price_paise:
                return "a price"
        return None

    def _literal_mismatch(self, spec: tools.ToolSpec, plan: Plan, transcript: str) -> tuple[str, int, int] | None:
        """The model's number against the one the owner actually said — the model never wins a digit.

        Numbers are deterministic here and meaning is the model's job. When both readings name the
        same unit and disagree, the turn asks instead of writing a price nobody said.
        """
        items = plan.arguments.get("items")
        if not isinstance(items, list) or not items or plan.tool is None:
            return None
        heard = spoken.parse_stock_lines(transcript)
        if len(heard) != len(items):
            return None
        for said_item, heard_item in zip(items, heard):
            if not isinstance(said_item, dict):
                return None
            name = str(said_item.get("product_name") or said_item.get("name") or heard_item.name or "?")
            for mine, theirs, same_unit in (
                (said_item.get("quantity"), heard_item.quantity,
                 _unit_family(str(said_item.get("unit") or "")) == _unit_family(heard_item.unit)),
                (said_item.get("price_paise"), heard_item.price_paise, True),
            ):
                if not isinstance(mine, (int, float)) or not theirs:
                    continue  # nothing heard for this field: there is no disagreement to settle
                if not same_unit:
                    continue  # "2 dozen" read as 24 pieces is arithmetic, not a disagreement
                if int(mine) != int(theirs):
                    return (name, int(theirs), int(mine))
        return None

    # A second write of one of these in the same breath is a different job (the payment, the bill
    # line, the price), so it keeps its own turn instead of riding along with the parked one.
    ABSORB_SKIP = {"take_payment", "start_sale", "setup_finish", "add_item", "remove_item", "set_price", "set_quantity"}

    def _absorb_writes(
        self,
        *,
        db: Session,
        shop: Shop,
        session: SessionState,
        transcript: str,
        steps: list[PlanStep],
        primary: str,
    ) -> tuple[list[PendingIntent], list[PlanStep], str]:
        """Read back the rest of the breath's writes, so one "haan" writes them all.

        "Bill two kilos of sugar, put 400 on Vikram's khata, order 25 kilos and save a note" is one
        sentence with four jobs. Parking only the first turned the other three into three more
        questions, and each question was a turn the shop did not have.
        """
        ctx = tools.ToolContext(
            db=db, shop=shop, language=session.language, transcript=transcript, session=session
        )
        approved: list[PendingIntent] = []
        rest: list[PlanStep] = []
        spoken: list[str] = []
        for step in steps:
            spec = tools.resolve(step.tool or "") if step.kind == "tool" else None
            if (
                spec is None
                or not spec.requires_confirmation
                or spec.name == primary
                or spec.name in self.ABSORB_SKIP
            ):
                rest.append(step)
                continue
            try:
                args = spec.args_model.model_validate(step.arguments or {})
                proposal = spec.preflight(ctx, args) if spec.preflight else "…"
                row = self.engine.begin(
                    db, shop=shop, session=session, spec=spec, arguments=args.model_dump(), readback=proposal
                )
            except Exception as exc:  # noqa: BLE001 - an unreadable job waits for its own turn
                logger.warning("queued write %s could not be read back: %s", spec.name, exc)
                rest.append(step)
                continue
            approved.append(
                PendingIntent(
                    tool=spec.name,
                    arguments=args.model_dump(),
                    proposal=proposal,
                    transcript=transcript,
                    proposal_id=row.id,
                )
            )
            spoken.append(proposal)
        return approved, rest, " ".join(text for text in spoken if text)

    def _run_steps(
        self, *, db: Session, shop: Shop, session: SessionState, plan: Plan, transcript: str, mode: modes.Mode
    ) -> TurnResponse:
        """A multi-intent turn: the queue runs in one loop, and a write parks the rest for "haan"."""
        from app.agent.executor import Executor

        # A bare "haan" right after a write was saved is agreeing with what it just heard, not asking
        # for the same write again: "200 on your khata, haan" then "haan" put 400 on it. Only a repeat
        # of the tool that was just written is refused this way — "haan, band kar do" still closes.
        first_write = next(
            (
                step
                for step in ([PlanStep(kind="tool", tool=plan.tool, arguments=plan.arguments)] if plan.tool else [])
                + list(plan.steps)
                if step.kind == "tool"
                and (tools.resolve(step.tool or "") or None) is not None
                and tools.resolve(step.tool or "").requires_confirmation
            ),
            None,
        )
        recent = (session.plan_state or {}).get("recent")
        if (
            first_write is not None
            and recent == first_write.tool
            and session.pending is None
            and spoken.is_bare_yes(transcript)
        ):
            return self._respond(session, "answer", messages.nothing_pending(session.language), transcript, next_action="command")

        queue: list[PlanStep] = []
        current = mode
        for step in plan.steps:
            if step.kind == "tool":
                spec = tools.resolve(step.tool or "")
                if spec is not None and spec.name in GLOBAL_TOOL_NAMES:
                    handled = self._global_tool(db=db, shop=shop, session=session, spec=spec, transcript=transcript)
                    return handled or self._respond(session, "answer", plan.reply or "", transcript)
                if spec is not None and not self._permits(session, current, spec.name, setup=current == modes.Mode.SETUP):
                    logger.info("mode %s refused tool %s in a queue", current.value, spec.name)
                    queue.append(PlanStep(kind="say", text=self.engine.blocked_reply(current, session.language)))
                    continue
                # A queue may open a sale and then add to it in one breath: the mode each step is
                # judged in is the one the step before it left behind.
                if spec is not None and spec.name in modes.MODE_ENTRY_TOOLS:
                    current = modes.after_tool(current, spec.name)
            queue.append(step)

        try:
            report = Executor(self.engine).run(
                db=db, shop=shop, session=session, plan=Plan(steps=queue), transcript=transcript
            )
        except MeghnaError as exc:
            # A queue step refused in words ("that is more than the balance") is an answer the
            # owner can act on, not an HTTP error page.
            return self._error(session, exc, transcript, tool=getattr(exc, "tool", None))

        if report.parked and report.pending is not None:
            session.pending = report.pending
            # Keep the jobs that came after the write: "haan" finishes the sentence, it does not
            # drop half of it. The queue lives on the session row, so a reload resumes it too.
            # An empty remainder means the executor already ran every later step.
            rest = report.remaining
            approved, rest, extra = self._absorb_writes(
                db=db, shop=shop, session=session, transcript=transcript, steps=rest, primary=report.pending.tool
            )
            state: dict = {}
            if rest:
                state["steps"] = [step.model_dump(mode="json") for step in rest]
            if approved:
                state["approved"] = [intent.model_dump() for intent in approved]
            recent = (session.plan_state or {}).get("recent")
            if recent:
                state["recent"] = recent
            session.plan_state = state or None
            session.queued = len(rest)
            reply = f"{report.spoken} {extra}".strip() if extra else report.spoken
            return self._respond(session, "needs_confirmation", reply, transcript, tool=report.pending.tool)

        last = report.outcomes[-1] if report.outcomes else None
        if last is not None and last.kind == "ran" and last.tool == "start_sale":
            # A queue that opened the bill and named the mode in the same breath has the total in
            # hand: the payment is read back here, so the owner's "haan" closes it.
            chained = self._sale_ready_to_confirm(
                db=db,
                shop=shop,
                session=session,
                spec=tools.resolve("start_sale"),
                result=ToolResult(reply=last.text, data=last.data, status=last.status),
                transcript=transcript,
            )
            if chained is not None:
                rest = report.remaining or []
                session.plan_state = {"steps": [step.model_dump(mode="json") for step in rest]} if rest else None
                session.queued = len(rest)
                return chained
        if last is not None and last.kind == "ran" and last.tool in {"draft_order", "edit_order"}:
            # A queue that drafted the order and stopped has still asked "send it?": the send is
            # parked here, so the owner's next "haan" sends instead of the model drafting again.
            spec = tools.resolve(last.tool)
            if spec is not None:
                chained = self._order_ready_to_send(
                    db=db,
                    shop=shop,
                    session=session,
                    spec=spec,
                    result=ToolResult(reply=last.text, data=last.data, status=last.status),
                    transcript=transcript,
                )
                if chained is not None:
                    rest = report.remaining or []
                    session.plan_state = {"steps": [step.model_dump(mode="json") for step in rest]} if rest else None
                    session.queued = len(rest)
                    return chained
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

    def _order_ready_to_send(
        self, *, db: Session, shop: Shop, session: SessionState, spec: Any, result: ToolResult, transcript: str
    ) -> TurnResponse | None:
        """A drafted order ends in "send it?". The send is parked, so the owner's next "haan" sends
        it instead of the model starting a fresh draft and asking the same question again."""
        if spec.name not in {"draft_order", "edit_order"}:
            return None
        if not isinstance(result.data, dict) or not result.data.get("lines"):
            return None
        if any("supplier_id" in line and not line.get("supplier_id") for line in session.supplier_cart):
            return self._respond(
                session, "answer", messages.draft_needs_supplier(language=session.language),
                transcript, tool=spec.name, data=result.data,
            )
        send = tools.TOOLS["send_order"]
        try:
            ctx = ToolContext(
                db=db, shop=shop, language=session.language, transcript=transcript, session=session
            )
            readback = send.preflight(ctx, tools.SendOrderArgs()) if send.preflight else ""
        except MeghnaError:
            return None
        row = self.engine.begin(db, shop=shop, session=session, spec=send, arguments={}, readback=readback)
        session.pending = PendingIntent(
            tool=send.name,
            arguments={},
            proposal=readback,
            transcript=transcript,
            proposal_id=row.id,
        )
        return self._respond(session, "needs_confirmation", result.reply or readback, transcript, tool=send.name)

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
        # The credit read-back already names the customer, items, mode and total.
        reply = readback if payment_mode == "credit" else f"{result.reply} {readback}"
        return self._respond(session, "needs_confirmation", reply, transcript, tool=payment.name)

    def _re_read_with_the_mode(
        self, *, db: Session, shop: Shop, session: SessionState, pending: Any, transcript: str
    ) -> TurnResponse:
        """A restated payment method replaces the parked one and is read back for one confirmation.

        The amount, the customer and the lines were already read out; only the method is new. The old
        park is rejected outright — applying it would write the bill on a method the owner just
        changed — and a fresh one carries the corrected method and the same bill.
        """
        corrected = {**(pending.arguments or {}), "payment_mode": session.turn_payment}
        if session.turn_payment != "cash":
            corrected.pop("cash_received_paise", None)
            corrected.pop("extra_credit_paise", None)
        spec = tools.resolve(pending.tool)
        self.engine.reject(db, session, session.language)
        session.pending = None
        session.proposal_id = None
        if spec is None:
            return self._respond(
                session, "error", messages.generic_failure(session.language), transcript, "tool_not_found"
            )
        logger.info("payment re-read as %s on the open bill", session.turn_payment)
        return self._run_tool(
            db=db, shop=shop, session=session, spec=spec, arguments=corrected, transcript=transcript, reading="confirm"
        )

    def _resolve_pending(self, *, db: Session, shop: Shop, session: SessionState, transcript: str) -> TurnResponse | None:
        pending = session.pending
        assert pending is not None

        row = self.engine.row(db, shop.id, pending.proposal_id)
        if row is not None and row.status == "confirmed":
            # Another path already wrote it (an HTTP turn from the same phone, a second tab, a
            # worker). The row is a receipt, not a stale question; "that is old work" over work
            # that had just succeeded is what the owner heard.
            session.pending = None
            session.proposal_id = None
            session.mode = modes.Mode.IDLE.value
            session.plan_state = None
            session.queued = 0
            return self._respond(
                session, "answer", messages.already_applied(session.language), transcript, tool=pending.tool
            )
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

        if (pending.tool not in self.PAYMENT_TOOLS and session.turn_payment in {"cash", "upi"}
                and self._money_only(transcript)):
            # Naming a payment method is never consent to an unrelated pending write.
            if session.cart and pending.tool == "add_credit":
                session.bill_payment = session.turn_payment
                session.plan_state = {**(session.plan_state or {}), "bill_after_credit": session.turn_payment}
            return self._respond(
                session, "needs_confirmation", pending.proposal, transcript, tool=pending.tool
            )
        if pending.tool == "adjust_stock" and setup.needs_setup(db, shop):
            # Only explicit assent can change a saved count. A repeated command
            # (including "kar do") or a number is not a second confirmation.
            answer = transcript.lower().strip(" .,!?।॥")
            if spoken.setup_control(transcript) == "cancel" or detect_confirmation(transcript) == "no":
                self.engine.reject(db, session, session.language)
                return self._respond(
                    session, "cancelled", messages.setup_cancelled(session.language), transcript, tool=pending.tool,
                )
            if answer not in {"हाँ", "हां", "हा", "हाँ जी", "હા", "हो", "haan", "han", "yes", "yes please"}:
                return self._respond(session, "needs_confirmation", pending.proposal, transcript, tool=pending.tool)
            verdict = "yes"
        else:
            verdict = detect_confirmation(transcript)
        control = spoken.setup_control(transcript) if pending.tool in {"setup_add_stock", "setup_finish"} else None
        if control == "unclear":
            return self._respond(
                session, "needs_confirmation", messages.confirmation_not_understood(session.language),
                transcript, tool=pending.tool,
            )
        if control == "confirm":
            verdict = "yes"
        if verdict is None and (self._wants_close(transcript) or self._wants_open(transcript)):
            # A shop command on its own ("dukaan band kar do") is not an answer to the read-back;
            # it is planned normally. With a "haan" in front it is a confirmation plus a command, and
            # the open happens right after the write below.
            return None
        if pending.tool == "setup_add_stock" and control != "confirm" and slots.names_new_items(db, shop.id, transcript):
            # A new stock line is never just a "haan": it goes into the queue, which still holds
            # everything said so far.
            self.engine.reject(db, session, session.language)
            return None
        if pending.tool in self.PAYMENT_TOOLS and session.turn_payment:
            # "nahi, UPI se diya" or "Customer is paying by UPI instead" corrects the money. The bill,
            # the customer and the amount were already read out, so the corrected mode is read back
            # once and settles on the next "haan": no silent write on a mode she did not confirm, and
            # no cancelled bill over a correction.
            return self._re_read_with_the_mode(db=db, shop=shop, session=session, pending=pending, transcript=transcript)
        if verdict is None:
            # Not a yes and not a no: answer this turn normally and keep the park for the next
            # "haan" instead of repeating the read-back at the owner.
            verdict = self._llm_verdict(db=db, shop=shop, session=session, transcript=transcript)
        if verdict is None:
            if pending.tool == "setup_add_stock":
                return None
            # A sentence that is neither a yes nor a no is new work, not an answer: it is planned on
            # its own, and the read-back the owner talked past is held aside so their next "haan"
            # still settles it. Repeating the question answered "make it 15 bags" with the old draft.
            session.pending = None
            session.pending_held = pending
            return None
        if verdict == "no":
            if pending.tool == "send_order":
                session.supplier_cart = []
            self.engine.reject(db, session, session.language)
            session.plan_state = None
            session.queued = 0
            return self._respond(session, "cancelled", messages.sale_cancelled(session.language), transcript, tool=pending.tool)
        if pending.tool == "take_payment" and self._re_prices_the_bill(session, transcript):
            # "haan, 45 rupaye kilo karke bech do" agrees and re-prices in the same breath: the turn
            # is planned so the new rate reaches the bill first, and the parked sale still answers it.
            return None

        if pending.tool == "setup_add_stock":
            # Another session may have changed the shared draft after this read-back.
            current = slots.load(db, shop.id)
            if not slots.complete(current) or slots.read_back(current, session.language) != pending.proposal:
                self.engine.reject(db, session, session.language)
                return self._slot_reply(
                    db=db, shop=shop, session=session, transcript=transcript,
                    state=setup.context(db, shop, session.language),
                )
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
        if (pending.tool == "add_supplier" and result.status == "saved" and session.supplier_cart
                and all("supplier_id" in line and not line["supplier_id"] for line in session.supplier_cart)):
            from app.services import supplier_channel

            supplier = supplier_channel.find_supplier(db, shop.id, (result.data or {}).get("phone") or "")
            if supplier is not None:
                session.supplier_cart = [
                    {**line, "supplier_id": supplier.id, "supplier_name": supplier.name}
                    for line in session.supplier_cart
                ]
                ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session)
                readback = tools.TOOLS["send_order"].preflight(ctx, tools.SendOrderArgs())
                order = ToolResult(reply=f"{result.reply} {readback}", data={"lines": session.supplier_cart})
                return self._order_ready_to_send(
                    db=db, shop=shop, session=session, spec=tools.TOOLS["draft_order"],
                    result=order, transcript=transcript,
                )
        applied = self._settle_held(
            db=db, shop=shop, session=session, applied=applied, transcript=transcript, settled_tool=pending.tool
        )
        # "Ha haan, save kar do aur dukaan chalu kar do" is one breath: the confirm that saved the
        # shelf also opens the shop, instead of asking the owner to say it again.
        if self._wants_open(transcript) and not slots.load(db, shop.id)["items"] and setup.needs_setup(db, shop):
            ready = setup.finish(db, shop, session.language)
            shops.set_open(db, shop, open=True)
            opened = self._result(
                db, shop, session,
                ToolResult(
                    reply=messages.setup_ready(items_count=ready.items_count, language=session.language),
                    status="saved",
                    data={
                        "summary": f"Setup complete: {ready.items_count} items on the shelf",
                        "setup": setup.context(db, shop, session.language),
                        "items_count": ready.items_count,
                    },
                ),
                transcript,
                tool="setup_finish",
            )
            applied = applied.model_copy(
                update={"reply": f"{applied.reply} {opened.reply}".strip(),
                        "data": {**(applied.data or {}), **(opened.data or {})}}
            )
        applied = self._apply_approved(db=db, shop=shop, session=session, applied=applied, transcript=transcript)
        bill_mode = (session.plan_state or {}).get("bill_after_credit")
        finished = self._finish_queue(db=db, shop=shop, session=session, applied=applied, transcript=transcript)
        if (pending.tool == "add_credit" and bill_mode in {"cash", "upi"} and session.cart
                and session.pending is None and finished.status == "saved"):
            payment = self._run_tool(
                db=db, shop=shop, session=session, spec=tools.TOOLS["take_payment"],
                arguments={"payment_mode": bill_mode}, transcript=bill_mode, reading="command",
            )
            return payment.model_copy(update={"reply": f"{finished.reply} {payment.reply}"})
        return finished

    def _apply_approved(
        self, *, db: Session, shop: Shop, session: SessionState, applied: TurnResponse, transcript: str
    ) -> TurnResponse:
        """The writes the read-back already spoke, in the order they were said.

        One "haan" answers the whole sentence, so every job it covered is written now rather than
        asked about again. A job that fails on its own (no stock, a closed counter) is spoken and the
        rest still stand: half a sentence done and said beats half a sentence lost.
        """
        approved = list((session.plan_state or {}).get("approved") or [])
        if not approved:
            return applied
        state = dict(session.plan_state or {})
        state.pop("approved", None)
        session.plan_state = state or None
        reply = applied.reply
        data = dict(applied.data or {})
        paid = self._paid_customer(applied) if (applied.tool or "") == "record_payment" else ""
        for item in approved:
            if paid and self._charges_customer(str(item.get("tool") or ""), item.get("arguments") or {}, paid):
                # The same 700 came back in the same "haan": the payment cleared the khata and the
                # charge written in the same breath put it back, so the balance never moved.
                logger.info("approved %s dropped: the payment settled that khata", item.get("tool"))
                continue
            spec = tools.resolve(str(item.get("tool") or ""))
            if spec is None:
                continue
            try:
                result, _ = self.engine.apply(
                    db,
                    shop=shop,
                    session=session,
                    spec=spec,
                    arguments=item.get("arguments") or {},
                    transcript=transcript,
                    proposal_id=item.get("proposal_id"),
                )
            except MeghnaError as exc:
                reply = f"{reply} {exc.message}".strip()
                continue
            except Exception:
                logger.exception("approved write %s crashed", item.get("tool"))
                continue
            if not isinstance(result, ToolResult):
                stored = result or {}
                result = ToolResult(
                    reply=stored.get("reply", ""), data=stored.get("data"), status=stored.get("status", "saved")
                )
            row = self.engine.row(db, shop.id, item.get("proposal_id"))
            if row is not None:
                self.engine.finish(db, session, row, spec.name, result)
            reply = f"{reply} {result.reply}".strip()
            data.update(result.data or {})
        return applied.model_copy(update={"reply": reply, "data": data})

    def _finish_queue(
        self, *, db: Session, shop: Shop, session: SessionState, applied: TurnResponse, transcript: str
    ) -> TurnResponse:
        """The write is done: run the steps it held back, and read back the whole sentence as one."""
        steps = (session.plan_state or {}).get("steps") or []
        applied_payment = (applied.tool or "") in self.PAYMENT_TOOLS and applied.status == "saved"
        if applied_payment:
            # The bill is settled: a payment step still queued for it would write the same sale
            # twice and read the same sentence back twice.
            steps = [step for step in steps if step.get("tool") not in self.PAYMENT_TOOLS]
        # The tool that was just written stays on the session for one turn: a bare "haan" behind a
        # saved write is agreement with it, not a request to write it again (200 became 400).
        recent = applied.tool if applied.status == "saved" else (session.plan_state or {}).get("recent")
        session.plan_state = {"recent": recent} if recent else None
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
        # The close says its own complete sentence: the day's numbers, then the shut counter. A
        # queued "say" behind it only narrates the same tool, and the owner heard it twice.
        if tail and (applied.tool == "close_shop" or spoken.already_said(tail, applied.reply)):
            tail = ""
        reply = f"{applied.reply} {tail}".strip() if tail else applied.reply
        if report.parked and report.pending is not None:
            rest = report.remaining
            approved, rest, extra = self._absorb_writes(
                db=db, shop=shop, session=session, transcript=transcript, steps=rest, primary=report.pending.tool
            )
            state: dict = {}
            if rest:
                state["steps"] = [step.model_dump(mode="json") for step in rest]
            if approved:
                state["approved"] = [intent.model_dump() for intent in approved]
            if recent:
                state["recent"] = recent
            session.pending = report.pending
            session.plan_state = state or None
            session.queued = len(rest)
            reply = f"{reply} {extra}".strip() if extra else reply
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
            # A supplier whose name is waiting for its number is not a bill either: a "no" drops
            # that draft too, or the number question goes on closing every later turn.
            from app.agent import drafts

            if self._supplier_number_waits(db, shop) or (
                session.pending is not None and session.pending.tool == "add_supplier"
            ):
                drafts.mark(db, shop.id, "add_supplier", "cancelled")
                db.commit()
            return self._respond(
                session, "answer", messages.sale_cancelled(session.language), transcript, tool="reject"
            )
        return None

    def _llm_verdict(self, *, db: Session, shop: Shop, session: SessionState, transcript: str) -> str | None:
        """The word lists did not settle a yes or no; ask the model once, and only for that."""
        docs = [
            ToolDoc(name="confirm", description="The owner agrees to what was just read back.", arguments_schema={}),
            ToolDoc(name="reject", description="The owner does not agree, or wants to drop it.", arguments_schema={}),
            ToolDoc(
                name="something_else",
                description=(
                    "The owner said something new that is neither yes nor no (another command, a "
                    "correction, a question). Pick this whenever it is not plain agreement."
                ),
                arguments_schema={},
            ),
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
        if isinstance(exc, CatalogueLocked):
            # The refusal is already a spoken sentence, built where the rule is kept.
            return self._respond(session, "answer", exc.message, transcript, exc.code, tool=tool)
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
        if isinstance(exc, tools.SmallerUnitRequired):
            return self._respond(session, "answer", exc.message, transcript, exc.code, tool=tool)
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
        # Every finished job is followed by a quiet "over to you", so the worker can go on or stop.
        # It is never added to a reply that asks something, and never while a confirmation or a
        # clarification is open: "और कुछ चाहिए?" tacked onto "पैसे कैसे मिले?" or "सही है?" got
        # answered "नहीं", and that "नहीं" read as a rejection and cancelled the entry she asked about.
        # A reply asking anything — a payment question, a name, a read-back — ends this list early.
        still_open = session.pending is not None or session.pending_clarification is not None
        asks = "?" in reply or "？" in reply
        followup = (
            messages.next_up(session.language)
            if status in ("answer", "saved", "cancelled", "error")
            and next_action != "command"
            and not (data or {}).get("camera")
            and not asks
            and not still_open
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


def pin_language(db: Session, shop: Shop, session: SessionState) -> Language | None:
    """An owned shop answers in the owner's primary language, whatever the microphone heard.

    The reply language used to follow the transcript, so one Devanagari reading moved an English
    shop to Hindi and "what is the status of the shop" — a single English marker — could not move it
    back: the answer came back in Hindi. The owner chose the language at the door and it is stored
    on the shop; that is the answer. `set_language` still changes it, because that writes the shop.

    Returns the pinned language, or None for a shop no owner has claimed (the demo shelf), whose
    caller may then take the screen's word for it.
    """
    primary = owners.primary_language(db, shop)
    if primary is not None and session.language != primary:
        logger.info("language pinned to the owner's %s (session was %s)", primary, session.language)
        session.speak_language(primary)
    return primary
