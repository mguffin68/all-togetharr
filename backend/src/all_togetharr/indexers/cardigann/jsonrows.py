"""JSON result-page parser for Cardigann definitions.

Implements the Prowlarr ``JsonParseRowsSelector`` / ``JsonParseFieldSelector``
/ ``HandleJsonSelector`` behaviour: dot-path selectors with ``:has`` /
``:not`` / ``:contains`` filters, per-row field extraction with the same
optional/default/``_``-scratch semantics as the HTML parser, and the ``..``
parent reference used by definitions such as ``yts.yml``.  Pure and offline:
no network, no database, no file I/O.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from all_togetharr.indexers.cardigann.definition import DefinitionError
from all_togetharr.indexers.cardigann.filters import apply_filters
from all_togetharr.indexers.cardigann.parser import _IMPLICIT_OPTIONAL_FIELDS
from all_togetharr.indexers.cardigann.template import TemplateError, render

__all__ = ["MISSING", "JsonSelectorError", "json_select", "json_value", "parse_json_rows"]

#: Sentinel returned by :func:`json_select` when a selector does not match.
MISSING: Any = object()

_SEGMENT_RE = re.compile(r"^(?P<name>[^\[\]]*?)(?:\[(?P<index>\d+)\])?$")
_FILTER_RE = re.compile(r"^(?P<kind>has|not|contains)\((?P<arg>.*)\)$", re.DOTALL)


class JsonSelectorError(DefinitionError):
    """A JSON selector, field block or response could not be resolved."""


def _normalize_block(block: Any, what: str) -> dict[str, Any]:
    """Accept a plain mapping or a pydantic model; return a mapping."""
    if isinstance(block, Mapping):
        return block
    if hasattr(block, "model_dump"):
        return block.model_dump()
    raise JsonSelectorError(f"{what} must be a mapping or a model, got {type(block).__name__}")


def _split_field_key(raw: str) -> tuple[str, list[str]]:
    """Split a field key into its name and ``|``-separated modifiers."""
    if "|" not in raw:
        return raw, []
    name, modifiers = raw.split("|", 1)
    return name, [m.strip() for m in modifiers.split("|") if m.strip()]


def _split_selector(selector: str) -> tuple[str, list[str]]:
    """Split ``path:filter:filter`` into its path and top-level filters."""
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in selector:
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        if char == ":" and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts[0], parts[1:]


def _resolve_path(root: Any, path: str) -> Any:
    """Resolve a dot path: ``$`` is the root, ``name[0]`` indexes a list."""
    path = path.strip()
    if path.startswith("."):
        path = path[1:]
    if not path:
        return root
    current: Any = root
    for segment in path.split("."):
        match = _SEGMENT_RE.match(segment)
        if match is None:
            return MISSING
        name = match.group("name")
        index = match.group("index")
        if name == "$":
            current = root
        elif name:
            if not isinstance(current, dict) or name not in current:
                return MISSING
            current = current[name]
        if index is not None:
            if not isinstance(current, list):
                return MISSING
            position = int(index)
            if position < 0 or position >= len(current):
                return MISSING
            current = current[position]
    return current


def _serialize(value: Any) -> str:
    try:
        return json.dumps(value)
    except TypeError:
        return str(value)


def _match_filter(target: Any, filter_text: str) -> bool:
    """Evaluate one ``:has``/``:not``/``:contains`` filter against ``target``."""
    match = _FILTER_RE.match(filter_text.strip())
    if match is None:
        raise JsonSelectorError(f"unsupported JSON selector filter: {filter_text!r}")
    kind = match.group("kind")
    arg = match.group("arg")
    if kind == "contains":
        return arg in _serialize(target)
    if kind == "has":
        return json_select(target, arg) is not MISSING
    return json_select(target, arg) is MISSING


def json_select(obj: Any, selector: str) -> Any:
    """Resolve a ``path[:filter]...`` selector against a parsed JSON object.

    Returns the value reached by the path when every filter matches, and
    :data:`MISSING` when the path or any filter does not.
    """
    path, filters = _split_selector(selector)
    value = _resolve_path(obj, path)
    if value is MISSING:
        return MISSING
    for filter_text in filters:
        if not _match_filter(value, filter_text):
            return MISSING
    return value


def _select_rows(obj: Any, rendered: str) -> Any:
    """Resolve a rendered rows selector, filtering per element (Prowlarr).

    The path is resolved first, then every ``:has``/``:not``/``:contains``
    filter is evaluated against each element of the resolved value: a list
    keeps only the elements that pass every filter, and a single object is
    one row when it passes them all and no rows otherwise.  An empty result
    is an empty list, not an error; an unresolvable path stays
    :data:`MISSING`.
    """
    path, filters = _split_selector(rendered)
    value = _resolve_path(obj, path)
    if value is MISSING or not filters:
        return value
    if isinstance(value, list):
        return [item for item in value if all(_match_filter(item, f) for f in filters)]
    if all(_match_filter(value, f) for f in filters):
        return value
    return []


def _stringify(value: Any) -> str:
    """Convert a JSON value to its string form, Prowlarr-style."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return ",".join(_stringify(item) for item in value)
    return _serialize(value)


