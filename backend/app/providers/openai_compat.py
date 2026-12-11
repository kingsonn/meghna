"""OpenAI-compatible chat providers: Azure OpenAI / Foundry, Cerebras, and anything else of that shape.

One wire format, two jobs. The plan turn and the camera read are both a chat completion, so the same
class answers for either provider and the only differences are the base URL, the auth header and the
deployment name. That is what makes Azure and Cerebras swappable as first choice and fallback.

Two guard rails around the request itself:
* `max_tokens` bounds the wait and the bill on every call — gpt-oss thinks before it answers, so the
  cap has to cover reasoning tokens too, or the reply comes back empty.
* A provider that refuses `response_format` or `reasoning_effort` (Azure serves these models through
  several surfaces and not all of them accept both) is retried once without the refused field rather
  than failing the turn.
"""

import base64
import json
import logging
from pathlib import Path
from typing import Any

import httpx

from app.providers.base import HistoryTurn, Plan, SceneRead, ToolDoc, parse_plan_json
from app.providers.http import new_client, request_json
from app.providers.prompt import build_system_prompt
from app.schemas import Language
from app.services.errors import ProviderError

logger = logging.getLogger(__name__)

# Dropped one at a time, in this order, when a provider answers 400 for them. JSON mode is validated
# strictly by most model-as-a-service surfaces; reasoning effort is usually accepted or ignored.
OPTIONAL_FIELDS = ("response_format", "reasoning_effort")


def learned_path() -> Path:
    """Where what a model refused is remembered between processes."""
    from app.config import get_settings  # noqa: PLC0415 - settings are built after this module loads

    configured = get_settings().provider_learned_path
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".cache" / "meghna" / "provider_learned.json"


def _extract_json(raw: str) -> str:
    """The same tolerance as a plan: strip a fence or a sentence around the object."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("```")[1] if "```" in text[3:] else text.strip("`")
        text = text.removeprefix("json").strip()
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if start >= 0 and end > start else text


class OpenAICompatibleClient:
    """Shared request path: auth header, optional fields, retries and one error type."""

    name = "openai_compatible"
    # Which settings field gives this client's default reasoning effort. Empty means "send none",
    # which lets a provider that does not know the field answer unchanged.
    effort_setting = ""

    # Learned across all clients of the same endpoint+model: a fresh provider is built per turn
    # (`routing/router.py`), so instance state would re-pay the refusals every turn.
    _learned: dict[tuple[str, str], tuple[bool, bool]] = {}
    # ...and across processes: a new container paid the two refused round trips (~700 ms) on its
    # first turn, because the learning lived only in this process.
    _learned_loaded = False

    @classmethod
    def _load_learned(cls) -> None:
        if cls._learned_loaded:
            return
        cls._learned_loaded = True
        try:
            entries = json.loads(learned_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for entry in entries if isinstance(entries, list) else []:
            try:
                key = (str(entry["endpoint"]), str(entry["model"]))
                cls._learned[key] = (bool(entry.get("completion_tokens")), bool(entry.get("no_temperature")))
            except (KeyError, TypeError):
                continue

    @classmethod
    def _save_learned(cls) -> None:
        path = learned_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = [
                {"endpoint": endpoint, "model": model, "completion_tokens": pair[0], "no_temperature": pair[1]}
                for (endpoint, model), pair in cls._learned.items()
            ]
            part = path.with_suffix(path.suffix + ".part")
            part.write_text(json.dumps(payload), encoding="utf-8")
            part.replace(path)
        except OSError:
            logger.warning("could not remember the provider refusals at %s", path)

    def __init__(
        self,
        *,
        provider_name: str,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 20.0,
        attempts: int = 3,
        api_key_header: str = "Authorization",
        max_tokens: int = 800,
        reasoning_effort: str | None = None,
    ) -> None:
        self.name = provider_name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.attempts = attempts
        self.max_tokens = max_tokens
        # `None` takes this client's default from settings; `""` sends no effort at all.
        self.reasoning_effort = self._default_effort() if reasoning_effort is None else (reasoning_effort or None)
        self._learned_key = (self.base_url, self.model)
        self._load_learned()
        self._completion_tokens, self._no_temperature = self._learned.get(self._learned_key, (False, False))
        # Azure authenticates with `api-key`; Cerebras and everyone else with a bearer token.
        self.auth_headers = (
            {"api-key": api_key} if api_key_header.lower() == "api-key" else {"Authorization": f"Bearer {api_key}"}
        )
        # (prompt_tokens, completion_tokens) of the last answered call, for the usage ledger —
        # the router prefers this over its len//4 estimate.
        self.last_usage: tuple[int, int] | None = None

    def _default_effort(self) -> str | None:
        """This client's configured effort, so a factory that does not know the field still gets one."""
        if not self.effort_setting:
            return None
        from app.config import get_settings  # noqa: PLC0415 - settings are built after this module loads

        return str(getattr(get_settings(), self.effort_setting, "") or "") or None

    def _chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderError(f"{self.name} is selected but no API key is configured")
        if not self.base_url:
            raise ProviderError(f"{self.name} is selected but no endpoint is configured")
        body = dict(payload)
        if self._completion_tokens and "max_tokens" in body:
            body["max_completion_tokens"] = body.pop("max_tokens")
        if self._no_temperature:
            body.pop("temperature", None)
        for _ in range(len(OPTIONAL_FIELDS) + 3):
            try:
                with new_client(timeout=self.timeout) as client:
                    return request_json(
                        client,
                        "POST",
                        f"{self.base_url}/chat/completions",
                        provider=self.name,
                        attempts=self.attempts,
                        headers=self.auth_headers,
                        json=body,
                    )
            except ProviderError as exc:
                message = str(exc)
                # Newer Foundry models (gpt-6-luna) renamed the token cap and only answer at the
                # default temperature; the shared payload keeps both for Cerebras, so each is
                # adapted here on the model's own refusal, never guessed from the name.
                if "max_tokens" in body and "max_completion_tokens" in message:
                    body["max_completion_tokens"] = body.pop("max_tokens")
                    self._completion_tokens = True
                    self._learned[self._learned_key] = (self._completion_tokens, self._no_temperature)
                    self._save_learned()
                    logger.info("%s wants max_completion_tokens; retrying with it", self.name)
                    continue
                if "temperature" in body and "'temperature' does not support" in message:
                    body.pop("temperature")
                    self._no_temperature = True
                    self._learned[self._learned_key] = (self._completion_tokens, self._no_temperature)
                    self._save_learned()
                    logger.info("%s refuses a sampling temperature; retrying without it", self.name)
                    continue
                rejected = next(
                    (field for field in OPTIONAL_FIELDS if field in body and "(HTTP 400)" in message),
                    None,
                )
                if rejected is None:
                    raise
                if rejected == "reasoning_effort":
                    # The model spends its own default thinking again: slower, not wrong, and it must
                    # not go unnoticed in the container log.
                    logger.warning(
                        "%s refused reasoning_effort=%s; its own default will be used (a slower turn)",
                        self.name,
                        body[rejected],
                    )
                else:
                    logger.info("%s refused %s, retrying without it", self.name, rejected)
                body.pop(rejected)
        raise ProviderError(f"{self.name} refused the request")

    @staticmethod
    def _content(body: dict[str, Any], provider: str) -> str:
        try:
            return body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as exc:
            raise ProviderError(f"{provider} returned no choices") from exc

    def _tokens(self, body: dict[str, Any]) -> tuple[int, int]:
        usage = body.get("usage") or {}
        completion = int(usage.get("completion_tokens") or 0)
        details = usage.get("completion_tokens_details") or {}
        reasoning = int(details.get("reasoning_tokens") or 0)
        if reasoning:
            # Reasoning is decoded before the first word, so this number is silence in a voice turn.
            logger.info(
                "%s spent %s of %s output tokens reasoning (effort=%s)",
                self.name,
                reasoning,
                completion,
                self.reasoning_effort or "default",
            )
        return int(usage.get("prompt_tokens") or 0), completion


