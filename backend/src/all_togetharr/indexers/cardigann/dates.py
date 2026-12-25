"""Cardigann date handling: Go/.NET layout parsing and RFC 1123 output.

Prowlarr's ``DateTimeUtil.ParseDateTimeGoLang`` works in two steps:

1. If the layout contains a literal ``y``, ``h`` or ``d`` (case-insensitive)
   it is first tried as a .NET custom date/time format; only when that fails
   (or the layout has none of those letters) is the Go path taken.
2. The Go path is a chained, order-dependent string replacement from Go
   reference-layout tokens to .NET tokens, followed by a .NET parse.  The
   chain order is load-bearing (``2006`` before ``06``, ``01`` before ``1``,
   ``02`` before ``2``) and is reproduced verbatim in ``_GO_TO_DOTNET``.

The .NET tokens produced by both paths are translated to their ``strptime``
equivalents (documented below).  Matching itself is done with an equivalent
internal regex instead of ``datetime.strptime`` for two portability reasons:

* ``strptime``'s ``%a``/``%A``/``%b``/``%B`` are bound to the host locale,
  while Cardigann definitions carry their own ``language`` and the server must
  not depend on installed locales;
* ``strptime``'s ``%z`` does not accept the short offsets ``+00``/``+0`` that
  .NET's ``zz``/``z`` tokens (and therefore the Go ``Z07``/``-07`` tokens)
  produce.

.NET token -> strptime equivalent (what the internal regex implements):

    yyyy %Y          yy %y (Python semantics: 00-68 -> 2000s, 69-99 -> 1900s)
    MMMM %B          MMM %b          (language tables, see _LANGUAGE_DATA)
    MM   %m          M   %m         (strptime accepts unpadded numbers)
    dddd %A          ddd %a          (language tables)
    dd   %d          d   %d
    HH   %H          H   %H          hh %I          h   %I
    mm   %M          m   %M          ss %S          s   %S
    tt   %p
    ffff/fff/ff/f/FFFF/FFF/FF/F %f   (fractional seconds, truncated)
    zzz  %z  (accepts +00:00, +0000, +00:00:00 and a literal Z)
    zz   %z  (additionally accepts +00)
    z    %z  (additionally accepts +0)
    (an offset of 24 hours or more is unusable, like any other bad value,
    and raises DateParseError instead of a bare ValueError)
    '...' quoted literal text

Single-character tokens (``M``, ``d``, ``h``, ``m``, ``s``, ``f``, ``F``,
``z``) are never matched inside longer tokens: the layout is tokenised
longest-first rather than blindly ``str.replace``-ed.

``format_rfc1123`` is a deliberate divergence from Prowlarr: Prowlarr's
``Rfc1123ZPattern`` is ``ddd, dd MMM yyyy HH':'mm':'ss z`` and therefore
emits ``+0`` instead of ``+0000``.  Real RFC 1123 wants the four-digit
offset, and Task 116 stores these values, so we emit
``Wed, 02 Dec 2026 12:00:00 +0000`` style output on an aware UTC datetime.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta, timezone
from functools import lru_cache

__all__ = [
    "DateParseError",
    "format_rfc1123",
    "from_time_ago",
    "from_unknown",
    "parse_with_layout",
]

logger = logging.getLogger(__name__)


class DateParseError(ValueError):
    """An unusable layout or a value that does not match the layout."""


# --------------------------------------------------------------------------
# Month and weekday name tables (decision D3: en, de, fr, es, it, pt, nl, ru).
# Plain literal tables on purpose: the ``locale`` module is not used because
# the server may not have those locales installed and tests must not depend
# on the host locale.  Abbreviations are stored without their trailing dot;
# the matcher accepts an optional dot after every name, which covers the
# dotted canonical forms (French "sept.", German "Okt.", Russian "янв.").
# --------------------------------------------------------------------------

_LANGUAGE_DATA: dict[str, dict[str, list[str]]] = {
    "en": {
        "months": [
            "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December",
        ],
        "months_abbr": [
            "Jan", "Feb", "Mar", "Apr", "May", "Jun",
            "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
        ],
        "weekdays": [
            "Monday", "Tuesday", "Wednesday", "Thursday",
            "Friday", "Saturday", "Sunday",
        ],
        "weekdays_abbr": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    },
    "de": {
        "months": [
            "Januar", "Februar", "März", "April", "Mai", "Juni",
            "Juli", "August", "September", "Oktober", "November", "Dezember",
        ],
        "months_abbr": [
            "Jan", "Feb", "Mär", "Apr", "Mai", "Jun",
            "Jul", "Aug", "Sep", "Okt", "Nov", "Dez",
        ],
        "weekdays": [
            "Montag", "Dienstag", "Mittwoch", "Donnerstag",
            "Freitag", "Samstag", "Sonntag",
        ],
        "weekdays_abbr": ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"],
    },
    "fr": {
        "months": [
            "janvier", "février", "mars", "avril", "mai", "juin",
            "juillet", "août", "septembre", "octobre", "novembre", "décembre",
        ],
        "months_abbr": [
            "janv", "févr", "mars", "avr", "mai", "juin",
            "juil", "août", "sept", "oct", "nov", "déc",
        ],
        "weekdays": [
            "lundi", "mardi", "mercredi", "jeudi",
            "vendredi", "samedi", "dimanche",
        ],
        "weekdays_abbr": ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"],
    },
    "es": {
        "months": [
            "enero", "febrero", "marzo", "abril", "mayo", "junio",
            "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
        ],
        "months_abbr": [
            "ene", "feb", "mar", "abr", "may", "jun",
            "jul", "ago", "sept", "oct", "nov", "dic",
        ],
        "weekdays": [
            "lunes", "martes", "miércoles", "jueves",
            "viernes", "sábado", "domingo",
        ],
        "weekdays_abbr": ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"],
    },
    "it": {
        "months": [
            "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
            "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre",
        ],
        "months_abbr": [
            "gen", "feb", "mar", "apr", "mag", "giu",
            "lug", "ago", "set", "ott", "nov", "dic",
        ],
        "weekdays": [
            "lunedì", "martedì", "mercoledì", "giovedì",
            "venerdì", "sabato", "domenica",
        ],
        "weekdays_abbr": ["lun", "mar", "mer", "gio", "ven", "sab", "dom"],
    },
    "pt": {
        "months": [
            "janeiro", "fevereiro", "março", "abril", "maio", "junho",
            "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
        ],
        "months_abbr": [
            "jan", "fev", "mar", "abr", "mai", "jun",
            "jul", "ago", "set", "out", "nov", "dez",
        ],
        "weekdays": [
            "segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
            "sexta-feira", "sábado", "domingo",
        ],
        "weekdays_abbr": ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"],
    },
    "nl": {
        "months": [
            "januari", "februari", "maart", "april", "mei", "juni",
            "juli", "augustus", "september", "oktober", "november", "december",
        ],
        "months_abbr": [
            "jan", "feb", "mrt", "apr", "mei", "jun",
            "jul", "aug", "sep", "okt", "nov", "dec",
        ],
        "weekdays": [
            "maandag", "dinsdag", "woensdag", "donderdag",
            "vrijdag", "zaterdag", "zondag",
        ],
        "weekdays_abbr": ["ma", "di", "wo", "do", "vr", "za", "zo"],
    },
    "ru": {
        "months": [
            "январь", "февраль", "март", "апрель", "май", "июнь",
            "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
        ],
        "months_abbr": [
            "янв", "фев", "мар", "апр", "май", "июн",
            "июл", "авг", "сен", "окт", "ноя", "дек",
        ],
        "weekdays": [
            "понедельник", "вторник", "среда", "четверг",
            "пятница", "суббота", "воскресенье",
        ],
        "weekdays_abbr": ["пн", "вт", "ср", "чт", "пт", "сб", "вс"],
    },
}

# Extra month-name aliases that do not fit the one-per-month lists:
# Russian sites write dates in the genitive ("14 октября"), and German and
# Spanish abbreviations have a second common spelling for some months.
_MONTH_ALIASES: dict[str, dict[str, int]] = {
    "de": {"mrz": 3, "sept": 9},
    "es": {"set": 9},
    "ru": {
        "января": 1,
        "февраля": 2,
        "марта": 3,
        "апреля": 4,
        "мая": 5,
        "июня": 6,
        "июля": 7,
        "августа": 8,
        "сентября": 9,
        "октября": 10,
        "ноября": 11,
        "декабря": 12,
    },
}

for _key, _data in _LANGUAGE_DATA.items():
    _index = {name.lower(): i + 1 for i, name in enumerate(_data["months"])}
    _index.update(
        {name.lower(): i + 1 for i, name in enumerate(_data["months_abbr"])}
    )
    _index.update(_MONTH_ALIASES.get(_key, {}))
    _data["month_index"] = _index  # type: ignore[assignment]
    _windex = {name.lower(): i for i, name in enumerate(_data["weekdays"])}
    _windex.update(
        {name.lower(): i for i, name in enumerate(_data["weekdays_abbr"])}
    )
    _data["weekday_index"] = _windex  # type: ignore[assignment]

_warned_languages: set[str] = set()


def _resolve_language(language: str | None) -> str:
    """Map a definition language (``fr-FR``, ``de``, ...) to a table key.

    English is always available; an unknown language falls back to English
    and logs once per language.
    """
    if not language or not isinstance(language, str):
        return "en"
    key = re.split(r"[-_]", language.strip())[0].lower()
    if key in _LANGUAGE_DATA:
        return key
    if key not in _warned_languages:
        _warned_languages.add(key)
        logger.warning(
            "No month-name tables for language %r; falling back to English.",
            language,
        )
    return "en"


# --------------------------------------------------------------------------
# Go layout -> .NET layout chain, in Prowlarr's exact order.
# --------------------------------------------------------------------------

_GO_TO_DOTNET: tuple[tuple[str, str], ...] = (
    ("2006", "yyyy"),
    ("06", "yy"),
    ("January", "MMMM"),
    ("Jan", "MMM"),
    ("01", "MM"),
    ("Monday", "dddd"),
    ("Mon", "ddd"),
    ("02", "dd"),
    ("2", "d"),
    ("05", "ss"),
    ("15", "HH"),
    ("03", "hh"),
    ("3", "h"),
    ("04", "mm"),
    ("4", "m"),
    ("5", "s"),
    ("1", "M"),
    (".0000", "ffff"),
    (".000", "fff"),
    (".00", "ff"),
    (".0", "f"),
    (".9999", "FFFF"),
    (".999", "FFF"),
    (".99", "FF"),
    (".9", "F"),
    ("PM", "tt"),
    ("pm", "tt"),  # Prowlarr: "not sure if this works"
    # Prowlarr repeats the two Z07 replacements verbatim; the repeats are
    # no-ops (the tokens are already consumed) and are kept for fidelity.
    ("Z07:00", "'Z'zzz"),
    ("Z07", "'Z'zz"),
    ("Z07:00", "'Z'zzz"),
    ("Z07", "'Z'zz"),
    ("-07:00", "zzz"),
    ("-07", "zz"),
)


def _apply_go_chain(layout: str) -> str:
    for go_token, dotnet_token in _GO_TO_DOTNET:
        layout = layout.replace(go_token, dotnet_token)
    return layout


_HAS_DOTNET_LETTERS = re.compile(r"[yhd]", re.IGNORECASE)


# --------------------------------------------------------------------------
# .NET layout tokeniser and regex compiler.
# --------------------------------------------------------------------------

_TOKEN_KINDS: dict[str, str] = {
    "yyyy": "year",
    "yy": "year2",
    "MMMM": "month_name",
    "MMM": "month_name",
    "MM": "month",
    "M": "month",
    "dddd": "weekday_name",
    "ddd": "weekday_name",
    "dd": "day",
    "d": "day",
    "HH": "hour24",
    "H": "hour24",
    "hh": "hour12",
    "h": "hour12",
    "mm": "minute",
    "m": "minute",
    "ss": "second",
    "s": "second",
    "tt": "ampm",
    "ffff": "frac",
    "fff": "frac",
    "ff": "frac",
    "f": "frac",
    "FFFF": "frac",
    "FFF": "frac",
    "FF": "frac",
    "F": "frac",
    "zzz": "offset",
    "zz": "offset",
    "z": "offset",
}

# Fixed sub-patterns for the simple numeric and AM/PM tokens.
_KIND_PATTERNS: dict[str, str] = {
    "year": r"\d{4}",
    "year2": r"\d{2}",
    "month": r"\d{1,2}",
    "day": r"\d{1,2}",
    "hour24": r"\d{1,2}",
    "hour12": r"\d{1,2}",
    "minute": r"\d{1,2}",
    "second": r"\d{1,2}",
    "ampm": r"(?i:[ap]\.?m\.?)",
}

# Offsets: a literal Z (UTC), +HH:MM, +HHMM, +HH:MM:SS, +HHMMSS, +HH or +H.
_OFFSET_SUB = (
    r"(?i:z|[+-]\d{2}:?\d{2}(?::\d{2}(?:\.\d{1,6})?)?|[+-]\d{1,2})"
)


def _tokenise(fmt: str) -> list[tuple[str, str]]:
    """Split a .NET format string into ("lit", text) / ("tok", token) parts.

    Longer tokens win over shorter ones, so ``M`` is never matched inside
    ``MMMM``.  Single quotes quote a literal; ``''`` inside quotes is an
    escaped quote.
    """
    tokens: list[tuple[str, str]] = []
    literals: list[str] = []
    i, n = 0, len(fmt)

    def _flush() -> None:
        if literals:
            tokens.append(("lit", "".join(literals)))
            literals.clear()

    while i < n:
        if fmt[i] == "'":
            _flush()
            i += 1
            buf: list[str] = []
            while i < n:
                if fmt[i] == "'":
                    if i + 1 < n and fmt[i + 1] == "'":
                        buf.append("'")
                        i += 2
                    else:
                        i += 1
                        break
                else:
                    buf.append(fmt[i])
                    i += 1
            tokens.append(("lit", "".join(buf)))
            continue
        token = None
        for width in (4, 3, 2, 1):
            candidate = fmt[i : i + width]
            if candidate in _TOKEN_KINDS:
                token = candidate
                break
        if token is not None:
            _flush()
            tokens.append(("tok", token))
            i += len(token)
        else:
            literals.append(fmt[i])
            i += 1
    _flush()
    return tokens


def _name_alternation(names: list[str]) -> str:
    """A case-insensitive alternation for the given month/weekday names.

    Longest names first so ``September`` wins over ``Sept``; every name may
    carry a trailing dot (French ``sept.``, German ``Okt.``, ...).
    """
    ordered = sorted(dict.fromkeys(names), key=len, reverse=True)
    alts = [re.escape(name) + r"\.?" for name in ordered]
    return "(?i:" + "|".join(alts) + ")"


@lru_cache(maxsize=512)
def _compiled(layout: str, lang_key: str) -> tuple[re.Pattern[str], tuple]:
    """Compile a .NET layout into (regex, fields) for the given language."""
    lang = _LANGUAGE_DATA[lang_key]
    parts: list[str] = []
    fields: list[tuple[str, str, str]] = []
    tokens = _tokenise(layout)
    n_groups = 0
    i = 0
    while i < len(tokens):
        part, text = tokens[i]
        if part == "lit":
            nxt = tokens[i + 1] if i + 1 < len(tokens) else None
            if (
                nxt is not None
                and nxt[0] == "tok"
                and _TOKEN_KINDS[nxt[1]] == "offset"
                and text == "Z"
            ):
                # Go's ``Z07:00`` -> ``'Z'zzz``: the value is either a
                # literal Z (UTC) or an explicit offset.  Both alternatives
                # live in one optional group so either shape parses.
                name = f"f{n_groups}"
                n_groups += 1
                parts.append(f"(?P<{name}>{_OFFSET_SUB})?")
                fields.append((name, "offset", "zzz"))
                i += 2
                continue
            if (
                nxt is not None
                and nxt[0] == "tok"
                and _TOKEN_KINDS[nxt[1]] == "frac"
                and text.endswith(".")
            ):
                # A literal dot directly before fractional seconds belongs
                # to the fraction itself (.NET ".fff" and the Go chain both
                # keep it attached to the fraction).
                text = text[:-1]
            if text:
                parts.append(re.escape(text))
            i += 1
            continue
        kind = _TOKEN_KINDS[text]
        name = f"f{n_groups}"
        n_groups += 1
        if kind == "frac":
            parts.append(f"(?P<{name}>\\.?\\d{{1,6}})?")
        elif kind == "offset":
            parts.append(f"(?P<{name}>{_OFFSET_SUB})")
        elif kind == "month_name":
            names = lang["months"] + lang["months_abbr"]
            names += sorted(_MONTH_ALIASES.get(lang_key, {}))
            parts.append(f"(?P<{name}>{_name_alternation(names)})")
        elif kind == "weekday_name":
            names = lang["weekdays"] + lang["weekdays_abbr"]
            parts.append(f"(?P<{name}>{_name_alternation(names)})")
        else:
            parts.append(f"(?P<{name}>{_KIND_PATTERNS[kind]})")
        fields.append((name, kind, text))
        i += 1
    pattern = re.compile("".join(parts))
    return pattern, tuple(fields)


def _parse_offset(text: str) -> timezone:
    """Turn a matched offset (Z, +05, +0530, -05:30, +05:30:15...) into a tz."""
    stripped = text.strip()
    if stripped.lower() == "z":
        return UTC
    sign = -1 if stripped[0] == "-" else 1
    digits = stripped[1:].replace(":", "")
    if len(digits) <= 2:
        digits = digits.rjust(2, "0")
        minutes = "00"
    else:
        minutes = digits[2:4]
    delta = timedelta(hours=int(digits[:2]), minutes=int(minutes))
    try:
        return timezone(sign * delta)
    except ValueError as exc:
        # timezone() refuses offsets of 24h or more; that is an unusable
        # value, not a crash: surface it as DateParseError like every
        # other parse failure so the filter can yield "".
        raise DateParseError(
            f"out-of-range timezone offset {stripped!r}"
        ) from exc


def _to_datetime(
    match: re.Match[str],
    fields: tuple[tuple[str, str, str], ...],
    lang: dict[str, list[str]],
) -> datetime:
    year, month, day = 1900, 1, 1
    hour: int | None = None
    hour_kind: str | None = None
    minute = second = 0
    micro = 0
    is_pm: bool | None = None
    tz: timezone | None = None

    for name, kind, _token in fields:
        text = match.group(name)
        if text is None:  # optional group that did not participate
            continue
        if kind == "year":
            year = int(text)
        elif kind == "year2":
            two = int(text)
            # Python %y semantics: 00-68 -> 2000s, 69-99 -> 1900s.
            year = 2000 + two if two <= 68 else 1900 + two
        elif kind == "month":
            month = int(text)
        elif kind == "month_name":
            key = text.lower().rstrip(".")
            try:
                month = lang["month_index"][key]  # type: ignore[index]
            except KeyError as exc:
                raise DateParseError(f"unknown month name: {text!r}") from exc
        elif kind == "day":
            day = int(text)
        elif kind == "hour24":
            if hour_kind is None:
                hour, hour_kind = int(text), "hour24"
        elif kind == "hour12":
            if hour_kind is None:
                hour, hour_kind = int(text), "hour12"
        elif kind == "minute":
            minute = int(text)
        elif kind == "second":
            second = int(text)
        elif kind == "ampm":
            is_pm = text.lower().startswith("p")
        elif kind == "frac":
            digits = text.lstrip(".")
            micro = int(digits.ljust(6, "0")[:6])
        elif kind == "offset":
            tz = _parse_offset(text)
        # weekday_name matches but is not used to build the datetime.

    if hour is None:
        hour = 0
    elif hour_kind == "hour12" and is_pm is not None:
        hour = hour % 12 + (12 if is_pm else 0)

    if tz is None:
        tz = UTC
    try:
        return datetime(year, month, day, hour, minute, second, micro, tz)
    except ValueError as exc:
        raise DateParseError(f"invalid date components: {exc}") from exc


def _parse_with_tokens(value: str, layout: str, lang_key: str) -> datetime:
    pattern, fields = _compiled(layout, lang_key)
    match = pattern.fullmatch(value)
    if match is None:
        raise DateParseError(f"value {value!r} does not match layout {layout!r}")
    return _to_datetime(match, fields, _LANGUAGE_DATA[lang_key])


def parse_with_layout(
    value: str, layout: str, *, language: str | None = None
) -> datetime:
    """Parse ``value`` with a Cardigann ``dateparse``/``timeparse`` layout.

    Mirrors Prowlarr's ``ParseDateTimeGoLang``: a layout containing ``y``,
    ``h`` or ``d`` (case-insensitive) is tried as a .NET custom format first,
    otherwise (or on failure) the Go reference-layout chain runs and the
    result is parsed as .NET.  Month and weekday names resolve for the
    definition's ``language`` (English fallback).  The returned datetime is
    aware: UTC when the layout carries no offset, otherwise the parsed
    offset.
    """
    if not isinstance(layout, str) or not layout.strip():
        raise DateParseError(f"unusable date layout: {layout!r}")
    if not isinstance(value, str) or not value.strip():
        raise DateParseError(f"unparseable date value: {value!r}")

    lang_key = _resolve_language(language)
    text = value.strip()

    if _HAS_DOTNET_LETTERS.search(layout):
        try:
            return _parse_with_tokens(text, layout, lang_key)
        except DateParseError:
            pass  # fall through to the Go path, as Prowlarr does

    return _parse_with_tokens(text, _apply_go_chain(layout), lang_key)


def format_rfc1123(dt: datetime) -> str:
    """Format an aware datetime as RFC 1123, always in UTC.

    Equivalent to ``strftime("%a, %d %b %Y %H:%M:%S %z")`` in the C locale,
    but built from the English name tables so the output never depends on
    the host locale.  Prowlarr's ``z`` token would emit ``+0``; RFC 1123
    wants ``+0000``, which is what we produce (recorded divergence).
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    dt = dt.astimezone(UTC)
    english = _LANGUAGE_DATA["en"]
    weekday = english["weekdays_abbr"][dt.weekday()]
    month = english["months_abbr"][dt.month - 1]
    return (
        f"{weekday}, {dt.day:02d} {month} {dt.year:04d} "
        f"{dt.hour:02d}:{dt.minute:02d}:{dt.second:02d} +0000"
    )


