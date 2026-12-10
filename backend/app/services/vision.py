"""Camera reads: a shelf or a handful of notes, turned into structured data.

The photo never reaches a tool on its own. A scan returns plain data (`CatalogScan`, `CashScan`) that
the caller turns into a proposal the owner confirms — the same rule as every other write.

The vision model is chosen by the router's `vision` task, so the daily free-tier budget is respected:
Gemini first, then Groq's Qwen vision model when Gemini is out of quota. Each candidate is tried
twice (one retry for a bad read), every attempt is written to `model_usage`, and if nothing works the
caller gets a `ProviderError` to turn into a spoken "show me again".
"""

import json
import logging
import time

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.routing import catalog as routing_catalog
from app.routing import router
from app.services import usage as usage_service
from app.services.errors import ProviderError

logger = logging.getLogger(__name__)

# What each purpose needs from the model, and the shape its JSON must take.
CATALOG_SCHEMA = {
    "type": "object",
    "properties": {
        "supplier_name": {"type": "string", "description": "Supplier or brand printed on the box, else empty"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "product_name": {"type": "string", "description": "Item name exactly as printed"},
                    "quantity": {"type": "integer", "description": "Whole units visible or printed"},
                    "unit_label": {"type": "string", "description": "kg, packet, bottle, dozen... else empty"},
                    "mrp_paise": {
                        "type": "integer",
                        "description": "Printed price per unit in paise (₹20 = 2000). 0 when no price is visible.",
                    },
                },
                "required": ["product_name", "quantity"],
            },
        },
    },
    "required": ["items"],
}

CASH_SCHEMA = {
    "type": "object",
    "properties": {
        "notes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "denomination_paise": {"type": "integer", "description": "500 rupee note is 50000"},
                    "count": {"type": "integer", "description": "How many of this note"},
                },
                "required": ["denomination_paise", "count"],
            },
        }
    },
    "required": ["notes"],
}

CATALOG_INSTRUCTION = (
    "Read this shop shelf or carton photo. Return every product you can actually see or read, with the "
    "name exactly as printed (do not translate, do not invent), the whole-unit quantity, and the price "
    "printed on the pack as mrp_paise (₹20 = 2000); when no price is visible put 0, never guess. "
    "Indian notes and coins are not products. If nothing is readable, return an empty items list."
)
CASH_INSTRUCTION = (
    "Count the Indian rupee notes and coins in this photo. Return each denomination in paise "
    "(500 rupee note = 50000, 100 = 10000, 50 = 5000, 20 = 2000, 10 = 1000, coin 5 = 500, 2 = 200, 1 = 100) "
    "and how many of each. Only count what is clearly visible."
)

CARD_SCHEMA = {
    "type": "object",
    "properties": {
        "supplier_name": {"type": "string", "description": "The person or firm name printed on the card"},
        "firm_name": {"type": "string", "description": "The shop or company name, if different"},
        "phone": {"type": "string", "description": "Mobile number as printed, digits only, empty when absent"},
        "address": {"type": "string", "description": "Address or area, else empty"},
    },
    "required": [],
}

BILL_SCHEMA = {
    "type": "object",
    "properties": {
        "supplier_name": {"type": "string", "description": "Supplier or firm name on the bill, else empty"},
        "invoice_number": {"type": "string", "description": "Bill number as printed, else empty"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "product_name": {"type": "string", "description": "Item name exactly as written"},
                    "quantity": {"type": "integer", "description": "Whole units billed"},
                    "unit_label": {"type": "string", "description": "peti, packet, kg, dozen... else empty"},
                    "unit_cost_paise": {
                        "type": "integer",
                        "description": "Rate per unit in paise (₹240 = 24000). 0 when no rate is written.",
                    },
                },
                "required": ["product_name", "quantity"],
            },
        },
        "total_paise": {"type": "integer", "description": "Bill total in paise; 0 when not written"},
    },
    "required": ["items"],
}

CARD_INSTRUCTION = (
    "Read this supplier's visiting card or a slip with their number. Return the supplier name, the firm "
    "name if it differs, the mobile number as digits (10 digits, drop +91 and spaces; empty if none is "
    "printed) and the address. Do not invent a number: a wrong number sends the shop's orders to a "
    "stranger. If the photo is not a card or slip, return empty fields."
)

BILL_INSTRUCTION = (
    "Read this supplier bill (parchi) photo. Return every line with the item name exactly as written "
    "(do not translate, do not invent), the billed whole-unit quantity, the unit word if printed, and the "
    "rate per unit in paise (₹240 = 24000; 0 when no rate is written). Also return the bill total in paise "
    "when printed. The handwriting may be Hindi, Marathi or English. If a line is unreadable, leave it out "
    "rather than guess its price."
)


class CatalogLine(BaseModel):
    product_name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(default=1, ge=1, le=9999)
    unit_label: str = Field(default="", max_length=20)
    mrp_paise: int = Field(default=0, ge=0, le=10_000_000)


