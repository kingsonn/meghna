"""Working memory: the agent's scratchpad for a conversation, keyed like Redis was.

Durable truth lives in Postgres (products, `shop_setup`, proposals). Working memory holds what the
agent is *in the middle of*: the stock lines it has read back, what it already asked, and the last
exchange, so a restart or a second worker does not make it start over.

Two backends, same interface:
  * `supabase` (default) - the `agent_memory` table (0009). One database to back up, one place to
    look when a turn resumes on another worker, and the RLS that protects every other table also
    covers the scratchpad.
  * `redis` - for a single-box deploy that wants the extra few milliseconds (MEMORY_BACKEND=redis).

If the chosen backend is unreachable the store falls back to an in-process dict and keeps working;
Redis retries the connection after a short backoff, Postgres after a fixed backoff too.
"""

import json
import logging
import re
import time
from typing import Any

import redis
from sqlalchemy import delete, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import get_settings
from app.models import AgentMemory

logger = logging.getLogger(__name__)

RETRY_AFTER_SECONDS = 30.0
SHOP_IN_KEY = re.compile(r":(\d+)$")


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


_memory: Any = None


class PostgresMemory:
    """The scratchpad as a table: key -> jsonb, with a TTL column instead of EXPIRE.

    One short transaction per operation; a failure degrades to the in-process dict exactly like the
    Redis backend does, so a database hiccup never stops a conversation from continuing.
    """

    def __init__(self, ttl_seconds: int | None = None) -> None:
        settings = get_settings()
        self._ttl = ttl_seconds if ttl_seconds is not None else settings.memory_ttl_minutes * 60
        self._local: dict[str, tuple[float, str]] = {}
        self._next_attempt = 0.0
        self._down = False

    def _session(self):
        from app.db import session_scope

        return session_scope()

    def _available(self) -> bool:
        if self._down and time.monotonic() < self._next_attempt:
            return False
        return True

    def _degrade(self, action: str, key: str, exc: Exception) -> None:
        logger.warning("agent_memory %s failed for %s, using in-process memory: %s", action, key, exc)
        self._down = True
        self._next_attempt = time.monotonic() + RETRY_AFTER_SECONDS

    @property
    def backend(self) -> str:
        return "local" if self._down else "supabase"

    def get(self, key: str) -> dict[str, Any] | None:
        if self._available():
            try:
                with self._session() as db:
                    row = db.execute(
                        text("select value from agent_memory where key = :key and expires_at > now()"),
                        {"key": key},
                    ).first()
                if row is not None:
                    return row[0]
                self._down = False
                return None
            except Exception as exc:  # noqa: BLE001
                self._degrade("read", key, exc)
        entry = self._local.get(key)
        if entry is None:
            return None
        expires_at, raw = entry
        if expires_at < time.time():
            self._local.pop(key, None)
            return None
        return json.loads(raw)

    def set(self, key: str, value: dict[str, Any]) -> None:
        raw = json.dumps(value, ensure_ascii=False, default=str)
        if self._available():
            try:
                shop = SHOP_IN_KEY.search(key)
                with self._session() as db:
                    statement = pg_insert(AgentMemory).values(
                        key=key,
                        shop_id=int(shop.group(1)) if shop else None,
                        value=value,
                        expires_at=text(f"now() + interval '{int(self._ttl)} seconds'"),
                    )
                    statement = statement.on_conflict_do_update(
                        index_elements=[AgentMemory.key],
                        set_={
                            "value": statement.excluded.value,
                            "expires_at": statement.excluded.expires_at,
                            "updated_at": text("now()"),
                        },
                    )
                    db.execute(statement)
                    db.commit()
                return
            except Exception as exc:  # noqa: BLE001
                self._degrade("write", key, exc)
        self._local[key] = (time.time() + self._ttl, raw)

    def delete(self, key: str) -> None:
        if self._available():
            try:
                with self._session() as db:
                    db.execute(delete(AgentMemory).where(AgentMemory.key == key))
                    db.commit()
                return
            except Exception as exc:  # noqa: BLE001
                self._degrade("delete", key, exc)
        self._local.pop(key, None)

    def health(self) -> dict[str, Any]:
        return {"backend": self.backend, "ttl_seconds": self._ttl}


def working_memory() -> Any:
    """The scratchpad the app uses: Supabase by default, Redis when MEMORY_BACKEND=redis."""
    global _memory
    if _memory is None:
        settings = get_settings()
        if (settings.memory_backend or "supabase").lower() == "redis":
            _memory = WorkingMemory()
        else:
            _memory = PostgresMemory()
    return _memory


def reset_memory(client: Any | None = None) -> None:
    """Tests replace the singleton so each test starts with an empty scratchpad."""
    global _memory
    _memory = client
