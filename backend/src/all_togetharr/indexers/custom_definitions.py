"""Validation and storage of user supplied Cardigann definitions.

Custom definitions live in ``<config_dir>/definitions/custom/<id>.yml`` and are
kept separate from the definitions downloaded with the application, so that
updating the downloaded definitions never overwrites user content.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from all_togetharr.indexers.cardigann import (
    CardigannDefinition,
    DefinitionError,
    load_definition,
    load_definition_text,
)

MAX_CUSTOM_BYTES = 1_000_000

_FILE_NAME_RE = re.compile(r"[A-Za-z0-9._-]+")


class CustomDefinitionError(ValueError):
    """Raised when a custom definition is invalid or cannot be stored."""


def custom_dir(config_dir: Path) -> Path:
    """Return the directory holding user supplied definitions."""
    return Path(config_dir) / "definitions" / "custom"


def add_custom(config_dir: Path, yaml_text: str) -> CardigannDefinition:
    """Validate *yaml_text* and store it under its definition id."""
    if len(yaml_text.encode("utf-8")) > MAX_CUSTOM_BYTES:
        raise CustomDefinitionError("definition is too large")

    try:
        definition = load_definition_text(yaml_text, source="custom definition")
    except DefinitionError as exc:
        raise CustomDefinitionError(str(exc)) from exc

    definition_id = getattr(definition, "id", None)
    if not isinstance(definition_id, str) or not _FILE_NAME_RE.fullmatch(
        definition_id
    ):
        raise CustomDefinitionError("id: must match [A-Za-z0-9._-]+")

    directory = custom_dir(config_dir)
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"{definition_id}.yml"

    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=directory,
        prefix=f".{definition_id}.",
        suffix=".tmp",
        delete=False,
    )
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(yaml_text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)

    return definition


def list_custom(config_dir: Path) -> list[dict]:
    """List custom definitions; unreadable files are reported with an error."""
    entries: list[dict] = []
    directory = custom_dir(config_dir)
    if not directory.exists():
        return entries

    for path in sorted(directory.glob("*.yml"), key=lambda item: item.name):
        entry: dict = {"file": path.stem}
        try:
            definition = load_definition(path)
            entry.update(
                {
                    "id": definition.id,
                    "name": definition.name,
                    "description": definition.description,
                    "type": definition.type,
                    "language": definition.language,
                    "error": None,
                }
            )
        except Exception as exc:
            entry["error"] = str(exc)
        entries.append(entry)
    return entries


def delete_custom(config_dir: Path, file: str) -> bool:
    """Delete ``custom/<file>.yml``; return False when it does not exist."""
    if not isinstance(file, str) or not _FILE_NAME_RE.fullmatch(file):
        raise LookupError(f"invalid custom definition file: {file!r}")

    path = custom_dir(config_dir) / f"{file}.yml"
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True
