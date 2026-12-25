"""Task 127b: user supplied Cardigann definition storage."""

from pathlib import Path

import pytest

from all_togetharr.indexers import custom_definitions
from all_togetharr.indexers.cardigann import load_definition
from all_togetharr.indexers.custom_definitions import (
    MAX_CUSTOM_BYTES,
    CustomDefinitionError,
    add_custom,
    custom_dir,
    delete_custom,
    list_custom,
)

# Copied from tests/test_task126a_probe.py (YAML_NO_CAPTCHA).
CUSTOM_YAML = """\
id: t
name: T
links: ["https://tracker.test/"]
caps:
  categorymappings:
    - {id: 1, cat: Movies}
  modes:
    search: [q]
settings:
  - {name: username, type: text, label: U}
  - {name: password, type: password, label: P}
search:
  paths:
    - path: browse.php
  rows:
    selector: tr
  fields:
    title:
      selector: a
    download:
      selector: a
      attribute: href
"""


def _with_id(definition_id: str) -> str:
    return CUSTOM_YAML.replace("id: t\n", f"id: {definition_id}\n", 1)


def test_add_custom_writes_loadable_file(tmp_path: Path):
    definition = add_custom(tmp_path, CUSTOM_YAML)

    assert definition.id == "t"
    assert definition.name == "T"
    path = custom_dir(tmp_path) / "t.yml"
    assert path.is_file()
    assert path.read_text(encoding="utf-8") == CUSTOM_YAML
    assert load_definition(path).id == definition.id
    assert load_definition(path).name == definition.name


def test_add_custom_replaces_existing_id(tmp_path: Path):
    add_custom(tmp_path, CUSTOM_YAML)
    updated = CUSTOM_YAML.replace("name: T\n", "name: Second\n", 1)

    definition = add_custom(tmp_path, updated)

    assert definition.name == "Second"
    path = custom_dir(tmp_path) / "t.yml"
    assert load_definition(path).name == "Second"
    assert [item.name for item in custom_dir(tmp_path).iterdir()] == ["t.yml"]


@pytest.mark.parametrize(
    ("text", "expected_in_message"),
    [
        (CUSTOM_YAML.split("search:\n")[0], "search"),
        (CUSTOM_YAML.replace("name: T\n", "name: [1, 2]\n", 1), "name"),
        (CUSTOM_YAML.replace("id: t\n", "id: [t\n", 1), "while parsing"),
    ],
    ids=["missing-search", "wrong-type", "broken-syntax"],
)
def test_add_custom_rejects_invalid_yaml_without_writing(
    tmp_path: Path, text: str, expected_in_message: str
):
    with pytest.raises(CustomDefinitionError) as excinfo:
        add_custom(tmp_path, text)

    message = str(excinfo.value)
    assert expected_in_message in message
    assert "custom definition" in message
    assert not custom_dir(tmp_path).exists()


def test_add_custom_rejects_oversize_and_unsafe_id(tmp_path: Path):
    oversize = CUSTOM_YAML + "#" * (MAX_CUSTOM_BYTES + 1)
    assert len(oversize.encode("utf-8")) > MAX_CUSTOM_BYTES
    with pytest.raises(CustomDefinitionError, match="definition is too large"):
        add_custom(tmp_path, oversize)

    with pytest.raises(
        CustomDefinitionError, match=r"id: must match \[A-Za-z0-9._-\]\+"
    ):
        add_custom(tmp_path, _with_id("../x"))

    assert not (tmp_path / "definitions").exists()
    assert not (tmp_path / "definitions" / "x.yml").exists()
    assert not (tmp_path / "x.yml").exists()


def test_list_custom_sorted_with_error_entry(tmp_path: Path):
    assert list_custom(tmp_path) == []
    add_custom(tmp_path, CUSTOM_YAML)
    broken = custom_dir(tmp_path) / "aaa.yml"
    broken.write_text("- id: aaa\n", encoding="utf-8")

    entries = list_custom(tmp_path)

    assert [entry["file"] for entry in entries] == ["aaa", "t"]
    assert set(entries[0]) == {"file", "error"}
    assert entries[0]["file"] == "aaa"
    assert entries[0]["error"].endswith(": <root>: expected a mapping")
    assert str(broken) in entries[0]["error"]
    good = entries[1]
    assert set(good) == {
        "file", "id", "name", "description", "type", "language", "error"
    }
    assert good == {
        "file": "t",
        "id": "t",
        "name": "T",
        "description": None,
        "type": None,
        "language": None,
        "error": None,
    }


def test_temp_file_cleaned_up_when_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    add_custom(tmp_path, CUSTOM_YAML)
    (custom_dir(tmp_path) / "t.yml").unlink()

    def raise_oserror(*args: object, **kwargs: object) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(custom_definitions.os, "replace", raise_oserror)

    with pytest.raises(OSError, match="replace failed"):
        add_custom(tmp_path, CUSTOM_YAML)

    leftovers = [
        path for path in custom_dir(tmp_path).iterdir() if path.name.endswith(".tmp")
    ]
    assert leftovers == []


def test_list_custom_is_sorted_by_file_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    for stem in ("zeta", "alpha", "mu"):
        add_custom(tmp_path, _with_id(stem))

    real_glob = Path.glob

    def reversed_glob(self: Path, pattern: str) -> list[Path]:
        return sorted(real_glob(self, pattern), key=lambda p: p.name, reverse=True)

    monkeypatch.setattr(Path, "glob", reversed_glob)

    assert [entry["file"] for entry in list_custom(tmp_path)] == [
        "alpha", "mu", "zeta"
    ]


def test_size_cap_counts_utf8_bytes_not_characters(tmp_path: Path):
    text = CUSTOM_YAML + "# " + "é" * 600_000
    assert len(text) <= MAX_CUSTOM_BYTES
    assert len(text.encode("utf-8")) > MAX_CUSTOM_BYTES

    with pytest.raises(CustomDefinitionError, match="definition is too large"):
        add_custom(tmp_path, text)

    assert not (custom_dir(tmp_path) / "t.yml").exists()


def test_delete_custom_only_touches_custom_folder(tmp_path: Path):
    add_custom(tmp_path, CUSTOM_YAML)
    downloaded = tmp_path / "definitions" / "11"
    downloaded.mkdir(parents=True)
    downloaded_file = downloaded / "t.yml"
    downloaded_file.write_text(CUSTOM_YAML, encoding="utf-8")

    assert delete_custom(tmp_path, "t") is True
    assert delete_custom(tmp_path, "t") is False
    with pytest.raises(LookupError):
        delete_custom(tmp_path, "../x")

    assert not (custom_dir(tmp_path) / "t.yml").exists()
    assert downloaded_file.read_text(encoding="utf-8") == CUSTOM_YAML
