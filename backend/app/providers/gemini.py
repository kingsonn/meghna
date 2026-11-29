"""Gemini reasoning and Groq Whisper speech providers. Keys stay in the backend process."""

import base64
import logging
from typing import Any

import httpx

from app.language import from_whisper
from app.providers.base import (
    HistoryTurn,
    InferenceProvider,
    InvoiceDraft,
    InvoiceLine,
    Plan,
    SceneRead,
    SpeechProvider,
    ToolDoc,
    Transcript,
    parse_plan_json,
)
from app.providers.http import request_json
from app.providers.prompt import build_system_prompt
from app.schemas import Language
from app.services.errors import ProviderError

logger = logging.getLogger(__name__)

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GROQ_BASE = "https://api.groq.com/openai/v1"

_GEMINI_TYPES = {
    "string": "STRING",
    "integer": "NUMBER",
    "number": "NUMBER",
    "boolean": "BOOLEAN",
    "array": "ARRAY",
    "object": "OBJECT",
}


def _gemini_type(spec: dict[str, Any], defs: dict[str, Any] | None = None) -> dict[str, Any]:
    """Translate one JSON-Schema property into Gemini's OpenAPI-subset schema.

    Pydantic puts nested models under `$defs` and points at them with `$ref`; Gemini has no such
    reference, so a ref is inlined here. Left unresolved it becomes a bare STRING, and every
    list-of-objects argument (stock lines, sale baskets) comes back as a flat list of names.
    """
    defs = defs or {}
    ref = spec.get("$ref")
    if isinstance(ref, str) and ref.rsplit("/", 1)[-1] in defs:
        spec = {**defs[ref.rsplit("/", 1)[-1]], **{key: value for key, value in spec.items() if key != "$ref"}}
    kind = _GEMINI_TYPES.get(str(spec.get("type", "string")), "STRING")
    converted: dict[str, Any] = {"type": kind}
    if spec.get("description"):
        converted["description"] = spec["description"]
    if spec.get("enum"):
        converted["enum"] = list(spec["enum"])
    if kind == "ARRAY":
        converted["items"] = _gemini_type(spec.get("items") or {"type": "string"}, defs)
    if kind == "OBJECT" and spec.get("properties"):
        # Without this a list of objects degrades to a bare ARRAY of OBJECT: the model has no
        # field names to fill, so it sends a flat list of strings and every nested payload fails
        # validation. Gemini also wants a propertyOrdering whenever properties are given.
        properties = spec["properties"]
        converted["properties"] = {name: _gemini_type(sub, defs) for name, sub in properties.items()}
        required = [name for name in (spec.get("required") or []) if name in properties]
        converted["propertyOrdering"] = required + [name for name in properties if name not in required]
    return converted


def plan_response_schema(tools: list[ToolDoc]) -> dict[str, Any]:
    """The exact shape a reasoning model must return, so JSON mode cannot wander.

    `arguments` is the merged argument surface of the registered tools: the model can only fill
    fields that some tool actually declares, and the orchestrator still validates them per tool.
    """
    arguments: dict[str, Any] = {}
    defs: dict[str, Any] = {}
    for tool in tools:
        defs.update(tool.arguments_schema.get("$defs") or {})
    for tool in tools:
        for name, spec in (tool.arguments_schema.get("properties") or {}).items():
            arguments.setdefault(name, _gemini_type(spec, defs))
    return {
        "type": "OBJECT",
        "properties": {
            "tool": {
                "type": "STRING",
                "nullable": True,
                "enum": [tool.name for tool in tools],
                "description": "Registered tool to call, or null when only a spoken reply is needed",
            },
            "arguments": {
                "type": "OBJECT",
                "description": "Arguments for the chosen tool; empty object when tool is null",
                "properties": arguments,
            },
            "reply": {
                "type": "STRING",
                "nullable": True,
                "description": "One or two short spoken sentences in the worker's language",
            },
        },
        "required": ["tool"],
    }


