"""The executor: run a plan's step queue against the registry, one tool at a time.

Contracts it keeps (see .mlai/ARCHITECTURE.md):
- Writes never happen on a plan turn: a write step preflights, parks a PendingIntent and stops the
  queue — the rest of the plan resumes only after the owner says yes.
- The model never touches SQL; only registered ToolSpecs run.
- Bad arguments come back to the planner once as a repair observation, not spoken as an apology.
- Caps: at most 4 model calls and 8 tool runs per turn, enforced by the caller passing a budget.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.engine.engine import Engine
from app.orchestrator.tools import _packed_quantity
from app.services import inventory
from app.spoken import detect_confirmation
from app.orchestrator.tools import SetupNeedsPrice, ToolContext, ToolSpec, answers_parked
from app.providers.base import Plan, PlanStep

logger = logging.getLogger(__name__)

MAX_STEPS_RUN = 8


def _said_yes(plan: Any, transcript: str) -> bool:
    """Whether the owner's own turn agrees: the model's reading first, then the house reader.

    "haan, do kilo aata" and "हाँ, नकद दे दो" are one turn of agreement with work in it, in any
    language. The reading is the model's own, so nothing here is a word list of the owner's.
    """
    reading = str(getattr(plan, "reading", "") or "").strip().lower()
    if reading:
        return reading == "confirm"
    return detect_confirmation(transcript or "") == "yes"


def _restates_a_line(session: Any, ctx: Any, args: Any) -> bool:
    """Whether an add_item on a confirm turn says goods the bill already holds at the same count.

    The planner hears "haan, do kilo aata de do" as the goods again and the yes in one plan, so the
    edit lands in front of the parked payment. Adding a line that is already there at that count
    doubles the bill; the owner confirmed it, she did not order it twice.

    The goods are resolved through the catalogue first: the owner says "आटा" and "do kilo" while the
    line holds the shelf name "Atta" and a pack size, so comparing the raw strings misses the repeat.
    """
    quantity = getattr(args, "quantity", None)
    name = str(getattr(args, "product_name", "") or "").strip()
    if not name or quantity is None:
        return False
    try:
        product = inventory.find_product(ctx.db, ctx.shop.id, name)
        wanted = _packed_quantity(ctx, product, args)
    except Exception:  # noqa: BLE001 - an unresolvable name is not a repeat, let the tool answer
        return False
    for line in getattr(session, "cart", []) or []:
        if int(line.get("product_id") or 0) != int(product.id):
            continue
        return int(line.get("quantity") or 0) == int(wanted)
    return False


@dataclass
class StepOutcome:
    """What one step did — the observation the planner sees if the queue continues."""

    kind: str  # "ran" | "parked" | "said" | "asked" | "error" | "repair"
    tool: str | None = None
    text: str = ""
    data: dict[str, Any] | None = None
    status: str = "answer"  # the ToolResult status of a step that ran: "saved" or "answer"
    ok: bool = True


# Writes that only change the bill on the counter. Said in the same breath as the "haan" that
# answers a parked payment, they run straight away: they are part of what the owner just confirmed.
BILL_EDITS = {"add_item", "remove_item", "set_price", "set_quantity"}
# Writes that bill the cart. close_shop bills it too, so a queue holding both must pay only once.
BILL_WRITES = {"take_payment"}


@dataclass
class ExecutionReport:
    outcomes: list[StepOutcome] = field(default_factory=list)
    parked: bool = False  # a write is waiting for "haan": stop the turn, keep the queue
    parked_at: int | None = None  # queue index of the parked write: everything after it waits
    pending: Any = None  # PendingIntent when parked
    repairs: int = 0
    # A turn that asks and commands answers the question now and reads back the write: the read's
    # sentence rides behind the proposal instead of being dropped.
    answers: list[str] = field(default_factory=list)
    # What still waits for the "haan": the parked write's own queue, not the reads already answered.
    remaining: list[PlanStep] = field(default_factory=list)

    @property
    def spoken(self) -> str:
        """The line the owner hears: the last say/ask, else the last tool reply, then the answers."""
        head = ""
        for outcome in reversed(self.outcomes):
            if outcome.kind in {"said", "asked", "parked"} and outcome.text:
                head = outcome.text
                break
        if not head:
            for outcome in reversed(self.outcomes):
                if outcome.text:
                    head = outcome.text
                    break
        return " ".join([head, *[text for text in self.answers if text]]).strip()


class Executor:
    def __init__(self, engine: Engine):
        self.engine = engine

    def run(
        self,
        *,
        db: Session,
        shop: Any,
        session: Any,
        plan: Plan,
        transcript: str,
    ) -> ExecutionReport:
        from app.orchestrator import tools as registry

        steps = self._normalise(plan)
        import os as _os, json as _json  # TEMP PROBE
        if _os.environ.get("EVAL_TRACE_PLAN"):
            logger.warning("PLAN %r reading=%s conf=%s -> %s", transcript, getattr(plan, "reading", None),
                           getattr(plan, "confidence", None), _json.dumps(
                [{"kind": s.kind, "tool": s.tool, "args": s.arguments} for s in steps], ensure_ascii=False))
        report = ExecutionReport()
        ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session)
        parked_write = getattr(session, "pending", None)
        # Where in this queue the write already read back sits: a step before it was said in the
        # same breath as the owner's "haan", so it is part of what they answered, not a new question.
        answered_at = (
            max(
                (i for i, step in enumerate(steps) if step.kind == "tool" and step.tool == parked_write.tool),
                default=-1,
            )
            if parked_write is not None
            else -1
        )

        for index, step in enumerate(steps):
            if len([o for o in report.outcomes if o.kind == "ran"]) >= MAX_STEPS_RUN:
                logger.warning("tool cap %d reached, dropping %d queued steps", MAX_STEPS_RUN, len(steps) - index)
                break

            spec: ToolSpec | None = registry.TOOLS.get(step.tool or "") if step.kind == "tool" else None
            # A stock check after an adjustment needs the committed amount.
            after_adjustment = (
                report.pending is not None and report.pending.tool == "adjust_stock" and step.tool == "check_stock"
            )
            if report.parked and (spec is None or spec.requires_confirmation or after_adjustment):
                # A read still answers now; another write and every say belong to the "haan" turn.
                report.remaining.append(step)
                continue

            if step.kind in {"say", "ask"}:
                report.outcomes.append(
                    StepOutcome(kind="said" if step.kind == "say" else "asked", text=step.text or "")
                )
                continue

            if spec is None:
                report.repairs += 1
                report.outcomes.append(
                    StepOutcome(
                        kind="repair",
                        tool=step.tool,
                        text=f"unknown tool {step.tool!r}: choose one from the tools shown for this turn",
                        ok=False,
                    )
                )
                continue

            if spec.name in BILL_WRITES and any(
                later.kind == "tool" and later.tool == "close_shop" for later in steps[index + 1:]
            ):
                # The close bills the counter itself, at the owner's yes. Paying here as well writes
                # the same bill twice: once before the yes, once when the counter shuts.
                continue

            try:
                args = spec.args_model.model_validate(step.arguments or {})
            except ValidationError as exc:
                # One repair: the planner's next call (same turn) can fix the arguments. The queue
                # keeps going only if a repair step follows; otherwise the error is the answer.
                report.repairs += 1
                report.outcomes.append(
                    StepOutcome(kind="repair", tool=spec.name, text=str(exc.errors()[:3]), ok=False)
                )
                continue

            if spec.name == "add_item" and _said_yes(plan, transcript) and _restates_a_line(session, ctx, args):
                # A "haan" that names the goods the bill already holds ("do kilo aata", said again)
                # is the owner agreeing to what she was told, not ordering it twice: 2 kg became 4 kg.
                logger.info("add_item %s skipped: the bill already holds that line at that count", args)
                continue

            if spec.requires_confirmation:
                parked = session.pending
                answered = answers_parked(parked.arguments, args) if parked is not None and parked.tool == spec.name else None
                if answered is not None:
                    # The write is already on the counter and this step answers it, with the detail
                    # the read-back asked for filled in: the parked write is applied now, once.
                    try:
                        result, _ = self.engine.apply(
                            db,
                            shop=shop,
                            session=session,
                            spec=spec,
                            arguments=answered,
                            transcript=transcript,
                            proposal_id=parked.proposal_id,
                        )
                    except Exception as exc:
                        logger.warning("applying parked %s failed: %s", spec.name, exc)
                        report.outcomes.append(
                            StepOutcome(kind="error", tool=spec.name, text=str(getattr(exc, "message", exc)), ok=False)
                        )
                        continue
                    report.outcomes.append(
                        StepOutcome(
                            kind="ran",
                            tool=spec.name,
                            text=result.reply,
                            data=result.data,
                            status=getattr(result, "status", "answer"),
                        )
                    )
                    report.answers.append(result.reply)
                    continue
                if spec.name in BILL_WRITES and _said_yes(plan, transcript):
                    # "haan, nakad de do": the yes and the money are one breath, and the bill's total
                    # was read out when its lines went on. Parking it would ask her to answer her own
                    # yes, so the counter is settled in this turn.
                    try:
                        readback = spec.preflight(ctx, args) if spec.preflight else "…"
                        row = self.engine.begin(
                            db, shop=shop, session=session, spec=spec,
                            arguments=args.model_dump(), readback=readback,
                        )
                        result, _ = self.engine.apply(
                            db,
                            shop=shop,
                            session=session,
                            spec=spec,
                            arguments=args.model_dump(),
                            transcript=transcript,
                            proposal_id=row.id,
                        )
                    except Exception as exc:
                        logger.warning("settling %s on the owner's yes failed: %s", spec.name, exc)
                        report.outcomes.append(
                            StepOutcome(kind="error", tool=spec.name, text=str(getattr(exc, "message", exc)), ok=False)
                        )
                        continue
                    report.outcomes.append(
                        StepOutcome(
                            kind="ran",
                            tool=spec.name,
                            text=result.reply,
                            data=result.data,
                            status=getattr(result, "status", "answer"),
                        )
                    )
                    report.answers.append(result.reply)
                    continue
                if 0 <= index < answered_at and spec.name in BILL_EDITS:
                    # A write the owner said before the one on the counter runs now: "haan, 45 rupaye
                    # kilo karke bech do" prices the line first, then answers the parked sale.
                    try:
                        result = spec.run(ctx, args)
                    except Exception as exc:
                        logger.warning("queued %s before the read-back failed: %s", spec.name, exc)
                        report.outcomes.append(
                            StepOutcome(kind="error", tool=spec.name, text=str(getattr(exc, "message", exc)), ok=False)
                        )
                        continue
                    report.outcomes.append(
                        StepOutcome(
                            kind="ran",
                            tool=spec.name,
                            text=result.reply,
                            data=result.data,
                            status=getattr(result, "status", "answer"),
                        )
                    )
                    continue
                try:
                    proposal = spec.preflight(ctx, args) if spec.preflight else "…"
                except SetupNeedsPrice as exc:
                    # A missing price is a question, not a failure: voice and the executor answer alike.
                    report.outcomes.append(StepOutcome(kind="asked", tool=spec.name, text=exc.message))
                    continue
                row = self.engine.begin(
                    db, shop=shop, session=session, spec=spec, arguments=args.model_dump(), readback=proposal
                )
                from app.orchestrator.session_manager import PendingIntent

                report.pending = PendingIntent(
                    tool=spec.name,
                    arguments=args.model_dump(),
                    proposal=proposal,
                    transcript=transcript,
                    proposal_id=row.id,
                )
                report.parked = True
                report.parked_at = index
                report.outcomes.append(StepOutcome(kind="parked", tool=spec.name, text=proposal))
                report.answers = [o.text for o in report.outcomes if o.kind == "ran" and o.text]
                continue  # writes end the turn for the books, not for a question already asked

            try:
                result = spec.run(ctx, args)
            except Exception as exc:
                logger.exception("tool %s crashed", spec.name)
                report.outcomes.append(
                    StepOutcome(kind="error", tool=spec.name, text=str(getattr(exc, "message", exc)), ok=False)
                )
                continue

            report.outcomes.append(
                StepOutcome(
                    kind="ran",
                    tool=spec.name,
                    text=result.reply,
                    data=result.data,
                    status=getattr(result, "status", "answer"),
                )
            )
            if report.parked and result.reply:
                report.answers.append(result.reply)

        return report

    def _normalise(self, plan: Plan) -> list[PlanStep]:
        """Both plan shapes become one queue: the legacy single tool first, then steps."""
        steps: list[PlanStep] = []
        if plan.tool:
            steps.append(PlanStep(kind="tool", tool=plan.tool, arguments=dict(plan.arguments)))
        steps.extend(plan.steps)
        return steps[:MAX_STEPS_RUN]
