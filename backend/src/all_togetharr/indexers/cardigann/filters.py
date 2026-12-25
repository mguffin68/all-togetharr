"""Cardigann string filters (Prowlarr ``CardigannBase.ApplyFilters``).

Pure and offline: no database, no network.  The semantics are taken from
``Prowlarr's src/NzbDrone.Core/Indexers/Definitions/Cardigann/CardigannBase.cs``
(``ApplyFilters``), not from prose.  Where Prowlarr's source and the plan
disagree the source wins; the differences are called out in the docstrings of
the individual filters.

Two deliberate divergences from Prowlarr, both so that Task 117's audit fails
loudly instead of losing data:

* an unknown filter name is a :class:`DefinitionError` (Prowlarr logs an error
  and continues), and
* a ``regexp`` pattern without a capture group 1, an out-of-range ``split``
  index and an out-of-range ``re_replace`` group are errors (Prowlarr throws
  and the indexer request fails; we raise the same kind of error, typed).

Date filters: ``dateparse`` and ``timeparse`` are implemented in
``cardigann/dates.py`` (Task 114a) and registered below.  The definition's
``language`` reaches them through :func:`apply_filters`'s ``language=``
keyword argument, which is threaded down to ``parse_with_layout``; the old
``IndexerLanguage`` variables seam is deleted, so definition-level data never
leaks into (and can never be forgotten in) the template variable scope.  The
relative-phrase filters (``timeago``/``reltime``, ``fuzzytime``) land in
Task 114b and are registered below like the rest: the first two share
Prowlarr's ``FromTimeAgo`` and ``fuzzytime`` is ``FromUnknown``.  "Now" is
not a template variable either: the filters use the wall clock and the
parsers in ``cardigann/dates.py`` take an injectable ``now`` for the tests.

Row filters (``rows.filters``) are not string filters at all; see
:data:`ROW_FILTER_NAMES` and :func:`release_matches_query`.
"""

from __future__ import annotations

import base64
import binascii
import html
import logging
import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from typing import Any
from urllib.parse import parse_qs

import regex

from .dates import (
    DateParseError,
    format_rfc1123,
    from_time_ago,
    from_unknown,
    parse_with_layout,
)
from .definition import DefinitionError, FilterBlock
from .template import _dotnet_replacement, render

__all__ = [
    "DATE_FILTER_NAMES",
    "FIELD_FILTER_NAMES",
    "ROW_FILTER_NAMES",
    "apply_filters",
    "compile_filters",
    "compile_row_filters",
    "release_matches_query",
]

_LOG = logging.getLogger("all_togetharr.indexers.cardigann.filters")

# Type aliases that keep the filter signatures inside the line-length budget.
_FilterArgs = Any
_Vars = dict[str, Any] | None
_Encoding = str
_Language = str | None

#: Filters owned by Task 114 (dates).  Accepted by the compile-time validator,
#: implemented in ``cardigann/dates.py`` and registered here then.
DATE_FILTER_NAMES: frozenset[str] = frozenset(
    {"dateparse", "timeparse", "timeago", "fuzzytime", "reltime"}
)

#: Filters that act on a row list, not on a string (``CardigannParser.ParseRowFilters``).
ROW_FILTER_NAMES: frozenset[str] = frozenset({"andmatch", "strdump"})

_COMMON_WORDS = frozenset({"and", "the", "an", "of"})

# .NET ``Path.GetInvalidFileNameChars()`` on Windows, plus the C0/C1 control
# characters.  Prowlarr's ``MakeValidFileName`` has no notion of "collapse" and
# does not touch a leading dot; only the characters in this set are replaced.
_INVALID_FILENAME_CHARS = frozenset('<>:"/\\|?*')
_INVALID_FILENAME_RE = re.compile(
    "[" + re.escape("".join(sorted(_INVALID_FILENAME_CHARS))) + "\x00-\x1f\x7f]"
)

# ``WebUtility.UrlEncode`` leaves alphanumerics and ``-_.!*'()`` alone, turns a
# space into ``+`` and percent-encodes everything else (upper-case hex).
_URL_SAFE = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.!*'()"
)

# .NET's ``string.Split(char[], StringSplitOptions)`` delimiters used by the
# ``validate`` filter, plus any whitespace.
_VALIDATE_DELIMITERS = frozenset(', /)(.;[]"|:')


# ---------------------------------------------------------------------------
# argument handling
# ---------------------------------------------------------------------------


