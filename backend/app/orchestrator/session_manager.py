"""Conversation state, stored in `voice_sessions` so a turn survives a restart or second worker.

The store is deliberately thin: it loads one row into a `SessionState`, and the caller saves the
state back after the turn. Pending intents live in the same row, so a read-back waiting for "yes"
is still there after a deploy.
"""

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import cast

from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.language import assess, next_language
from app.models import VoiceSession
from app.providers.base import HistoryTurn
from app.schemas import Language
from app.services.errors import MeghnaError

logger = logging.getLogger(__name__)


class PendingIntent(BaseModel):
    """A validated tool call that is waiting for the worker to say yes."""

    tool: str
    arguments: dict
    proposal: str
    transcript: str
    proposal_id: str | None = None
    # Asked again once after being talked past; a second talk-past drops it instead of repeating.
    reoffered: bool = False


class PendingClarification(BaseModel):
    """A tool whose arguments are incomplete: the question is parked, the known args ride along.

    The next "yes"-shaped answer ("do kilo", "500 ke") is merged into the known arguments and the
    tool is retried — the owner never repeats the whole sentence for one missing field.
    """

    tool: str
    arguments: dict
    question: str
    field: str | None = None
    # The choices a question offered ("Sugar ya Tea Masala?"): the answer may pick one by place.
    candidates: list[str] = Field(default_factory=list)
    # A question about the catalogue draft rather than a tool argument ("doosre item ka rate?").
    # The draft owns the answer, so the setup turn reads it and this record never fills an argument.
    draft_kind: str | None = None
    item_index: int | None = None


@dataclass
class SessionState:
    id: str
    shop_id: int
    language: Language
    history: list[HistoryTurn] = field(default_factory=list)
    pending: PendingIntent | None = None
    # A read-back the owner talked past ("make it 15 bags instead") instead of answering. It keeps
    # its own slot so the sentence they did say runs, and the question they still owe is asked
    # again after it, never repeated at them in place of an answer.
    pending_held: PendingIntent | None = None
    pending_clarification: PendingClarification | None = None
    mode: str = "IDLE"
    proposal_id: str | None = None
    cart: list = field(default_factory=list)
    supplier_cart: list = field(default_factory=list)
    cart_at: float | None = None
    # The customer named while the bill was being built ("Savita ke liye"). The payment turn rarely
    # repeats the name, so the bill carries it to the write instead of losing it.
    bill_customer: str | None = None
    # The money words said while this bill was open. Never read from an earlier bill: a "nakad" for
    # the last customer must not pay the next one's bill.
    bill_payment: str | None = None
    # The money word said on this breath only; folded into `bill_payment` at the end of the turn.
    turn_payment: str | None = None
    # The goods the shop last named, so "ek bottle" or "उसमें से एक" has something to point at
    # without the owner repeating a name the agent already heard.
    last_product: str | None = None
    language_candidate: Language | None = None
    language_streak: int = 0
    last_skills: list[str] = field(default_factory=list)
    queued: int = 0
    plan_state: dict | None = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def remember(self, role: str, text: str, limit: int) -> None:
        self.history.append(HistoryTurn(role=role, text=text))
        del self.history[: max(0, len(self.history) - limit)]

    def hear(self, text: str, *, reported: Language | None = None) -> None:
        """Follow the language actually spoken; strong evidence switches, weak evidence waits."""
        spoken = assess(text, hint=reported or self.language)
        before = self.language
        self.language, self.language_candidate, self.language_streak = next_language(
            self.language,
            spoken,
            candidate=self.language_candidate,
            streak=self.language_streak,
        )
        if self.language != before:
            logger.info("session %s switched language %s -> %s", self.id, before, self.language)

    def speak_language(self, language: Language) -> None:
        """An explicit choice by the owner: it wins and clears any evidence built up so far."""
        self.language = language
        self.language_candidate = None
        self.language_streak = 0


class SessionNotFound(MeghnaError):
    code = "session_not_found"


def _epoch(value: datetime | None) -> float:
    if value is None:
        return time.time()
    return value.timestamp()


