"""Azure OpenAI / Foundry over its OpenAI-compatible v1 surface.

`POST {endpoint}/openai/v1/chat/completions` with an `api-key` header is the same request shape
Cerebras takes, so the Azure provider is the shared client with Azure's endpoint, deployment name and
header. Keeping it a thin factory is the point: swapping the primary provider must not touch the
wire code.

One deployment answers everything: the plan turn, quick replies and the camera read all go to
`AZURE_TEXT_DEPLOYMENT` (gpt-6-luna), so there is one model to reason about and one quota to count.
`AZURE_VISION_ENDPOINT` only exists for a host whose camera resource is a different one; the model
name is never split.
"""

from app.config import Settings
from app.providers.openai_compat import OpenAICompatibleReasoningProvider, OpenAICompatibleVisionProvider
from app.services.errors import ProviderError

V1_PATH = "/openai/v1"


def base_url(endpoint: str) -> str:
    """`https://x.openai.azure.com` → `https://x.openai.azure.com/openai/v1`."""
    endpoint = endpoint.strip().rstrip("/")
    if not endpoint:
        return ""
    return endpoint if endpoint.endswith(V1_PATH) else f"{endpoint}{V1_PATH}"


def reasoning(settings: Settings) -> OpenAICompatibleReasoningProvider:
    return OpenAICompatibleReasoningProvider(
        provider_name="azure",
        base_url=base_url(settings.azure_text_endpoint),
        api_key=settings.azure_api_key,
        model=settings.azure_text_deployment,
        timeout=settings.provider_timeout_seconds,
        attempts=settings.provider_max_attempts,
        api_key_header="api-key",
        max_tokens=settings.plan_max_tokens,
    )


def vision(settings: Settings) -> OpenAICompatibleVisionProvider:
    """The camera reads with the same deployment that plans: one Azure model, one quota."""
    endpoint = settings.azure_text_endpoint or settings.azure_vision_endpoint
    if not base_url(endpoint):
        raise ProviderError("Azure vision is selected but no Azure endpoint is configured")
    return OpenAICompatibleVisionProvider(
        provider_name="azure",
        base_url=base_url(endpoint),
        api_key=settings.azure_api_key,
        model=settings.azure_text_deployment,
        timeout=settings.vision_timeout_seconds,
        attempts=settings.provider_max_attempts,
        api_key_header="api-key",
        max_tokens=settings.vision_max_tokens,
    )
