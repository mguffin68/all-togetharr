"""Task 147: a Torznab base URL never carries the API key (Gitea #107)."""

import httpx

from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.routes import _split_apikey, get_torznab_factory
from all_togetharr.indexers.torznab import TorznabClient
from all_togetharr.platform.secrets import SecretBox
from tests.test_task24_indexer_api import (  # noqa: F401
    API_KEY,
    URL,
    admin,
    create_indexer,
    login_as,
    session,
)

# ---------------------------------------------------------------------------
# 1. _split_apikey unit behaviour
# ---------------------------------------------------------------------------


def test_split_apikey_unit():
    assert _split_apikey("http://h:9696/1/api?apikey=K1&extended=1&t=search") == (
        "http://h:9696/1/api?extended=1",
        "K1",
    )
    assert _split_apikey("https://example.com/api") == ("https://example.com/api", None)
    assert _split_apikey("http://h/api?APIKEY=K2") == ("http://h/api", "K2")


# ---------------------------------------------------------------------------
# 2. Create: the key moves out of the URL and into the encrypted field
# ---------------------------------------------------------------------------


def test_create_moves_key_out_of_url(admin, session):  # noqa: F811
    response = admin.post(
        URL,
        json={
            "name": "Prowlarr",
            "base_url": "http://h:9696/1/api?apikey=K1&extended=1&t=search",
            "categories": [2000],
            "priority": 25,
            "enabled": True,
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["base_url"] == "http://h:9696/1/api?extended=1"
    assert "K1" not in response.text
    session.commit()
    stored = session.get(Indexer, body["id"])
    assert stored.base_url == "http://h:9696/1/api?extended=1"
    box: SecretBox = admin.app.state.secret_box
    assert box.decrypt(stored.api_key_encrypted) == "K1"


# ---------------------------------------------------------------------------
# 3. Create: the same key in both places is fine
# ---------------------------------------------------------------------------


def test_create_same_key_both_places_ok(admin, session):  # noqa: F811
    response = create_indexer(
        admin,
        name="SameKey",
        base_url="http://h:9696/1/api?apikey=K1&extended=1",
        api_key="K1",
    )
    assert response.status_code == 201
    body = response.json()
    assert body["base_url"] == "http://h:9696/1/api?extended=1"
    session.commit()
    stored = session.get(Indexer, body["id"])
    box: SecretBox = admin.app.state.secret_box
    assert box.decrypt(stored.api_key_encrypted) == "K1"


# ---------------------------------------------------------------------------
# 4. Create: two different keys are a 422, nothing is stored
# ---------------------------------------------------------------------------


def test_create_conflicting_keys_is_422(admin, session):  # noqa: F811
    body = {
        "name": "Conflict",
        "base_url": "http://h:9696/1/api?apikey=K1",
        "api_key": "OTHER",
        "categories": [2000],
        "priority": 25,
        "enabled": True,
    }
    response = admin.post(URL, json=body)
    assert response.status_code == 422
    session.commit()
    rows = session.query(Indexer).filter(Indexer.name == "Conflict").all()
    assert rows == []


# ---------------------------------------------------------------------------
# 5. Update: the key moves out of the URL
# ---------------------------------------------------------------------------


def test_update_moves_key_out_of_url(admin, session):  # noqa: F811
    response = create_indexer(admin, name="MoveKey")
    assert response.status_code == 201
    indexer_id = response.json()["id"]

    updated = admin.put(
        f"{URL}/{indexer_id}", json={"base_url": "http://h/api?apikey=K3"}
    )
    assert updated.status_code == 200
    session.commit()
    stored = session.get(Indexer, indexer_id)
    box: SecretBox = admin.app.state.secret_box
    assert stored.base_url == "http://h/api"
    assert box.decrypt(stored.api_key_encrypted) == "K3"


# ---------------------------------------------------------------------------
# 6. Update: a plain URL keeps the stored key
# ---------------------------------------------------------------------------


def test_update_plain_url_keeps_key(admin, session):  # noqa: F811
    response = create_indexer(admin, name="KeepKey")
    assert response.status_code == 201
    indexer_id = response.json()["id"]

    updated = admin.put(
        f"{URL}/{indexer_id}", json={"base_url": "https://other.example/api"}
    )
    assert updated.status_code == 200
    session.commit()
    stored = session.get(Indexer, indexer_id)
    assert stored.base_url == "https://other.example/api"
    box: SecretBox = admin.app.state.secret_box
    assert box.decrypt(stored.api_key_encrypted) == API_KEY


# ---------------------------------------------------------------------------
# 7. Listing: keys of rows stored before the fix never leak
# ---------------------------------------------------------------------------


def test_list_hides_key_of_old_rows(admin, session):  # noqa: F811
    box: SecretBox = admin.app.state.secret_box
    legacy = Indexer(
        name="Old",
        kind="torznab",
        base_url="https://p.example/api?apikey=SECRET9&extended=1",
        api_key_encrypted=box.encrypt("k"),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    session.add(legacy)
    session.commit()

    response = admin.get(URL)
    assert response.status_code == 200
    assert "SECRET9" not in response.text
    items = [item for item in response.json() if item["name"] == "Old"]
    assert len(items) == 1
    assert items[0]["base_url"] == "https://p.example/api?extended=1"


# ---------------------------------------------------------------------------
# 8. The draft test route sees the cleaned URL and the extracted key
# ---------------------------------------------------------------------------


def test_draft_test_uses_split_key(admin, session):  # noqa: F811
    seen: list[tuple[str, str]] = []
    admin.app.dependency_overrides[get_torznab_factory] = lambda: lambda u, k: (
        seen.append((u, k)) or TorznabClient(u, k, transport=httpx.MockTransport(
            lambda r: httpx.Response(500)
        ))
    )
    try:
        admin.post(
            f"{URL}/test",
            json={"kind": "torznab", "base_url": "http://h/api?apikey=K4&t=caps"},
        )
    finally:
        admin.app.dependency_overrides.clear()
    assert seen == [("http://h/api", "K4")]
