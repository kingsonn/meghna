"""A supplier writes in the language they think in; the owner hears it in theirs.

Sarvam's translate endpoint is used because it is the same vendor already paid for speech, it
handles Hindi/Marathi/English and code-mixed supplier copy, and it costs one small call. When it is
not configured or refuses, the caller is told `None` and shows the original text: an untranslated
message is still a message, a guessed translation is a wrong one.
"""

import logging

import httpx

from app.config import get_settings
from app.providers.http import new_client, request_json
from app.services.errors import ProviderError

logger = logging.getLogger(__name__)

SARVAM_BASE = "https://api.sarvam.ai"
LANGUAGE_CODES = {
    "hi": "hi-IN",
    "mr": "mr-IN",
    "en": "en-IN",
    "bn": "bn-IN",
    "ta": "ta-IN",
    "te": "te-IN",
    "gu": "gu-IN",
    "kn": "kn-IN",
    "ml": "ml-IN",
    "pa": "pa-IN",
    "or": "od-IN",
}


def translate(text: str, *, target: str, source: str = "auto") -> str | None:
    """`text` in the target language, or None when it cannot be done."""
    clean = (text or "").strip()
    wanted = (target or "").lower()
    if wanted not in LANGUAGE_CODES:
        # No guess at Hindi: a supplier line the shop cannot read is left as it came.
        logger.warning("no translation target (%r), leaving the text as it is", target)
        return None
    target_code = LANGUAGE_CODES[wanted]
    source_code = LANGUAGE_CODES.get((source or "auto").lower(), "auto")
    if not clean:
        return None
    if source_code != "auto" and source_code == target_code:
        return None
    settings = get_settings()
    if not settings.sarvam_api_key:
        return None
    try:
        with new_client(timeout=settings.sarvam_timeout_seconds) as client:
            body = request_json(
                client,
                "POST",
                f"{SARVAM_BASE}/translate",
                provider="sarvam",
                attempts=settings.provider_max_attempts,
                headers={"api-subscription-key": settings.sarvam_api_key},
                json={
                    "input": clean[:4000],
                    "source_language_code": source_code,
                    "target_language_code": target_code,
                    "model": settings.sarvam_translate_model,
                    "numerals_format": "native",
                },
            )
    except ProviderError as exc:
        logger.warning("translate failed (%s -> %s): %s", source_code, target_code, exc.message)
        return None
    except httpx.HTTPError as exc:
        logger.warning("translate unreachable: %s", exc)
        return None
    translated = str(body.get("translated_text") or "").strip()
    return translated or None
