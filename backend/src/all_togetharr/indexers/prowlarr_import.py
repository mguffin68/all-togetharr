"""Pure planner for importing Prowlarr indexers.

Turns rows from Prowlarr's ``GET /api/v1/indexer`` into the indexers we
would create, plus a report of what could not be imported. This module
performs no HTTP and no database writes; a later slice adds the route.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from all_togetharr.indexers.cardigann import CardigannDefinition, DefinitionError

Loader = Callable[[str], CardigannDefinition]

DEFAULT_CATEGORIES = [2000, 5000]

# Prowlarr fields the planner consumes itself; never reported as unknown.
_CONSUMED_FIELDS = frozenset({"definitionFile", "baseUrl", "cardigannCaptcha"})

_LIMIT_KEYS = ("baseSettings.queryLimit", "baseSettings.grabLimit")
_HOURLY_LIMIT_REASON = "hourly limits are not supported"


@dataclass(frozen=True)
class PlannedIndexer:
    source_id: int
    name: str
    kind: Literal["cardigann", "torznab"]
    definition_file: str | None
    url: str | None
    settings: dict[str, str]
    base_url: str | None
    api_key: str | None
    priority: int
    enabled: bool
    categories: list[int]
    query_limit_per_day: int | None
    grab_limit_per_day: int | None


@dataclass(frozen=True)
class Unsupported:
    name: str
    reason: Literal["unknown_definition", "usenet", "native_unsupported", "invalid"]
    detail: str


@dataclass(frozen=True)
class DroppedField:
    indexer: str
    field: str
    reason: str


@dataclass
class ImportPlan:
    create: list[PlannedIndexer] = field(default_factory=list)
    present: list[str] = field(default_factory=list)
    unsupported: list[Unsupported] = field(default_factory=list)
    dropped: list[DroppedField] = field(default_factory=list)


def _daily_limit(values: dict[str, Any], key: str) -> int | None:
    """A daily limit is an int >= 1 (bools are not limits); otherwise None."""
    value = values.get(key)
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return None


def _select_choice(setting: Any, value: Any) -> str | None:
    """Prowlarr encodes a select as an int index into the ordinally sorted option keys."""
    keys = sorted(str(key) for key in (setting.options or {}))
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(keys):
        return keys[value]
    return None


def _map_settings(
    definition: CardigannDefinition,
    values: dict[str, Any],
    indexer: str,
    plan: ImportPlan,
) -> tuple[dict[str, str], set[str]]:
    """Map Prowlarr field values onto the definition's settings; report the bad ones."""
    settings: dict[str, str] = {}
    setting_names: set[str] = set()
    for setting in definition.settings or []:
        setting_names.add(setting.name)
        setting_type = setting.type
        if setting_type is None or setting_type.startswith("info"):
            continue
        value = values.get(setting.name)
        if value is None or value == "":
            continue
        if setting_type == "checkbox":
            if isinstance(value, bool):
                settings[setting.name] = "true" if value else "false"
            else:
                plan.dropped.append(DroppedField(indexer, setting.name, "not a checkbox value"))
        elif setting_type == "select":
            choice = _select_choice(setting, value)
            if choice is None:
                plan.dropped.append(
                    DroppedField(indexer, setting.name, "select index out of range")
                )
            else:
                settings[setting.name] = choice
        else:
            settings[setting.name] = str(value)
    return settings, setting_names


def _report_unknown_fields(
    row: dict[str, Any],
    setting_names: set[str],
    indexer: str,
    plan: ImportPlan,
) -> None:
    """Report Prowlarr fields that are not part of our definition, silently skipping the rest."""
    for field_row in row.get("fields", []):
        name = field_row["name"]
        if name in setting_names:
            continue
        value = field_row.get("value")
        field_type = field_row.get("type") or ""
        if name in _CONSUMED_FIELDS:
            continue
        if "." in name:
            continue
        if field_type.startswith("info"):
            continue
        if value is None or value == "":
            continue
        plan.dropped.append(DroppedField(indexer, name, "not in our definition"))


