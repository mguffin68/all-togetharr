"""Selector engine: CSS selection and ``SelectorBlock`` application.

Pure and offline: an HTML body (``str`` or ``bytes``) is parsed once into a
lenient ``lxml`` tree wrapped in :class:`Document`, and any number of CSS
selectors can then be run over it.  :func:`apply_block` implements
``CardigannBase.MatchSelector`` for one :class:`SelectorBlock` (``text`` /
``selector`` / ``attribute`` / ``remove`` / ``case`` / ``optional`` /
``default``) and always returns ``str | None``, never an element.

``remove`` is a CSS selector list, not a regex: the elements it matches
inside the field element are deleted from a copy of that element (so the
shared document is never mutated) before the text is read, which is
Prowlarr's ``HandleSelector``.  It does not apply to ``text`` blocks, which
have no element to select from.

A block's ``filters`` run after extraction, ``remove`` and ``case`` and
before the optional/default decision (Prowlarr's ``HandleSelector``): a
filter that fails (an unparseable ``dateparse``) yields ``""``, and an
optional block then falls back to its ``default``.

Sugar is translated before compiling, exactly once:

* ``:contains(x)`` is rewritten to soupsieve's ``:-soup-contains(x)``.  The
  rewrite is a literal replacement of ``:contains(``, so an argument
  containing quotes or brackets and several ``:contains()`` in one selector
  are all handled.
* ``:root`` is stripped and the selection restarts from the document, which
  is Prowlarr's rule for definitions that anchor a selector with ``:root``.

Failures are typed: :class:`SelectorError` (a ``DefinitionError``, and thus a
``ValueError``) names the offending selector and, when the caller passes
``field=``, the field too.
"""

from __future__ import annotations

import codecs
import copy
import re
import warnings
from functools import lru_cache
from typing import Any

import soupsieve
from bs4 import BeautifulSoup
from bs4.element import Tag

from .definition import DefinitionError, SelectorBlock
from .filters import apply_filters
from .template import TemplateError, render

__all__ = ["Document", "SelectorError", "apply_block", "parse_document"]


class SelectorError(DefinitionError):
    """An uncompilable selector, an unparseable body or a malformed block.

    The message names the offending selector and, where known, the field.
    """


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------


def _decode(text: str | bytes, encoding: str) -> str:
    """Decode ``text`` with ``encoding``, tolerating a BOM.

    A ``str`` body is already decoded, so ``encoding`` is ignored for it; a
    ``bytes`` body is decoded with ``encoding`` (never the page's own
    declaration) and invalid bytes are replaced rather than raising.
    """
    if isinstance(text, (bytes, bytearray, memoryview)):
        try:
            decoded = codecs.decode(bytes(text), encoding, errors="replace")
        except LookupError as exc:
            raise SelectorError(f"document: unknown encoding {encoding!r}: {exc}") from exc
    else:
        decoded = text
    return decoded.removeprefix("\ufeff")


class Document:
    """A parsed response body: parse once, select many times."""

    __slots__ = ("_soup",)

    def __init__(self, soup: BeautifulSoup) -> None:
        self._soup = soup

    @property
    def soup(self) -> BeautifulSoup:
        """The underlying BeautifulSoup tree (shared by every field)."""
        return self._soup

    def select_all(self, css: str) -> list[Tag]:
        """Return every element matching ``css``; raise on a bad selector."""
        return _select_all(self, css)

    def select_one(self, css: str) -> Tag | None:
        """Return the first element matching ``css``, or ``None``."""
        found = _select_all(self, css)
        return found[0] if found else None

    def __len__(self) -> int:
        return len(self._soup.find_all(True))

    def __repr__(self) -> str:
        return f"Document({len(self)} elements)"


def parse_document(text: str | bytes, *, encoding: str = "UTF-8") -> Document:
    """Parse an HTML body leniently into a :class:`Document`.

    ``encoding`` overrides any declaration in the page (``UTF-8`` by
    default) and a leading BOM is dropped.  A body that is not HTML at all
    is not an error: BeautifulSoup recovers and the document has no matching
    elements, so selectors simply return nothing.
    """
    decoded = _decode(text, encoding)
    with warnings.catch_warnings():
        # BeautifulSoup warns when a body looks like a filename or URL, and
        # when XML is parsed as HTML.  Both are expected for scraped pages.
        warnings.simplefilter("ignore")
        try:
            soup = BeautifulSoup(decoded, "lxml")
        except Exception as exc:  # pragma: no cover - lxml is very forgiving
            raise SelectorError(f"document: cannot parse body: {exc}") from exc
    return Document(soup)


# --------------------------------------------------------------------------
# Selection
# --------------------------------------------------------------------------