def json_value(
    obj: Any,
    block: dict,
    variables: dict,
    *,
    language: str | None = None,
    encoding: str = "UTF-8",
    required: bool = True,
    parent: Any = None,
    field: str | None = None,
) -> str | None:
    """Resolve one field block against ``obj`` (Prowlarr ``HandleJsonSelector``).

    ``text`` renders as a template; ``selector`` resolves as a JSON dot path,
    with ``..``-prefixed paths resolving against ``parent`` (the parent row
    object).  ``case`` matches the value exactly, else the ``"*"`` key, and
    renders the mapped template; when neither matches and there is no
    ``"*"`` the resolved value is kept unchanged.  ``filters`` run last.  A
    missing selector returns ``None`` when ``required`` is false and raises
    :class:`JsonSelectorError` naming the selector otherwise.
    """
    block = _normalize_block(block, "field block")
    label = field or "field"

    if "text" in block and block["text"] is not None:
        try:
            result = render(str(block["text"]), variables)
        except TemplateError as exc:
            raise JsonSelectorError(f"{label}: text template: {exc}") from exc
    else:
        if "selector" not in block or block["selector"] is None:
            raise JsonSelectorError(f"{label}: block has neither selector nor text")
        raw_selector = str(block["selector"])
        try:
            raw_selector = render(raw_selector, variables)
        except TemplateError as exc:
            raise JsonSelectorError(f"{label}: selector template: {exc}") from exc
        target = obj
        selector = raw_selector
        if selector.startswith(".."):
            if parent is None:
                raise JsonSelectorError(f"{label}: parent selector {raw_selector!r} has no parent")
            target = parent
            selector = selector[2:]
        if selector.startswith("."):
            selector = selector[1:]
        value = json_select(target, selector)
        if value is MISSING:
            if not required:
                return None
            raise JsonSelectorError(f"{label}: JSON selector {raw_selector!r} did not resolve")
        result = _stringify(value)

    case = block.get("case")
    if case:
        lookup = {str(key): mapped for key, mapped in case.items()}
        if result in lookup:
            result = render(str(lookup[result]), variables)
        elif "*" in lookup:
            result = render(str(lookup["*"]), variables)

    filters = block.get("filters")
    if filters:
        result = apply_filters(result, filters, variables, language=language, encoding=encoding)
    return result


def _row_pairs(
    rows_block: dict,
    obj: Any,
    base_vars: dict,
) -> list[tuple[Any, Any]]:
    """Expand the rows selector/attribute/multiple into ``(row, parent)`` pairs."""
    missing_no_results = bool(
        rows_block.get("missingAttributeEqualsNoResults")
        or rows_block.get("missing_attribute_equals_no_results")
    )
    selector = rows_block.get("selector")
    if selector is not None:
        try:
            rendered = render(str(selector), base_vars)
        except TemplateError as exc:
            raise JsonSelectorError(f"rows selector template: {exc}") from exc
        if not rendered.strip():
            raise JsonSelectorError(f"rows selector {selector!r} renders to an empty string")
        rows_obj = _select_rows(obj, rendered)
    else:
        rows_obj = obj
    if rows_obj is MISSING:
        if missing_no_results:
            return []
        raise JsonSelectorError(f"rows selector {selector!r} did not resolve")
    rows = rows_obj if isinstance(rows_obj, list) else [rows_obj]

    attribute = rows_block.get("attribute")
    multiple = bool(rows_block.get("multiple"))
    pairs: list[tuple[Any, Any]] = []
    for parent in rows:
        if attribute is None:
            pairs.append((parent, parent))
            continue
        attr_value = json_select(parent, str(attribute))
        if attr_value is MISSING:
            if missing_no_results:
                continue
            raise JsonSelectorError(f"rows attribute {str(attribute)!r} did not resolve")
        if multiple:
            items = attr_value if isinstance(attr_value, list) else [attr_value]
            pairs.extend((item, parent) for item in items)
        else:
            pairs.append((attr_value, parent))
    return pairs


