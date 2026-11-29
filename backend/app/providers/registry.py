"""Provider registry: one place that maps configuration to concrete classes."""

import logging
from dataclasses import dataclass

from app.config import Settings
from app.providers.base import InferenceProvider, ReasoningProvider, SpeechProvider
from app.providers.gemini import GeminiReasoningProvider, GeminiVisionProvider, GroqWhisperProvider
from app.providers.mock import MockInferenceProvider, MockReasoningProvider, MockSpeechProvider
from app.providers.openai_compat import OpenAICompatibleReasoningProvider
from app.providers.sarvam import SarvamSpeechProvider

logger = logging.getLogger(__name__)

REASONING_CHOICES = ("mock", "auto", "gemini", "groq", "cerebras")
SPEECH_CHOICES = ("mock", "auto", "sarvam", "groq_whisper")
INFERENCE_CHOICES = ("mock", "gemini_vision")


@dataclass(frozen=True)
class Providers:
    reasoning: ReasoningProvider
    speech: SpeechProvider
    inference: InferenceProvider

    @property
    def mode(self) -> str:
        names = (self.reasoning.name, self.speech.name, self.inference.name)
        return "mock" if all(name == "mock" for name in names) else "live"


def build_reasoning(settings: Settings) -> ReasoningProvider:
    choice = settings.reasoning_provider.lower()
    if choice == "mock":
        return MockReasoningProvider()
    if choice in ("auto", "routed"):
        if not any((settings.gemini_api_key, settings.groq_api_key, settings.cerebras_api_key)):
            logger.warning("no model keys configured; reasoning falls back to the deterministic mock")
            return MockReasoningProvider()
        from app.routing.router import RoutedReasoningProvider

        return RoutedReasoningProvider(settings)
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
    if choice == "auto":
        if settings.sarvam_api_key:
            choice = "sarvam"
        elif settings.groq_api_key:
            choice = "groq_whisper"
        else:
            logger.warning("no Sarvam or Groq key configured; speech falls back to the mock transcriber")
            return MockSpeechProvider()
    if choice == "sarvam":
        return SarvamSpeechProvider(
            api_key=settings.sarvam_api_key,
            model=settings.sarvam_speech_model,
            timeout=settings.provider_timeout_seconds * 2,
            attempts=2,
        )
    if choice == "groq_whisper":
        return GroqWhisperProvider(
            api_key=settings.groq_api_key,
            model=settings.groq_speech_model,
            timeout=settings.provider_timeout_seconds,
            attempts=settings.provider_max_attempts,
        )
    raise ValueError(f"Unknown speech provider '{choice}'. Choose one of: {', '.join(SPEECH_CHOICES)}")


def build_inference(settings: Settings) -> InferenceProvider:
    choice = (settings.inference_provider or "").lower()
    if choice in ("", "auto"):
        choice = "gemini_vision" if settings.gemini_api_key else "mock"
    if choice == "mock":
        return MockInferenceProvider()
    if choice == "gemini_vision":
        return GeminiVisionProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_vision_model,
            timeout=settings.provider_timeout_seconds,
            attempts=settings.provider_max_attempts,
        )
    raise ValueError(f"Unknown inference provider '{choice}'. Choose one of: {', '.join(INFERENCE_CHOICES)}")


def build_providers(settings: Settings) -> Providers:
    providers = Providers(
        reasoning=build_reasoning(settings),
        speech=build_speech(settings),
        inference=build_inference(settings),
    )
    for provider in (providers.reasoning, providers.speech, providers.inference):
        if not getattr(provider, "api_key", "mock"):
            logger.warning("%s is selected but has no API key: its turns will answer with a spoken error", provider.name)
    logger.info(
        "providers: reasoning=%s speech=%s inference=%s mode=%s",
        providers.reasoning.name,
        providers.speech.name,
        providers.inference.name,
        providers.mode,
    )
    return providers
