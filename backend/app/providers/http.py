"""One HTTP policy for every provider: bounded retries, a timeout per call, one error type.

A model provider is a remote dependency that fails regularly: a dropped connection, a 429 while a
free tier refills, a 503 from a busy region. Retrying briefly turns most of those into a normal
answer. What is left becomes a `ProviderError`, which the orchestrator turns into a spoken sentence
in the worker's language — the app never shows a stack trace to a shopkeeper.
"""

import logging
import time
from typing import Any

import httpx

from app.services.errors import ProviderError

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})
RETRYABLE_EXCEPTIONS = (httpx.TimeoutException, httpx.TransportError)


def request_json(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    provider: str,
    attempts: int = 3,
    backoff_seconds: float = 0.5,
    **kwargs: Any,
) -> dict[str, Any]:
    """Call a provider and return its JSON body, retrying transient failures.

    `attempts` counts the first try, so 3 means at most two retries. A 4xx that is not retryable
    (bad request, bad key) fails immediately: retrying cannot fix it and would only delay the
    worker hearing what went wrong.
    """
    last_reason = "no attempt was made"
    for attempt in range(1, max(attempts, 1) + 1):
        try:
            response = client.request(method, url, **kwargs)
        except RETRYABLE_EXCEPTIONS as exc:
            last_reason = f"{type(exc).__name__}: {exc}"
        else:
            if response.status_code in RETRYABLE_STATUS:
                last_reason = f"HTTP {response.status_code}"
            elif response.status_code >= 400:
                logger.warning("%s rejected the request: HTTP %s", provider, response.status_code)
                raise ProviderError(f"{provider} rejected the request (HTTP {response.status_code})")
            else:
                try:
                    return response.json()
                except ValueError as exc:
                    raise ProviderError(f"{provider} returned a body that is not JSON") from exc

        if attempt < attempts:
            delay = backoff_seconds * (2 ** (attempt - 1))
            logger.info("%s attempt %s/%s failed (%s), retrying in %.1fs", provider, attempt, attempts, last_reason, delay)
            time.sleep(delay)

    logger.warning("%s failed after %s attempts: %s", provider, attempts, last_reason)
    raise ProviderError(f"{provider} could not be reached")