class SessionStore:
    """Durable session store. Every method takes the request's DB session."""

    def __init__(self, ttl_minutes: int = 60, max_history: int = 12) -> None:
        self.ttl_seconds = ttl_minutes * 60
        self.max_history = max_history

    def create(self, db: Session, shop_id: int, language: Language) -> SessionState:
        state = SessionState(id=uuid.uuid4().hex, shop_id=shop_id, language=language)
        db.add(VoiceSession(id=state.id, shop_id=shop_id, language=language, pending=None, history=[]))
        db.commit()
        self._sweep(db)
        logger.info("session created id=%s shop_id=%s language=%s", state.id, shop_id, language)
        return state

    def get(self, db: Session, session_id: str) -> SessionState:
        row = db.get(VoiceSession, session_id)
        if row is None:
            raise SessionNotFound("This voice session has expired. Start a new one.")
        updated_at = _epoch(row.updated_at)
        if time.time() - updated_at > self.ttl_seconds:
            db.delete(row)
            db.commit()
            raise SessionNotFound("This voice session has expired. Start a new one.")
        state = SessionState(
            id=row.id,
            shop_id=row.shop_id,
            language=cast(Language, row.language),
            history=[HistoryTurn(**entry) for entry in (row.history or [])],
            pending=PendingIntent(**row.pending) if row.pending else None,
            pending_held=(
                PendingIntent(**row.context["held_order"]) if (row.context or {}).get("held_order") else None
            ),
            pending_clarification=(
                PendingClarification(**row.context["pending_clarification"])
                if (row.context or {}).get("pending_clarification")
                else None
            ),
            mode=row.mode or "IDLE",
            proposal_id=row.proposal_id,
            cart=[line for line in row.cart or [] if "supplier_id" not in line],
            supplier_cart=list((row.context or {}).get("supplier_cart") or [
                line for line in row.cart or [] if "supplier_id" in line
            ]),
            cart_at=_epoch(row.cart_at) if row.cart_at else None,
            plan_state=row.plan_state or None,
            queued=len(((row.plan_state or {}).get("steps")) or []),
            language_candidate=cast(Language | None, (row.context or {}).get("language_candidate")),
            language_streak=int((row.context or {}).get("language_streak") or 0),
            bill_customer=(row.context or {}).get("bill_customer"),
            bill_payment=(row.context or {}).get("bill_payment"),
            last_product=(row.context or {}).get("last_product"),
            created_at=_epoch(row.created_at),
            updated_at=updated_at,
        )
        # The row is not touched here: `save` writes updated_at at the end of the turn, which is
        # also the only write that needs to happen. A touch per read was a second round trip.
        return state

    def refresh(self, db: Session, state: SessionState) -> SessionState:
        """Reload the durable half of a session another path wrote, keeping this turn's scratch.

        The websocket holds one state object for the life of the socket while an HTTP turn (or the
        phone's second tab) loads, writes and saves the same row. Without this the socket answered
        from its own stale copy: it re-asked a question the row had already answered, and called a
        proposal the other path had just confirmed "old work". Only supplier holds persist. Payment cues
        are per-breath and stay as this turn left them.
        """
        fresh = self.get(db, state.id)
        for name in (
            "language",
            "history",
            "pending",
            "pending_clarification",
            "pending_held",
            "mode",
            "proposal_id",
            "cart",
            "supplier_cart",
            "cart_at",
            "plan_state",
            "queued",
            "language_candidate",
            "language_streak",
            "bill_customer",
            "bill_payment",
            "last_product",
            "updated_at",
        ):
            setattr(state, name, getattr(fresh, name))
        return state

    def save(self, db: Session, state: SessionState) -> None:
        """Persist language, pending intent and history after a turn. No-op if the shop was reset."""
        row = db.get(VoiceSession, state.id)
        if row is None:
            return
        row.language = state.language
        row.pending = state.pending.model_dump() if state.pending else None
        row.context = {
            **(row.context or {}),
            # Written even when None: a merged dict would otherwise keep an answered question
            # forever and resume it on a later, unrelated turn.
            "pending_clarification": (
                state.pending_clarification.model_dump() if state.pending_clarification else None
            ),
            "supplier_cart": state.supplier_cart,
            "held_order": (
                state.pending_held.model_dump()
                if state.pending_held and state.pending_held.tool == "send_order" else None
            ),
            "language_candidate": state.language_candidate,
            "language_streak": state.language_streak,
            # The session is rebuilt from this row every turn, so a customer or product named on
            # the last turn is gone unless it is written here.
            "bill_customer": state.bill_customer,
            "bill_payment": state.bill_payment,
            "last_product": state.last_product,
        }
        row.mode = state.mode
        row.proposal_id = state.proposal_id
        row.plan_state = state.plan_state
        row.cart = state.cart
        row.cart_at = (
            datetime.fromtimestamp(state.cart_at, tz=timezone.utc) if state.cart_at and state.cart else None
        )
        row.history = [turn.model_dump() for turn in state.history]
        row.updated_at = datetime.now(timezone.utc)
        db.commit()

    def _sweep(self, db: Session) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=self.ttl_seconds)
        expired = db.execute(delete(VoiceSession).where(VoiceSession.updated_at < cutoff)).rowcount
        db.commit()
        if expired:
            logger.info("swept %s expired sessions", expired)