def _args_list(args: Any) -> list[Any]:
    """Normalise a ``FilterBlock.args`` value to a list.

    Prowlarr's ``args`` is a ``List<object>`` in the YAML schema, but definitions
    also write a bare string or a bare int where a list is expected.
    """
    if args is None:
        return []
    if isinstance(args, list):
        return list(args)
    return [args]


def _args_str(args: Any) -> str | None:
    """The single argument of a scalar filter, or ``None`` when there is none."""
    values = _args_list(args)
    if not values:
        return None
    value = values[0]
    return "" if value is None else str(value)


def _args_at(args: Any, index: int) -> str:
    values = _args_list(args)
    if index >= len(values):
        raise DefinitionError(f"filter argument {index + 1} is missing (args={args!r})")
    value = values[index]
    return "" if value is None else str(value)


def _render(value: str, variables: dict[str, Any] | None) -> str:
    return render(value, variables)


# ---------------------------------------------------------------------------
# individual filters
# ---------------------------------------------------------------------------


def _filter_querystring(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """One parameter out of ``value`` read as a query string (``ParseUtil``).

    Prowlarr throws when ``value`` has no ``?`` at all; we return ``""`` so a
    definition that points at a page without a query string yields empty data
    instead of a crashed indexer.
    """
    param = _args_str(args)
    if param is None:
        return ""
    # Prowlarr does value.Split('?', 2)[1] and throws when there is no "?"; a
    # bare query string ("a=1&b=two") is parsed as-is instead.
    query = value.split("?", 1)[1] if "?" in value else value
    query = query.split("#", 1)[0]
    values = parse_qs(query, keep_blank_values=True, errors="replace")
    found = values.get(param)
    return found[0] if found else ""


def _filter_regexp(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """Group 1 of the first match; no match is ``""`` (``Match.Groups[1]``)."""
    pattern = _args_str(args) or ""
    try:
        compiled = regex.compile(pattern)
    except regex.error as exc:
        raise DefinitionError(f"filter 'regexp': invalid pattern {pattern!r}: {exc}") from exc
    if compiled.groups < 1:
        raise DefinitionError(
            f"filter 'regexp': pattern {pattern!r} has no capture group 1"
        )
    match = compiled.search(value)
    if match is None:
        return ""
    return match.group(1) or ""


def _filter_re_replace(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """``Regex.Replace`` with a template-rendered, .NET-style replacement.

    ``_dotnet_replacement`` in ``template.py`` is the single home for ``$1``,
    ``${name}`` and ``$$``; it is not reimplemented here.
    """
    pattern = _args_at(args, 0)
    replacement = _render(_args_at(args, 1), variables)
    try:
        compiled = regex.compile(pattern)
    except regex.error as exc:
        raise DefinitionError(f"filter 're_replace': invalid pattern {pattern!r}: {exc}") from exc
    try:
        return compiled.sub(_dotnet_replacement(replacement), value)
    except (IndexError, KeyError, regex.error) as exc:
        raise DefinitionError(
            f"filter 're_replace': replacement {replacement!r} references a group "
            f"that pattern {pattern!r} does not define: {exc}"
        ) from exc


def _filter_split(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """``data.Split(sep[0])[index]``; a negative index counts from the end.

    Out of range: Prowlarr throws ``IndexOutOfRangeException`` and the request
    fails.  We raise :class:`DefinitionError` naming the value's part count.
    """
    sep = _args_at(args, 0)
    if not sep:
        raise DefinitionError("filter 'split': separator argument is empty")
    raw_index = _args_at(args, 1)
    try:
        index = int(str(raw_index).strip())
    except ValueError as exc:
        raise DefinitionError(
            f"filter 'split': index {raw_index!r} is not an integer"
        ) from exc
    parts = value.split(sep[0])
    if index < 0:
        index += len(parts)
    if not 0 <= index < len(parts):
        raise DefinitionError(
            f"filter 'split': index {raw_index!r} is out of range for "
            f"{len(parts)} part(s) split on {sep[0]!r}"
        )
    return parts[index]


def _filter_replace(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """Literal ``String.Replace``; only the replacement is template-rendered."""
    old = _args_at(args, 0)
    new = _render(_args_at(args, 1), variables)
    return value.replace(old, new)


def _filter_trim(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """``data.Trim(cutset[0])`` — one character, not a character set.

    No args is a plain whitespace trim.  An empty cutset string is treated as no
    args (Prowlarr would throw on ``cutset[0]``).
    """
    cutset = _args_str(args)
    if not cutset:
        return value.strip()
    return value.strip(cutset[0])


def _filter_prepend(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    return _render(_args_str(args) or "", variables) + value


def _filter_append(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    return value + _render(_args_str(args) or "", variables)


def _filter_tolower(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    return value.lower()


def _filter_toupper(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    return value.upper()


def _filter_base64encode(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """``WebEncoders.Base64UrlEncode``: URL-safe and unpadded, not standard base64."""
    return base64.urlsafe_b64encode(value.encode(encoding)).decode("ascii").rstrip("=")


def _filter_base64decode(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """URL-safe decode accepting padded and unpadded input."""
    data = value.strip().replace("+", "-").replace("/", "_")
    padding = -len(data) % 4
    try:
        raw = base64.urlsafe_b64decode(data + "=" * padding)
    except (binascii.Error, ValueError) as exc:
        raise DefinitionError(f"filter 'base64decode': invalid base64url {value!r}: {exc}") from exc
    return raw.decode(encoding, errors="replace")


def _url_encode(value: str, encoding: str) -> str:
    """``WebUtility.UrlEncode`` shape: space is ``+``, ``-_.!*'()`` stay literal."""
    if not value:
        return ""
    out: list[str] = []
    for byte in value.encode(encoding):
        char = chr(byte)
        if char == " ":
            out.append("+")
        elif char in _URL_SAFE:
            out.append(char)
        else:
            out.append(f"%{byte:02X}")
    return "".join(out)


def _url_decode(value: str, encoding: str) -> str:
    """``WebUtility.UrlDecode``: ``+`` is a space, ``%XX`` decoded, bad escapes kept."""
    if not value:
        return ""
    data = bytearray()
    index = 0
    length = len(value)
    while index < length:
        char = value[index]
        if char == "+":
            data.append(0x20)
            index += 1
            continue
        if char == "%" and index + 2 < length:
            hexpair = value[index + 1 : index + 3]
            try:
                data.append(int(hexpair, 16))
            except ValueError:
                data.extend(char.encode(encoding))
            else:
                index += 3
                continue
            index += 1
            continue
        data.extend(char.encode(encoding))
        index += 1
    return data.decode(encoding, errors="replace")


def _filter_urlencode(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    return _url_encode(value, encoding)


def _filter_urldecode(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    return _url_decode(value, encoding)


def _filter_htmldecode(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    return html.unescape(value)


def _filter_htmlencode(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """``WebUtility.HtmlEncode``: ``& < > "`` (and ``'``), non-ASCII passed through."""
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def _filter_validfilename(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """``StringUtil.MakeValidFileName(data, '_', false)``.

    Invalid filename characters and control characters become ``_``; a leading
    dot is kept (nothing strips it) and consecutive replacements are not
    collapsed — Prowlarr does neither.  An empty result is ``"_"``, as in the
    source.
    """
    result = _INVALID_FILENAME_RE.sub("_", value)
    return result or "_"


def _filter_diacritics(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """Strip non-spacing marks (NFD, drop Mn, NFC); only ``"replace"`` is legal."""
    operation = _args_str(args)
    if operation != "replace":
        raise DefinitionError(
            f"filter 'diacritics': unsupported argument {operation!r} (expected 'replace')"
        )
    decomposed = unicodedata.normalize("NFD", value)
    stripped = "".join(char for char in decomposed if unicodedata.category(char) != "Mn")
    return unicodedata.normalize("NFC", stripped)


def _filter_validate(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """Intersect the allowed values with the data, preserving the ``args`` order."""
    allowed = _split_validate(_args_str(args) or "")
    seen = _split_validate(value)
    keep = [item for item in allowed if item in seen]
    unique: list[str] = []
    for item in keep:
        if item not in unique:
            unique.append(item)
    return ", ".join(unique)


def _split_validate(text: str) -> list[str]:
    items: list[str] = []
    current: list[str] = []
    for char in text.lower():
        if char in _VALIDATE_DELIMITERS or char.isspace():
            if current:
                items.append("".join(current))
                current = []
            continue
        current.append(char)
    if current:
        items.append("".join(current))
    return items


def _filter_strdump(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """Debug only: log at debug level and return the value unchanged."""
    tag = _args_str(args)
    rendered = value.replace("\r", "\\r").replace("\n", "\\n").replace("\xa0", "\\xA0")
    _LOG.debug("strdump%s: %s", f"({tag})" if tag else "", rendered)
    return value


def _filter_hexdump(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """Debug only: log each character with its code point and return the value."""
    hexdata = "".join(f"{char}({ord(char):02X})" for char in value)
    _LOG.debug("hexdump: %s", hexdata)
    return value


def _filter_timeago(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """``timeago``/``reltime``: Prowlarr's ``FromTimeAgo``, RFC 1123 UTC out.

    Both names map to the same parser in Prowlarr's ``ApplyFilters``, so
    ``reltime`` is this filter too.  ``args`` is accepted and ignored, as in
    the source: a unit matching no branch (``Yesterday, 07:00`` leaves the
    digit run ``07`` followed by the unit token ``:``) yields ``""`` with a
    debug log, never a failed indexer.
    """
    try:
        parsed = from_time_ago(value, now=None)
    except DateParseError as exc:
        _LOG.debug("filter 'timeago': %s", exc)
        return ""
    return format_rfc1123(parsed)


# ``reltime`` is the same operation: Prowlarr shares the ``FromTimeAgo`` path.
_filter_reltime = _filter_timeago


def _filter_fuzzytime(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """``fuzzytime``: Prowlarr's ``FromUnknown``, RFC 1123 UTC out.

    Tries exact RFC 1123, an all-digit unix timestamp (UTC), ``now``
    phrases, ``... ago``, today/yesterday/tomorrow with a time of day,
    ``[weekday] at [time]`` walking back to the most recent match, two
    missing-year repairs and the fuzzy subset — see
    :func:`all_togetharr.indexers.cardigann.dates.from_unknown`.  ``args`` is
    Prowlarr's ``format`` parameter: ``"UK"`` reads numeric dates
    day-first, anything else (the default) month-first.  An unrecognised
    shape yields ``""`` with a debug log.
    """
    fmt = _args_str(args)
    try:
        parsed = from_unknown(value, format=fmt, language=language, now=None)
    except DateParseError as exc:
        _LOG.debug("filter 'fuzzytime': %s", exc)
        return ""
    return format_rfc1123(parsed)


def _filter_dateparse(
    value: str, args: _FilterArgs, variables: _Vars, encoding: _Encoding, language: _Language
) -> str:
    """``dateparse``/``timeparse``: parse with a layout, emit RFC 1123 (UTC).

    Prowlarr catches ``InvalidDateException``, logs it at debug and moves on;
    an unparseable date therefore leaves the value empty instead of failing
    the indexer.  ``args`` is the single layout string, in Go or .NET custom
    format syntax (see ``cardigann/dates.py``).  Month and weekday names
    resolve for the definition's ``language``, which the caller passes as
    ``apply_filters(..., language=...)``; ``None`` means English.  It is a
    keyword argument, never a template variable: the ``IndexerLanguage``
    variables seam is deleted, so definition-level data cannot leak into the
    template scope (and a caller cannot forget it invisibly).
    """
    layout = _args_str(args) or ""
    try:
        parsed = parse_with_layout(value, layout, language=language)
    except DateParseError as exc:
        _LOG.debug("filter 'dateparse': %s", exc)
        return ""
    return format_rfc1123(parsed)


# ``timeparse`` is the same operation with a time-only layout.
_filter_timeparse = _filter_dateparse


_FieldFilter = Callable[[str, Any, dict[str, Any] | None, str, _Language], str]

FIELD_FILTERS: dict[str, _FieldFilter] = {
    "querystring": _filter_querystring,
    "regexp": _filter_regexp,
    "re_replace": _filter_re_replace,
    "split": _filter_split,
    "replace": _filter_replace,
    "trim": _filter_trim,
    "prepend": _filter_prepend,
    "append": _filter_append,
    "tolower": _filter_tolower,
    "toupper": _filter_toupper,
    "base64encode": _filter_base64encode,
    "base64decode": _filter_base64decode,
    "urlencode": _filter_urlencode,
    "urldecode": _filter_urldecode,
    "htmlencode": _filter_htmlencode,
    "htmldecode": _filter_htmldecode,
    "validfilename": _filter_validfilename,
    "diacritics": _filter_diacritics,
    "validate": _filter_validate,
    "strdump": _filter_strdump,
    "hexdump": _filter_hexdump,
    "dateparse": _filter_dateparse,
    "timeparse": _filter_timeparse,
    "timeago": _filter_timeago,
    "reltime": _filter_reltime,
    "fuzzytime": _filter_fuzzytime,
}

FIELD_FILTER_NAMES: frozenset[str] = frozenset(FIELD_FILTERS)


# ---------------------------------------------------------------------------
# compile-time validation
# ---------------------------------------------------------------------------


def _iter_filters(filters: Iterable[Any]) -> Iterable[tuple[str, Any]]:
    for index, filter_block in enumerate(filters):
        if isinstance(filter_block, FilterBlock):
            yield filter_block.name, filter_block.args
        elif isinstance(filter_block, dict):
            yield str(filter_block.get("name", "")), filter_block.get("args")
        elif isinstance(filter_block, str):
            yield filter_block, None
        else:
            raise DefinitionError(
                f"filter #{index} is not a filter block: {filter_block!r}"
            )


def _reject_unknown(
    filters: Iterable[Any], allowed: frozenset[str], kind: str, source: str | None
) -> None:
    unknown: list[str] = []
    for name, _args in _iter_filters(filters):
        if name not in allowed and name not in unknown:
            unknown.append(name)
    if unknown:
        where = f"{source}: " if source else ""
        names = ", ".join(repr(name) for name in unknown)
        raise DefinitionError(f"{where}unknown {kind} filter {names}")


def compile_filters(filters: Iterable[Any] | None, *, source: str | None = None) -> None:
    """Validate field filter names against the registry; raise on an unknown one.

    Task 117's audit calls this so a definition with a filter we do not
    implement is reported instead of silently dropping data (Prowlarr logs
    ``Unsupported field filter`` and carries on).
    """
    if filters is None:
        return
    _reject_unknown(filters, FIELD_FILTER_NAMES, "field", source)


def compile_row_filters(filters: Iterable[Any] | None, *, source: str | None = None) -> None:
    """Validate ``rows.filters`` names; only ``andmatch`` and ``strdump`` exist."""
    if filters is None:
        return
    _reject_unknown(filters, ROW_FILTER_NAMES, "row", source)


# ---------------------------------------------------------------------------
# public entry point
# ---------------------------------------------------------------------------


def apply_filters(
    value: str,
    filters: Sequence[Any] | None,
    variables: dict[str, Any] | None = None,
    *,
    encoding: str = "UTF-8",
    language: str | None = None,
) -> str:
    """Apply a field's ``filters`` in order, like ``CardigannBase.ApplyFilters``.

    ``variables`` are the search variables resolved so far; a filter argument
    that references ``.Result.foo`` sees them through the template engine.
    ``language`` is the definition's language, threaded to the date filters'
    month and weekday name tables (``None`` means English); it is an explicit
    keyword argument and never enters ``variables``, so templates cannot see
    it.  The old ``IndexerLanguage`` variables key is gone, with no fallback.
    """
    if not filters:
        return value
    compile_filters(filters)
    data = "" if value is None else str(value)
    for name, args in _iter_filters(filters):
        handler = FIELD_FILTERS[name]
        try:
            data = handler(data, args, variables, encoding, language)
        except DefinitionError as exc:
            raise DefinitionError(f"filter {name!r}: {exc}") from exc
    return data


# ---------------------------------------------------------------------------
# row filters
# ---------------------------------------------------------------------------


_QUERY_SPLIT_RE = re.compile(r"[^\w]+")


def release_matches_query(
    title: str | None,
    description: str | None,
    keywords: str | None,
    *,
    is_rss_search: bool = False,
    is_id_search: bool = False,
) -> bool:
    """``IndexerBase.FilterReleasesByQuery`` — what ``andmatch`` actually means.

    ``andmatch`` is a row marker, not a string filter: Prowlarr's
    ``ParseRowFilters`` no-ops it and the indexer instead filters the release
    list by the search terms.  RSS and id searches are never filtered.  Terms
    are the search term split on non-word characters, minus empty terms, terms
    of length 1 and the common words ``and``/``the``/``an``/``of``; a release is
    kept when more than one term matches the title or description if there is
    more than one term, else when any term matches.  With no usable terms
    nothing matches, exactly as in the source.
    """
    if is_rss_search or is_id_search:
        return True

    terms = [
        term
        for term in _QUERY_SPLIT_RE.split(keywords or "")
        if term and len(term) > 1 and term.lower() not in _COMMON_WORDS
    ]
    if not terms:
        return False

    lowered_title = (title or "").lower()
    lowered_description = (description or "").lower()
    matched = sum(
        1
        for term in terms
        if term.lower() in lowered_title or term.lower() in lowered_description
    )
    return matched > 1 if len(terms) > 1 else matched >= 1
