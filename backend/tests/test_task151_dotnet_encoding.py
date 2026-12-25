import pytest
import yaml

from all_togetharr.indexers.cardigann import load_definition_text
from all_togetharr.indexers.cardigann.definition import DefinitionError


def _load(encoding):
    data = {
        "id": "m",
        "name": "M",
        "links": ["https://example.com/"],
        "caps": {},
        "search": {},
        "encoding": encoding,
    }
    return load_definition_text(yaml.safe_dump(data), source="inline")

def test_windows_874_maps_to_cp874():
    assert _load("windows-874").encoding == "cp874"

def test_mapping_ignores_case():
    assert _load("Windows-874").encoding == "cp874"
    assert _load("WINDOWS-874").encoding == "cp874"

@pytest.mark.parametrize("name", ["UTF-8", "windows-1251", "ISO-8859-2", "tis-620"])
def test_known_names_are_unchanged(name):
    assert _load(name).encoding == name

def test_unknown_encoding_still_rejected():
    with pytest.raises(DefinitionError) as exc:
        _load("windows-9999")
    assert "unknown encoding" in str(exc)

def test_cp874_decodes_thai():
    assert b"\xa1".decode(_load("windows-874").encoding) == "ก"