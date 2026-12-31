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
        max_entries: int | None = None,
    ) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._max_entries = max_entries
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
            # Re-inserting moves the key to the newest position.
            self._store.pop(key, None)
            self._store[key] = (self._clock() + self._ttl, value)
            if self._max_entries is not None:
                while len(self._store) > self._max_entries:
                    oldest = next(iter(self._store))
                    del self._store[oldest]

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


DISCOVER_CACHE = TtlCache(3600)
EXTRAS_CACHE = TtlCache(21600, max_entries=300)
