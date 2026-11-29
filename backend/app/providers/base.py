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


class InvoiceLine(BaseModel):
    """One line read from a supplier invoice. The product name is as printed on the paper."""

    product_name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(gt=0, le=99999)
    unit_cost_paise: int = Field(gt=0, le=100_000_000)


class InvoiceDraft(BaseModel):
    """The only shape a vision model may return for a photographed invoice."""

    model_config = ConfigDict(extra="forbid")

    supplier_name: str = Field(default="", max_length=120)
    invoice_number: str = Field(default="", max_length=60)
    lines: list[InvoiceLine] = Field(default_factory=list)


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
    ) -> Plan: ...


@runtime_checkable
class SpeechProvider(Protocol):
    name: str

    def transcribe(self, *, audio: bytes, filename: str, language: Language) -> Transcript: ...


@runtime_checkable
class InferenceProvider(Protocol):
    """Reads what the camera sees. Never writes; a purchase found here is confirmed separately."""

    name: str

    def read_invoice(self, *, image: bytes, mime_type: str, language: Language) -> InvoiceDraft: ...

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
    """Tolerate fenced or chatty JSON from a model, then validate strictly."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("```")[1] if "```" in text[3:] else text.strip("`")
        text = text.removeprefix("json").strip()
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    return Plan.model_validate_json(text)
