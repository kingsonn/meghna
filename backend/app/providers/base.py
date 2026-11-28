"""Provider abstractions. Everything the app calls a model goes through these two protocols.

Swapping Gemini for Groq, Cerebras, or a Sarvam/Bhashini adapter later means adding one class and
registering it — no orchestration or service code changes.
"""

from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from app.schemas import Language


class ToolDoc(BaseModel):
    """What a model is allowed to see about a tool."""

    name: str
    description: str
    arguments_schema: dict[str, Any]


class Plan(BaseModel):
    """The only thing a reasoning model may return. Validated before any handler runs."""

    model_config = ConfigDict(extra="forbid")

    tool: str | None = Field(default=None, description="Name of a registered tool, or null to only reply")
    arguments: dict[str, Any] = Field(default_factory=dict)
    reply: str | None = Field(default=None, description="Spoken answer when no tool is called")


class HistoryTurn(BaseModel):
    role: str
    text: str


class Transcript(BaseModel):
    """What a speech provider heard, and which language it believes was spoken."""

    text: str
    language: Language | None = None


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
    ) -> Plan: ...


@runtime_checkable
class SpeechProvider(Protocol):
    name: str

    def transcribe(self, *, audio: bytes, filename: str, language: Language) -> Transcript: ...


def parse_plan_json(raw: str) -> Plan:
    """Tolerate fenced or chatty JSON from a model, then validate strictly."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("```")[1] if "```" in text[3:] else text.strip("`")
        text = text.removeprefix("json").strip()
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    return Plan.model_validate_json(text)
