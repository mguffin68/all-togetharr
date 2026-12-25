"""Stage 3 B6: shared media server helpers."""

from types import SimpleNamespace
from urllib.parse import quote

import pytest

from all_togetharr.media_server.servers import (
    item_url,
    linked_token,
    linked_user_id,
    server_name,
)

MOVIE_UUID = "02c00106-e0f5-0d00-0000-000000000000"
MOVIE_CONTENT_ID = "movie-tmdb-228064"
LOCAL_UUID = "02c40123-4567-89ab-cdef-0123456789ab"
LOCAL_CONTENT_ID = "local-0123456789abcdef0123456789ab"


def jellyfin(**overrides):
    base = {
        "kind": "jellyfin",
        "base_url": "http://jellyfin.test:8096",
        "public_url": None,
        "native_url": None,
        "enabled": True,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def silo(**overrides):
    base = {
        "kind": "silo",
        "base_url": "http://silo-compat.test:8098",
        "public_url": None,
        "native_url": "http://silo.test:8090",
        "enabled": True,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def user(**overrides):
    base = {
        "jellyfin_user_id": None,
        "jellyfin_token_encrypted": None,
        "silo_user_id": None,
        "silo_token_encrypted": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_server_name():
    assert server_name("jellyfin") == "Jellyfin"
    assert server_name("silo") == "Silo"
    with pytest.raises(ValueError):
        server_name("plex")


def test_jellyfin_item_url_uses_base_url_and_trims_slash():
    assert (
        item_url(jellyfin(), "0123456789abcdef0123456789abcdef")
        == "http://jellyfin.test:8096/web/#/details?id=0123456789abcdef0123456789abcdef"
    )
    assert (
        item_url(jellyfin(base_url="http://jellyfin.test:8096/"), "abc-123")
        == "http://jellyfin.test:8096/web/#/details?id=abc-123"
    )


def test_jellyfin_item_url_prefers_public_url():
    server = jellyfin(
        base_url="http://internal.test:8096",
        public_url="https://jellyfin.example.com/",
    )
    assert item_url(server, "abc") == "https://jellyfin.example.com/web/#/details?id=abc"


def test_silo_item_url_uses_public_url_or_native_url_not_base_url():
    assert item_url(silo(), MOVIE_UUID) == f"http://silo.test:8090/item/{MOVIE_CONTENT_ID}"
    assert (
        item_url(silo(native_url="http://silo.test:8090/"), LOCAL_UUID)
        == f"http://silo.test:8090/item/{LOCAL_CONTENT_ID}"
    )
    server = silo(
        public_url="https://silo.example.com/",
        native_url="http://silo.test:8090",
    )
    assert item_url(server, MOVIE_UUID) == f"https://silo.example.com/item/{MOVIE_CONTENT_ID}"
    # base_url is the Jellyfin-compatible API address and has no web pages.
    assert item_url(silo(native_url=None), MOVIE_UUID) is None


def test_silo_item_url_escapes_content_id(monkeypatch):
    class FakeIds:
        @staticmethod
        def content_id(item_id):
            return "movie-tmdb-x/y z"

    from all_togetharr.media_server import servers

    monkeypatch.setattr(servers, "silo_ids", FakeIds)
    assert item_url(silo(), "whatever") == "http://silo.test:8090/item/" + quote(
        "movie-tmdb-x/y z", safe=""
    )


def test_item_url_none_when_server_missing_or_disabled():
    assert item_url(None, MOVIE_UUID) is None
    assert item_url(jellyfin(enabled=False), "abc") is None
    assert item_url(silo(enabled=False), MOVIE_UUID) is None


def test_item_url_none_when_no_address_saved():
    assert item_url(jellyfin(base_url=""), "abc") is None
    assert item_url(jellyfin(base_url=None), "abc") is None
    assert item_url(silo(native_url=None), MOVIE_UUID) is None
    assert item_url(silo(native_url=""), MOVIE_UUID) is None
    assert item_url(silo(native_url="/", public_url=""), MOVIE_UUID) is None


@pytest.mark.parametrize("item_id", [None, "", "   ", "has space", "a/b", "x" * 65])
def test_jellyfin_item_url_rejects_missing_or_bad_id(item_id):
    assert item_url(jellyfin(), item_id) is None


@pytest.mark.parametrize(
    "item_id",
    [None, "", "   ", "not-a-uuid", "01c00106-e0f5-0d00-0000-000000000000", 5],
)
def test_silo_item_url_rejects_missing_or_bad_id(item_id):
    assert item_url(silo(), item_id) is None


def test_linked_ids_and_tokens_read_only_their_own_columns():
    both = user(
        jellyfin_user_id="same-id",
        silo_user_id="same-id",
        jellyfin_token_encrypted="enc-jellyfin",
        silo_token_encrypted="enc-silo",
    )
    assert linked_user_id(both, "jellyfin") == "same-id"
    assert linked_user_id(both, "silo") == "same-id"
    assert linked_token(both, "jellyfin") == "enc-jellyfin"
    assert linked_token(both, "silo") == "enc-silo"


def test_linked_id_and_token_do_not_cross_columns():
    only_jellyfin = user(
        jellyfin_user_id="jf-id",
        jellyfin_token_encrypted="enc-jf",
    )
    assert linked_user_id(only_jellyfin, "silo") is None
    assert linked_token(only_jellyfin, "silo") is None
    assert linked_user_id(only_jellyfin, "jellyfin") == "jf-id"
    assert linked_token(only_jellyfin, "jellyfin") == "enc-jf"

    only_silo = user(silo_user_id="silo-id", silo_token_encrypted="enc-silo")
    assert linked_user_id(only_silo, "jellyfin") is None
    assert linked_token(only_silo, "jellyfin") is None
    assert linked_user_id(only_silo, "silo") == "silo-id"
    assert linked_token(only_silo, "silo") == "enc-silo"


def test_linked_helpers_reject_unknown_kind():
    with pytest.raises(ValueError):
        linked_user_id(user(), "plex")
    with pytest.raises(ValueError):
        linked_token(user(), "plex")
    with pytest.raises(ValueError):
        item_url(SimpleNamespace(kind="plex", enabled=True), "abc")
