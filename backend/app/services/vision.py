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


PURPOSES = {
    "catalog": (CatalogScan, CATALOG_SCHEMA, CATALOG_INSTRUCTION),
    # "shelf" is the setup word for the same read: a shelf photo while the shop is being taught.
    "shelf": (CatalogScan, CATALOG_SCHEMA, CATALOG_INSTRUCTION),
    "cash": (CashScan, CASH_SCHEMA, CASH_INSTRUCTION),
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
            try:
                raw, tokens_in, tokens_out = client.read_structured(
                    image=image,
                    mime_type=mime_type,
                    instruction=instruction,
                    schema=schema,
                )
                parsed = model.model_validate_json(raw)
                if isinstance(parsed, CatalogScan) and not parsed.items:
                    raise ProviderError("nothing readable in that photo")
                if isinstance(parsed, CashScan) and not parsed.notes:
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
    logger.warning("%s vision gave up after every candidate: %s", purpose, last_error)
    raise ProviderError(f"The camera read failed ({last_error})")
