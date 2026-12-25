"""Prowlarr Cardigann definition (schema v11) models and loader.

Pure and network-free: loads a definition from a ``.yml`` file or from text
into typed Pydantic v2 models. Malformed definitions raise :class:`DefinitionError`
whose message is always ``<source>: <field path>: <problem>``.
"""

from __future__ import annotations

import codecs
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

__all__ = [
    "CardigannDefinition",
    "BeforeBlock",
    "CapsBlock",
    "CategoryMapping",
    "CountBlock",
    "DateHeadersBlock",
    "DefinitionError",
    "DownloadBlock",
    "DownloadSelectorBlock",
    "FieldsBlock",
    "FilterBlock",
    "InfoHashBlock",
    "LoginBlock",
    "LoginCaptchaBlock",
    "LoginErrorBlock",
    "LoginErrorMessage",
    "LoginTestBlock",
    "RatioBlock",
    "ResponseBlock",
    "RowsBlock",
    "SearchBlock",
    "SearchPathBlock",
    "SelectorBlock",
    "SettingsField",
    "load_definition",
    "load_definition_text",
]


class DefinitionError(ValueError):
    """A malformed Cardigann definition.

    The message is always ``<source>: <field path>: <problem>``.
    """


class _DuplicateKeyError(Exception):
    def __init__(self, path: str, key: Any) -> None:
        self.path = path
        self.key = key
        super().__init__(f"{path}: duplicate key {key!r}")


