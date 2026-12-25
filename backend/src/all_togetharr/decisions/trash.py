"""TRaSH-Guides / Radarr custom format conversion (pure: no DB, no I/O)."""

from __future__ import annotations

# Radarr SourceSpecification enum values we understand.
_RADARR_SOURCES: dict[int, str] = {
    1: "CAM",
    2: "TS",
    5: "DVD",
    6: "HDTV",
    7: "WEB-DL",
    8: "WEBRip",
    9: "BluRay",
}

# Radarr IndexerFlagSpecification enum values we understand.
_RADARR_FLAGS: dict[int, str] = {
    1: "freeleech",
    2: "halfleech",
    4: "doubleupload",
}

# Implementations whose fields.value maps straight onto our spec value.
_PASS_THROUGH: dict[str, str] = {
    "ReleaseTitleSpecification": "release_title",
    "ReleaseGroupSpecification": "release_group",
    "ResolutionSpecification": "resolution",
}

_SOURCES_BY_NAME = {name.lower(): number for number, name in _RADARR_SOURCES.items()}
_FLAGS_BY_NAME = {name.lower(): number for number, name in _RADARR_FLAGS.items()}
_IMPLEMENTATIONS_BY_KIND = {kind: impl for impl, kind in _PASS_THROUGH.items()}


def from_trash(obj: dict) -> tuple[dict, list[dict]]:
    """Convert a TRaSH/Radarr custom format object to our stored shape.

    Returns ``(format_dict, skipped)``: the format has the keys ``name``,
    ``include_when_renaming`` and ``specifications`` (in our spec shape), and
    ``skipped`` lists every specification with no equivalent of its own as
    ``{"name": ..., "implementation": ...}``.
    """
    name = obj.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("TRaSH format is missing a non-empty name")
    specifications = obj.get("specifications")
    if not isinstance(specifications, list):
        raise ValueError("TRaSH format specifications must be a list")

    converted: list[dict] = []
    skipped: list[dict] = []
    for spec in specifications:
        if not isinstance(spec, dict):
            skipped.append({"name": None, "implementation": None})
            continue
        implementation = spec.get("implementation")
        fields = spec.get("fields")
        if not isinstance(fields, dict):
            fields = {}
        value = fields.get("value")

        kind = _PASS_THROUGH.get(implementation)
        if kind is None:
            if implementation == "SourceSpecification":
                value = _RADARR_SOURCES.get(value)
                if value is None:
                    skipped.append({"name": spec.get("name"), "implementation": implementation})
                    continue
                kind = "source"
            elif implementation == "SizeSpecification":
                kind = "size"
                value = {
                    "min_gb": fields.get("min") or 0,
                    "max_gb": fields.get("max") or None,
                }
            elif implementation == "IndexerFlagSpecification":
                value = _RADARR_FLAGS.get(value)
                if value is None:
                    skipped.append({"name": spec.get("name"), "implementation": implementation})
                    continue
                kind = "indexer_flag"
            else:
                skipped.append({"name": spec.get("name"), "implementation": implementation})
                continue

        converted.append(
            {
                "name": spec.get("name") or kind,
                "kind": kind,
                "negate": bool(spec.get("negate", False)),
                "required": bool(spec.get("required", False)),
                "value": value,
            }
        )

    return (
        {
            "name": name,
            "include_when_renaming": bool(obj.get("includeCustomFormatWhenRenaming", False)),
            "specifications": converted,
        },
        skipped,
    )


def to_trash(name: str, include_when_renaming: bool, specifications: list[dict]) -> dict:
    """Convert a stored custom format to the TRaSH/Radarr shape.

    Specifications with no Radarr equivalent (e.g. kind ``codec``, or a
    source / indexer-flag value Radarr cannot express) are left out.
    """
    converted: list[dict] = []
    for spec in specifications:
        if not isinstance(spec, dict):
            continue
        kind = spec.get("kind")
        value = spec.get("value")

        implementation = _IMPLEMENTATIONS_BY_KIND.get(kind)
        if implementation is not None:
            fields = {"value": value}
        elif kind == "source":
            number = _SOURCES_BY_NAME.get(str(value).lower())
            if number is None:
                continue
            implementation = "SourceSpecification"
            fields = {"value": number}
        elif kind == "size":
            size = value if isinstance(value, dict) else {}
            implementation = "SizeSpecification"
            fields = {
                "min": size.get("min_gb") or 0,
                "max": size.get("max_gb") or 0,
            }
        elif kind == "indexer_flag":
            number = _FLAGS_BY_NAME.get(str(value).lower())
            if number is None:
                continue
            implementation = "IndexerFlagSpecification"
            fields = {"value": number}
        else:
            continue

        converted.append(
            {
                "name": spec.get("name") or kind,
                "implementation": implementation,
                "negate": bool(spec.get("negate", False)),
                "required": bool(spec.get("required", False)),
                "fields": fields,
            }
        )

    return {
        "name": name,
        "includeCustomFormatWhenRenaming": bool(include_when_renaming),
        "specifications": converted,
    }