# --------------------------------------------------------------------------
# Relative phrases: Prowlarr's FromTimeAgo and FromUnknown (Task 114b).
#
# ``timeago`` and ``reltime`` share ``FromTimeAgo``; ``fuzzytime`` is
# ``FromUnknown``, which in order tries exact RFC 1123, an all-digit unix
# timestamp (interpreted as UTC here, where Prowlarr uses local time), the
# word ``now``, ``\\bago`` (delegating to the timeago path), today/yesterday/
# tomorrow with a remaining time of day, ``[weekday] at [time]`` walking
# backwards to the most recent match, two missing-year repairs, and finally
# a pragmatic subset of the ``DateTimeRoutines`` fuzzy parse (see
# ``_from_fuzzy_time`` for what that subset is).
#
# "Now" is injectable through the ``now`` keyword argument on both parsers
# (``None`` means the current wall-clock time in UTC), so tests never depend
# on the clock; the filters always thread ``now=None``.  Every failure raises
# :class:`DateParseError`, which the filter turns into ``""`` with a debug
# log (Prowlarr's behaviour) — nothing here ever drops a row.
# --------------------------------------------------------------------------


def _resolve_now(now: datetime | None) -> datetime:
    """The reference "now": injectable for tests, wall clock by default.

    A naive ``now`` is treated as UTC rather than local time, so results
    never depend on the host timezone.
    """
    if now is not None:
        return now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    return datetime.now(UTC)