class GeminiReasoningProvider:
    name = "gemini"

    def __init__(self, *, api_key: str, model: str, timeout: float = 20.0, attempts: int = 3) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.attempts = attempts

    def plan(
        self,
        *,
        transcript: str,
        language: Language,
        tools: list[ToolDoc],
        shop_context: dict,
        history: list[HistoryTurn],
    ) -> Plan:
        if not self.api_key:
            raise ProviderError("gemini is selected but GEMINI_API_KEY is not set")
        system = build_system_prompt(language=language, tools=tools, shop_context=shop_context)
        contents = [
            {"role": "user" if turn.role == "user" else "model", "parts": [{"text": turn.text}]} for turn in history
        ]
        contents.append({"role": "user", "parts": [{"text": transcript}]})
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": plan_response_schema(tools),
            },
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                body = request_json(
                    client,
                    "POST",
                    f"{GEMINI_BASE}/models/{self.model}:generateContent",
                    provider="gemini",
                    attempts=self.attempts,
                    params={"key": self.api_key},
                    json=payload,
                )
            raw = body["candidates"][0]["content"]["parts"][0]["text"]
            return parse_plan_json(raw)
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("gemini request failed: %s", exc)
            raise ProviderError("gemini could not be reached") from exc
        except (KeyError, IndexError, ValueError) as exc:
            logger.warning("gemini returned an unusable payload: %s", exc)
            raise ProviderError("gemini returned an invalid response") from exc


class GeminiVisionProvider(InferenceProvider):
    """Reads a photographed supplier invoice with Gemini's vision model.

    It returns only `InvoiceDraft` — a supplier, an invoice number and line items. It never sees the
    database and cannot create a purchase; the worker confirms the read-back first.
    """

    name = "gemini_vision"

    def __init__(self, *, api_key: str, model: str, timeout: float = 30.0, attempts: int = 3) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.attempts = attempts

    def read_invoice(self, *, image: bytes, mime_type: str, language: Language) -> InvoiceDraft:
        if not self.api_key:
            raise ProviderError("gemini_vision is selected but GEMINI_API_KEY is not set")
        if not image:
            raise ProviderError("The invoice photo was empty")
        schema = {
            "type": "OBJECT",
            "properties": {
                "supplier_name": {"type": "STRING", "description": "Supplier or distributor name as printed"},
                "invoice_number": {"type": "STRING", "description": "Invoice or bill number as printed"},
                "lines": {
                    "type": "ARRAY",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "product_name": {"type": "STRING", "description": "Item name exactly as printed"},
                            "quantity": {"type": "NUMBER", "description": "Whole units received"},
                            "unit_cost_paise": {
                                "type": "NUMBER",
                                "description": "Price per unit in paise: a printed rupee amount times 100",
                            },
                        },
                        "required": ["product_name", "quantity", "unit_cost_paise"],
                    },
                },
            },
            "required": ["supplier_name", "invoice_number", "lines"],
        }
        instruction = (
            "Read this supplier invoice. Return every line item with the product name exactly as printed, "
            "the whole-unit quantity, and the unit cost in paise (multiply any rupee amount by 100). "
            "Do not invent lines, round quantities, or add tax, discount or total rows as items. "
            "If the photo is unreadable, return no lines."
        )
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": instruction},
                        {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image).decode("ascii")}},
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": schema,
            },
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                body = request_json(
                    client,
                    "POST",
                    f"{GEMINI_BASE}/models/{self.model}:generateContent",
                    provider="gemini_vision",
                    attempts=self.attempts,
                    params={"key": self.api_key},
                    json=payload,
                )
            raw = body["candidates"][0]["content"]["parts"][0]["text"]
            draft = InvoiceDraft.model_validate_json(raw)
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("gemini vision request failed: %s", exc)
            raise ProviderError("The invoice reader could not be reached") from exc
        except (KeyError, IndexError, ValueError) as exc:
            logger.warning("gemini vision returned an unusable payload: %s", exc)
            raise ProviderError("The invoice could not be read") from exc
        if not draft.lines:
            raise ProviderError("No line items were readable in that photo")
        return InvoiceDraft(
            supplier_name=draft.supplier_name.strip(),
            invoice_number=draft.invoice_number.strip(),
            lines=[InvoiceLine(**line.model_dump()) for line in draft.lines],
        )


    def read_scene(
        self,
        *,
        image: bytes,
        mime_type: str,
        question: str,
        hints: list[str],
        language: Language,
    ) -> SceneRead:
        """One glance through the camera: what this is, in a sentence the reasoner can use.

        This is the cheap flash read that runs before reasoning, the way the phone's own MediaPipe
        detector narrows the frame first: the detector's labels arrive as `hints`.
        """
        if not self.api_key:
            raise ProviderError("gemini_vision is selected but GEMINI_API_KEY is not set")
        if not image:
            raise ProviderError("The camera frame was empty")
        schema = {
            "type": "OBJECT",
            "properties": {
                "kind": {
                    "type": "STRING",
                    "description": "One of: invoice, product, cash, document, shelf, other",
                },
                "summary": {
                    "type": "STRING",
                    "description": "One short sentence in English saying what is visible, with names and counts",
                },
                "items": {
                    "type": "ARRAY",
                    "items": {"type": "STRING"},
                    "description": "Readable product names or labels in the frame, most prominent first",
                },
            },
            "required": ["kind", "summary", "items"],
        }
        heard = f' The shopkeeper said: "{question}".' if question else ""
        seen = f" An on-device detector already labelled: {', '.join(hints[:6])}." if hints else ""
        spoken_in = {
            "hi": "Hindi in Devanagari script",
            "mr": "Marathi in Devanagari script",
            "en": "plain English",
        }.get(language, "plain English")
        instruction = (
            "You are the eyes of a voice-first bookkeeping app for a small Indian kirana shop. "
            "Describe only what is clearly visible in this camera frame, in one short sentence, "
            f"written in {spoken_in}. "
            "Use 'invoice' when a supplier bill or printed receipt is the subject, 'product' for goods, "
            "'cash' for notes or coins, 'document' for other papers. Never guess prices or quantities "
            "that are not printed, and never invent items."
            f"{heard}{seen}"
        )
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": instruction},
                        {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image).decode("ascii")}},
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": schema,
            },
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                body = request_json(
                    client,
                    "POST",
                    f"{GEMINI_BASE}/models/{self.model}:generateContent",
                    provider="gemini_vision",
                    attempts=self.attempts,
                    params={"key": self.api_key},
                    json=payload,
                )
            raw = body["candidates"][0]["content"]["parts"][0]["text"]
            scene = SceneRead.model_validate_json(raw)
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("gemini scene request failed: %s", exc)
            raise ProviderError("The camera reader could not be reached") from exc
        except (KeyError, IndexError, ValueError) as exc:
            logger.warning("gemini scene returned an unusable payload: %s", exc)
            raise ProviderError("I could not tell what the camera showed") from exc
        return SceneRead(
            kind=scene.kind.strip().lower() or "other",
            summary=scene.summary.strip()[:400],
            items=[item.strip()[:60] for item in scene.items[:8] if item.strip()],
        )


