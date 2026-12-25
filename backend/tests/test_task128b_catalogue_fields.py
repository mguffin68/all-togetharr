"""Task 128b: catalogue list items carry families/needs_login/captcha and updated_at."""

from datetime import UTC, datetime
from types import SimpleNamespace

from all_togetharr.indexers.definition_routes import (
    _catalogue_item,
    _custom_item,
    _families,
    invalidate_catalogue_cache,
    list_definitions,
)


def test_families_examples():
    assert _families(["TV/Anime", "Audio", "Movies/HD", "TV"]) == ["Movies", "TV"]
    assert _families(["Audio"]) == []
    assert _families([]) == []
    assert _families(["Movies", "Movies/UHD"]) == ["Movies"]


def test_catalogue_item_login_variants():
    item = _catalogue_item({"login": None})
    assert item["needs_login"] is False
    assert item["captcha"] is False

    item = _catalogue_item({"login": {}})
    assert item["needs_login"] is True
    assert item["captcha"] is False

    item = _catalogue_item({"login": {"captcha": {"type": "image"}}})
    assert item["needs_login"] is True
    assert item["captcha"] is True


def test_catalogue_item_missing_caps():
    assert _catalogue_item({})["families"] == []
    assert _catalogue_item({"caps": None})["families"] == []
    assert _catalogue_item({"caps": {"categorymappings": [{"id": "1"}]}})["families"] == []


def test_catalogue_item_families_from_mappings():
    entry = {
        "caps": {
            "categorymappings": [
                {"id": "1", "cat": "TV/Anime"},
                {"id": "2", "cat": "Movies/HD"},
            ]
        }
    }
    assert _catalogue_item(entry)["families"] == ["Movies", "TV"]


def test_custom_item_from_loaded_definition():
    class FakeStore:
        def __init__(self, definition=None, exc=None):
            self.definition = definition
            self.exc = exc

        def load(self, file):
            if self.exc is not None:
                raise self.exc
            return self.definition

    definition = SimpleNamespace(
        caps=SimpleNamespace(category_mappings=[SimpleNamespace(cat="Movies")]),
        login=SimpleNamespace(captcha=object()),
    )
    item = _custom_item({"file": "x", "id": "x", "name": "X"}, FakeStore(definition=definition))
    assert item["families"] == ["Movies"]
    assert item["needs_login"] is True
    assert item["captcha"] is True

    item = _custom_item({"file": "x"}, FakeStore(exc=ValueError("broken")))
    assert item["families"] == []
    assert item["needs_login"] is False
    assert item["captcha"] is False

    definition = SimpleNamespace(
        caps=SimpleNamespace(category_mappings=[]),
        login=None,
    )
    item = _custom_item({"file": "x"}, FakeStore(definition=definition))
    assert item["needs_login"] is False


def _fake_request(tmp_path):
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(config_dir=tmp_path)
            )
        )
    )


def _raw_entry():
    return {
        "id": "test-indexer",
        "name": "Test Indexer",
        "description": "desc",
        "type": "torrent",
        "language": "en",
        "protocol": "torrent",
        "caps": {"categorymappings": [{"id": "1", "cat": "Movies"}]},
        "login": None,
    }


def test_list_definitions_updated_at(tmp_path):
    class FakeStore:
        def __init__(self, last_success_at):
            self.last_success_at_value = last_success_at

        def catalogue(self):
            return [_raw_entry()]

        def last_success_at(self):
            return self.last_success_at_value

    invalidate_catalogue_cache()
    try:
        store = FakeStore(datetime(2026, 12, 4, 12, 0, tzinfo=UTC))
        result = list_definitions(
            store=store,
            request=_fake_request(tmp_path),
            q=None, type=None, language=None, protocol=None,
            page=1, page_size=50,
        )
        assert result["updated_at"] == "2026-12-04T12:00:00+00:00"
        assert len(result["items"]) == 1
        item = result["items"][0]
        assert item["families"] == ["Movies"]
        assert item["needs_login"] is False
        assert item["captcha"] is False

        invalidate_catalogue_cache()
        store = FakeStore(None)
        result = list_definitions(
            store=store,
            request=_fake_request(tmp_path),
            q=None, type=None, language=None, protocol=None,
            page=1, page_size=50,
        )
        assert result["updated_at"] is None
    finally:
        invalidate_catalogue_cache()
