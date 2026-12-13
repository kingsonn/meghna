"""One HTTP policy for every provider: bounded retries, a timeout per call, one error type.

A model provider is a remote dependency that fails regularly: a dropped connection, a 429 while a
free tier refills, a 503 from a busy region. Retrying briefly turns most of those into a normal
answer. What is left becomes a `ProviderError`, which the orchestrator turns into a spoken sentence
in the worker's language — the app never shows a stack trace to a shopkeeper.
"""

import logging
import os
import threading
import time
from typing import Any

import httpx

from app.services.errors import ProviderError

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})
RETRYABLE_EXCEPTIONS = (httpx.TimeoutException, httpx.TransportError)

# A throttled model says how long to wait. A shopkeeper is standing there, so the wait is honoured
# only up to this much: a longer one is a fact for the caller (it retries or reports), not a pause.
RETRY_AFTER_CEILING_SECONDS = 8.0


def _retry_after(response: httpx.Response) -> float | None:
    """The provider's own wait, in seconds, when it names one."""
    header = (response.headers.get("retry-after") or "").strip()
    if not header:
        return None
    try:
        return max(0.0, float(header))
    except ValueError:
        return None  # an HTTP date: the backoff is as good a guess and keeps this simple


def _error_message(response: httpx.Response) -> str:
    """The provider's own sentence for a rejected request, truncated for a log-safe error."""
    try:
        payload = response.json()
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    error = payload.get("error", {})
    if isinstance(error, dict):
        error = error.get("message") or ""
    return str(error)[:200]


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
    worker hearing what went wrong. A throttle that names its wait gets one try beyond `attempts`:
    the provider has said when it will answer, and the owner is better served by that than by a
    second model reading the same sentence differently.
    """
    limit = max(attempts, 1)
    throttles_left = 1
    attempt = 0
    last_reason = "no attempt was made"
    while True:
        attempt += 1
        wait: float | None = None
        try:
            response = client.request(method, url, **kwargs)
        except RETRYABLE_EXCEPTIONS as exc:
            last_reason = f"{type(exc).__name__}: {exc}"
        else:
            if response.status_code in RETRYABLE_STATUS:
                last_reason = f"HTTP {response.status_code}"
                wait = _retry_after(response)
            elif response.status_code >= 400:
                logger.warning("%s rejected the request: HTTP %s", provider, response.status_code)
                # The body often names the refused parameter ("'max_tokens' is not supported with
                # this model"), which the caller needs to adapt the payload to a stricter model.
                detail = _error_message(response)
                raise ProviderError(
                    f"{provider} rejected the request (HTTP {response.status_code})"
                    + (f": {detail}" if detail else "")
                )
            else:
                try:
                    return response.json()
                except ValueError as exc:
                    raise ProviderError(f"{provider} returned a body that is not JSON") from exc

        delay = backoff_seconds * (2 ** (attempt - 1))
        if wait is not None:
            delay = min(max(wait, delay), RETRY_AFTER_CEILING_SECONDS)
        if attempt >= limit:
            if wait is None or not throttles_left:
                break
            throttles_left -= 1
        logger.info("%s attempt %s failed (%s), retrying in %.1fs", provider, attempt, last_reason, delay)
        time.sleep(delay)

    logger.warning("%s failed after %s attempts: %s", provider, attempt, last_reason)
    raise ProviderError(f"{provider} could not be reached")


def _environment_proxy() -> str | None:
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return None


def new_client(timeout: float, **kwargs: Any) -> httpx.Client:
    """An httpx client that the environment it inherits cannot keep from being built.

    httpx reads the proxy variables when a client is made, and one NO_PROXY entry it cannot parse —
    a bracketed IPv6 such as ``[::1]``, which some container runtimes set — raises ``InvalidURL``
    before a single request is sent, so every model call fails for a reason that is not the provider's.
    A rejected environment is retried with the proxy kept and NO_PROXY left out.
    """
    try:
        return httpx.Client(timeout=timeout, **kwargs)
    except (httpx.InvalidURL, ValueError) as exc:
        proxy = _environment_proxy()
        logger.info("environment proxy settings unusable (%s); using proxy=%s without NO_PROXY", exc, proxy)
        if "transport" in kwargs:
            return httpx.Client(timeout=timeout, trust_env=False, **kwargs)
        return httpx.Client(timeout=timeout, proxy=proxy, trust_env=False, **kwargs)


_shared_clients: dict[float, httpx.Client] = {}
_shared_lock = threading.Lock()


def shared_client(timeout: float) -> httpx.Client:
    """One kept-alive client per timeout for the whole process.

    A client made per call pays a TCP and TLS handshake before every model call — 430 ms to the Azure
    endpoint from this machine. The client is never closed: it lives as long as the process does.
    """
    client = _shared_clients.get(timeout)
    if client is not None:
        return client
    with _shared_lock:
        client = _shared_clients.get(timeout)
        if client is None:
            client = new_client(
                timeout, limits=httpx.Limits(max_keepalive_connections=16, keepalive_expiry=60.0)
            )
            _shared_clients[timeout] = client
    return client


def forget_shared_clients() -> None:
    """Drop the kept-alive clients, so a test that patches the client class gets its own."""
    with _shared_lock:
        _shared_clients.clear()
