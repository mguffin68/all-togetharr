"""Custom format definitions and release matching (pure: no DB, no I/O)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import regex

from all_togetharr.decisions.parser import ParsedRelease

KINDS: tuple[str, ...] = (
    "release_title",
    "release_group",
    "source",
    "resolution",
    "codec",
    "size",
    "indexer_flag",
)

_GB = 1024**3


@dataclass(frozen=True, slots=True, kw_only=True)
class Specification:
    name: str
    kind: str
    negate: bool = False
    required: bool = False
    value: Any


@dataclass(frozen=True, slots=True, kw_only=True)
class Format:
    name: str
    specifications: list[Specification]


def spec_from_dict(d: dict) -> Specification:
    kind = d["kind"]
    if kind not in KINDS:
        raise ValueError(f"unknown specification kind: {kind!r}")
    return Specification(
        name=d.get("name") or kind,
        kind=kind,
        negate=bool(d.get("negate", False)),
        required=bool(d.get("required", False)),
        value=d.get("value"),
    )


def _regex_search(pattern: Any, text: str) -> bool:
    if not isinstance(pattern, str):
        return False
    try:
        return regex.search(pattern, text, regex.IGNORECASE) is not None
    except regex.error:
        return False


def _spec_passes(
    spec: Specification,
    parsed: ParsedRelease,
    *,
    release_name: str,
    size_bytes: int,
    flags: list[str],
) -> bool:
    kind = spec.kind
    value = spec.value

    if kind == "release_title":
        passed = _regex_search(value, release_name)
    elif kind == "release_group":
        if parsed.group is None:
            passed = False
        else:
            passed = _regex_search(value, parsed.group)
    elif kind == "source":
        passed = parsed.source is not None and parsed.source.lower() == str(value).lower()
    elif kind == "resolution":
        try:
            target = int(value)
        except (TypeError, ValueError):
            passed = False
        else:
            passed = parsed.resolution is not None and parsed.resolution == target
    elif kind == "codec":
        passed = parsed.codec is not None and parsed.codec.lower() == str(value).lower()
    elif kind == "size":
        if not isinstance(value, dict):
            passed = False
        else:
            size_gb = size_bytes / _GB
            min_gb = value.get("min_gb")
            max_gb = value.get("max_gb")
            passed = True
            if min_gb is not None and size_gb < float(min_gb):
                passed = False
            if max_gb is not None and size_gb > float(max_gb):
                passed = False
    elif kind == "indexer_flag":
        wanted = str(value).lower()
        passed = any(str(flag).lower() == wanted for flag in flags)
    else:
        passed = False

    if spec.negate:
        passed = not passed
    return passed


def matches(
    fmt: Format,
    parsed: ParsedRelease,
    *,
    release_name: str,
    size_bytes: int,
    flags: list[str],
) -> bool:
    if not fmt.specifications:
        return False

    for spec in fmt.specifications:
        if spec.required and not _spec_passes(
            spec, parsed, release_name=release_name, size_bytes=size_bytes, flags=flags
        ):
            return False

    non_required_by_kind: dict[str, list[Specification]] = {}
    for spec in fmt.specifications:
        if not spec.required:
            non_required_by_kind.setdefault(spec.kind, []).append(spec)

    for specs in non_required_by_kind.values():
        if not any(
            _spec_passes(s, parsed, release_name=release_name, size_bytes=size_bytes, flags=flags)
            for s in specs
        ):
            return False

    return True


def matching_formats(
    formats: list[Format],
    parsed: ParsedRelease,
    *,
    release_name: str,
    size_bytes: int,
    flags: list[str],
) -> list[Format]:
    return [
        fmt
        for fmt in formats
        if matches(fmt, parsed, release_name=release_name, size_bytes=size_bytes, flags=flags)
    ]