def _utc_today(now: datetime) -> datetime:
    """Midnight of ``now``'s day, the base for today/yesterday/weekday forms."""
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


_TIME_AGO_RE = re.compile(r"\s*?([\d\.]+)\s*?([^\d\s\.]+)\s*?")


def _unit_delta(amount: float, unit: str) -> timedelta:
    """One timeago match's contribution, in Prowlarr's branch order.

    The unit tests are substring-based and order-sensitive: ``min`` before
    the exact ``m``, and ``month``/``mo`` after ``m`` — so ``1 mo`` is 30
    days while ``1 m`` is one minute.  A unit matching no branch raises
    :class:`DateParseError` (Prowlarr's ``InvalidDateException``).
    """
    if "sec" in unit or unit == "s":
        return timedelta(seconds=amount)
    if "min" in unit or unit == "m":
        return timedelta(minutes=amount)
    if "hour" in unit or "hr" in unit or unit == "h":
        return timedelta(hours=amount)
    if "day" in unit or unit == "d":
        return timedelta(days=amount)
    if "week" in unit or "wk" in unit or unit == "w":
        return timedelta(days=amount * 7)
    if "month" in unit or unit == "mo":
        return timedelta(days=amount * 30)
    if "year" in unit or unit == "y":
        return timedelta(days=amount * 365)
    raise DateParseError(f"TimeAgo parsing failed, unknown unit: {unit!r}")


