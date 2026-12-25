"""Task 114a: Cardigann absolute-date layouts (``dateparse``/``timeparse``).

Expected behaviour is taken from Prowlarr's
``DateTimeUtil.ParseDateTimeGoLang`` (``Prowlarr's src``) and the real
``dateparse`` corpus shape: most layouts are already .NET formats (they contain
``y``/``h``/``d`` and take the .NET path), a few are Go reference layouts, and
the output is RFC 1123 in UTC (``+0000``, a deliberate divergence from
Prowlarr's ``z`` token which emits ``+0``).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from all_togetharr.indexers.cardigann import (
    DateParseError,
    FilterBlock,
    apply_filters,
    format_rfc1123,
    parse_with_layout,
)


def _apply(
    value: str,
    layout: Any,
    *,
    name: str = "dateparse",
    language: str | None = None,
) -> str:
    """Run one date filter through the real filter pipeline.

    ``language`` is ``apply_filters``' keyword argument, not a template
    variable: the old ``IndexerLanguage`` variables seam is deleted.
    """
    blocks = [FilterBlock(name=name, args=layout)]
    return apply_filters(value, blocks, language=language)


# ---------------------------------------------------------------------------
# the real dateparse corpus, every layout from the count table
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "layout", "expected"),
    [
        (
            "2026-12-02 08:30:00 +00:00",
            "yyyy-MM-dd HH:mm:ss zzz",
            datetime(2026, 12, 2, 8, 30, tzinfo=UTC),
        ),
        (
            # no separator between date and time; a tokeniser that assumes
            # separators fails here
            "2023-09-1420:15:30 +02:00",
            "yyyy-MM-ddHH:mm:ss zzz",
            datetime(
                2023, 9, 14, 20, 15, 30, tzinfo=timezone(timedelta(hours=2))
            ),
        ),
        (
            "09/14/2023 08:30:00 -05:00",
            "MM/dd/yyyy HH:mm:ss zzz",
            datetime(
                2023, 9, 14, 8, 30, tzinfo=timezone(timedelta(hours=-5))
            ),
        ),
        (
            "2023-09-14 20:15 +08:00",
            "yyyy-MM-dd HH:mm zzz",
            datetime(
                2023, 9, 14, 20, 15, tzinfo=timezone(timedelta(hours=8))
            ),
        ),
        (
            "Thu, 14 Sep 2023 08:30:00 +00:00",
            "ddd, dd MMM yyyy HH:mm:ss zzz",
            datetime(2023, 9, 14, 8, 30, tzinfo=UTC),
        ),
        (
            "14-09-2023 20:15",
            "dd-MM-yyyy HH:mm",
            datetime(2023, 9, 14, 20, 15, tzinfo=UTC),
        ),
        (
            "Sep 14 2023, 20:15",
            "MMM dd yyyy, HH:mm",
            datetime(2023, 9, 14, 20, 15, tzinfo=UTC),
        ),
        (
            "14.09.2023 20:15:30 +01:00",
            "dd.MM.yyyy HH:mm:ss zzz",
            datetime(
                2023, 9, 14, 20, 15, 30, tzinfo=timezone(timedelta(hours=1))
            ),
        ),
        (
            "2023-09-1420:15:30",
            "yyyy-MM-ddHH:mm:ss",
            datetime(2023, 9, 14, 20, 15, 30, tzinfo=UTC),
        ),
        ("14/09/2023", "dd/MM/yyyy", datetime(2023, 9, 14, tzinfo=UTC)),
        # the single timeparse layout in the corpus
        ("12:30 +00:00", "HH:mm zzz", datetime(1900, 1, 1, 12, 30, tzinfo=UTC)),
    ],
)
def test_corpus_layouts_parse(value: str, layout: str, expected: datetime) -> None:
    parsed = parse_with_layout(value, layout)
    assert parsed == expected
    # always aware; UTC when the layout carries no offset
    assert parsed.tzinfo is not None


def test_time_only_value_defaults_like_strptime() -> None:
    # A time-only layout (timeparse) leaves the date at the Python strptime
    # default 1900-01-01, deterministic and offset-free.
    parsed = parse_with_layout("12:30 +00:00", "HH:mm zzz")
    assert (parsed.year, parsed.month, parsed.day) == (1900, 1, 1)


# ---------------------------------------------------------------------------
# Go layouts through the chain
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "layout", "expected"),
    [
        (
            "2023-09-14 20:15:30",
            "2006-01-02 15:04:05",
            datetime(2023, 9, 14, 20, 15, 30, tzinfo=UTC),
        ),
        (
            "2023-09-14T20:15:30+02:00",
            "2006-01-02T15:04:05Z07:00",
            datetime(
                2023, 9, 14, 20, 15, 30, tzinfo=timezone(timedelta(hours=2))
            ),
        ),
        # Go's Z07:00 also matches a literal Z (UTC)
        (
            "2023-09-14T18:15:30Z",
            "2006-01-02T15:04:05Z07:00",
            datetime(2023, 9, 14, 18, 15, 30, tzinfo=UTC),
        ),
        (
            "2023-09-14T20:15:30-07:00",
            "2006-01-02T15:04:05-07:00",
            datetime(
                2023, 9, 14, 20, 15, 30, tzinfo=timezone(timedelta(hours=-7))
            ),
        ),
    ],
)
def test_go_layouts_through_the_chain(
    value: str, layout: str, expected: datetime
) -> None:
    assert parse_with_layout(value, layout) == expected


# ---------------------------------------------------------------------------
# .NET-path detection and 1337x's date_path shape
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "layout", "expected"),
    [
        # a layout containing 'h' takes the .NET path and succeeds; the
        # trailing 'a' is a literal in .NET custom formats
        ("Sep 14 08:30a", "MMM d hh:mma", datetime(1900, 9, 14, 8, 30, tzinfo=UTC)),
        (
            "Sep 14 08:30PM",
            "MMM d hh:mmtt",
            datetime(1900, 9, 14, 20, 30, tzinfo=UTC),
        ),
        # 1337x's date_path: trailing dot after MMM, two-digit year
        ("Sep. 14 23", "MMM. d yy", datetime(2023, 9, 14, tzinfo=UTC)),
    ],
)
def test_dotnet_path_and_1337x_shape(
    value: str, layout: str, expected: datetime
) -> None:
    assert parse_with_layout(value, layout) == expected


# ---------------------------------------------------------------------------
# month and weekday names per definition language
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "layout", "language", "expected"),
    [
        (
            "sept. 14 2023 20:15",
            "MMM. d yyyy HH:mm",
            "fr-FR",
            datetime(2023, 9, 14, 20, 15, tzinfo=UTC),
        ),
        (
            "14 sept. 2023",
            "dd MMMM yyyy",
            "fr-FR",
            datetime(2023, 9, 14, tzinfo=UTC),
        ),
        (
            "Okt. 14 2023 20:15",
            "MMM. d yyyy HH:mm",
            "de-DE",
            datetime(2023, 10, 14, 20, 15, tzinfo=UTC),
        ),
        (
            "Mi, 14 Okt. 2023 20:15 +02:00",
            "ddd, dd MMM. yyyy HH:mm zzz",
            "de-DE",
            datetime(
                2023, 10, 14, 20, 15, tzinfo=timezone(timedelta(hours=2))
            ),
        ),
        (
            "14 окт. 2023",
            "dd MMM yyyy",
            "ru-RU",
            datetime(2023, 10, 14, tzinfo=UTC),
        ),
        # Russian sites often write the genitive form
        (
            "14 октября 2023",
            "dd MMMM yyyy",
            "ru-RU",
            datetime(2023, 10, 14, tzinfo=UTC),
        ),
    ],
)
def test_month_names_resolve_for_definition_language(
    value: str, layout: str, language: str, expected: datetime
) -> None:
    assert parse_with_layout(value, layout, language=language) == expected


def test_unknown_language_falls_back_to_english_and_logs_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="all_togetharr.indexers.cardigann.dates")
    # 'Sep' is an English month name; zh-CN has no tables and falls back.
    parsed = parse_with_layout("Sep 14 2023", "MMM dd yyyy", language="zh-CN")
    assert parsed == datetime(2023, 9, 14, tzinfo=UTC)
    assert len(caplog.records) == 1
    assert "zh-CN" in caplog.records[0].getMessage()
    # a second parse with the same language does not log again
    parse_with_layout("Sep 15 2023", "MMM dd yyyy", language="zh-CN")
    assert len(caplog.records) == 1


# ---------------------------------------------------------------------------
# offsets, fractional seconds, quoted literals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "layout", "expected"),
    [
        ("12:30 +00:00", "HH:mm zzz", datetime(1900, 1, 1, 12, 30, tzinfo=UTC)),
        ("12:30 +0000", "HH:mm zzz", datetime(1900, 1, 1, 12, 30, tzinfo=UTC)),
        ("12:30 +00", "HH:mm zz", datetime(1900, 1, 1, 12, 30, tzinfo=UTC)),
        ("12:30 +0", "HH:mm z", datetime(1900, 1, 1, 12, 30, tzinfo=UTC)),
        (
            "12:30 +05:30",
            "HH:mm zzz",
            datetime(
                1900, 1, 1, 12, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))
            ),
        ),
        (
            "2023-09-14T20:15:30Z",
            "yyyy-MM-ddTHH:mm:sszzz",
            datetime(2023, 9, 14, 20, 15, 30, tzinfo=UTC),
        ),
    ],
)
def test_offset_forms(value: str, layout: str, expected: datetime) -> None:
    assert parse_with_layout(value, layout) == expected


@pytest.mark.parametrize(
    ("value", "layout", "expected_microsecond"),
    [
        ("2023-09-14 20:15:30.123", "2006-01-02 15:04:05.000", 123000),
        ("2023-09-14 20:15:30.5", "2006-01-02 15:04:05.999", 500000),
    ],
)
def test_fractional_seconds(
    value: str, layout: str, expected_microsecond: int
) -> None:
    parsed = parse_with_layout(value, layout)
    assert parsed.microsecond == expected_microsecond


@pytest.mark.parametrize(
    ("value", "layout", "expected"),
    [
        # a quoted literal in a .NET layout ('Z'zzz, Prowlarr's Z07:00 result)
        (
            "2023-09-14T20:15:30+02:00",
            "yyyy-MM-ddTHH:mm:ss'Z'zzz",
            datetime(
                2023, 9, 14, 20, 15, 30, tzinfo=timezone(timedelta(hours=2))
            ),
        ),
        (
            "2023-09-14T18:15:30Z",
            "yyyy-MM-ddTHH:mm:ss'Z'zzz",
            datetime(2023, 9, 14, 18, 15, 30, tzinfo=UTC),
        ),
        # a literal-only quoted format
        (
            "2023-09-14T20:15:30",
            "yyyy-MM-dd'T'HH:mm:ss",
            datetime(2023, 9, 14, 20, 15, 30, tzinfo=UTC),
        ),
    ],
)
def test_quoted_literals(value: str, layout: str, expected: datetime) -> None:
    assert parse_with_layout(value, layout) == expected


# ---------------------------------------------------------------------------
# failures are empty values, never exceptions through the filter
# ---------------------------------------------------------------------------


def test_dateparse_error_is_a_value_error() -> None:
    assert issubclass(DateParseError, ValueError)


def test_unparseable_value_through_the_filter_is_empty(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="all_togetharr.indexers.cardigann.filters")
    assert _apply("not a date at all", "yyyy-MM-dd") == ""
    assert any("dateparse" in record.getMessage() for record in caplog.records)
    # an empty layout argument is unusable, not fatal either
    assert _apply("2023-09-14", "") == ""
    assert _apply("2023-09-14", None) == ""


def test_unparseable_value_raises_from_the_parser() -> None:
    with pytest.raises(DateParseError):
        parse_with_layout("not a date at all", "yyyy-MM-dd")
    with pytest.raises(DateParseError):
        parse_with_layout("2023-09-14", "")
    with pytest.raises(DateParseError):
        parse_with_layout("", "yyyy-MM-dd")


def test_invalid_components_raise_date_parse_error() -> None:
    # a month without tables for the language, and impossible field values
    with pytest.raises(DateParseError):
        parse_with_layout("Foo 14 2023", "MMM dd yyyy", language="fr-FR")
    with pytest.raises(DateParseError):
        parse_with_layout("2023-13-01", "yyyy-MM-dd")


# ---------------------------------------------------------------------------
# the RFC 1123 output format
# ---------------------------------------------------------------------------


def test_format_rfc1123_utc_value() -> None:
    assert (
        format_rfc1123(datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC))
        == "Wed, 02 Dec 2026 12:00:00 +0000"
    )


def test_format_rfc1123_converts_to_utc() -> None:
    source = datetime(2023, 9, 14, 12, 0, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert format_rfc1123(source) == "Thu, 14 Sep 2023 06:30:00 +0000"


def test_dateparse_filter_output_format() -> None:
    # the exact string dateparse produces for the corpus's most common layout
    assert _apply("2026-12-02 08:30:00 +00:00", "yyyy-MM-dd HH:mm:ss zzz") == (
        "Wed, 02 Dec 2026 08:30:00 +0000"
    )


def test_out_of_range_offsets_yield_empty_not_an_exception() -> None:
    # timezone() refuses offsets of 24h or more; through the filter those
    # values are unusable dates (empty string), never a stray ValueError
    # that escapes both DateParseError handlers and fails the indexer.
    assert _apply("12:30 +99", "HH:mm zz") == ""
    assert _apply("12:30 -2400", "HH:mm zzz") == ""
    assert _apply("2023-09-14 20:15:30 +25:00", "yyyy-MM-dd HH:mm:ss zzz") == ""


def test_out_of_range_offset_raises_date_parse_error_naming_the_offset() -> None:
    with pytest.raises(DateParseError, match=r"\+99"):
        parse_with_layout("12:30 +99", "HH:mm zz")
    with pytest.raises(DateParseError, match=r"-2400"):
        parse_with_layout("12:30 -2400", "HH:mm zzz")
    with pytest.raises(DateParseError, match=r"\+25:00"):
        parse_with_layout(
            "2023-09-14 20:15:30 +25:00", "yyyy-MM-dd HH:mm:ss zzz"
        )


def test_dateparse_filter_uses_the_language_keyword() -> None:
    # de-DE month tables reach parse_with_layout through apply_filters'
    # language= keyword argument: 'Okt.' is October in German.
    assert _apply("Okt. 14 2023", "MMM. d yyyy", language="de-DE") == (
        "Sat, 14 Oct 2023 00:00:00 +0000"
    )


def test_no_language_means_english() -> None:
    # 'Okt.' is not an English month name, so without language= the parse
    # fails and the filter yields "" rather than raising.
    assert _apply("Okt. 14 2023", "MMM. d yyyy") == ""
    assert _apply("Sep 14 2023", "MMM d yyyy", language=None) == (
        "Thu, 14 Sep 2023 00:00:00 +0000"
    )


def test_indexer_language_variable_no_longer_reaches_the_parser() -> None:
    # The old seam is deleted with no fallback: a stale IndexerLanguage
    # entry in the variables is inert, and language= is the only way in.
    blocks = [FilterBlock(name="dateparse", args="MMM. d yyyy")]
    assert apply_filters("Okt. 14 2023", blocks, {"IndexerLanguage": "de-DE"}) == ""


def test_args_may_be_a_list_with_one_layout() -> None:
    assert _apply("2023-09-14", ["yyyy-MM-dd"]) == "Thu, 14 Sep 2023 00:00:00 +0000"


def test_timeparse_is_the_same_filter_with_a_time_layout() -> None:
    assert _apply("12:30 +00:00", "HH:mm zzz", name="timeparse") == (
        "Mon, 01 Jan 1900 12:30:00 +0000"
    )
