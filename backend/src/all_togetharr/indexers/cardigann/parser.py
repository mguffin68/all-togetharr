"""HTML result-page parser for Cardigann definitions.

Pure and offline: parses an HTML result page into one dict per row, in row
order, using the shared ``selectors`` and ``template`` helpers.  No network,
no database, no file I/O.  JSON bodies are out of scope (Task 116b).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from all_togetharr.indexers.cardigann.definition import DefinitionError
from all_togetharr.indexers.cardigann.selector import (
    apply_block,
    parse_document,
)
from all_togetharr.indexers.cardigann.template import TemplateError, render

__all__ = ["parse_rows"]

# Prowlarr's ``CardigannBase.OptionalFields``: these field names are optional
# regardless of what the definition says, so a miss never drops the row.
_IMPLICIT_OPTIONAL_FIELDS = frozenset(
    {
        "imdb",
        "imdbid",
        "tmdbid",
        "rageid",
        "tvdbid",
        "tvmazeid",
        "traktid",
        "doubanid",
        "poster",
        "banner",
        "description",
        "genre",
    }
)


def _normalize_search_block(search_block: Any) -> dict[str, Any]:
    """Accept a plain mapping or a ``SearchBlock`` model; return a mapping."""
    if isinstance(search_block, Mapping):
        return search_block
    if hasattr(search_block, "model_dump"):
        return search_block.model_dump()
    raise TypeError(
        f"search_block must be a mapping or a pydantic model, got {type(search_block).__name__}"
    )


def _normalize_field_block(field_block: Any) -> dict[str, Any]:
    """Accept a mapping or a ``SelectorBlock`` model; return a mapping."""
    if isinstance(field_block, Mapping):
        return field_block
    if hasattr(field_block, "model_dump"):
        return field_block.model_dump()
    raise TypeError(
        f"field block must be a mapping or a pydantic model, got {type(field_block).__name__}"
    )


def _merge_after(rows: list[Any], after: int) -> list[Any]:
    """Merge each row with the ``after`` following rows, as Prowlarr does.

    The following rows' child nodes are appended into the current row and
    those rows are removed from the list; the kept row is then followed by
    the row after the absorbed block.
    """
    merged: list[Any] = []
    index = 0
    while index < len(rows):
        row = rows[index]
        following = rows[index + 1 : index + 1 + after]
        for extra in following:
            for child in list(extra.children):
                row.append(child)
        index += 1 + len(following)
        merged.append(row)
    return merged


def _split_field_key(raw: str) -> tuple[str, list[str]]:
    """Split a field key into its name and ``|``-separated modifiers."""
    if "|" not in raw:
        return raw, []
    name, modifiers = raw.split("|", 1)
    return name, [m.strip() for m in modifiers.split("|") if m.strip()]


def parse_rows(
    body: str,
    search_block: dict,
    variables: dict,
    *,
    language: str | None = None,
    encoding: str = "UTF-8",
    source: str | None = None,
) -> list[dict[str, str]]:
    """Parse an HTML result page into one dict per row.

    Args:
        body: raw HTML of the result page.
        search_block: the definition's ``search:`` block (a mapping, or the
            ``SearchBlock`` model from the definition loader).
        variables: template variables (``Config``, ``Keywords``, ...).
        language: the definition's ``language``, threaded into every field
            block so language-aware filters (``dateparse`` month and weekday
            names) use it; ``None`` means English.
        encoding: the definition's ``encoding``, used to decode a ``bytes``
            body and threaded into the text-encoding filters.
        source: the definition's id or file name, used only to name errors.

    Returns:
        One dict per row, in row order.  Field names starting with ``_`` are
        scratch values: kept in the per-row ``Result`` scope but never in the
        returned dict.  A row whose non-optional field misses is dropped; a
        field that is hit but empty (a failed filter, an element with no
        text) keeps the row with an empty value.  When the rows block carries
        a ``dateheaders`` block, each kept row is assigned the date of the
        nearest preceding header row (its previous siblings, then its
        parent's previous siblings), overriding any ``date`` field; a row
        with no matching header is dropped unless the block is ``optional``.
    """
    block = _normalize_search_block(search_block)
    rows_block = block.get("rows") or {}
    fields = block.get("fields") or {}
    name = source or "definition"

    document = parse_document(body, encoding=encoding)
    rows_selector_raw = rows_block.get("selector")
    if not rows_selector_raw:
        raise DefinitionError(f"{name}: search block has no rows.selector")
    try:
        rows_selector = render(str(rows_selector_raw), variables)
    except TemplateError as exc:
        raise DefinitionError(f"{name}: rows selector template: {exc}") from exc
    if not rows_selector.strip():
        raise DefinitionError(f"{name}: rows selector renders to an empty string")
    rows = list(document.select_all(rows_selector))

    after = rows_block.get("after")
    if isinstance(after, int) and not isinstance(after, bool) and after > 0:
        rows = _merge_after(rows, after)

    results: list[dict[str, str]] = []
    for row in rows:
        row_vars = dict(variables)
        row_vars["Result"] = {}
        result: dict[str, str] = {}
        dropped = False
        for raw_name, field_block in fields.items():
            field_block = _normalize_field_block(field_block)
            field_name, modifiers = _split_field_key(str(raw_name))
            optional = (
                bool(field_block.get("optional"))
                or "optional" in modifiers
                or field_name in _IMPLICIT_OPTIONAL_FIELDS
            )

            value = apply_block(
                row,
                field_block,
                row_vars,
                field=str(raw_name),
                language=language,
                encoding=encoding,
            )
            if optional and (value is None or not str(value).strip()):
                try:
                    default = render(str(field_block.get("default") or ""), row_vars)
                except TemplateError as exc:
                    raise DefinitionError(
                        f"field {raw_name!r}: default template: {exc}"
                    ) from exc
                if not str(default).strip():
                    row_vars["Result"][field_name] = ""
                    continue
                value = default
            elif value is None:
                dropped = True
                break

            value = str(value)
            row_vars["Result"][field_name] = value
            if not field_name.startswith("_"):
                result[field_name] = value

        dh_block = rows_block.get("dateheaders") or rows_block.get("date_headers")
        if not dropped and dh_block:
            dh_block = _normalize_field_block(dh_block)
            optional = bool(dh_block.get("optional"))
            # ``optional`` is the caller's decision, not an apply_block one:
            # a miss must come back as ``None`` so the row can be kept or dropped.
            dh_block = {k: v for k, v in dh_block.items() if k != "optional"}
            prev = row.find_previous_sibling()
            if prev is None and row.parent is not None:
                prev = row.parent.find_previous_sibling()
            date_value = None
            while prev is not None:
                date_value = apply_block(
                    prev,
                    dh_block,
                    row_vars,
                    field="dateheaders",
                    language=language,
                    encoding=encoding,
                )
                if date_value is not None:
                    break
                nxt = prev.find_previous_sibling()
                if nxt is None and prev.parent is not None:
                    nxt = prev.parent.find_previous_sibling()
                prev = nxt
            if date_value is not None:
                result["date"] = date_value
            elif not optional:
                dropped = True

        if not dropped:
            results.append(result)

    return results
