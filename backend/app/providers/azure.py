"""Azure OpenAI / Foundry over its OpenAI-compatible v1 surface.

`POST {endpoint}/openai/v1/chat/completions` with an `api-key` header is the same request shape
Cerebras takes, so the Azure provider is the shared client with Azure's endpoint, deployment name and
header. Keeping it a thin factory is the point: swapping the primary provider must not touch the
wire code.

The text and vision deployments can live in different accounts, because Azure does not serve every
model in every region — gpt-oss-120b is in South India, qwen3.8-27b is not. One key covers both
accounts if they belong to the same subscription-wide resource; otherwise set the vision key too.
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
    endpoint = settings.azure_vision_endpoint or settings.azure_text_endpoint
    if not base_url(endpoint):
        raise ProviderError("Azure vision is selected but no Azure endpoint is configured")
    return OpenAICompatibleVisionProvider(
        provider_name="azure",
        base_url=base_url(endpoint),
        api_key=settings.azure_api_key,
        model=settings.azure_vision_deployment,
        timeout=settings.vision_timeout_seconds,
        attempts=settings.provider_max_attempts,
        api_key_header="api-key",
        max_tokens=settings.vision_max_tokens,
    )