def parse_json_rows(
    body: str,
    search_block: dict,
    variables: dict,
    *,
    language: str | None = None,
    encoding: str = "UTF-8",
    source: str | None = None,
) -> list[dict[str, str]]:
    """Parse a JSON response body into one dict per row, in row order.

    ``source`` names the definition the body came from; every
    :class:`JsonSelectorError` is re-raised with it as a prefix.

    Mirrors :func:`all_togetharr.indexers.cardigann.parser.parse_rows` for
    JSON bodies: the ``rows`` block selects the row objects (``count`` can
    short-circuit to no results, ``attribute``/``multiple`` expand each row),
    then every field in definition order resolves against the row object,
    with ``..`` selectors reading the parent row object.  A non-optional
    field that misses drops only its row; ``_``-prefixed fields are scratch
    values kept in the per-row ``.Result`` scope but excluded from the output.
    """
    try:
        return _parse_json_rows(
            body, search_block, variables, language=language, encoding=encoding
        )
    except JsonSelectorError as exc:
        raise JsonSelectorError(f"{source or 'definition'}: {exc}") from exc


def _parse_json_rows(
    body: str,
    search_block: dict,
    variables: dict,
    *,
    language: str | None = None,
    encoding: str = "UTF-8",
) -> list[dict[str, str]]:
    """Do the parsing; errors carry no source prefix."""
    search_block = _normalize_block(search_block, "search block")
    rows_block = _normalize_block(search_block.get("rows") or {}, "rows block")
    fields = search_block.get("fields") or {}

    try:
        obj = json.loads(body)
    except (json.JSONDecodeError, TypeError) as exc:
        raise JsonSelectorError(f"invalid JSON response: {exc}") from exc

    base_vars = dict(variables)
    base_vars["Result"] = {}

    count_block = rows_block.get("count")
    if count_block is not None:
        count_value = json_value(
            obj, count_block, base_vars, language=language, encoding=encoding, required=False
        )
        if count_value is not None and count_value.strip():
            try:
                count = int(count_value)
            except ValueError:
                count = None
            if count is not None and count < 1:
                return []

    pairs = _row_pairs(rows_block, obj, base_vars)

    results: list[dict[str, str]] = []
    for row_obj, parent_obj in pairs:
        row_vars = dict(base_vars)
        row_vars["Result"] = {}
        row_result: dict[str, str] = {}
        dropped = False
        for raw_name, raw_block in fields.items():
            field_name, modifiers = _split_field_key(str(raw_name))
            field_block = _normalize_block(raw_block, f"field {raw_name!r} block")
            optional = (
                bool(field_block.get("optional"))
                or "optional" in modifiers
                or field_name in _IMPLICIT_OPTIONAL_FIELDS
            )

            try:
                value = json_value(
                    row_obj,
                    field_block,
                    row_vars,
                    language=language,
                    encoding=encoding,
                    required=not optional,
                    parent=parent_obj,
                    field=str(raw_name),
                )
            except JsonSelectorError:
                dropped = True
                break

            if optional and (value is None or not str(value).strip()):
                try:
                    default = render(str(field_block.get("default") or ""), row_vars)
                except TemplateError as exc:
                    raise JsonSelectorError(f"field {raw_name!r}: default template: {exc}") from exc
                if not default.strip():
                    row_vars["Result"][field_name] = ""
                    continue
                value = default

            value = str(value)
            row_vars["Result"][field_name] = value
            if not field_name.startswith("_"):
                row_result[field_name] = value

        if not dropped:
            results.append(row_result)

    return results
