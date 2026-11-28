"""API contracts shared by the backend and mirrored in the frontend's TypeScript types."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Language = Literal["hi", "mr", "en"]
TurnStatus = Literal["answer", "needs_confirmation", "saved", "cancelled", "error"]


class ShopContext(BaseModel):
    id: int
    slug: str
    name: str
    owner_name: str
    address: str
    currency: str

    model_config = ConfigDict(from_attributes=True)


class ProductOut(BaseModel):
    id: int
    name: str
    name_hi: str
    name_mr: str
    unit: str
    price_paise: int
    stock_qty: int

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


class MetaResponse(BaseModel):
    mode: Literal["mock", "live"]
    reasoning_provider: str
    speech_provider: str
    inference_provider: str
    languages: list[Language]
    shop: ShopContext
    shop_info: dict[str, Any]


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
    tool: str | None = None
    data: dict[str, Any] | None = None
    error_code: str | None = None


class ErrorBody(BaseModel):
    detail: str
    code: str
