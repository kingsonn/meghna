"""OpenAI-compatible chat providers (Groq, Cerebras). One class, two registrations."""

import logging

import httpx

from app.providers.base import HistoryTurn, Plan, ToolDoc, parse_plan_json
from app.providers.http import request_json
from app.providers.prompt import build_system_prompt
from app.schemas import Language
from app.services.errors import ProviderError

logger = logging.getLogger(__name__)


class OpenAICompatibleReasoningProvider:
    name = "openai_compatible"

    def __init__(
        self,
        *,
        provider_name: str,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 20.0,
        attempts: int = 3,
    ) -> None:
        self.name = provider_name
        self.base_url = base_url.rstrip("/")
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
            raise ProviderError(f"{self.name} is selected but no API key is configured")
        messages = [{"role": "system", "content": build_system_prompt(language=language, tools=tools, shop_context=shop_context)}]
        messages.extend({"role": turn.role, "content": turn.text} for turn in history)
        messages.append({"role": "user", "content": transcript})
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                body = request_json(
                    client,
                    "POST",
                    f"{self.base_url}/chat/completions",
                    provider=self.name,
                    attempts=self.attempts,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=payload,
                )
            content = body["choices"][0]["message"]["content"]
            return parse_plan_json(content)
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("%s request failed: %s", self.name, exc)
            raise ProviderError(f"{self.name} could not be reached") from exc
        except (KeyError, IndexError, ValueError) as exc:
            logger.warning("%s returned an unusable payload: %s", self.name, exc)
            raise ProviderError(f"{self.name} returned an invalid response") from exc
