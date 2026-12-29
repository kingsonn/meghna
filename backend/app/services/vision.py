"""Camera reads: a shelf or a handful of notes, turned into structured data.

The photo never reaches a tool on its own. A scan returns plain data (`CatalogScan`, `CashScan`) that
the caller turns into a proposal the owner confirms — the same rule as every other write.

The vision model is chosen by the router's `vision` task, so the daily free-tier budget is respected:
Gemini first, then Groq's Qwen vision model when Gemini is out of quota. Each candidate is tried
twice (one retry for a bad read), every attempt is written to `model_usage`, and if nothing works the
caller gets a `ProviderError` to turn into a spoken "show me again".
"""

import io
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

# A pack the model could barely read is not stock: 60 out of 100 is "the name is on the packet and I
# can read it", and anything lower is a guess dressed as a product.
_MIN_CONFIDENCE = 60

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
                    "product_name": {"type": "string", "description": "Readable brand, product, variant and pack size, at most 80 characters"},
                    "quantity": {"type": "integer", "description": "Whole units visible or printed"},
                    "unit_label": {"type": "string", "description": "kg, packet, bottle, dozen... else empty"},
                    "mrp_paise": {
                        "type": "integer",
                        "description": "Printed price per unit in paise (₹20 = 2000). 0 when no price is visible.",
                    },
                    "confidence": {
                        "type": "integer",
                        "description": (
                            "0-100: how clearly this pack's name can actually be read in this photo. "
                            "A blurred or half-seen packet is below 60."
                        ),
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
    "short name using only printed words (do not translate, do not invent). Omit partly hidden brands "
    "instead of completing them. Include the product type, variant and readable net weight or volume, "
    "but omit marketing slogans. Count identical packs together, left to right, top to bottom. "
    "A single 500 g bag means quantity 1, unit_label packet, with 500 g in its name. "
    "Return the whole-unit quantity and the price "
    "printed on the pack as mrp_paise (₹20 = 2000); when no price is visible put 0, never guess. "
    "Indian notes and coins are not products. Give each line a confidence out of 100 for how clearly "
    "the pack's name is readable, and leave out anything you cannot read at all: a blurred, empty or "
    "cluttered photo is an empty items list, never a guess at what might have been on the table."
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
    "stranger. A paper with only a 10-digit number is a valid slip: transcribe that number into phone "
    "and leave both names empty. If the photo is not a card or slip, return empty fields."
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
    # How clearly the pack could be read. An empty table once came back as "Dabur Chyawanprash", so a
    # line under this confidence is not stock.
    confidence: int = Field(default=100, ge=0, le=100)


class CatalogScan(BaseModel):
    supplier_name: str = Field(default="", max_length=120)
    items: list[CatalogLine] = Field(default_factory=list, max_length=60)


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
        attempts=1,
        max_tokens=settings.vision_max_tokens,
    )


_CLIENTS = {"azure": _azure, "cerebras": _cerebras}

# Below this many seconds left in the read budget another model cannot answer in time, so the turn
# says the photo was unclear instead of opening a call it will have to abandon.
_MIN_ATTEMPT_SECONDS = 4.0


def _featureless(image: bytes) -> bool:
    """True when the frame has almost no light variation, so there is nothing to read in it."""
    try:
        from PIL import Image, ImageStat

        with Image.open(io.BytesIO(image)) as picture:
            grey = picture.convert("L")
            if grey.width * grey.height > 250_000:
                grey.thumbnail((500, 500))
            return ImageStat.Stat(grey).stddev[0] < 18
    except Exception:  # an unreadable file is the model's problem, not this check's
        return False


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
    if purpose == "catalog" and _featureless(image):
        # A grey wall, a thumb over the lens, a table with nothing on it: the model reads something
        # anyway (an empty table once came back as "Dabur Chyawanprash"), so this frame never reaches it.
        raise ProviderError("nothing readable in that photo")
    candidates = router.available(db, "vision", settings)
    if not candidates:
        raise ProviderError("No vision model has budget left today")

    last_error: str = "vision_unavailable"
    # One wall clock for the whole read: the owner is waiting with the camera on, and two models
    # tried twice each at 25 s is two minutes of silence (a phone frame once took 50 s and the turn
    # was re-asked by hand). Every attempt gets whatever is left of the budget.
    deadline = time.monotonic() + settings.vision_total_seconds
    logger.info(
        "%s camera read: %d KB, %d candidate model(s)",
        purpose,
        max(1, len(image) // 1024),
        len(candidates),
    )
    for spec in candidates:
        build = _CLIENTS.get(spec.provider)
        if build is None:
            continue
        remaining = deadline - time.monotonic()
        if remaining < _MIN_ATTEMPT_SECONDS:
            last_error = "vision_budget_spent"
            logger.warning("%s vision budget spent before %s", purpose, spec.key)
            break
        started = time.monotonic()
        try:
            client = build(settings, spec)
            client.timeout = min(float(settings.vision_timeout_seconds), remaining)
            raw, tokens_in, tokens_out = client.read_structured(
                image=image,
                mime_type=mime_type,
                instruction=instruction,
                schema=schema,
            )
            parsed = model.model_validate_json(raw)
            if isinstance(parsed, CatalogScan):
                kept = [line for line in parsed.items if line.confidence >= _MIN_CONFIDENCE]
                if len(kept) != len(parsed.items):
                    logger.info(
                        "vision: dropped %d unreadable line(s) below confidence %d",
                        len(parsed.items) - len(kept),
                        _MIN_CONFIDENCE,
                    )
                parsed.items = kept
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
            logger.warning("%s vision failed on %s: %s", purpose, spec.key, exc)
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
            # A timed-out or broken model hands over to the next candidate; so does an unreadable
            # frame, because the same photo gives the same empty answer on a second look.
    logger.warning("%s vision gave up after every candidate: %s", purpose, last_error)
    raise ProviderError(f"The camera read failed ({last_error})")