def _split_quoted(css: str) -> list[tuple[bool, str]]:
    """Split ``css`` into ``(is_string, text)`` segments.

    A quoted string (``"..."`` or ``'...'``) is one segment, and a
    backslash inside it escapes the next character, so ``"...\\\"..."``
    stays one string.  Outside a string a backslash escapes the next
    character too, so the ``\\\"`` of a YAML plain scalar (``=\\\"...\"]``)
    is not mistaken for the start of a string.
    """
    segments: list[tuple[bool, str]] = []
    plain_start = 0
    i = 0
    while i < len(css):
        char = css[i]
        if char == "\\":
            i += 2
        elif char in "\"'":
            j = i + 1
            while j < len(css) and css[j] != char:
                j += 2 if css[j] == "\\" else 1
            end = min(j + 1, len(css))
            segments.append((False, css[plain_start:i]))
            segments.append((True, css[i:end]))
            i = plain_start = end
        else:
            i += 1
    segments.append((False, css[plain_start:]))
    return segments


def _prepare(css: str) -> tuple[str, bool]:
    """Translate Cardigann sugar; return ``(selector, restarts_from_root)``."""
    if not isinstance(css, str):
        raise SelectorError(f"selector {css!r}: selector must be a string")
    translated = css.replace(":contains(", ":-soup-contains(")
    root = ":root" in translated
    if root:
        translated = translated.replace(":root", "").strip()
        # ``:root > div`` loses its anchor, and the leading combinator is
        # stripped with it, so the rest is searched from the document.  No
        # fixture combines ``:root`` with a combinator; this is Prowlarr's
        # approximation, not a redesign.
        while translated[:1] in (">", "+", "~"):
            translated = translated[1:].strip()
    if root and not translated:
        # A selector that is only ``:root`` strips to nothing; soupsieve
        # cannot compile the empty string, so keep the anchor.
        translated = ":root"
    # The attribute rewrites run only outside quoted strings: a
    # ``:contains("[x=1]")`` argument is literal text, not an attribute
    # selector.  Rule 4 (YAML plain scalars leaving ``=\"...\"]``) sees
    # the whole unquoted segment, where its own ``\"`` never opens a
    # string, while ``:contains("...=\"x\"]...")`` is inside one and is
    # left alone.
    parts: list[str] = []
    for is_string, text in _split_quoted(translated):
        if not is_string:
            # Rewrite ``=\"...\"]`` to a quoted value.
            text = re.sub(r'([~|^$*]?=)\\"([^"\]]*)\\"\]', r'\1"\2"]', text)
            # Quote unquoted attribute values that are not CSS
            # identifiers (``[border=1]`` -> ``[border="1"]``).
            text = re.sub(r'\[([\w-]+)([~|^$*]?=)([^\]"\'\s]+)\]', r'[\1\2"\3"]', text)
        parts.append(text)
    translated = "".join(parts)
    return translated, root


@lru_cache(maxsize=512)
def _compile(translated: str) -> Any:
    """Compile an already-translated selector, caching it across documents."""
    try:
        return soupsieve.compile(translated, flags=soupsieve.NOSTRICT)
    except Exception as exc:
        raise SelectorError(f"selector {translated!r}: {exc}") from exc


def _document_of(scope: Any) -> Any:
    """Return the whole document (the soup) containing ``scope``."""
    if isinstance(scope, Document):
        return scope.soup
    current = scope
    while True:
        parent = getattr(current, "parent", None)
        if parent is None:
            return current
        current = parent


def _container(scope: Document | Tag) -> Any:
    return scope.soup if isinstance(scope, Document) else scope


def _self_matches(scope: Document | Tag, compiled: Any) -> bool:
    """Whether the scope element itself matches (Prowlarr's ``dom.Matches``)."""
    if isinstance(scope, Document):
        return False
    try:
        return soupsieve.match(compiled, scope)
    except Exception:
        return False


def _select_all(scope: Document | Tag, css: str) -> list[Tag]:
    translated, root = _prepare(css)
    container = _document_of(scope) if root else _container(scope)
    compiled = _compile(translated)
    try:
        matches = list(soupsieve.select(compiled, container))
    except SelectorError:
        raise
    except Exception as exc:
        raise SelectorError(f"selector {css!r}: {exc}") from exc
    # Prowlarr tests the scope element itself first: a field selector may
    # match the row it is applied to, which ``select`` never returns.
    if not root and _self_matches(scope, compiled):
        matches.insert(0, scope)
    return matches


# --------------------------------------------------------------------------
# SelectorBlock application
# --------------------------------------------------------------------------


def _render(template: str, variables: dict[str, Any], label: str) -> str:
    try:
        return render(template, variables)
    except TemplateError as exc:
        raise SelectorError(f"field {label}: template {template!r}: {exc}") from exc


def _text_of(element: Tag, attribute: str | None) -> str | None:
    if attribute is None:
        return element.get_text()
    value = element.get(attribute)
    if isinstance(value, list):
        return " ".join(value)
    return value


