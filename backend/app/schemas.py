"""API contracts shared by the backend and mirrored in the frontend's TypeScript types."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Language = Literal["hi", "mr", "en"]


def language_of(value: str | None, fallback: Language = "hi") -> Language:
    """A language code from the database or a request, or the fallback when it is not one of ours."""
    return value if value in ("hi", "mr", "en") else fallback  # type: ignore[return-value]


TurnStatus = Literal["answer", "needs_confirmation", "saved", "cancelled", "closed", "error"]

# What the assistant should do once it has spoken its reply:
#   followup — wait for a short answer ("anything else?" / "shall I save it?")
#   command  — the worker said yes to "anything else"; wait for a new instruction
#   sleep    — the worker said no; go quiet until the wake word
NextAction = Literal["followup", "command", "sleep"]


class ShopContext(BaseModel):
    id: int
    slug: str
    name: str
    owner_name: str
    address: str
    currency: str
    preferred_language: str = "hi"
    secondary_language: str | None = None

    model_config = ConfigDict(from_attributes=True)


class ProductOut(BaseModel):
    id: int
    name: str
    name_hi: str = ""
    name_mr: str = ""
    unit: str
    price_paise: int
    stock_qty: int
    is_active: bool = True
    expires_on: str | None = None

    model_config = ConfigDict(from_attributes=True)


class SaleOut(BaseModel):
    id: int
    product_name: str
    quantity: int
    unit: str
    unit_price_paise: int
    total_paise: int
    payment_mode: str
    customer_name: str | None
    created_at: datetime


class TodaySummary(BaseModel):
    count: int
    total_paise: int
    cash_paise: int = 0
    upi_paise: int = 0
    credit_paise: int = 0


class LedgerResponse(BaseModel):
    shop: ShopContext
    today: TodaySummary
    recent: list[SaleOut]


class DashboardTopProduct(BaseModel):
    product_name: str
    quantity: int
    total_paise: int


class DashboardLowStock(BaseModel):
    product_name: str
    stock_qty: int
    unit: str


class DashboardResponse(BaseModel):
    range: Literal["day", "week"]
    sales_count: int
    sales_total_paise: int
    purchases_total_paise: int
    credit_total_paise: int
    top_products: list[DashboardTopProduct]
    low_stock: list[DashboardLowStock]
    orders_open: list[OrderOut] = Field(default_factory=list)
    expiring: list[ExpiringOut] = Field(default_factory=list)
    reorder: list[ReorderOut] = Field(default_factory=list)
    stock_value_paise: int = 0


class MetaResponse(BaseModel):
    mode: Literal["mock", "live"]
    reasoning_provider: str
    speech_provider: str
    inference_provider: str
    languages: list[Language]
    shop: ShopContext
    shop_info: dict[str, Any]
    voice_pipeline: str
    voice_latency_target_ms: int


class SessionResponse(BaseModel):
    session_id: str
    shop: ShopContext
    language: Language


class TurnResponse(BaseModel):
    session_id: str
    status: TurnStatus
    reply: str = Field(description="Text to speak and show. Always written in the session language.")
    transcript: str
    language: Language
    trace: dict[str, Any] | None = Field(
        default=None,
        description="What the agent did this turn: model, task, tool, memory and timings, for the UI.",
    )
    tool: str | None = None
    data: dict[str, Any] | None = None
    error_code: str | None = None
    followup: str | None = Field(
        default=None, description="Question to speak after the reply, e.g. 'Anything else?'."
    )
    next: NextAction = Field(default="followup", description="What the app should do after speaking.")
    camera: Literal["catalog", "cash", "supplier_card"] | None = Field(
        default=None,
        description="The reply asks for a photo: capture a frame and POST it to /sessions/{id}/camera.",
    )
    timings: dict[str, int] | None = Field(
        default=None, description="Milliseconds per stage of this turn: speech, vision, plan, total."
    )


class ErrorBody(BaseModel):
    detail: str
    code: str


class OrderItemOut(BaseModel):
    product_name: str
    quantity: int
    unit: str
    line_total_paise: int


class OrderOut(BaseModel):
    id: int
    customer_name: str
    status: Literal["placed", "ready", "delivered", "cancelled"]
    total_paise: int
    created_at: datetime
    items: list[OrderItemOut]


class AuditEntryOut(BaseModel):
    id: int
    tool: str
    status: str
    summary: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ExpiringOut(BaseModel):
    product: str
    days_left: int
    stock_qty: int
    unit: str
    expires_on: str | None


class ReorderOut(BaseModel):
    product: str
    stock_qty: int
    unit: str
    per_day: float
    suggest_qty: int
    price_paise: int


class RoutingModelOut(BaseModel):
    provider: str
    model: str
    label: str
    tasks: list[str]
    configured: bool
    weight: float
    calls_used: int
    call_limit: int
    tokens_used: int
    token_limit: int
    credits_used: float
    credit_budget: int
    avg_latency_ms: int
    failures: int
    status: Literal["healthy", "key_missing", "cooling", "exhausted", "idle"]
    exhausted_since: datetime | None = None


class RoutingRuleOut(BaseModel):
    task: str
    label: str
    order: list[str]


class RoutingCallOut(BaseModel):
    provider: str
    model: str
    task: str
    tokens_in: int
    tokens_out: int
    credits: float
    latency_ms: int
    ok: bool
    error_code: str | None
    created_at: datetime


class RoutingResponse(BaseModel):
    mode: Literal["mock", "live"]
    strategy: str
    resets_at: datetime
    models: list[RoutingModelOut]
    rules: list[RoutingRuleOut]
    recent_calls: list[RoutingCallOut]
    calls_today: int
    credits_today: float
    credit_budget: int
    saved_ms_vs_baseline: int


class InboxItem(BaseModel):
    """One recommendation the back office is waiting on."""

    id: str
    action: str
    prompt: str
    arguments: dict
    workflow_thread_id: str | None = None
    created_at: str
    expires_at: str


class InboxAnswer(BaseModel):
    approve: bool
    note: str = ""


class InboxResult(BaseModel):
    status: str
    proposal_id: str
    result: dict | None = None
    replayed: bool = False


class WorkerTick(BaseModel):
    seen: int
    done: int
    failed: int
    ignored: int


class SpeechRequest(BaseModel):
    text: str = Field(min_length=1, max_length=400)
    language: Literal["hi", "mr", "en"] = "hi"
