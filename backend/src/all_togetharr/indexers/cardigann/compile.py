"""Compile-check a Cardigann definition: prove every construct is supported.

`compile_definition` walks a definition file and returns one `Finding` per
unsupported or broken construct.  It collects every problem; it never stops
at the first one.  A definition that fails `load_definition` yields exactly
one `Finding(construct="load")` and nothing else.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from all_togetharr.indexers.cardigann import filters as filters_module
from all_togetharr.indexers.cardigann import selector as selector_module
from all_togetharr.indexers.cardigann import template as template_module
from all_togetharr.indexers.cardigann.definition import DefinitionError, load_definition

__all__ = ["NEWZNAB_CATEGORY_NAMES", "Finding", "compile_definition"]


@dataclass(frozen=True)
class Finding:
    source: str  # the file name, e.g. "1337x.yml"
    path: str  # dotted field path, e.g. "search.rows.dateheaders.selector"
    construct: str  # load|template|selector|filter|setting_type|category|login_method|response_type
    message: str


# The 71 category names from the v11 schema's definitions.IndexerCategories.enum.
NEWZNAB_CATEGORY_NAMES = frozenset(
    {
        "Console",
        "Console/NDS",
        "Console/PSP",
        "Console/Wii",
        "Console/XBox",
        "Console/XBox 360",
        "Console/Wiiware",
        "Console/XBox 360 DLC",
        "Console/PS3",
        "Console/Other",
        "Console/3DS",
        "Console/PS Vita",
        "Console/WiiU",
        "Console/XBox One",
        "Console/PS4",
        "Movies",
        "Movies/Foreign",
        "Movies/Other",
        "Movies/SD",
        "Movies/HD",
        "Movies/UHD",
        "Movies/BluRay",
        "Movies/3D",
        "Movies/DVD",
        "Movies/WEB-DL",
        "Audio",
        "Audio/MP3",
        "Audio/Video",
        "Audio/Audiobook",
        "Audio/Lossless",
        "Audio/Other",
        "Audio/Foreign",
        "PC",
        "PC/0day",
        "PC/ISO",
        "PC/Mac",
        "PC/Mobile-Other",
        "PC/Games",
        "PC/Mobile-iOS",
        "PC/Mobile-Android",
        "TV",
        "TV/WEB-DL",
        "TV/Foreign",
        "TV/SD",
        "TV/HD",
        "TV/UHD",
        "TV/Other",
        "TV/Sport",
        "TV/Anime",
        "TV/Documentary",
        "XXX",
        "XXX/DVD",
        "XXX/WMV",
        "XXX/XviD",
        "XXX/x264",
        "XXX/UHD",
        "XXX/Pack",
        "XXX/ImageSet",
        "XXX/Other",
        "XXX/SD",
        "XXX/WEB-DL",
        "Books",
        "Books/Mags",
        "Books/EBook",
        "Books/Comics",
        "Books/Technical",
        "Books/Other",
        "Books/Foreign",
        "Other",
        "Other/Misc",
        "Other/Hashed",
    }
)

_SETTING_TYPES = frozenset(
    {
        "info",
        "text",
        "password",
        "checkbox",
        "select",
        "info_category_8000",
        "info_cookie",
        "info_flaresolverr",
        "info_useragent",
    }
)

_LOGIN_METHODS = frozenset({"form", "post", "cookie", "get", "oneurl"})


def _stringify_keys(value: Any) -> Any:
    """Recursively stringify mapping keys (YAML 1.1 turns `yes`/`on` into bools)."""
    if isinstance(value, Mapping):
        return {str(k): _stringify_keys(v) for k, v in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [_stringify_keys(v) for v in value]
    return value


def _get(value: Any, key: str) -> Any:
    if isinstance(value, Mapping):
        return value.get(key)
    return None


def _walk_strings(value: Any, path: str, out: list[tuple[str, str]]) -> None:
    """Collect (path, string) for every string value containing `{{`."""
    if isinstance(value, Mapping):
        for k, v in value.items():
            child = f"{path}.{k}" if path else str(k)
            _walk_strings(v, child, out)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _walk_strings(v, f"{path}[{i}]", out)
    elif isinstance(value, str) and "{{" in value:
        out.append((path, value))


def _check_templates(raw: dict[str, Any], source: str) -> list[Finding]:
    findings: list[Finding] = []
    strings: list[tuple[str, str]] = []
    _walk_strings(raw, "", strings)
    for path, text in strings:
        try:
            template_module._parse(text)
        except template_module.TemplateError as exc:
            findings.append(Finding(source, path, "template", str(exc)))
    return findings


def _setting_defaults(raw: dict[str, Any]) -> dict[str, str]:
    defaults: dict[str, str] = {}
    settings = raw.get("settings")
    if isinstance(settings, list):
        for setting in settings:
            if isinstance(setting, Mapping):
                name = setting.get("name")
                if isinstance(name, str):
                    default = setting.get("default")
                    defaults[name] = "" if default is None else str(default)
    return defaults


def _render_context(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "Config": _setting_defaults(raw),
        "Keywords": "",
        "Query": {},
        "Result": {},
        "Today": {"Year": "2026"},
    }


def _response_types(raw: dict[str, Any]) -> list[tuple[str, Any]]:
    """Collect (path, type) for `search.response.type` and every `search.paths[*].response.type`."""
    out: list[tuple[str, Any]] = []
    search = raw.get("search")
    if not isinstance(search, Mapping):
        return out
    response = search.get("response")
    if isinstance(response, Mapping) and "type" in response:
        out.append(("search.response.type", response.get("type")))
    paths = search.get("paths")
    if isinstance(paths, list):
        for i, block in enumerate(paths):
            resp = _get(block, "response")
            if isinstance(resp, Mapping) and "type" in resp:
                out.append((f"search.paths[{i}].response.type", resp.get("type")))
    return out


def _is_json_response(raw: dict[str, Any]) -> bool:
    return any(t == "json" for _path, t in _response_types(raw))


def _collect_selectors(raw: dict[str, Any]) -> list[tuple[str, str]]:
    """Collect (path, css) for every CSS selector in the definition."""
    out: list[tuple[str, str]] = []
    login = raw.get("login")
    if isinstance(login, Mapping):
        if isinstance(login.get("form"), str):
            out.append(("login.form", login["form"]))
        test = login.get("test")
        if isinstance(test, Mapping) and isinstance(test.get("selector"), str):
            out.append(("login.test.selector", test["selector"]))
        errors = login.get("error")
        if isinstance(errors, list):
            for i, err in enumerate(errors):
                if isinstance(err, Mapping) and isinstance(err.get("selector"), str):
                    out.append((f"login.error[{i}].selector", err["selector"]))
        for key in ("selectorinputs", "getselectorinputs"):
            inputs = login.get(key)
            if isinstance(inputs, Mapping):
                for name, spec in inputs.items():
                    if isinstance(spec, Mapping) and isinstance(spec.get("selector"), str):
                        out.append((f"login.{key}.{name}.selector", spec["selector"]))
    download = raw.get("download")
    if isinstance(download, Mapping):
        selectors = download.get("selectors")
        if isinstance(selectors, list):
            for i, spec in enumerate(selectors):
                if isinstance(spec, Mapping) and isinstance(spec.get("selector"), str):
                    out.append((f"download.selectors[{i}].selector", spec["selector"]))
        infohash = download.get("infohash")
        if isinstance(infohash, Mapping):
            for part in ("hash", "title"):
                spec = infohash.get(part)
                if isinstance(spec, Mapping) and isinstance(spec.get("selector"), str):
                    out.append((f"download.infohash.{part}.selector", spec["selector"]))
    search = raw.get("search")
    if isinstance(search, Mapping) and not _is_json_response(raw):
        rows = search.get("rows")
        if isinstance(rows, Mapping):
            if isinstance(rows.get("selector"), str):
                out.append(("search.rows.selector", rows["selector"]))
            dateheaders = rows.get("dateheaders")
            if isinstance(dateheaders, Mapping) and isinstance(dateheaders.get("selector"), str):
                out.append(("search.rows.dateheaders.selector", dateheaders["selector"]))
            count = rows.get("count")
            if isinstance(count, Mapping) and isinstance(count.get("selector"), str):
                out.append(("search.rows.count.selector", count["selector"]))
        fields = search.get("fields")
        if isinstance(fields, Mapping):
            for name, spec in fields.items():
                if not isinstance(spec, Mapping):
                    continue
                if isinstance(spec.get("selector"), str):
                    out.append((f"search.fields.{name}.selector", spec["selector"]))
                if isinstance(spec.get("remove"), str):
                    out.append((f"search.fields.{name}.remove", spec["remove"]))
                case = spec.get("case")
                if isinstance(case, Mapping):
                    for css in case:
                        out.append((f"search.fields.{name}.case.{css}", str(css)))
    return out


def _check_selectors(raw: dict[str, Any], source: str) -> list[Finding]:
    findings: list[Finding] = []
    context = _render_context(raw)
    for path, css in _collect_selectors(raw):
        rendered = css
        if "{{" in css:
            try:
                rendered = template_module.render(css, context)
            except template_module.TemplateError as exc:
                # An unparseable template is already reported once by
                # `_check_templates`; do not repeat it here.
                try:
                    template_module._parse(css)
                except template_module.TemplateError:
                    continue
                findings.append(Finding(source, path, "template", str(exc)))
                continue
        try:
            translated, _root = selector_module._prepare(rendered)
            selector_module._compile(translated)
        except selector_module.SelectorError as exc:
            findings.append(Finding(source, path, "selector", str(exc)))
    return findings


def _check_filter_list(
    value: Any, path: str, source: str, findings: list[Finding]
) -> None:
    if not isinstance(value, list):
        return
    try:
        filters_module.compile_filters(value, source=source)
    except DefinitionError as exc:
        findings.append(Finding(source, path, "filter", str(exc)))


def _check_filters(raw: dict[str, Any], source: str) -> list[Finding]:
    findings: list[Finding] = []
    login = raw.get("login")
    if isinstance(login, Mapping):
        for key in ("selectorinputs", "getselectorinputs"):
            inputs = login.get(key)
            if isinstance(inputs, Mapping):
                for name, spec in inputs.items():
                    if isinstance(spec, Mapping):
                        _check_filter_list(
                            spec.get("filters"), f"login.{key}.{name}.filters", source, findings
                        )
    download = raw.get("download")
    if isinstance(download, Mapping):
        selectors = download.get("selectors")
        if isinstance(selectors, list):
            for i, spec in enumerate(selectors):
                if isinstance(spec, Mapping):
                    _check_filter_list(
                        spec.get("filters"), f"download.selectors[{i}].filters", source, findings
                    )
        infohash = download.get("infohash")
        if isinstance(infohash, Mapping):
            for part in ("hash", "title"):
                spec = infohash.get(part)
                if isinstance(spec, Mapping):
                    _check_filter_list(
                        spec.get("filters"),
                        f"download.infohash.{part}.filters",
                        source,
                        findings,
                    )
    search = raw.get("search")
    if isinstance(search, Mapping):
        rows = search.get("rows")
        if isinstance(rows, Mapping):
            row_filters = rows.get("filters")
            if isinstance(row_filters, list):
                try:
                    filters_module.compile_row_filters(row_filters, source=source)
                except DefinitionError as exc:
                    findings.append(Finding(source, "search.rows.filters", "filter", str(exc)))
            dateheaders = rows.get("dateheaders")
            if isinstance(dateheaders, Mapping):
                _check_filter_list(
                    dateheaders.get("filters"), "search.rows.dateheaders.filters", source, findings
                )
            count = rows.get("count")
            if isinstance(count, Mapping):
                _check_filter_list(
                    count.get("filters"), "search.rows.count.filters", source, findings
                )
        _check_filter_list(
            search.get("keywordsfilters"), "search.keywordsfilters", source, findings
        )
        fields = search.get("fields")
        if isinstance(fields, Mapping):
            for name, spec in fields.items():
                if isinstance(spec, Mapping):
                    _check_filter_list(
                        spec.get("filters"), f"search.fields.{name}.filters", source, findings
                    )
    return findings


def _check_settings(raw: dict[str, Any], source: str) -> list[Finding]:
    findings: list[Finding] = []
    settings = raw.get("settings")
    if isinstance(settings, list):
        for i, setting in enumerate(settings):
            if not isinstance(setting, Mapping):
                continue
            setting_type = setting.get("type")
            if not isinstance(setting_type, str) or setting_type not in _SETTING_TYPES:
                findings.append(
                    Finding(
                        source,
                        f"settings[{i}].type",
                        "setting_type",
                        f"unsupported setting type {setting_type!r}",
                    )
                )
    return findings


def _check_categories(raw: dict[str, Any], source: str) -> list[Finding]:
    findings: list[Finding] = []
    caps = raw.get("caps")
    if not isinstance(caps, Mapping):
        return findings
    mappings = caps.get("categorymappings")
    if isinstance(mappings, list):
        for i, mapping in enumerate(mappings):
            if not isinstance(mapping, Mapping):
                continue
            cat = mapping.get("cat")
            if cat not in NEWZNAB_CATEGORY_NAMES:
                findings.append(
                    Finding(
                        source,
                        f"caps.categorymappings[{i}].cat",
                        "category",
                        f"unknown category {cat!r}",
                    )
                )
    categories = caps.get("categories")
    if isinstance(categories, Mapping):
        for cat_id, name in categories.items():
            if name not in NEWZNAB_CATEGORY_NAMES:
                findings.append(
                    Finding(
                        source,
                        f"caps.categories.{cat_id}",
                        "category",
                        f"unknown category {name!r}",
                    )
                )
    return findings


def _check_login_method(raw: dict[str, Any], source: str) -> list[Finding]:
    login = raw.get("login")
    if not isinstance(login, Mapping):
        return []
    method = login.get("method")
    if method is None:
        return []
    if not isinstance(method, str) or method not in _LOGIN_METHODS:
        return [
            Finding(source, "login.method", "login_method", f"unsupported login method {method!r}")
        ]
    return []


def _check_response_type(raw: dict[str, Any], source: str) -> list[Finding]:
    findings: list[Finding] = []
    for path, response_type in _response_types(raw):
        if response_type is None or response_type == "json":
            continue
        findings.append(
            Finding(
                source,
                path,
                "response_type",
                f"unsupported response type {response_type!r}",
            )
        )
    return findings


def compile_definition(path: str | Path) -> list[Finding]:
    """Check a Cardigann definition file and return every unsupported construct."""
    p = Path(path)
    source = p.name
    try:
        load_definition(p)
    except Exception as exc:  # noqa: BLE001 - any load failure is one finding
        return [Finding(source, "", "load", f"{type(exc).__name__}: {exc}")]
    raw = _stringify_keys(yaml.safe_load(p.read_text(encoding="utf-8")))
    if not isinstance(raw, Mapping):
        return [Finding(source, "", "load", "definition is not a YAML mapping")]
    raw = dict(raw)
    findings: list[Finding] = []
    findings.extend(_check_templates(raw, source))
    findings.extend(_check_settings(raw, source))
    findings.extend(_check_categories(raw, source))
    findings.extend(_check_login_method(raw, source))
    findings.extend(_check_response_type(raw, source))
    findings.extend(_check_selectors(raw, source))
    findings.extend(_check_filters(raw, source))
    return findings
