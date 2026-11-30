"""The engine object the orchestrator talks to.

Small on purpose: it answers four questions and nothing else.
  1. Which mode is this session in, and which tools does that mode offer?
  2. Is this tool call allowed, or does it belong to work the owner has not asked for?
  3. For a write: park it as a proposal and return the row.
  4. For a yes: run it once under an idempotency key and hand back the result.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app import messages
from app.engine import modes
from app.engine import proposals as proposal_store
from app.engine.idempotency import run_once
from app.models import Proposal, Shop
from app.orchestrator.session_manager import SessionState
from app.orchestrator.tools import ToolContext, ToolResult, ToolSpec
from app.schemas import Language
from app.services.errors import MeghnaError

logger = logging.getLogger(__name__)


class EngineBlocked(MeghnaError):
    """The model asked for work that the current mode does not own."""

    code = "mode_blocked"


@dataclass
class Engine:
    live_ttl_minutes: int = 2

    def mode(self, session: SessionState) -> modes.Mode:
        return modes.parse(session.mode)

    def allows(self, mode: modes.Mode, tool: str) -> bool:
        return modes.permitted(mode, tool)

    def release(self, session: SessionState) -> None:
        """A turn does not silently change the mode: the owner steps out with back_to_idle (or a
        confirmed write, which closes the job it belonged to). An open bill keeps its mode so the
        next "aur do kilo" still lands in the cart."""
        if session.pending is None and session.mode == modes.Mode.SETUP.value:
            session.mode = modes.Mode.IDLE.value

    def begin(
        self,
        db: Session,
        *,
        shop: Shop,
        session: SessionState,
        spec: ToolSpec,
        arguments: dict,
        readback: str,
        source: str = "live",
        action: str = "",
        workflow_thread_id: str | None = None,
    ) -> Proposal:
        row = proposal_store.create(
            db,
            shop_id=shop.id,
            session_id=session.id,
            tool=spec.name,
            arguments=arguments,
            reply=readback,
            source=source,
            action=action or spec.name,
            workflow_thread_id=workflow_thread_id,
            ttl=proposal_store.LIVE_TTL if source == "live" else proposal_store.BACKOFFICE_TTL,
        )
        if source == "live":
            session.proposal_id = row.id
            session.mode = (modes.mode_for_tool(spec.name) or modes.parse(session.mode)).value
        return row

    def expired(self, row: Proposal) -> bool:
        return row.expires_at <= datetime.now(timezone.utc)

    def row(self, db: Session, shop_id: int, proposal_id: str | None) -> Proposal | None:
        if not proposal_id:
            return None
        return proposal_store.get(db, shop_id, proposal_id)

    def abandon(self, db: Session, row: Proposal | None) -> None:
        """A confirm that could not be carried out leaves the proposal answered, not pending."""
        if row is not None and row.status == "pending":
            proposal_store.resolve(db, row, "rejected")

    def apply(
        self,
        db: Session,
        *,
        shop: Shop,
        session: SessionState,
        spec: ToolSpec,
        arguments: dict,
        transcript: str,
        proposal_id: str | None,
    ) -> tuple[ToolResult, bool]:
        """Run the confirmed call once. The key is the proposal, so a repeated "yes" is a replay."""
        key = proposal_id or f"{session.id}:{spec.name}:{datetime.now(timezone.utc).isoformat()}"
        context = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session)
        result, replayed = run_once(
            db,
            shop_id=shop.id,
            key=key,
            scope=spec.name,
            action=lambda: spec.run(context, spec.args_model(**arguments)),
        )
        if replayed:
            logger.info("replayed confirmed %s for proposal %s", spec.name, proposal_id)
        return result, replayed  # type: ignore[return-value]

    def reject(self, db: Session, session: SessionState, language: Language) -> None:
        row = self.row(db, session.shop_id, session.proposal_id)
        if row is not None and row.status == "pending":
            proposal_store.resolve(db, row, "rejected")
        session.proposal_id = None
        session.mode = modes.Mode.IDLE.value
        session.pending = None

    def finish(self, db: Session, session: SessionState, row: Proposal | None, tool: str, result: ToolResult) -> None:
        if row is not None:
            proposal_store.resolve(db, row, "confirmed", result.data or {"reply": result.reply})
        session.proposal_id = None
        session.pending = None
        session.mode = modes.after_confirmation(modes.parse(session.mode), tool).value

    def blocked_reply(self, mode: modes.Mode, language: Language) -> str:
        return messages.mode_blocked(modes.label(mode, language), language)

    def sweep(self, db: Session, shop_id: int) -> int:
        return proposal_store.sweep(db, shop_id)
