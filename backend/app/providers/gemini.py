"""Gemini reasoning and Groq Whisper speech providers. Keys stay in the backend process."""

import logging
from typing import Any

import httpx

from app.language import from_whisper
from app.providers.base import HistoryTurn, Plan, SpeechProvider, ToolDoc, Transcript, parse_plan_json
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


def _gemini_type(spec: dict[str, Any]) -> dict[str, Any]:
    """Translate one JSON-Schema property into Gemini's OpenAPI-subset schema."""
    kind = _GEMINI_TYPES.get(str(spec.get("type", "string")), "STRING")
    converted: dict[str, Any] = {"type": kind}
    if spec.get("description"):
        converted["description"] = spec["description"]
    if spec.get("enum"):
        converted["enum"] = list(spec["enum"])
    if kind == "ARRAY":
        converted["items"] = _gemini_type(spec.get("items") or {"type": "string"})
    return converted


def plan_response_schema(tools: list[ToolDoc]) -> dict[str, Any]:
    """The exact shape a reasoning model must return, so JSON mode cannot wander.

    `arguments` is the merged argument surface of the registered tools: the model can only fill
    fields that some tool actually declares, and the orchestrator still validates them per tool.
    """
    arguments: dict[str, Any] = {}
    for tool in tools:
        for name, spec in (tool.arguments_schema.get("properties") or {}).items():
            arguments.setdefault(name, _gemini_type(spec))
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
