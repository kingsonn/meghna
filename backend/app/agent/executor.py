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
from app.orchestrator.tools import SetupNeedsPrice, ToolContext, ToolSpec
from app.providers.base import Plan, PlanStep

logger = logging.getLogger(__name__)

MAX_STEPS_RUN = 8


@dataclass
class StepOutcome:
    """What one step did — the observation the planner sees if the queue continues."""

    kind: str  # "ran" | "parked" | "said" | "asked" | "error" | "repair"
    tool: str | None = None
    text: str = ""
    data: dict[str, Any] | None = None
    status: str = "answer"  # the ToolResult status of a step that ran: "saved" or "answer"
    ok: bool = True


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
        report = ExecutionReport()
        ctx = ToolContext(db=db, shop=shop, language=session.language, transcript=transcript, session=session)

        for index, step in enumerate(steps):
            if len([o for o in report.outcomes if o.kind == "ran"]) >= MAX_STEPS_RUN:
                logger.warning("tool cap %d reached, dropping %d queued steps", MAX_STEPS_RUN, len(steps) - index)
                break

            spec: ToolSpec | None = registry.TOOLS.get(step.tool or "") if step.kind == "tool" else None
            if report.parked and (spec is None or spec.requires_confirmation):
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

            if spec.requires_confirmation:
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
