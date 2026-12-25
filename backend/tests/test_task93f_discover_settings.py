"""Task 93f: Discover region/language settings definitions and API validation."""

import re

import pytest

from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.settings_store import DEFINITIONS, SettingsStore

PASSWORD = "correct horse battery"
REGION = "tmdb.discover_region"
LANGUAGES = "tmdb.discover_languages"
SETTINGS_URL = "/api/v1/settings"


def login_as(client, role=Role.ADMIN, name="Mike"):
    with client.app.state.session_factory() as session:
        create_user(session, name, role, password=PASSWORD)
        session.commit()
    client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})


@pytest.fixture
def store(client):
    with client.app.state.session_factory() as session:
        yield SettingsStore(session, client.app.state.secret_box)


# --- Store defaults ---

def test_unset_discover_settings_have_their_defaults(store):
    assert store.get(REGION) is None
    assert store.get(LANGUAGES) == []
    assert store.is_set(REGION) is False
    assert store.is_set(LANGUAGES) is False


def test_default_language_list_is_copied_not_shared(store):
    first = store.get(LANGUAGES)

    first.append("fr")

    assert store.get(LANGUAGES) == []
    assert DEFINITIONS[LANGUAGES].default == []


# --- API round trips ---

def test_region_round_trips(client, store):
    login_as(client)

    response = client.put(f"{SETTINGS_URL}/{REGION}", json={"value": "US"})

    assert response.status_code == 200
    assert response.json()["value"] == "US"
    assert response.json()["is_set"] is True
    assert client.get(f"{SETTINGS_URL}/{REGION}").json()["value"] == "US"
    assert store.get(REGION) == "US"


def test_languages_round_trip(client, store):
    login_as(client)

    response = client.put(f"{SETTINGS_URL}/{LANGUAGES}", json={"value": ["fr", "en"]})

    assert response.status_code == 200
    assert response.json()["value"] == ["fr", "en"]
    assert client.get(f"{SETTINGS_URL}/{LANGUAGES}").json()["value"] == ["fr", "en"]
    assert store.get(LANGUAGES) == ["fr", "en"]


def test_delete_region_resets_it_to_none(client):
    login_as(client)
    client.put(f"{SETTINGS_URL}/{REGION}", json={"value": "US"})

    response = client.delete(f"{SETTINGS_URL}/{REGION}")

    assert response.status_code == 204
    assert client.get(f"{SETTINGS_URL}/{REGION}").json()["value"] is None


def test_empty_language_list_clears_the_filter(client):
    login_as(client)
    client.put(f"{SETTINGS_URL}/{LANGUAGES}", json={"value": ["fr"]})

    response = client.put(f"{SETTINGS_URL}/{LANGUAGES}", json={"value": []})

    assert response.status_code == 200
    assert client.get(f"{SETTINGS_URL}/{LANGUAGES}").json()["value"] == []


def test_five_languages_are_allowed(client):
    login_as(client)
    value = ["en", "fr", "de", "es", "it"]

    response = client.put(f"{SETTINGS_URL}/{LANGUAGES}", json={"value": value})

    assert response.status_code == 200
    assert response.json()["value"] == value


def test_list_includes_the_discover_settings(client):
    login_as(client)

    items = {item["key"]: item for item in client.get(SETTINGS_URL).json()}

    assert items[REGION] == {
        "key": REGION, "value": None, "secret": False, "is_set": False,
    }
    assert items[LANGUAGES] == {
        "key": LANGUAGES, "value": [], "secret": False, "is_set": False,
    }


# --- Validation ---

@pytest.mark.parametrize("value", ["USA", "us", "1A", "", 5, ["US"], None])
def test_invalid_region_is_rejected_and_the_stored_value_is_kept(client, value):
    login_as(client)
    client.put(f"{SETTINGS_URL}/{REGION}", json={"value": "US"})

    response = client.put(f"{SETTINGS_URL}/{REGION}", json={"value": value})

    assert response.status_code == 422
    assert client.get(f"{SETTINGS_URL}/{REGION}").json()["value"] == "US"


@pytest.mark.parametrize(
    "value",
    [
        ["EN"],
        ["eng"],
        ["fr", "fr"],
        ["fr", 1],
        "fr",
        5,
        ["en", "fr", "de", "es", "it", "pt"],
        None,
        {"fr": True},
    ],
)
def test_invalid_languages_are_rejected_and_the_stored_value_is_kept(client, value):
    login_as(client)
    client.put(f"{SETTINGS_URL}/{LANGUAGES}", json={"value": ["en"]})

    response = client.put(f"{SETTINGS_URL}/{LANGUAGES}", json={"value": value})

    assert response.status_code == 422
    assert client.get(f"{SETTINGS_URL}/{LANGUAGES}").json()["value"] == ["en"]


def _mentions(detail: str, value: str) -> bool:
    """True when value appears in detail as a whole token, not inside a word."""
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])", detail) is not None


@pytest.mark.parametrize(
    ("key", "value"),
    [
        (REGION, "USA"),
        (REGION, "us"),
        (REGION, "1A"),
        (REGION, ""),
        (LANGUAGES, ["EN"]),
        (LANGUAGES, ["eng"]),
        (LANGUAGES, ["fr", "fr"]),
        (LANGUAGES, ["en", "fr", "de", "es", "it", "pt"]),
    ],
)
def test_validation_detail_is_a_readable_string_without_the_value(client, key, value):
    login_as(client)

    response = client.put(f"{SETTINGS_URL}/{key}", json={"value": value})

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert isinstance(detail, str)
    for submitted in value if isinstance(value, list) else [value]:
        if submitted:
            assert not _mentions(detail, submitted)


def test_manager_cannot_change_discover_filters(client):
    login_as(client, role=Role.MANAGER, name="Manager")

    assert client.put(f"{SETTINGS_URL}/{REGION}", json={"value": "US"}).status_code == 403
    assert client.put(
        f"{SETTINGS_URL}/{LANGUAGES}", json={"value": ["fr"]},
    ).status_code == 403
