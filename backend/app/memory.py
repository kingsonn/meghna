"""Redis working memory: the agent's scratchpad for a conversation, keyed by shop.

Durable truth stays in Postgres (products, `shop_setup`). Redis holds what the agent is *in the
middle of*: the stock lines it has read back, what it already asked, and the last exchange, so a
restart or a second worker does not make it start over. When Redis is unreachable the store falls
back to an in-process dict and keeps working; it retries the connection after a short backoff.
"""

import json
import logging
import time
from typing import Any

import redis

from app.config import get_settings

logger = logging.getLogger(__name__)

RETRY_AFTER_SECONDS = 30.0


class WorkingMemory:
    def __init__(self, url: str | None = None, ttl_seconds: int | None = None) -> None:
        settings = get_settings()
        self._url = url if url is not None else settings.redis_url
        self._ttl = ttl_seconds if ttl_seconds is not None else settings.memory_ttl_minutes * 60
        self._client: redis.Redis | None = None
        self._next_attempt = 0.0
        self._local: dict[str, tuple[float, str]] = {}

    # ---- connection -------------------------------------------------------
    def _redis(self) -> redis.Redis | None:
        if not self._url:
            return None
        if self._client is not None:
            return self._client
        now = time.monotonic()
        if now < self._next_attempt:
            return None
        try:
            client = redis.Redis.from_url(
                self._url,
                decode_responses=True,
                socket_timeout=0.25,
                socket_connect_timeout=0.25,
            )
            client.ping()
        except Exception as exc:  # noqa: BLE001 - any connection failure means "use local memory"
            logger.warning("redis unavailable, using in-process memory: %s", exc)
            self._next_attempt = now + RETRY_AFTER_SECONDS
            return None
        self._client = client
        logger.info("working memory attached to redis")
        return client

    @property
    def backend(self) -> str:
        return "redis" if self._redis() is not None else "local"

    # ---- store ------------------------------------------------------------
    def get(self, key: str) -> dict[str, Any] | None:
        client = self._redis()
        if client is not None:
            try:
                raw = client.get(key)
            except Exception as exc:  # noqa: BLE001
                logger.warning("redis read failed for %s: %s", key, exc)
                self._client = None
                self._next_attempt = time.monotonic() + RETRY_AFTER_SECONDS
                raw = None
            return json.loads(raw) if raw else None
        entry = self._local.get(key)
        if entry is None:
            return None
        expires_at, raw = entry
        if expires_at < time.time():
            self._local.pop(key, None)
            return None
        return json.loads(raw)

    def set(self, key: str, value: dict[str, Any]) -> None:
        raw = json.dumps(value, ensure_ascii=False)
        client = self._redis()
        if client is not None:
            try:
                client.set(key, raw, ex=self._ttl)
                return
            except Exception as exc:  # noqa: BLE001
                logger.warning("redis write failed for %s: %s", key, exc)
                self._client = None
                self._next_attempt = time.monotonic() + RETRY_AFTER_SECONDS
        self._local[key] = (time.time() + self._ttl, raw)

    def delete(self, key: str) -> None:
        client = self._redis()
        if client is not None:
            try:
                client.delete(key)
            except Exception:  # noqa: BLE001
                self._client = None
        self._local.pop(key, None)

    def health(self) -> dict[str, Any]:
        client = self._redis()
        return {"backend": "redis" if client is not None else "local", "ttl_seconds": self._ttl}


_memory: WorkingMemory | None = None


def working_memory() -> WorkingMemory:
    global _memory
    if _memory is None:
        _memory = WorkingMemory()
    return _memory


def reset_memory(client: WorkingMemory | None = None) -> None:
    """Tests replace the singleton so each test starts with an empty scratchpad."""
    global _memory
    _memory = client