def from_time_ago(value: str, *, now: datetime | None = None) -> datetime:
    """Parse a relative phrase like ``3 hours ago`` (``FromTimeAgo``).

    Mirrors Prowlarr's ``FromTimeAgo``: lowercase; any string containing
    ``now`` is "now"; then ``,`` ``ago`` and ``and`` are stripped everywhere
    and every ``number unit`` pair is subtracted (``Yesterday, 07:00``
    fails here: after the comma strip the digit run ``07`` is followed by
    the unit token ``:``, which matches no branch).  Weeks are 7 days,
    months 30, years 365; a string with no ``number unit`` pair at all
    (Prowlarr's ``yesterday``) yields ``now`` unchanged.
    """
    if not isinstance(value, str) or not value.strip():
        raise DateParseError(f"unparseable relative time: {value!r}")
    current = _resolve_now(now)

    lowered = value.lower()
    if "now" in lowered:
        return current

    cleaned = lowered.replace(",", "").replace("ago", "").replace("and", "")
    elapsed = timedelta(0)
    for match in _TIME_AGO_RE.finditer(cleaned):
        try:
            amount = float(match.group(1))
            elapsed += _unit_delta(amount, match.group(2))
        except DateParseError:
            raise
        except (OverflowError, ValueError) as exc:
            raise DateParseError(
                f"timeago parsing failed for {match.group(0)!r}: {exc}"
            ) from exc
    try:
        return current - elapsed
    except OverflowError as exc:
        raise DateParseError(f"timeago result out of range: {value!r}") from exc


