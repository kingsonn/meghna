"""Groq's vision model: the fallback when Gemini's free tier is out of quota.

Same contract as Gemini's structured read — raw JSON for a given schema, plus token counts — so the
vision service can try one model after another without caring which provider answered.
"""

import base64
import json
import logging
from typing import Any

import httpx

from app.providers.http import request_json
from app.services.errors import ProviderError

logger = logging.getLogger(__name__)

GROQ_BASE = "https://api.groq.com/openai/v1"


class GroqVisionProvider:
    name = "groq_vision"

    def __init__(self, *, api_key: str, model: str, timeout: float = 40.0) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def read_structured(
        self,
        *,
        image: bytes,
        mime_type: str,
        instruction: str,
        schema: dict,
    ) -> tuple[str, int, int]:
        if not self.api_key:
            raise ProviderError("groq_vision is selected but GROQ_API_KEY is not set")
        if not image:
            raise ProviderError("The camera frame was empty")
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": 900,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": f"{instruction}\n\nReply with JSON only, matching this schema:\n{json.dumps(schema)}"},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime_type};base64,{base64.b64encode(image).decode('ascii')}"},
                        },
                    ],
                }
            ],
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                body = request_json(
                    client,
                    "POST",
                    f"{GROQ_BASE}/chat/completions",
                    provider="groq_vision",
                    attempts=1,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=payload,
                )
            raw = body["choices"][0]["message"]["content"]
            usage = body.get("usage") or {}
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("groq vision request failed: %s", exc)
            raise ProviderError("The camera reader could not be reached") from exc
        except (KeyError, IndexError, ValueError) as exc:
            logger.warning("groq vision returned an unusable payload: %s", exc)
            raise ProviderError("The camera could not be read") from exc
        return raw, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
