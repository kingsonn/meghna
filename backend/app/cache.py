"""A small in-process TTL cache for answers that a turn reads but rarely changes.

Today's totals and the setup gate are read on every turn and cost a round trip each. Both are safe
to reuse for a minute: totals are a dashboard figure, and the setup gate is invalidated the moment
setup writes anything, so a stale "needs setup" can never outlive the turn that finished setup.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any, TypeVar

T = TypeVar("T")


class TTLCache:
    """Thread-safe key → value map where each entry expires after `ttl` seconds."""

    def __init__(self, ttl: float, max_items: int = 256) -> None:
        self.ttl = ttl
        self.max_items = max_items
        self._lock = threading.Lock()
        self._items: dict[Any, tuple[float, Any]] = {}
        self.hits = 0
        self.misses = 0

    def get(self, key: Any) -> Any | None:
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= time.monotonic():
                self._items.pop(key, None)
                return None
            return value

    def put(self, key: Any, value: Any) -> Any:
        with self._lock:
            if len(self._items) >= self.max_items:
                self._items.pop(next(iter(self._items)), None)
            self._items[key] = (time.monotonic() + self.ttl, value)
        return value

    def read(self, key: Any, produce: Callable[[], T]) -> T:
        """The cached value for `key`, or `produce()` stored and returned on a miss."""
        with self._lock:
            entry = self._items.get(key)
            if entry is not None and entry[0] > time.monotonic():
                self.hits += 1
                return entry[1]
        self.misses += 1
        return self.put(key, produce())

    def invalidate(self, key: Any) -> None:
        with self._lock:
            self._items.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"ttl": int(self.ttl), "items": len(self._items), "hits": self.hits, "misses": self.misses}


# Today's spend per provider/model, for the router's budget check.
provider_spend: TTLCache = TTLCache(ttl=60)
# Whether a shop still has to run its first-run setup, keyed by shop id.
setup_state: TTLCache = TTLCache(ttl=60)


def reset() -> None:
    """Drop every cached answer (used by tests and on demand)."""
    provider_spend.clear()
    setup_state.clear()