# FromUnknown's ordered probes, Prowlarr's regexes verbatim.
_AGO_RE = re.compile(r"\bago", re.IGNORECASE)
_TODAY_RE = re.compile(r"\btoday(?:[\s,]+(?:at){0,1}\s*|[\s,]*|$)", re.IGNORECASE)
_YESTERDAY_RE = re.compile(
    r"\byesterday(?:[\s,]+(?:at){0,1}\s*|[\s,]*|$)", re.IGNORECASE
)
_TOMORROW_RE = re.compile(
    r"\btomorrow(?:[\s,]+(?:at){0,1}\s*|[\s,]*|$)", re.IGNORECASE
)
_MISSING_YEAR_RE = re.compile(r"^(\d{1,2}-\d{1,2})(\s|$)")
_MISSING_YEAR2_RE = re.compile(r"^(\d{1,2}\s+\w{3})\s+(\d{1,2}\:\d{1,2}.*)$")

#: Prowlarr's ``Rfc1123ZPattern`` is ``ddd, dd MMM yyyy HH':'mm':'ss z``; our
#: ``zzz`` shape accepts everything its ``z`` does (short and long offsets),
#: so this one layout round-trips both Prowlarr's and our own output.
_RFC1123_PARSE_LAYOUT = "ddd, dd MMM yyyy HH:mm:ss zzz"

