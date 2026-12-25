"""Tests for per-indexer pacing (task 121)."""

import threading
import time
from datetime import UTC, datetime

import pytest

from all_togetharr.indexers.cardigann.client import CardigannError, ErrorKind
from all_togetharr.indexers.cardigann.pacing import (
    IndexerPacer,
    PacerRegistry,
    parse_retry_after,
)


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_spacing_uses_clock_sleep_only(monkeypatch):
    def fail(_seconds):
        raise AssertionError("time.sleep must not be called")

    monkeypatch.setattr(time, "sleep", fail)
    c = FakeClock()
    p = IndexerPacer(2.0, clock=c)
    for _ in range(3):
        with p.slot():
            pass
    assert c.sleeps == [2.0, 2.0]


def test_spacing_first_request_does_not_sleep():
    c = FakeClock()
    p = IndexerPacer(2.0, clock=c)
    for _ in range(3):
        with p.slot():
            pass
    assert c.sleeps == [2.0, 2.0]


def test_spacing_counts_from_start_not_end():
    c = FakeClock()
    p = IndexerPacer(2.0, clock=c)
    with p.slot():
        c.now += 1.0
    c.now += 1.0
    with p.slot():
        pass
    assert c.sleeps == []


def test_spacing_counts_from_start_partial():
    c = FakeClock()
    p = IndexerPacer(2.0, clock=c)
    with p.slot():
        c.now += 1.0
    c.now += 0.5
    with p.slot():
        pass
    assert c.sleeps[-1] == pytest.approx(0.5)


def test_spacing_counts_from_start_of_previous_request():
    c = FakeClock()
    p = IndexerPacer(2.0, clock=c)
    with p.slot():
        pass
    c.now += 1.5
    with p.slot():
        pass
    assert c.sleeps[-1] == pytest.approx(0.5)


def test_429_with_retry_after_and_defaults():
    c = FakeClock()
    p = IndexerPacer(0.0, clock=c)
    p.note_response(429, "60")
    with p.slot():
        pass
    assert c.sleeps == [60.0]

    c = FakeClock()
    p = IndexerPacer(0.0, clock=c)
    p.note_response(429, None)
    with p.slot():
        pass
    assert c.sleeps == [60.0]

    c = FakeClock()
    p = IndexerPacer(0.0, clock=c)
    p.note_response(503, "5")
    with p.slot():
        pass
    assert c.sleeps == [5.0]

    c = FakeClock()
    p = IndexerPacer(0.0, clock=c)
    p.note_response(200, None)
    with p.slot():
        pass
    assert c.sleeps == []


def test_429_without_header_sleeps_exactly_default_with_default_max_wait():
    c = FakeClock()
    p = IndexerPacer(0.0, clock=c)
    p.note_response(429, None)
    with p.slot():
        pass
    assert c.sleeps == [60.0]


def test_cooldown_cap():
    c = FakeClock()
    p = IndexerPacer(0.0, clock=c, max_wait=10_000)
    p.note_response(429, "99999")
    with p.slot():
        pass
    assert c.sleeps == [3600.0]


def test_max_wait_rounding_pinned():
    c = FakeClock()
    p = IndexerPacer(0.0, clock=c, max_wait=10)
    p.note_response(429, "11")
    c.now += 0.5
    with pytest.raises(CardigannError) as excinfo:
        with p.slot():
            pass
    assert excinfo.value.kind == ErrorKind.RATE_LIMITED
    assert excinfo.value.detail == "rate limited for 11 s"


def test_max_wait_error_detail_rounds_up():
    c = FakeClock()
    p = IndexerPacer(0.0, clock=c)
    p.note_response(429, "600")
    with pytest.raises(CardigannError) as excinfo:
        with p.slot():
            pass
    assert excinfo.value.kind == ErrorKind.RATE_LIMITED
    assert excinfo.value.detail == "rate limited for 600 s"
    assert p.busy is False


def test_parse_retry_after():
    assert parse_retry_after("120") == 120.0
    assert parse_retry_after("") is None
    assert parse_retry_after("soon") is None
    assert parse_retry_after(
        "Wed, 21 Oct 2026 07:28:30 GMT",
        now=datetime(2026, 10, 21, 7, 28, 0, tzinfo=UTC),
    ) == 30.0
    assert parse_retry_after(
        "Wed, 21 Oct 2026 07:28:30 GMT",
        now=datetime(2026, 10, 21, 7, 29, 0, tzinfo=UTC),
    ) == 0.0


def test_parse_retry_after_naive_minus_zero_date():
    assert parse_retry_after(
        "Wed, 21 Oct 2026 07:28:30 -0000",
        now=datetime(2026, 10, 21, 7, 28, 0, tzinfo=UTC),
    ) == 30.0


def test_note_response_accepts_naive_date_header():
    c = FakeClock()
    p = IndexerPacer(0.0, clock=c)
    p.note_response(503, "Wed, 21 Oct 2026 07:28:30 -0000")
    with p.slot():
        pass


def test_lock_freed_on_every_path():
    c = FakeClock()
    p = IndexerPacer(0.0, clock=c)
    with pytest.raises(CardigannError):
        with p.slot():
            raise CardigannError(ErrorKind.UNREACHABLE, detail="timeout")
    assert p.busy is False

    with pytest.raises(ValueError):
        with p.slot():
            raise ValueError("boom")
    assert p.busy is False

    with p.slot():
        pass
    assert p.busy is False


def test_two_threads_serialise():
    c = FakeClock()
    p = IndexerPacer(0.0, clock=c)
    entered_a = threading.Event()
    entered_b = threading.Event()
    release_a = threading.Event()

    def thread_a():
        with p.slot():
            entered_a.set()
            release_a.wait(timeout=5)

    def thread_b():
        with p.slot():
            entered_b.set()

    t_a = threading.Thread(target=thread_a)
    t_a.start()
    assert entered_a.wait(5)
    t_b = threading.Thread(target=thread_b)
    t_b.start()
    time.sleep(0.2)
    assert entered_b.wait(0.2) is False
    assert p.busy is True
    release_a.set()
    assert entered_b.wait(5) is True
    t_a.join(timeout=5)
    t_b.join(timeout=5)


def test_registry():
    c = FakeClock()
    r = PacerRegistry(clock=c)
    assert r.get(1, 2.0) is r.get(1, 2.0)
    assert r.get(2) is not r.get(1)
    assert r.get(1, 5.0).min_interval == 5.0
