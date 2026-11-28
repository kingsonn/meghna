"""Provider registry: one place that maps configuration to concrete classes."""

import logging
from dataclasses import dataclass

from app.config import Settings
from app.providers.base import ReasoningProvider, SpeechProvider
from app.providers.gemini import GeminiReasoningProvider, GroqWhisperProvider
from app.providers.mock import MockReasoningProvider, MockSpeechProvider
from app.providers.openai_compat import OpenAICompatibleReasoningProvider

logger = logging.getLogger(__name__)

REASONING_CHOICES = ("mock", "gemini", "groq", "cerebras")
SPEECH_CHOICES = ("mock", "groq_whisper")


@dataclass(frozen=True)
class Providers:
    reasoning: ReasoningProvider
    speech: SpeechProvider

    @property
    def mode(self) -> str:
        return "mock" if self.reasoning.name == "mock" and self.speech.name == "mock" else "live"


def build_reasoning(settings: Settings) -> ReasoningProvider:
    choice = settings.reasoning_provider.lower()
    if choice == "mock":
        return MockReasoningProvider()
    if choice == "gemini":
        return GeminiReasoningProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_text_model,
            timeout=settings.provider_timeout_seconds,
            attempts=settings.provider_max_attempts,
        )
    if choice == "groq":
        return OpenAICompatibleReasoningProvider(
            provider_name="groq",
            base_url="https://api.groq.com/openai/v1",
            api_key=settings.groq_api_key,
            model=settings.groq_text_model,
            timeout=settings.provider_timeout_seconds,
            attempts=settings.provider_max_attempts,
        )
    if choice == "cerebras":
        return OpenAICompatibleReasoningProvider(
            provider_name="cerebras",
            base_url="https://api.cerebras.ai/v1",
            api_key=settings.cerebras_api_key,
            model=settings.cerebras_text_model,
            timeout=settings.provider_timeout_seconds,
            attempts=settings.provider_max_attempts,
        )
    raise ValueError(f"Unknown reasoning provider '{choice}'. Choose one of: {', '.join(REASONING_CHOICES)}")


def build_speech(settings: Settings) -> SpeechProvider:
    choice = settings.speech_provider.lower()
    if choice == "mock":
        return MockSpeechProvider()
    if choice == "groq_whisper":
        return GroqWhisperProvider(
            api_key=settings.groq_api_key,
            model=settings.groq_speech_model,
            timeout=settings.provider_timeout_seconds,
            attempts=settings.provider_max_attempts,
        )
    raise ValueError(f"Unknown speech provider '{choice}'. Choose one of: {', '.join(SPEECH_CHOICES)}")


def build_providers(settings: Settings) -> Providers:
    providers = Providers(reasoning=build_reasoning(settings), speech=build_speech(settings))
    for provider in (providers.reasoning, providers.speech):
        if not getattr(provider, "api_key", "mock"):
            logger.warning("%s is selected but has no API key: its turns will answer with a spoken error", provider.name)
    logger.info("providers: reasoning=%s speech=%s mode=%s", providers.reasoning.name, providers.speech.name, providers.mode)
    return providers
