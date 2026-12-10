"""Sarvam Saarika: speech recognition built for Indian languages, Hinglish and code-mixed speech.

Whisper is trained mostly on clean English and reads a shopkeeper's "do kilo cheeni dedo" as broken
English. Saarika is trained on exactly that speech, so it keeps the words as spoken instead of
translating them on the way in — which is what the planner needs.
"""

import logging

import httpx

from app.language import detect_language
from app.providers.base import SpeechProvider, Transcript
from app.providers.http import new_client, request_json
from app.schemas import Language
from app.services.errors import ProviderError

logger = logging.getLogger(__name__)

SARVAM_BASE = "https://api.sarvam.ai"

# Sarvam wants a BCP-47 tag; without one it auto-detects, which mixes Hindi and Marathi up.
_LANGUAGE_CODES: dict[Language, str] = {"hi": "hi-IN", "mr": "mr-IN", "en": "en-IN"}
_CODES_TO_LANGUAGE: dict[str, Language] = {code: lang for lang, code in _LANGUAGE_CODES.items()}

_MIME_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg"}


def _mime_for(filename: str) -> str:
    suffix = filename.lower()[filename.rfind(".") :] if "." in filename else ""
    return _MIME_TYPES.get(suffix, "audio/webm")


class SarvamSpeechProvider(SpeechProvider):
    """One multipart call per turn: the clip in, the transcript and the language out."""

    name = "sarvam"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout: float = 20.0,
        attempts: int = 2,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.attempts = attempts
        self.transport = transport

    def transcribe(self, *, audio: bytes, filename: str, language: Language) -> Transcript:
        if not self.api_key:
            raise ProviderError("sarvam is selected but SARVAM_API_KEY is not set")
        try:
            with new_client(timeout=self.timeout, transport=self.transport) as client:
                body = request_json(
                    client,
                    "POST",
                    f"{SARVAM_BASE}/speech-to-text",
                    provider="sarvam",
                    attempts=self.attempts,
                    headers={"api-subscription-key": self.api_key},
                    files={"file": (filename or "turn.webm", audio, _mime_for(filename or "turn.webm"))},
                    data={
                        "model": self.model,
                        "mode": "transcribe",
                        "language_code": _LANGUAGE_CODES.get(language, "hi-IN"),
                    },
                )
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("sarvam request failed: %s", exc)
            raise ProviderError("Speech recognition could not be reached") from exc

        text = str(body.get("transcript", "")).strip()
        if not text:
            return Transcript(text="", language=None)
        # Sarvam reports hi-IN / mr-IN, which share Devanagari; the script markers settle it.
        reported = _CODES_TO_LANGUAGE.get(str(body.get("language_code", "")).strip())
        return Transcript(text=text, language=detect_language(text, hint=reported or language) or reported or language)
