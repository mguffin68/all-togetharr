"""Task 114b: Cardigann relative-phrase filters (``timeago``/``reltime``/``fuzzytime``).

Expected behaviour is taken from Prowlarr's ``DateTimeUtil.FromTimeAgo`` and
``FromUnknown`` (``Prowlarr's src``) plus the real 1337x date-column shapes.
Two rulings are pinned here: ``timeago`` on ``Yesterday, 07:00`` fails (after
the comma strip the digit run ``07`` is followed by the unit token ``:``), while
``fuzzytime`` on the same string returns yesterday at 07:00.

Nothing depends on the wall clock: the parsers take an injectable ``now``
(every parser-level expectation derives from :data:`NOW`), and the filter-level
tests freeze the parsers' clock through the ``_resolve_now`` seam, which is
where the filters' ``now=None`` becomes the wall clock.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta, timezone

import pytest

import all_togetharr.indexers.cardigann.dates as dates_module
from all_togetharr.indexers.cardigann import (
    DateParseError,
    FilterBlock,
    apply_filters,
    format_rfc1123,
    from_time_ago,
    from_unknown,
)

#: Wednesday 2026-12-02 15:30:45 UTC, the injected "now" for every test.
NOW = datetime(2026, 12, 2, 15, 30, 45, tzinfo=UTC)
TODAY = datetime(2026, 12, 2, tzinfo=UTC)
#: The most recent Saturday on or before NOW's Wednesday.
LAST_SATURDAY = datetime(2026, 11, 28, tzinfo=UTC)


def _apply(
    value: str,
    args: object,
    *,
    name: str = "fuzzytime",
    language: str | None = None,
) -> str:
    """Run one relative-date filter through the real filter pipeline."""
    blocks = [FilterBlock(name=name, args=args)]  # type: ignore[arg-type]
    return apply_filters(value, blocks, language=language)


@pytest.fixture
def frozen_now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """Freeze the parsers' wall clock so filter-level tests are deterministic.

    The filters thread ``now=None``; ``_resolve_now`` is the seam where that
    becomes the wall clock, so patching it pins the whole pipeline to NOW.
    """
    monkeypatch.setattr(dates_module, "_resolve_now", lambda now: NOW)
    return NOW


# ---------------------------------------------------------------------------
# from_time_ago: the timeago/reltime parser
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "delta"),
    [
        ("3 hours ago", -timedelta(hours=3)),
        ("45 seconds ago", -timedelta(seconds=45)),
        ("10 minutes", -timedelta(minutes=10)),  # "ago" is optional
        ("1 day ago", -timedelta(days=1)),
        ("2 weeks ago", -timedelta(days=14)),
        ("1 month ago", -timedelta(days=30)),
        ("1 year ago", -timedelta(days=365)),
        ("2 hours 1 day ago", -timedelta(days=1, hours=2)),
        ("1 hour and 30 minutes ago", -timedelta(hours=1, minutes=30)),
        # abbreviated units
        ("1 hr", -timedelta(hours=1)),
        ("1 h", -timedelta(hours=1)),
        ("1 d", -timedelta(days=1)),
        ("1 w", -timedelta(days=7)),
        ("1 wk", -timedelta(days=7)),
        ("1 s", -timedelta(seconds=1)),
        ("5 min", -timedelta(minutes=5)),
        ("1 y", -timedelta(days=365)),
    ],
)
def test_timeago_units(value: str, delta: timedelta) -> None:
    assert from_time_ago(value, now=NOW) == NOW + delta


def test_timeago_month_abbreviation_is_not_minutes() -> None:
    # The unit branches run substring-first in Prowlarr's order: "min" before
    # the exact "m", "month"/"mo" after it.  "1 mo" is 30 days, "1 m" a minute.
    assert from_time_ago("1 mo", now=NOW) == NOW - timedelta(days=30)
    assert from_time_ago("1 m", now=NOW) == NOW - timedelta(minutes=1)
    assert from_time_ago("1 month", now=NOW) == NOW - timedelta(days=30)


@pytest.mark.parametrize("value", ["just now", "Now", "NOW"])
def test_timeago_now(value: str) -> None:
    # any string containing "now" is "now", Prowlarr's substring check
    assert from_time_ago(value, now=NOW) == NOW


def test_reltime_negative_minutes() -> None:
    # reltime shares the timeago path; the sign is dropped, as in Prowlarr.
    assert from_time_ago("-5 minutes", now=NOW) == NOW - timedelta(minutes=5)


def test_timeago_yesterday_with_time_is_an_error() -> None:
    # Ruling: after the comma strip the digit run "07" is followed by the unit
    # token ":", which matches no unit branch.
    with pytest.raises(DateParseError):
        from_time_ago("Yesterday, 07:00", now=NOW)


@pytest.mark.parametrize("value", ["3 blargs ago", "999999999999 years ago"])
def test_timeago_failures(value: str) -> None:
    with pytest.raises(DateParseError):
        from_time_ago(value, now=NOW)


def test_timeago_without_any_number_unit_pair_is_now() -> None:
    # Prowlarr's loop finds no match and returns now - 0 (fidelity quirk).
    assert from_time_ago("yesterday", now=NOW) == NOW


# ---------------------------------------------------------------------------
# from_unknown: the fuzzytime parser, probes in Prowlarr's order
# ---------------------------------------------------------------------------


def test_fuzzytime_rfc1123_roundtrip() -> None:
    stamp = format_rfc1123(
        datetime(2023, 9, 14, 20, 15, 30, tzinfo=timezone(timedelta(hours=2)))
    )
    assert stamp == "Thu, 14 Sep 2023 18:15:30 +0000"
    assert from_unknown(stamp, now=NOW) == datetime(2023, 9, 14, 18, 15, 30, tzinfo=UTC)


def test_fuzzytime_unix_timestamp_is_utc() -> None:
    # recorded divergence: Prowlarr reads unix timestamps as local time; we
    # read them as UTC, like every other date in the engine.
    assert from_unknown("1697006400", now=NOW) == datetime.fromtimestamp(
        1697006400, tz=UTC
    )


def test_fuzzytime_out_of_range_timestamp_is_an_error() -> None:
    with pytest.raises(DateParseError):
        from_unknown("99999999999999999999", now=NOW)


def test_fuzzytime_ago_delegates_to_timeago() -> None:
    assert from_unknown("3 hours ago", now=NOW) == NOW - timedelta(hours=3)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Today", TODAY),
        ("Today 12:25", TODAY + timedelta(hours=12, minutes=25)),
        ("Today at 12:25", TODAY + timedelta(hours=12, minutes=25)),
        ("Today, 12:25 a.m.", TODAY + timedelta(minutes=25)),
        ("Yesterday", TODAY - timedelta(days=1)),
        ("Yesterday at 07:00", TODAY - timedelta(days=1, hours=-7)),
        ("Yesterday, 07:00", TODAY - timedelta(days=1) + timedelta(hours=7)),
        ("Tomorrow 01:00", TODAY + timedelta(days=1, hours=1)),
        ("Tomorrow", TODAY + timedelta(days=1)),
    ],
)
def test_fuzzytime_today_yesterday_tomorrow(value: str, expected: datetime) -> None:
    assert from_unknown(value, now=NOW) == expected


def test_fuzzytime_today_yesterday_tomorrow_across_a_month_boundary() -> None:
    # "now" on 2026-03-01: yesterday steps back into a 28-day February
    # (2026 is not a leap year) and tomorrow into March's day 2.
    now = datetime(2026, 3, 1, 15, 30, 45, tzinfo=UTC)
    assert from_unknown("Today", now=now) == datetime(2026, 3, 1, tzinfo=UTC)
    assert from_unknown("Yesterday", now=now) == datetime(2026, 2, 28, tzinfo=UTC)
    assert from_unknown("Tomorrow", now=now) == datetime(2026, 3, 2, tzinfo=UTC)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # walk backwards from Wednesday 2026-12-02 to the most recent match
        ("Saturday at 14:22", LAST_SATURDAY + timedelta(hours=14, minutes=22)),
        ("Sunday at 09:00", datetime(2026, 11, 29, 9, 0, tzinfo=UTC)),
        ("Wednesday at 09:00", TODAY + timedelta(hours=9)),  # today itself
    ],
)
def test_fuzzytime_weekday_at_time(value: str, expected: datetime) -> None:
    assert from_unknown(value, now=NOW) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # missing year, form 1: the current year is prefixed
        ("03-15", datetime(2026, 3, 15, tzinfo=UTC)),
        ("12-02", datetime(2026, 12, 2, tzinfo=UTC)),
        # missing year, form 2: the current year is inserted before the time
        ("1 Jan 10:30", datetime(2026, 1, 1, 10, 30, tzinfo=UTC)),
    ],
)
def test_fuzzytime_missing_year_repairs(value: str, expected: datetime) -> None:
    assert from_unknown(value, now=NOW) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Sep. 14th", datetime(2026, 9, 14, tzinfo=UTC)),
        ("September 14, 2023", datetime(2023, 9, 14, tzinfo=UTC)),
        ("Apr. 18th '11", datetime(2011, 4, 18, tzinfo=UTC)),
        ("14th Sep", datetime(2026, 9, 14, tzinfo=UTC)),
        ("7am Sep. 14th", datetime(2026, 9, 14, 7, 0, tzinfo=UTC)),
        ("12:25am", TODAY + timedelta(minutes=25)),  # 1337x's date_today shape
        ("12:25 am", TODAY + timedelta(minutes=25)),
        ("7am", TODAY + timedelta(hours=7)),
        ("2:22 pm", TODAY + timedelta(hours=14, minutes=22)),
        ("14:22", TODAY + timedelta(hours=14, minutes=22)),
        ("Mon 12:25", LAST_SATURDAY + timedelta(days=2, hours=12, minutes=25)),
    ],
)
def test_fuzzytime_fuzzy_shapes(value: str, expected: datetime) -> None:
    assert from_unknown(value, now=NOW) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("09/14/2023", datetime(2023, 9, 14, tzinfo=UTC)),
        ("12/25", datetime(2026, 12, 25, tzinfo=UTC)),  # no year: now's year
        ("12.02.2026", datetime(2026, 12, 2, tzinfo=UTC)),
        ("09/14/23", datetime(2023, 9, 14, tzinfo=UTC)),  # 2-digit year pivots
        ("2026-12-02", datetime(2026, 12, 2, tzinfo=UTC)),  # ISO, year first
    ],
)
def test_fuzzytime_numeric_dates_us_order(value: str, expected: datetime) -> None:
    assert from_unknown(value, now=NOW) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("25/12/2023", datetime(2023, 12, 25, tzinfo=UTC)),
        ("14/09/23", datetime(2023, 9, 14, tzinfo=UTC)),
    ],
)
def test_fuzzytime_numeric_dates_uk_order(value: str, expected: datetime) -> None:
    assert from_unknown(value, format="UK", now=NOW) == expected


def test_fuzzytime_uk_shape_is_an_error_under_us_order() -> None:
    with pytest.raises(DateParseError):
        from_unknown("25/12/2023", now=NOW)


@pytest.mark.parametrize(
    ("value", "language", "expected"),
    [
        ("14 Okt. 2023", "de", datetime(2023, 10, 14, tzinfo=UTC)),
        ("18. Okt. '11", "de", datetime(2011, 10, 18, tzinfo=UTC)),
        ("14 sept. 2023", "fr", datetime(2023, 9, 14, tzinfo=UTC)),
        ("18 abr. 2011", "es", datetime(2011, 4, 18, tzinfo=UTC)),
        ("14 октября 2023", "ru", datetime(2023, 10, 14, tzinfo=UTC)),
        ("14 mrt. 2023", "nl", datetime(2023, 3, 14, tzinfo=UTC)),
        ("14 set. 2023", "pt", datetime(2023, 9, 14, tzinfo=UTC)),
        ("14 gen 2023", "it", datetime(2023, 1, 14, tzinfo=UTC)),
    ],
)
def test_fuzzytime_month_names_follow_the_definition_language(
    value: str, language: str, expected: datetime
) -> None:
    assert from_unknown(value, language=language, now=NOW) == expected


def test_fuzzytime_weekday_follows_the_definition_language() -> None:
    assert from_unknown("Samstag at 14:22", language="de", now=NOW) == (
        LAST_SATURDAY + timedelta(hours=14, minutes=22)
    )


def test_fuzzytime_unknown_language_falls_back_to_english(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # the fallback warning fires once per language per process, so the
    # seen-set is reset to prove it really is logged for this call
    monkeypatch.setattr(dates_module, "_warned_languages", set())
    with caplog.at_level(logging.WARNING, logger="all_togetharr.indexers.cardigann.dates"):
        assert from_unknown("Sep. 14th 2023", language="zh-CN", now=NOW) == (
            datetime(2023, 9, 14, tzinfo=UTC)
        )
    assert any("zh-CN" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize(
    "value",
    [
        "hello world",
        "2 hours 1 day",  # no "ago", not a date
        "2026-12",  # an incomplete ISO date
        "",
        "   ",
    ],
)
def test_fuzzytime_unrecognised_shapes_raise(value: str) -> None:
    with pytest.raises(DateParseError):
        from_unknown(value, now=NOW)


# ---------------------------------------------------------------------------
# through apply_filters: registered, RFC 1123 out, "" on failure
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("timeago", "3 hours ago", "Wed, 02 Dec 2026 12:30:45 +0000"),
        ("timeago", "1 day ago", "Tue, 01 Dec 2026 15:30:45 +0000"),
        ("timeago", "2 weeks ago", "Wed, 18 Nov 2026 15:30:45 +0000"),
        ("timeago", "1 month ago", "Mon, 02 Nov 2026 15:30:45 +0000"),
        ("timeago", "1 year ago", "Tue, 02 Dec 2025 15:30:45 +0000"),
        ("timeago", "just now", "Wed, 02 Dec 2026 15:30:45 +0000"),
        ("reltime", "-5 minutes", "Wed, 02 Dec 2026 15:25:45 +0000"),
        ("reltime", "just now", "Wed, 02 Dec 2026 15:30:45 +0000"),
        ("reltime", "3 hours ago", "Wed, 02 Dec 2026 12:30:45 +0000"),
        ("fuzzytime", "12:25am", "Wed, 02 Dec 2026 00:25:00 +0000"),
        ("fuzzytime", "Today 12:25", "Wed, 02 Dec 2026 12:25:00 +0000"),
        ("fuzzytime", "Yesterday at 07:00", "Tue, 01 Dec 2026 07:00:00 +0000"),
        ("fuzzytime", "Tomorrow 01:00", "Thu, 03 Dec 2026 01:00:00 +0000"),
        ("fuzzytime", "Saturday at 14:22", "Sat, 28 Nov 2026 14:22:00 +0000"),
        ("fuzzytime", "1 Jan 10:30", "Thu, 01 Jan 2026 10:30:00 +0000"),
        ("fuzzytime", "12-02", "Wed, 02 Dec 2026 00:00:00 +0000"),
    ],
)
def test_relative_filters_through_the_pipeline(
    frozen_now: datetime, name: str, value: str, expected: str
) -> None:
    assert _apply(value, None, name=name) == expected


def test_timeago_yesterday_with_time_yields_empty_through_the_filter(
    frozen_now: datetime,
) -> None:
    # the ruling, end to end: timeago fails, fuzzytime succeeds
    assert _apply("Yesterday, 07:00", None, name="timeago") == ""
    assert _apply("Yesterday, 07:00", None, name="fuzzytime") == (
        "Tue, 01 Dec 2026 07:00:00 +0000"
    )


@pytest.mark.parametrize(
    ("name", "value", "logged"),
    [
        # reltime shares the timeago code path, so the debug record names
        # 'timeago' for both, exactly as the shared handler logs it
        ("timeago", "3 blargs ago", "filter 'timeago'"),
        ("reltime", "-5 whatevers", "filter 'timeago'"),
        ("fuzzytime", "complete gibberish", "filter 'fuzzytime'"),
    ],
)
def test_unparseable_values_yield_empty_and_log_at_debug(
    frozen_now: datetime,
    name: str,
    value: str,
    logged: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(
        logging.DEBUG, logger="all_togetharr.indexers.cardigann.filters"
    ):
        assert _apply(value, None, name=name) == ""
    assert any(logged in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize(
    ("value", "args", "expected"),
    [
        # our own RFC 1123 output round-trips, whatever the wall clock is
        ("Thu, 14 Sep 2023 18:15:30 +0000", None, "Thu, 14 Sep 2023 18:15:30 +0000"),
        ("1697006400", None, "Wed, 11 Oct 2023 06:40:00 +0000"),
        ("25/12/2023", "UK", "Mon, 25 Dec 2023 00:00:00 +0000"),
        ("Apr. 18th '11", None, "Mon, 18 Apr 2011 00:00:00 +0000"),
        # an unknown format argument falls back to US, Prowlarr's default
        ("09/14/2023", "US", "Thu, 14 Sep 2023 00:00:00 +0000"),
    ],
)
def test_fuzzytime_deterministic_shapes(
    value: str, args: object, expected: str
) -> None:
    assert _apply(value, args) == expected


def test_fuzzytime_language_is_the_only_language_seam() -> None:
    # language travels as apply_filters' keyword argument, never a variable
    assert _apply("14 Okt. 2023", None, language="de") == (
        "Sat, 14 Oct 2023 00:00:00 +0000"
    )
    assert _apply("14 Okt. 2023", None, language=None) == ""


def test_dateparse_still_works_alongside_the_new_filters(
    frozen_now: datetime,
) -> None:
    assert _apply("2023-09-14", "yyyy-MM-dd", name="dateparse") == (
        "Thu, 14 Sep 2023 00:00:00 +0000"
    )


def test_reltime_just_now_through_the_frozen_pipeline(frozen_now: datetime) -> None:
    # end to end through the frozen ``_resolve_now`` seam: the filter's
    # ``now=None`` becomes the parsers' clock, and the exact RFC 1123 string
    # comes back — no wall-clock window, so it cannot drift or flake.
    assert _apply("just now", None, name="reltime") == (
        "Wed, 02 Dec 2026 15:30:45 +0000"
    )