class _DuplicateCheckingLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate mapping keys instead of overwriting."""

    def __init__(self, stream: Any) -> None:
        super().__init__(stream)
        self._path_stack: list[str] = []


def _construct_mapping(loader: _DuplicateCheckingLoader, node: Any) -> dict:
    mapping: dict = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in mapping:
            path = ".".join([*loader._path_stack, str(key)])
            raise _DuplicateKeyError(path, key)
        loader._path_stack.append(str(key))
        try:
            # Values must be constructed eagerly (deep=True): lazy sequence
            # construction would pop this key off the path stack before the
            # nested mappings build, truncating the duplicate-key path.
            mapping[key] = loader.construct_object(value_node, deep=True)
        finally:
            loader._path_stack.pop()
    return mapping


_DuplicateCheckingLoader.add_constructor("tag:yaml.org,2002:map", _construct_mapping)

# YAML 1.2: only true/false (case-insensitive) are booleans.
# YAML 1.1 treats on/off/yes/no as booleans, which breaks Prowlarr.
_DuplicateCheckingLoader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:bool"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_DuplicateCheckingLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)


class FilterBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    args: str | int | list[Any] | None = None


class SelectorBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    selector: str | None = None
    text: str | int | float | None = None
    attribute: str | None = None
    remove: str | None = None
    case: dict[Any, Any] | None = None
    filters: list[FilterBlock] | None = None
    optional: bool | None = None
    default: str | int | float | None = None


class FieldsBlock(BaseModel):
    """A ``search.fields`` mapping: field name to :class:`SelectorBlock`.

    The YAML shape is a plain mapping, so :attr:`SearchBlock.fields` stays
    typed as ``dict[str, SelectorBlock]``. This model is the named shape
    (schema v11 ``FieldsBlock``) for code that validates or reads a fields
    mapping on its own; entries are held as extra keys and never rejected.
    """

    model_config = ConfigDict(extra="allow")

    def field(self, name: str) -> SelectorBlock | None:
        """Return field ``name`` as a :class:`SelectorBlock`, or ``None``."""
        value = (self.model_extra or {}).get(name)
        if value is None or isinstance(value, SelectorBlock):
            return value
        return SelectorBlock.model_validate(value)


class CountBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    selector: str | None = None


class DateHeadersBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    selector: str | None = None
    filters: list[FilterBlock] | None = None


class RowsBlock(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    selector: str | None = None
    attribute: str | None = None
    count: CountBlock | None = None
    date_headers: DateHeadersBlock | None = Field(default=None, alias="dateheaders")
    filters: list[FilterBlock] | None = None
    multiple: bool | None = None
    missing_attribute_equals_no_results: bool | None = Field(
        default=None, alias="missingAttributeEqualsNoResults"
    )


class CategoryMapping(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | int
    cat: str | None = None
    desc: str | None = None


class CapsBlock(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    category_mappings: list[CategoryMapping] | None = Field(default=None, alias="categorymappings")
    modes: dict[str, Any] | None = None
    allow_raw_search: bool | None = Field(default=None, alias="allowrawsearch")
    allow_tv_search_imdb: bool | None = Field(default=None, alias="allowtvsearchimdb")


class SettingsField(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    type: str | None = None
    label: str | None = None
    default: bool | int | float | str | None = None
    options: dict[str | int, Any] | None = None


class LoginTestBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str | None = None
    selector: str | None = None


class LoginErrorMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    selector: str | None = None
    text: str | None = None


class LoginErrorBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    selector: str | None = None
    message: LoginErrorMessage | str | None = None


class LoginCaptchaBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: str | None = None
    selector: str | None = None
    input: str | None = None


class LoginBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str | None = None
    method: str | None = None
    form: Any = None
    inputs: dict[str, Any] | None = None
    test: LoginTestBlock | None = None
    error: list[LoginErrorBlock] | None = None
    captcha: LoginCaptchaBlock | None = None
    submitpath: str | None = None
    selectors: bool | None = None
    selectorinputs: dict[str, SelectorBlock] | None = None
    getselectorinputs: dict[str, SelectorBlock] | None = None
    headers: dict[str, list[str] | str] | None = None
    cookies: list[str] | None = None


class ResponseBlock(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    type: str | None = None
    no_results_message: str | None = Field(default=None, alias="noResultsMessage")


class SearchPathBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str
    # Site category ids or names (schema v11 allows integer or string).
    categories: list[int | str] | None = None
    response: ResponseBlock | None = None

    @field_validator("categories", mode="before")
    @classmethod
    def _wrap_scalar_categories(cls, value: Any) -> Any:
        """A scalar category id or name is wrapped into a one-item list."""
        if value is None or isinstance(value, list):
            return value
        return [value]


class SearchBlock(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    path: str | None = None
    paths: list[SearchPathBlock] | None = None
    inputs: dict[str, Any] | None = None
    keywords_filters: list[FilterBlock] | None = Field(default=None, alias="keywordsfilters")
    headers: dict[str, Any] | None = None
    rows: RowsBlock | None = None
    fields: dict[str, SelectorBlock] | None = None
    selector_inputs: Any = Field(default=None, alias="selectorinputs")
    get_selector_inputs: Any = Field(default=None, alias="getselectorinputs")
    submit_path: Any = Field(default=None, alias="submitpath")
    path_selector: Any = Field(default=None, alias="pathselector")
    use_before_response: bool | None = Field(default=None, alias="usebeforeresponse")
    query_separator: Any = Field(default=None, alias="queryseparator")
    allow_empty_inputs: bool | None = Field(default=None, alias="allowEmptyInputs")
    inherit_inputs: bool | None = Field(default=None, alias="inheritinputs")


class BeforeBlock(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    path: str | None = None
    path_selector: SelectorBlock | None = Field(default=None, alias="pathselector")
    method: str | None = None
    inputs: dict[str, Any] | None = None
    query_separator: str | None = Field(default=None, alias="queryseparator")


class InfoHashBlock(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    # Schema v11 types these as SelectorField; the corpus only ever has
    # selector mappings here, but a bare string is accepted too.
    hash: SelectorBlock | str | None = Field(default=None, alias=AliasChoices("hash", "Hash"))
    title: SelectorBlock | str | None = None
    use_before_response: bool | None = Field(default=None, alias="usebeforeresponse")


class RatioBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    minimumratio: float | None = None
    minimumseedtime: int | None = None


class DownloadSelectorBlock(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    selector: str | None = None
    attribute: str | None = None
    filters: list[FilterBlock] | None = None
    use_before_response: bool | None = Field(default=None, alias="usebeforeresponse")


class DownloadBlock(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    selectors: list[DownloadSelectorBlock] | None = None
    before: BeforeBlock | None = None
    infohash: InfoHashBlock | None = None
    method: str | None = None
    headers: dict[str, Any] | None = None


class CardigannDefinition(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str
    name: str
    description: str | None = None
    language: str | None = None
    type: str | None = None
    encoding: str = "UTF-8"
    request_delay: float = Field(default=0.0, alias="requestDelay")
    links: list[str]
    legacy_links: list[str] | None = Field(default=None, alias="legacylinks")
    follow_redirect: bool | None = Field(default=None, alias="followredirect")
    test_link_torrent: bool | None = Field(
        default=None, alias=AliasChoices("testlinktorrent", "testLinkTorrent")
    )
    caps: CapsBlock
    settings: list[SettingsField] | None = None
    login: LoginBlock | None = None
    ratio: RatioBlock | None = None
    download: DownloadBlock | None = None
    search: SearchBlock


# .NET encoding names that Python's codecs registry spells differently.
_DOTNET_ENCODINGS = {"windows-874": "cp874"}


def _load_text(text: str, *, source: str) -> CardigannDefinition:
    text = text.removeprefix("\ufeff")  # tolerate a UTF-8 BOM
    try:
        data = yaml.load(text, Loader=_DuplicateCheckingLoader)
    except _DuplicateKeyError as e:
        raise DefinitionError(f"{source}: {e.path}: duplicate key {e.key!r}") from e
    except yaml.YAMLError as e:
        raise DefinitionError(f"{source}: {e}") from e
    if not isinstance(data, dict):
        raise DefinitionError(f"{source}: <root>: expected a mapping")
    try:
        definition = CardigannDefinition.model_validate(data)
    except ValidationError as e:
        err = e.errors()[0]
        loc = ".".join(str(p) for p in err["loc"]) or "<root>"
        raise DefinitionError(f"{source}: {loc}: {err['msg']}") from e
    mapped = _DOTNET_ENCODINGS.get(definition.encoding.lower())
    if mapped is not None:
        definition.encoding = mapped
    try:
        codecs.lookup(definition.encoding)
    except LookupError as e:
        raise DefinitionError(
            f"{source}: encoding: unknown encoding {definition.encoding!r}"
        ) from e
    return definition


def load_definition(path: str | Path) -> CardigannDefinition:
    """Load a Cardigann definition from a ``.yml`` file."""
    path = Path(path)
    source = str(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        raise DefinitionError(f"{source}: {e}") from e
    return _load_text(text, source=source)


def load_definition_text(text: str, *, source: str) -> CardigannDefinition:
    """Load a Cardigann definition from text, naming ``source`` in every error."""
    return _load_text(text, source=source)