# A time of day: "07:00", "14:22", "2:22 pm", "7am", "12:25 a.m.".  A bare
# hour with neither a colon nor an am/pm marker is not accepted (like
# DateTime.Parse, which rejects a bare "7").
_TIME_OF_DAY_RE = re.compile(
    r"(?i)\s*(\d{1,2})(?::(\d{1,2}))?(?::(\d{1,2}))?\s*(?:([ap])\.?m\.?)?\s*"
)


def _time_of_day_delta(
    hour: int, minute: int, second: int, marker: str | None
) -> timedelta:
    """Validate the components and apply the am/pm marker (12am -> 0)."""
    if marker is not None:
        if not 1 <= hour <= 12:
            raise DateParseError(f"hour {hour} is out of range for an am/pm time")
        hour = hour % 12 + (12 if marker.lower() == "p" else 0)
    elif hour > 23:
        raise DateParseError(f"hour {hour} is out of range")
    if minute > 59 or second > 59:
        raise DateParseError(f"minute/second out of range: {minute}:{second}")
    return timedelta(hours=hour, minutes=minute, seconds=second)


def _parse_time_span(time: str) -> timedelta:
    """The remaining text after today/yesterday/weekday, as a time of day.

    ``ParseTimeSpan``: whitespace is midnight; anything else is parsed as a
    time and only its time-of-day part is used.
    """
    if not time or not time.strip():
        return timedelta(0)
    match = _TIME_OF_DAY_RE.fullmatch(time)
    if match is None or (match.group(2) is None and match.group(4) is None):
        raise DateParseError(f"unparseable time of day: {time!r}")
    return _time_of_day_delta(
        int(match.group(1)),
        int(match.group(2) or 0),
        int(match.group(3) or 0),
        match.group(4),
    )


def _weekday_number(name: str, lang_key: str) -> int:
    """Monday=0..Sunday=6 for a matched weekday name, language first."""
    key = name.lower().rstrip(".")
    lang = _LANGUAGE_DATA[lang_key]
    index = lang["weekday_index"].get(key)  # type: ignore[index]
    if index is None:
        index = _LANGUAGE_DATA["en"]["weekday_index"].get(key)  # type: ignore[index]
    if index is None:
        raise DateParseError(f"unknown weekday name: {name!r}")
    return index  # type: ignore[return-value]


def _month_number(name: str, lang_key: str) -> int:
    """1-12 for a matched month name, the language's tables first, then English."""
    key = name.lower().rstrip(".")
    lang = _LANGUAGE_DATA[lang_key]
    month = lang["month_index"].get(key)  # type: ignore[index]
    if month is None:
        month = _LANGUAGE_DATA["en"]["month_index"].get(key)  # type: ignore[index]
    if month is None:
        raise DateParseError(f"unknown month name: {name!r}")
    return month  # type: ignore[return-value]


