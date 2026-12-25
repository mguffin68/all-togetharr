"""Task 123i — the ``notifications.app_url`` setting definition.

Covers the new ``notifications.app_url`` definition in ``SettingsStore``:
empty default, str type enforcement, ``internal`` flag, and that the generic
settings API cannot see the key.
"""

import pytest
from sqlalchemy.orm import sessionmaker

from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings_store import (
    DEFINITIONS,
    Setting,
    SettingsStore,
)

PASSWORD = "correct horse battery"
KEY = "notifications.app_url"


@pytest.fixture
def box(tmp_path):
    return SecretBox(load_or_create_key(tmp_path / "keys"))


@pytest.fixture
def engine(settings):
    db_engine = create_db_engine(settings)
    run_migrations(db_engine)
    yield db_engine
    db_engine.dispose()


@pytest.fixture
def session(engine):
    with sessionmaker(bind=engine)() as db_session:
        yield db_session


@pytest.fixture
def store(session, box):
    return SettingsStore(session, box)


def _login(client, role=Role.ADMIN, name="admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    resp = client.post(
        "/api/v1/auth/login",
        json={"name": name, "password": PASSWORD},
    )
    assert resp.status_code == 200


# Definition


def test_definition_is_registered():
    assert KEY in DEFINITIONS


def test_definition_has_the_expected_shape():
    definition = DEFINITIONS[KEY]
    assert definition.key == KEY
    assert definition.value_type is str
    assert definition.secret is False
    assert definition.default == ""
    assert definition.internal is True


# Store behaviour


def test_unset_app_url_returns_the_empty_default(store):
    assert store.get(KEY) == ""
    assert store.is_set(KEY) is False


def test_set_and_get_round_trips_a_url(store):
    store.set(KEY, "https://media.example.com")

    assert store.get(KEY) == "https://media.example.com"
    assert store.is_set(KEY) is True


def test_set_empty_string_stores_empty(store):
    store.set(KEY, "")

    assert store.get(KEY) == ""
    assert store.is_set(KEY) is True


def test_set_twice_updates_one_row(store, session):
    store.set(KEY, "https://one.example.com")
    store.set(KEY, "https://two.example.com")

    assert store.get(KEY) == "https://two.example.com"
    assert session.query(Setting).filter(Setting.key == KEY).count() == 1


def test_delete_returns_to_the_empty_default(store):
    store.set(KEY, "https://media.example.com")

    store.delete(KEY)

    assert store.get(KEY) == ""
    assert store.is_set(KEY) is False


def test_app_url_is_stored_in_plaintext(store, session):
    """app_url is not a secret, so the raw row holds the URL."""
    store.set(KEY, "https://media.example.com")

    row = session.get(Setting, KEY)
    assert row is not None
    assert "https://media.example.com" in row.value


def test_set_rejects_a_non_string_value(store):
    with pytest.raises(ValueError):
        store.set(KEY, 5)


def test_set_rejects_a_bool_value(store):
    with pytest.raises(ValueError):
        store.set(KEY, True)


# Generic settings API cannot see an internal key


def test_generic_settings_list_hides_the_key(client):
    _login(client)

    items = client.get("/api/v1/settings").json()

    assert all(item["key"] != KEY for item in items)


def test_generic_settings_get_one_returns_404(client):
    _login(client)

    resp = client.get(f"/api/v1/settings/{KEY}")

    assert resp.status_code == 404


def test_generic_settings_put_returns_404(client):
    _login(client)

    resp = client.put(f"/api/v1/settings/{KEY}", json={"value": "https://a.example.com"})

    assert resp.status_code == 404