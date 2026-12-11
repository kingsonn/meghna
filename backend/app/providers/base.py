"""Provider abstractions. Everything the app calls a model goes through these two protocols.

Swapping Azure for Cerebras, or a Sarvam/Bhashini adapter later, means adding one class and
registering it — no orchestration or service code changes.
"""

import json
import logging
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas import Language

logger = logging.getLogger(__name__)

# One breath may carry a whole evening's work: bill two lines, put 400 on a khata, order 25 kg and
# save a note. Three steps read that sentence back in pieces and dropped the last job.
MAX_PLAN_STEPS = 5


class ToolDoc(BaseModel):
    """What a model is allowed to see about a tool."""

    name: str
    description: str
    arguments_schema: dict[str, Any]


class PlanStep(BaseModel):
    """One instruction in a multi-step plan: run a tool, speak a line, or ask a question."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["tool", "say", "ask"]
    tool: str | None = Field(default=None, description="Tool name when kind is 'tool'")
    arguments: dict[str, Any] = Field(default_factory=dict)
    text: str | None = Field(default=None, description="Spoken line when kind is 'say' or 'ask'")


class Plan(BaseModel):
    """The only thing a reasoning model may return. Validated before any handler runs.

    `steps` carries a queued turn (two tools in one breath, or a say after a tool). When it is
    empty the turn is the single `tool`/`reply` contract every provider already speaks; the
    executor normalises both shapes into the same step queue.
    """

    model_config = ConfigDict(extra="forbid")

    tool: str | None = Field(default=None, description="Name of a registered tool, or null to only reply")
    arguments: dict[str, Any] = Field(default_factory=dict)
    reply: str | None = Field(default=None, description="Spoken answer when no tool is called")
    steps: list[PlanStep] = Field(default_factory=list, description="Optional queued steps; at most five")
    reading: str = Field(
        default="",
        description="What the provider believes the owner meant: command | confirm | reject | close | greeting | question",
    )
    confidence: float = Field(default=1.0, ge=0.0, le=1.0, description="How sure the provider is of this reading")
    alternatives: list[str] = Field(
        default_factory=list, description="The other readings worth naming when confidence is low"
    )

    @field_validator("reading")
    @classmethod
    def _reading_word(cls, value: str) -> str:
        return (value or "").strip().lower()[:24]

    @model_validator(mode="after")
    def _steps_shape(self) -> "Plan":
        if len(self.steps) > MAX_PLAN_STEPS:
            raise ValueError(f"at most {MAX_PLAN_STEPS} steps per turn")
        for i, step in enumerate(self.steps):
            if step.kind == "tool" and not step.tool:
                raise ValueError(f"step {i}: kind 'tool' needs a tool name")
            if step.kind in {"say", "ask"} and not step.text:
                raise ValueError(f"step {i}: kind '{step.kind}' needs text")
        return self


class HistoryTurn(BaseModel):
    role: str
    text: str


class Transcript(BaseModel):
    """What a speech provider heard, and which language it believes was spoken."""

    text: str
    language: Language | None = None


class SceneRead(BaseModel):
    """One glance through the customer's camera, as a vision model describes it in a sentence."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(default="other", description="invoice, product, cash, document, shelf or other")
    summary: str = Field(default="", max_length=400)
    items: list[str] = Field(default_factory=list)


@runtime_checkable
class ReasoningProvider(Protocol):
    name: str

    def plan(
        self,
        *,
        transcript: str,
        language: Language,
        tools: list[ToolDoc],
        shop_context: dict[str, Any],
        history: list[HistoryTurn],
        active_skills: list[str] | None = None,
    ) -> Plan: ...


@runtime_checkable
class SpeechProvider(Protocol):
    name: str

    def transcribe(self, *, audio: bytes, filename: str, language: Language) -> Transcript: ...


@runtime_checkable
class InferenceProvider(Protocol):
    """Reads what the camera sees. Never writes; a purchase found here is confirmed separately."""

    name: str

    def read_scene(
        self,
        *,
        image: bytes,
        mime_type: str,
        question: str,
        hints: list[str],
        language: Language,
    ) -> SceneRead: ...


def parse_plan_json(raw: str) -> Plan:
    """Tolerate fenced or chatty JSON from a model, then validate strictly.

    Extra top-level keys are dropped rather than rejected: open models add a field of their own now
    and then (`final`, `confidence`), and losing a whole turn — plus the fallback's time — over one
    unknown key is not worth it. The three fields the contract names are still validated strictly.
    """
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("```")[1] if "```" in text[3:] else text.strip("`")
        text = text.removeprefix("json").strip()
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"plan was not JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("plan was not a JSON object")
    # gpt-oss on Azure wraps the whole plan as {"final": {...}}; any single wrapper object that holds
    # the contract's fields is unwrapped rather than throwing the turn away.
    if not set(payload) & set(Plan.model_fields):
        wrapped = [value for value in payload.values() if isinstance(value, dict) and set(value) & set(Plan.model_fields)]
        if len(wrapped) == 1:
            logger.info("plan arrived wrapped in %r; unwrapped", next(iter(payload)))
            payload = wrapped[0]
    # The same model also mistypes the wrapper key ("final{") while still filling in `reply` and
    # `reading` beside it. Those are contract fields, so the rule above does not fire and the turn's
    # tool is silently lost. When no tool came out but one nested object carries a tool, take it and
    # let its own fields win; this is a wrapper repair, not a second guess at the plan.
    if payload.get("tool") is None:
        wrapped = [value for key, value in payload.items()
                   if isinstance(value, dict) and isinstance(value.get("tool"), str) and value["tool"]]
        if len(wrapped) == 1:
            inner = dict(wrapped[0])
            for key, value in payload.items():
                if key not in inner and value not in (None, "", [], {}):
                    inner[key] = value
            logger.info("plan's tool arrived wrapped under a mistyped key; unwrapped")
            payload = inner
    unexpected = sorted(set(payload) - set(Plan.model_fields))
    if unexpected:
        logger.info("plan had unexpected keys, dropped: %s", ", ".join(unexpected))
    return Plan.model_validate({key: payload[key] for key in payload if key in Plan.model_fields})