class OpenAICompatibleReasoningProvider(OpenAICompatibleClient):
    """Turns one spoken turn into a validated `Plan`."""

    effort_setting = "reasoning_effort_plan"

    def plan(
        self,
        *,
        transcript: str,
        language: Language,
        tools: list[ToolDoc],
        shop_context: dict,
        history: list[HistoryTurn],
        active_skills: list[str] | None = None,
        reasoning_effort: str | None = None,
    ) -> Plan:
        messages = [
            {
                "role": "system",
                "content": build_system_prompt(
                    language=language, tools=tools, shop_context=shop_context, active_skills=active_skills
                ),
            }
        ]
        messages.extend({"role": turn.role, "content": turn.text} for turn in history)
        messages.append({"role": "user", "content": transcript})
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }
        effort = reasoning_effort if reasoning_effort is not None else self.reasoning_effort
        if effort:
            payload["reasoning_effort"] = effort
        try:
            body = self._chat(payload)
            self.last_usage = self._tokens(body)
            return parse_plan_json(self._content(body, self.name))
        except ProviderError:
            raise
        except httpx.HTTPError as exc:
            logger.warning("%s request failed: %s", self.name, exc)
            raise ProviderError(f"{self.name} could not be reached") from exc
        except (KeyError, IndexError, ValueError) as exc:
            logger.warning("%s returned an unusable payload: %s", self.name, exc)
            raise ProviderError(f"{self.name} returned an invalid response") from exc


class OpenAICompatibleVisionProvider(OpenAICompatibleClient):
    """Reads a photo into the caller's schema, and describes a scene in one sentence."""

    effort_setting = "reasoning_effort_vision"

    def _image_message(self, instruction: str, image: bytes, mime_type: str, schema: dict | None) -> list[dict]:
        text = instruction
        if schema is not None:
            text = f"{instruction}\n\nAnswer with one JSON object matching this schema:\n{json.dumps(schema)}"
        encoded = base64.b64encode(image).decode()
        return [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{encoded}"}},
        ]

    def read_structured(
        self,
        *,
        image: bytes,
        mime_type: str,
        instruction: str,
        schema: dict,
    ) -> tuple[str, int, int]:
        """Raw JSON for `schema`, plus token counts, so the caller validates before trusting it."""
        if not image:
            raise ProviderError("The camera frame was empty")
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": self._image_message(instruction, image, mime_type, schema)}],
            "temperature": 0,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        body = self._chat(payload)
        tokens_in, tokens_out = self._tokens(body)
        self.last_usage = (tokens_in, tokens_out)
        return self._content(body, self.name), tokens_in, tokens_out

    def read_scene(
        self,
        *,
        image: bytes,
        mime_type: str,
        question: str,
        hints: list[str],
        language: Language,
    ) -> SceneRead:
        if not image:
            raise ProviderError("The camera frame was empty")
        instruction = question
        if hints:
            instruction = f"{question}\nOn-device labels: {', '.join(hints)}"
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": self._image_message(
                        f"{instruction}\nAnswer in {language} with one JSON object holding kind, summary, items.",
                        image,
                        mime_type,
                        None,
                    ),
                }
            ],
            "temperature": 0,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        body = self._chat(payload)
        try:
            return SceneRead.model_validate_json(_extract_json(self._content(body, self.name)))
        except (ValueError, KeyError) as exc:
            raise ProviderError(f"{self.name} returned an unreadable scene") from exc
