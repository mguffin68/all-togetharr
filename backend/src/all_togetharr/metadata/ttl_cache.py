"""Thread-safe TTL cache for TMDB discover responses."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable


class TtlCache:
    """In-memory cache with time-to-live expiration.

    Parameters
    ----------
    ttl_seconds:
        How long a value stays valid after being set.
    clock:
        A zero-argument callable returning monotonic seconds.
        Defaults to :func:`time.monotonic`.
    """

    def __init__(
        self,
        ttl_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._store: dict[Hashable, tuple[float, object]] = {}
        self._lock = threading.Lock()

    def get(self, key: Hashable) -> object | None:
        with self._lock:
            entry = self._store.pop(key, None)
            if entry is None:
                return None
            expiry, value = entry
            if self._clock() > expiry:
                return None
            # Not expired — put it back.
            self._store[key] = entry
            return value

    def set(self, key: Hashable, value: object) -> None:
        with self._lock:
            self._store[key] = (self._clock() + self._ttl, value)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


DISCOVER_CACHE = TtlCache(3600)