def _month_names(lang_key: str) -> list[str]:
    """The language's month names plus English, English always available."""
    lang = _LANGUAGE_DATA[lang_key]
    names = list(lang["months"]) + list(lang["months_abbr"])
    names += sorted(_MONTH_ALIASES.get(lang_key, {}))
    english = _LANGUAGE_DATA["en"]
    names += list(english["months"]) + list(english["months_abbr"])
    return names


@lru_cache(maxsize=64)
def _fuzzy_patterns(lang_key: str) -> tuple[
    re.Pattern[str], re.Pattern[str], re.Pattern[str], re.Pattern[str]
]:
    """Fuzzy-parser regexes for one language: (month-day, day-month, weekday
    prefix, weekday-at)."""
    month_alt = _name_alternation(_month_names(lang_key))
    lang = _LANGUAGE_DATA[lang_key]
    weekday_names = (
        list(_LANGUAGE_DATA["en"]["weekdays"])
        + list(_LANGUAGE_DATA["en"]["weekdays_abbr"])
        + list(lang["weekdays"])
        + list(lang["weekdays_abbr"])
    )
    weekday_alt = _name_alternation(weekday_names)
    month_day = re.compile(
        r"(" + month_alt + r")[\s,]+(\d{1,2})(?:st|nd|rd|th)?\.?"
        r"(?:[\s,]+'?(\d{2,4}))?",
        re.IGNORECASE,
    )
    day_month = re.compile(
        r"(\d{1,2})(?:st|nd|rd|th)?\.?[\s,]+(" + month_alt + r")"
        r"(?:[\s,]+'?(\d{2,4}))?",
        re.IGNORECASE,
    )
    weekday_prefix = re.compile(
        r"^\s*(" + weekday_alt + r")[\s,]+", re.IGNORECASE
    )
    weekday_at = re.compile(
        r"\b(" + weekday_alt + r")\s+at\s+", re.IGNORECASE
    )
    return month_day, day_month, weekday_prefix, weekday_at


# Fuzzy shapes: a numeric date (12-02-2026, 12/25, 14.09.2023), a time
# ("12:25am", "2:22 pm", "14:22") or nothing at all; the date patterns are
# tried before the time at every position so a day is never eaten as an hour.
_FUZZY_NUMERIC_RE = re.compile(r"(\d{1,4})([./-])(\d{1,2})(?:[./-](\d{2,4}))?")
_FUZZY_TIME_RE = re.compile(
    r"(?i)(\d{1,2})(?::(\d{1,2}))?(?::(\d{1,2}))?\s*(?:([ap])\.?m\.?)?(?=\s|$)"
)


def _fuzzy_year(text: str | None, default_year: int) -> int:
    """Expand a matched year, defaulting to ``now``'s; ``'11`` -> 2011."""
    if text is None:
        return default_year
    digits = text.lstrip("'")
    if len(digits) == 4:
        return int(digits)
    if len(digits) == 2:
        two = int(digits)
        return 2000 + two if two <= 68 else 1900 + two
    raise DateParseError(f"unusable year in date: {text!r}")


def _fuzzy_date_at(
    text: str, lang_key: str, day_first: bool, default_year: int
) -> tuple[tuple[int, int, int], str] | None:
    """Match a date at the start of ``text``; (parts, remainder) or ``None``.

    Numeric dates with a four-digit first token are ISO (year first);
    otherwise ``US`` (Prowlarr's default) reads month-day-year and ``UK``
    day-month-year.
    """
    match = _FUZZY_NUMERIC_RE.match(text)
    if match is not None:
        first, second, third = match.group(1), match.group(3), match.group(4)
        if len(first) == 4:
            if third is None:
                return None
            year, month, day = int(first), int(second), int(third)
        elif len(first) <= 2:
            year = _fuzzy_year(third, default_year)
            if day_first:
                day, month = int(first), int(second)
            else:
                month, day = int(first), int(second)
        else:
            return None
        return (year, month, day), text[match.end() :]

    month_day, day_month, _, _ = _fuzzy_patterns(lang_key)
    match = month_day.match(text)
    if match is not None:
        parts = (
            _fuzzy_year(match.group(3), default_year),
            _month_number(match.group(1), lang_key),
            int(match.group(2)),
        )
        return parts, text[match.end() :]

    match = day_month.match(text)
    if match is not None:
        parts = (
            _fuzzy_year(match.group(3), default_year),
            _month_number(match.group(2), lang_key),
            int(match.group(1)),
        )
        return parts, text[match.end() :]
    return None