class CatalogScan(BaseModel):
    supplier_name: str = Field(default="", max_length=120)
    items: list[CatalogLine] = Field(default_factory=list)


class CashNote(BaseModel):
    denomination_paise: int = Field(gt=0, le=200_000)
    count: int = Field(ge=1, le=500)


class CashScan(BaseModel):
    notes: list[CashNote] = Field(default_factory=list)

    @property
    def total_paise(self) -> int:
        return sum(note.denomination_paise * note.count for note in self.notes)


class SupplierCard(BaseModel):
    supplier_name: str = Field(default="", max_length=120)
    firm_name: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=40)
    address: str = Field(default="", max_length=200)


class BillLine(BaseModel):
    product_name: str = Field(min_length=1, max_length=120)
    quantity: int = Field(default=1, ge=1, le=9999)
    unit_label: str = Field(default="", max_length=20)
    unit_cost_paise: int = Field(default=0, ge=0, le=10_000_000)


class SupplierBill(BaseModel):
    supplier_name: str = Field(default="", max_length=120)
    invoice_number: str = Field(default="", max_length=60)
    items: list[BillLine] = Field(default_factory=list)
    total_paise: int = Field(default=0, ge=0, le=1_000_000_000)

    @property
    def computed_total_paise(self) -> int:
        return sum(line.quantity * line.unit_cost_paise for line in self.items)


PURPOSES = {
    "catalog": (CatalogScan, CATALOG_SCHEMA, CATALOG_INSTRUCTION),
    # "shelf" is the setup word for the same read: a shelf photo while the shop is being taught.
    "shelf": (CatalogScan, CATALOG_SCHEMA, CATALOG_INSTRUCTION),
    "cash": (CashScan, CASH_SCHEMA, CASH_INSTRUCTION),
    "supplier_card": (SupplierCard, CARD_SCHEMA, CARD_INSTRUCTION),
    "supplier_bill": (SupplierBill, BILL_SCHEMA, BILL_INSTRUCTION),
}


def _azure(settings, spec):
    from app.providers.azure import vision

    return vision(settings)


def _cerebras(settings, spec):
    from app.providers.openai_compat import OpenAICompatibleVisionProvider

    return OpenAICompatibleVisionProvider(
        provider_name="cerebras",
        base_url="https://api.cerebras.ai/v1",
        api_key=settings.cerebras_api_key or "",
        model=settings.cerebras_vision_model,
        timeout=settings.vision_timeout_seconds,
        attempts=settings.provider_max_attempts,
        max_tokens=settings.vision_max_tokens,
    )


_CLIENTS = {"azure": _azure, "cerebras": _cerebras}


def scan(
    db: Session,
    *,
    purpose: str,
    image: bytes,
    mime_type: str,
    shop_id: int | None = None,
) -> BaseModel:
    """Run one structured read, trying each routed vision model twice before giving up."""
    if purpose not in PURPOSES:
        raise ValueError(f"unknown camera purpose {purpose}")
    model, schema, instruction = PURPOSES[purpose]
    settings = get_settings()
    candidates = router.available(db, "vision", settings)
    if not candidates:
        raise ProviderError("No vision model has budget left today")

    last_error: str = "vision_unavailable"
    for spec in candidates:
        build = _CLIENTS.get(spec.provider)
        if build is None:
            continue
        client = build(settings, spec)
        for attempt in (1, 2):
            started = time.monotonic()
            unreadable = False
            try:
                raw, tokens_in, tokens_out = client.read_structured(
                    image=image,
                    mime_type=mime_type,
                    instruction=instruction,
                    schema=schema,
                )
                parsed = model.model_validate_json(raw)
                if isinstance(parsed, CatalogScan) and not parsed.items:
                    unreadable = True
                    raise ProviderError("nothing readable in that photo")
                if isinstance(parsed, CashScan) and not parsed.notes:
                    unreadable = True
                    raise ProviderError("no notes readable in that photo")
                usage_service.record(
                    db,
                    provider=spec.provider,
                    model=spec.model,
                    task="vision",
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    credits=0,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    ok=True,
                    shop_id=shop_id,
                )
                return parsed
            except (ProviderError, ValidationError, ValueError, json.JSONDecodeError) as exc:
                last_error = getattr(exc, "code", "vision_failed") or "vision_failed"
                logger.warning("%s vision attempt %s failed on %s: %s", purpose, attempt, spec.key, exc)
                usage_service.record(
                    db,
                    provider=spec.provider,
                    model=spec.model,
                    task="vision",
                    tokens_in=0,
                    tokens_out=0,
                    credits=0,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    ok=False,
                    error_code=last_error,
                    shop_id=shop_id,
                )
                # The same photo gives the same empty answer on a second look. A retry only spends
                # another five seconds of the owner's time, so try the next model instead.
                if unreadable:
                    break
    logger.warning("%s vision gave up after every candidate: %s", purpose, last_error)
    raise ProviderError(f"The camera read failed ({last_error})")
