"""Per-indexer pacing: one request at a time, requestDelay spacing, 429 cooldowns."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Protocol

from all_togetharr.indexers.cardigann.client import CardigannError, ErrorKind

MAX_COOLDOWN = 3600.0       # a Retry-After is capped at 1 hour
DEFAULT_COOLDOWN = 60.0     # a 429 without Retry-After
DEFAULT_MAX_WAIT = 60.0     # waits longer than this raise rate_limited instead of sleeping


class Clock(Protocol):
    def monotonic(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if stripped.isdigit():
        return float(int(stripped))
    try:
        parsed = parsedate_to_datetime(stripped)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        reference = now or datetime.now(UTC)
        if reference.tzinfo is None:
            reference = reference.replace(tzinfo=UTC)
        seconds = (parsed - reference).total_seconds()
    except (TypeError, ValueError):
        return None
    return max(0.0, seconds)


class IndexerPacer:
    """Gate for one indexer. Use ``with pacer.slot(): ...`` around each request."""

    def __init__(self, min_interval: float = 0.0, *, clock: Clock | None = None,
                 max_wait: float = DEFAULT_MAX_WAIT) -> None:
        self.min_interval = max(0.0, float(min_interval))
        self.clock = clock or SystemClock()
        self.max_wait = max_wait
        self._lock = threading.Lock()
        self._state = threading.Lock()
        self._last_start: float | None = None
        self._cooldown_until = 0.0

    @contextmanager
    def slot(self) -> Iterator[None]:
        self._lock.acquire()
        try:
            now = self.clock.monotonic()
            with self._state:
                ready = self._cooldown_until
            if self._last_start is not None:
                ready = max(ready, self._last_start + self.min_interval)
            wait = ready - now
            if wait > self.max_wait:
                raise CardigannError(
                    ErrorKind.RATE_LIMITED,
                    detail=f"rate limited for {int(wait + 0.999)} s",
                )
            if wait > 0:
                self.clock.sleep(wait)
            self._last_start = self.clock.monotonic()
            yield
        finally:
            self._lock.release()

    def note_response(self, status_code: int, retry_after: str | None) -> None:
        seconds = parse_retry_after(retry_after)
        if seconds is None and status_code == 429:
            seconds = DEFAULT_COOLDOWN
        if seconds is None:
            return
        until = self.clock.monotonic() + min(seconds, MAX_COOLDOWN)
        with self._state:
            self._cooldown_until = max(self._cooldown_until, until)

    @property
    def busy(self) -> bool:
        return self._lock.locked()


class PacerRegistry:
    """One pacer per indexer id, shared by search and the RSS job."""

    def __init__(self, *, clock: Clock | None = None) -> None:
        self._clock = clock
        self._pacers: dict[int, IndexerPacer] = {}
        self._guard = threading.Lock()

    def get(self, indexer_id: int, min_interval: float = 0.0) -> IndexerPacer:
        with self._guard:
            pacer = self._pacers.get(indexer_id)
            if pacer is None:
                pacer = IndexerPacer(min_interval, clock=self._clock)
                self._pacers[indexer_id] = pacer
            else:
                pacer.min_interval = max(0.0, float(min_interval))
            return pacer