def plan_import(rows: list[dict], loader: Loader, existing: Iterable[Any]) -> ImportPlan:
    """Plan the indexers to create from Prowlarr indexer rows, plus a report."""
    loaded: dict[Any, CardigannDefinition] = {}

    def memo_loader(file: Any) -> CardigannDefinition:
        cached = loaded.get(file)
        if cached is not None:
            return cached
        definition = loader(file)
        loaded[file] = definition
        return definition

    plan = ImportPlan()
    existing_rows = list(existing)
    existing_names = {row.name for row in existing_rows}
    planned_names: set[str] = set()
    planned_cardigann: set[tuple[str | None, str | None]] = set()
    planned_torznab: set[str | None] = set()

    for row in rows:
        name = row["name"].strip()
        values = {f["name"]: f.get("value") for f in row.get("fields", [])}
        protocol = row.get("protocol")
        implementation = row.get("implementation")

        kind: Literal["cardigann", "torznab"]
        definition_file: str | None = None
        url: str | None = None
        settings: dict[str, str] = {}
        base_url: str | None = None
        api_key: str | None = None

        if protocol == "usenet":
            plan.unsupported.append(Unsupported(name, "usenet", ""))
            continue

        if implementation == "Torznab":
            api_key = values.get("apiKey")
            if not api_key:
                plan.unsupported.append(Unsupported(name, "invalid", "missing apiKey"))
                continue
            base_url_value = values.get("baseUrl")
            if not base_url_value:
                plan.unsupported.append(Unsupported(name, "invalid", "missing baseUrl"))
                continue
            # Prowlarr's Torznab URL rule: baseUrl without trailing slash, plus apiPath or "/api".
            base_url = str(base_url_value).rstrip("/") + (values.get("apiPath") or "/api")
            kind = "torznab"
        elif implementation == "Cardigann":
            definition_file = values.get("definitionFile") or row.get("definitionName")
            try:
                definition = memo_loader(definition_file)
            except (LookupError, DefinitionError, OSError):
                # OSError: a definitionName/definitionFile of 252+ valid
                # filename characters makes the real loader stat a path the
                # kernel refuses (Errno 36), so the row is simply unknown.
                # The detail is truncated so a huge value is never echoed.
                plan.unsupported.append(
                    Unsupported(name, "unknown_definition", str(definition_file)[:100])
                )
                continue
            raw_url = values.get("baseUrl")
            if not raw_url:
                url = definition.links[0]
            else:
                url = str(raw_url)
                if not url.endswith("/"):
                    url += "/"
                if url not in definition.links:
                    url = definition.links[0]
                    plan.dropped.append(
                        DroppedField(name, "baseUrl", "not one of the definition's links")
                    )
            settings, setting_names = _map_settings(definition, values, name, plan)
            _report_unknown_fields(row, setting_names, name, plan)
            kind = "cardigann"
        else:
            plan.unsupported.append(Unsupported(name, "native_unsupported", str(implementation)))
            continue

        # Limits: only daily limits are imported; hourly limits are reported, never imported.
        unit = values.get("baseSettings.limitsUnit")
        if unit in (0, None):
            query_limit = _daily_limit(values, "baseSettings.queryLimit")
            grab_limit = _daily_limit(values, "baseSettings.grabLimit")
        else:
            query_limit = None
            grab_limit = None
            for key in _LIMIT_KEYS:
                if _daily_limit(values, key) is not None:
                    plan.dropped.append(DroppedField(name, key, _HOURLY_LIMIT_REASON))

        raw_priority = row.get("priority")
        priority = min(50, max(1, int(raw_priority if raw_priority is not None else 25)))

        # Never create a duplicate of an existing indexer, or of one
        # already planned earlier in this same run.
        if name in existing_names or name in planned_names:
            plan.present.append(name)
            continue
        if kind == "cardigann":
            duplicate = (definition_file, url) in planned_cardigann or any(
                existing.kind == "cardigann"
                and existing.definition_file == definition_file
                and existing.url == url
                for existing in existing_rows
            )
        else:
            duplicate = base_url in planned_torznab or any(
                existing.kind == "torznab" and existing.base_url == base_url
                for existing in existing_rows
            )
        if duplicate:
            plan.present.append(name)
            continue

        planned_names.add(name)
        if kind == "cardigann":
            planned_cardigann.add((definition_file, url))
        else:
            planned_torznab.add(base_url)
        plan.create.append(
            PlannedIndexer(
                source_id=row["id"],
                name=name,
                kind=kind,
                definition_file=definition_file,
                url=url,
                settings=settings,
                base_url=base_url,
                api_key=api_key,
                priority=priority,
                enabled=bool(row.get("enable")),
                categories=list(DEFAULT_CATEGORIES),
                query_limit_per_day=query_limit,
                grab_limit_per_day=grab_limit,
            )
        )
    return plan