class GroqWhisperProvider(SpeechProvider):
    """Groq Whisper. One call transcribes and reports the language it heard.

    The language hint is deliberately not sent: Whisper's own detection is the point of this
    deliverable, and the transcript's script then confirms or corrects it (Hindi and Marathi share
    Devanagari, so Whisper confuses them; the marker check in `app.language` does not).
    """

    name = "groq_whisper"

    def __init__(self, *, api_key: str, model: str, timeout: float = 30.0, attempts: int = 3) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.attempts = attempts

    def transcribe(self, *, audio: bytes, filename: str, language: Language) -> Transcript:
        if not self.api_key:
            raise ProviderError("groq_whisper is selected but GROQ_API_KEY is not set")
        try:
            with httpx.Client(timeout=self.timeout) as client:
                body = request_json(
                    client,
                    "POST",
                    f"{GROQ_BASE}/audio/transcriptions",
                    provider="groq_whisper",
                    attempts=self.attempts,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    files={"file": (filename or "turn.webm", audio, "audio/webm")},
                    data={"model": self.model, "response_format": "verbose_json", "temperature": "0"},
                )
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("groq whisper request failed: %s", exc)
            raise ProviderError("Speech recognition could not be reached") from exc

        text = str(body.get("text", "")).strip()
        if not text:
            return Transcript(text="", language=None)
        return Transcript(text=text, language=from_whisper(body.get("language"), text, hint=language))