def _strip_removed(element: Tag, css: str, label: str) -> Tag:
    """Return a copy of ``element`` with the ``css`` matches deleted.

    ``remove`` is a selector list (``52pt.yml:180``
    ``a, b, font, img, span``), applied to a copy so the shared document is
    never mutated for the next field.
    """
    clone = copy.copy(element)
    translated, _root = _prepare(css)
    try:
        matches = soupsieve.select(_compile(translated), clone)
    except SelectorError as exc:
        raise SelectorError(f"field {label}: remove {css!r}: {exc}") from exc
    for match in matches:
        match.decompose()
    return clone


def _case_matches(scope: Document | Tag, css: str) -> bool:
    """Whether case key ``css`` matches in the row/scope (itself included)."""
    translated, root = _prepare(css)
    container = _document_of(scope) if root else _container(scope)
    try:
        compiled = _compile(translated)
        if soupsieve.select(compiled, container):
            return True
    except SelectorError:
        return False
    return not root and _self_matches(scope, compiled)


def _apply_case(
    scope: Document | Tag,
    value: str,
    case: dict[Any, Any],
    variables: dict[str, Any],
    label: str,
) -> str:
    """Map ``value`` through the block's ``case`` rules.

    A case key is a selector matched inside the row (``wihd.yml``:
    ``:contains("Films"):contains("1080p")``, ``torrent9.yml``:
    ``i[class="fa fa-video-camera"]``) or, failing that, a literal compared
    (case-insensitively) with the extracted value.  ``"*"`` is the
    definitions' catch-all and only applies when nothing else matched.  Keys
    are tried in definition order, so the corpus's more specific keys win.
    """
    for key, mapped in case.items():
        if str(key).strip() == "*":
            continue
        if _case_matches(scope, str(key)):
            return _render(str(mapped), variables, label)
    for key, mapped in case.items():
        if str(key).strip() == "*":
            continue
        if value.strip().casefold() == str(key).strip().casefold():
            return _render(str(mapped), variables, label)
    for key, mapped in case.items():
        if str(key).strip() == "*":
            return _render(str(mapped), variables, label)
    return value


def apply_block(
    scope: Document | Tag,
    block: SelectorBlock | dict[str, Any],
    variables: dict[str, Any] | None = None,
    *,
    field: str | None = None,
    language: str | None = None,
    encoding: str = "UTF-8",
) -> str | None:
    """Apply one :class:`SelectorBlock` to ``scope``; return ``str | None``.

    ``text`` wins over ``selector``: it is rendered as a template and then
    goes through the ``case`` path (Prowlarr's ``MatchSelector``).
    Otherwise ``selector`` is rendered, compiled and run over ``scope``
    (the scope element itself included); ``attribute`` is read from the
    first match, else its own text.  ``remove`` deletes the elements it
    selects from a copy of that first match before the text is read, and is
    ignored for ``text`` blocks.  A block with only a ``case`` (``wihd.yml``'s
    ``downloadvolumefactor``) starts from an empty value and lets the case
    selectors decide.  ``filters`` run on the extracted value after ``case``
    and before the optional/default decision, with ``encoding`` and
    ``language`` threaded to the field filters.  A miss is a selector that
    matches nothing or an ``attribute`` missing from the matched element:
    it returns ``default`` when the block is ``optional`` (``""`` when
    there is no default) and ``None`` when it is not, so the caller can
    drop the row.  A hit whose value is empty (an element that matches
    with no text, or a filter that failed) is not a miss: an optional
    block returns its ``default`` chain and a required one returns ``""``,
    so the row is kept with an empty value.
    """
    if isinstance(block, dict):
        block = SelectorBlock.model_validate(block)
    variables = variables if variables is not None else {}
    label = field or block.selector or (str(block.text) if block.text is not None else "<block>")
    value: str | None = None
    hit = False

    if block.text is not None:
        value = _render(str(block.text), variables, label)
        hit = True
    elif block.selector is None:
        if not block.case:
            raise SelectorError(f"field {label}: block has neither selector nor text")
        value = ""
        hit = True
    else:
        css = _render(block.selector, variables, label)
        try:
            elements = _select_all(scope, css)
        except SelectorError as exc:
            raise SelectorError(f"field {label}: {exc}") from exc
        if elements:
            hit = True
            element = elements[0]
            if block.remove is not None:
                element = _strip_removed(element, block.remove, label)
            value = _text_of(element, block.attribute)

    if not hit or value is None:
        # A miss: no element matched, or the attribute is missing from the
        # matched element.  Only a miss can drop a required row.
        if block.optional:
            if block.default is not None:
                return _render(str(block.default), variables, label)
            return ""
        return None

    # A hit: case, then filters, then the optional/default decision.
    if block.case:
        value = _apply_case(scope, value, block.case, variables, label)
    value = value.strip()
    if block.filters:
        try:
            value = apply_filters(
                value, block.filters, variables, encoding=encoding, language=language
            )
        except DefinitionError as exc:
            raise DefinitionError(f"field {label}: {exc}") from exc

    if value:
        return value
    if block.optional:
        if block.default is not None:
            return _render(str(block.default), variables, label)
        return ""
    # A required field whose value is empty (matched with no text, or a
    # filter that failed) keeps its row with an empty value.
    return value