def _from_fuzzy_time(
    text: str, *, lang_key: str, day_first: bool, now: datetime
) -> datetime:
    """The pragmatic subset of ``DateTimeRoutines`` behind ``fuzzytime``.

    Recognised: an optional leading weekday (language tables, English
    always), then a date and/or a time in either order.  Dates are numeric
    (US or UK ordering, optional year, ISO when the first token is four
    digits) or month-name (``Sep. 14th``, ``Apr. 18th '11``, ``14 Okt.``,
    month names in the definition's language).  Times are ``14:22``,
    ``2:22 pm`` or ``7am``.  A lone time means today (1337x's ``12:25am``);
    a lone weekday walks back to the most recent match.  Deliberately
    narrowed from DateTimeRoutines: no bare "next tuesday" style offsets, no
    bare hour without a colon or am/pm, no seconds-with-fraction fuzzy
    forms, and leftover text after a recognised prefix is an error rather
    than ignored.
    """
    _month_day, _day_month, weekday_prefix, _ = _fuzzy_patterns(lang_key)

    remaining = text
    weekday: int | None = None
    prefix = weekday_prefix.match(remaining)
    if prefix is not None:
        weekday = _weekday_number(prefix.group(1), lang_key)
        remaining = remaining[prefix.end() :]

    date: tuple[int, int, int] | None = None
    time_delta: timedelta | None = None
    while True:
        remaining = remaining.lstrip(" ,")
        if not remaining:
            break
        if date is None:
            parsed = _fuzzy_date_at(remaining, lang_key, day_first, now.year)
            if parsed is not None:
                date, remaining = parsed
                continue
        if time_delta is None:
            match = _FUZZY_TIME_RE.match(remaining)
            if match is not None and (match.group(2) is not None or match.group(4)):
                time_delta = _time_of_day_delta(
                    int(match.group(1)),
                    int(match.group(2) or 0),
                    int(match.group(3) or 0),
                    match.group(4),
                )
                remaining = remaining[match.end() :]
                continue
        break

    leftover = remaining.strip(" ,.")
    if date is None and time_delta is None:
        raise DateParseError(f"unrecognised date or time: {text!r}")
    if leftover:
        raise DateParseError(
            f"unrecognised text {leftover!r} after date/time in {text!r}"
        )

    if date is not None:
        try:
            result = datetime(date[0], date[1], date[2], tzinfo=UTC)
        except ValueError as exc:
            raise DateParseError(f"invalid date components in {text!r}: {exc}") from exc
    else:
        result = _utc_today(now)
        if weekday is not None:
            while result.weekday() != weekday:
                result -= timedelta(days=1)
    if time_delta is not None:
        result += time_delta
    return result


def from_unknown(
    value: str,
    *,
    format: str | None = None,
    language: str | None = None,
    now: datetime | None = None,
) -> datetime:
    """Parse an unknown-format date string (Prowlarr's ``FromUnknown``).

    The probes run in Prowlarr's order and the first match wins: exact
    RFC 1123 (English month names, as in the wire format), an all-digit
    unix timestamp in **UTC** (Prowlarr uses local time), any string
    containing ``now``, ``\\bago`` (delegating to :func:`from_time_ago`),
    today/yesterday/tomorrow with a time of day, ``[weekday] at [time]``
    walking backwards to the most recent matching weekday, the two
    missing-year repairs (``12-02`` gains the current year in front,
    ``1 Jan 10:30`` gains one between date and time), and finally the
    fuzzy subset in :func:`_from_fuzzy_time`.

    ``format`` is our extension: Prowlarr's ``ApplyFilters`` passes no
    format argument for ``fuzzytime`` (``DateTimeUtil.cs:709-711`` calls
    ``FromUnknown(data)``).  ``"UK"`` reads numeric dates day-first,
    anything else (including ``None``) month-first.  ``language`` is the
    definition's language for the month and weekday name tables
    (English fallback, see ``_resolve_language``).  Every unrecognised
    shape raises :class:`DateParseError`; the ``fuzzytime`` filter turns
    that into an empty value with a debug log.
    """
    if not isinstance(value, str) or not value.strip():
        raise DateParseError(f"unparseable date value: {value!r}")
    current = _resolve_now(now)
    text = value.strip()
    lang_key = _resolve_language(language)
    day_first = str(format or "").strip().upper() == "UK"

    try:
        return parse_with_layout(text, _RFC1123_PARSE_LAYOUT, language="en")
    except DateParseError:
        pass

    if text.isdigit():
        try:
            return datetime.fromtimestamp(int(text), tz=UTC)
        except (OverflowError, OSError, ValueError) as exc:
            raise DateParseError(f"unix timestamp out of range: {text!r}") from exc

    if "now" in text.lower():
        return current

    if _AGO_RE.search(text):
        return from_time_ago(text, now=current)

    for regex, day_offset in (
        (_TODAY_RE, 0),
        (_YESTERDAY_RE, -1),
        (_TOMORROW_RE, 1),
    ):
        match = regex.search(text)
        if match:
            time = text.replace(match.group(0), "")
            return (
                _utc_today(current)
                + timedelta(days=day_offset)
                + _parse_time_span(time)
            )

    weekday_at = _fuzzy_patterns(lang_key)[3]
    match = weekday_at.search(text)
    if match:
        target = _weekday_number(match.group(1), lang_key)
        dt = _utc_today(current) + _parse_time_span(text.replace(match.group(0), ""))
        while dt.weekday() != target:
            dt -= timedelta(days=1)
        return dt

    match = _MISSING_YEAR_RE.match(text)
    if match:
        text = text.replace(match.group(1), f"{current.year}-{match.group(1)}")

    match = _MISSING_YEAR2_RE.match(text)
    if match:
        text = f"{match.group(1)} {current.year} {match.group(2)}"

    return _from_fuzzy_time(
        text, lang_key=lang_key, day_first=day_first, now=current
    )
