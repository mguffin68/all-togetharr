"""Task 123a — notification event list, app-url setting schema, and helpers.

Covers the three new channel events (``upgrade``, ``deleted``,
``download_warning``), the ``app_url`` setting on the settings request/response
models, and the ``get_app_url`` store helper.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.notifications.schemas import (
    EVENTS,
    SettingsResponse,
    SettingsUpdateBody,
    get_app_url,
    validate_events,
)
from all_togetharr.platform.db import Base
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings_store import SettingsStore

# ── Fixtures and helpers (from tests/test_task164c_service_poster.py) ──────


@pytest.fixture
def db_engine(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def db_session(db_engine):
    SessionLocal = sessionmaker(bind=db_engine)
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def secret_box(tmp_path):
    return SecretBox(load_or_create_key(tmp_path / "keys"))


class _FakeStore:
    """A SettingsStore stand-in that records the key it was asked for."""

    def __init__(self, value=None, raises=False):
        self._value = value
        self._raises = raises
        self.asked_keys: list[str] = []

    def get(self, key):
        self.asked_keys.append(key)
        if self._raises:
            raise RuntimeError("boom")
        return self._value


# ── 1. EVENTS list: exact members and order ────────────────────────────────


def test_events_has_exactly_the_ten_contract_events():
    assert EVENTS == [
        "requested",
        "grabbed",
        "imported",
        "upgrade",
        "available",
        "download_failed",
        "download_warning",
        "import_failed",
        "deleted",
        "health_issue",
    ]


def test_events_has_no_duplicates():
    assert len(EVENTS) == len(set(EVENTS))


@pytest.mark.parametrize(
    "event",
    ["requested", "grabbed", "imported", "upgrade", "available", "download_failed",
     "download_warning", "import_failed", "deleted", "health_issue"],
)
def test_every_contract_event_is_in_the_list(event):
    assert event in EVENTS


# ── 2. validate_events: accepts the new values, rejects unknowns, dedupes ───


@pytest.mark.parametrize("event", ["upgrade", "deleted", "download_warning"])
def test_validate_events_accepts_new_events(event):
    assert validate_events([event]) == [event]


@pytest.mark.parametrize("event", ["upgrade", "deleted", "download_warning"])
def test_validate_events_accepts_new_events_alongside_old(event):
    result = validate_events([event, "grabbed"])
    assert result == [event, "grabbed"]


def test_validate_events_still_rejects_unknown():
    with pytest.raises(ValueError):
        validate_events(["not_an_event"])


def test_validate_events_rejects_removed_or_misspelled_variants():
    with pytest.raises(ValueError):
        validate_events(["upgrde"])  # typo
    with pytest.raises(ValueError):
        validate_events([""])


def test_validate_events_dedupes_preserving_input_order():
    assert validate_events(["upgrade", "upgrade"]) == ["upgrade"]


def test_validate_events_dedupe_does_not_sort_into_events_order():
    # validate_events preserves caller order, not EVENTS order.
    assert validate_events(["deleted", "upgrade", "deleted"]) == ["deleted", "upgrade"]


def test_validate_events_empty_list():
    assert validate_events([]) == []


# ── 3. get_app_url: store helper ────────────────────────────────────────────


def test_get_app_url_returns_set_value():
    store = _FakeStore(value="https://media.example.com")
    assert get_app_url(store) == "https://media.example.com"


def test_get_app_url_reads_the_notifications_app_url_key():
    store = _FakeStore(value="")
    get_app_url(store)
    assert store.asked_keys == ["notifications.app_url"]


def test_get_app_url_returns_empty_string_when_store_returns_none():
    assert get_app_url(_FakeStore(value=None)) == ""


def test_get_app_url_swallows_store_errors():
    assert get_app_url(_FakeStore(raises=True)) == ""


def test_get_app_url_missing_setting_row_is_empty_string(db_session, secret_box):
    # Before the settings key is defined, store.get raises UnknownSettingError;
    # get_app_url must fall back to "" rather than propagate.
    store = SettingsStore(db_session, secret_box)
    assert get_app_url(store) == ""


# ── 4. Settings models carry app_url with an empty-string default ───────────


def test_settings_response_app_url_defaults_to_empty():
    assert SettingsResponse(ntfy_base_url="https://ntfy.sh").app_url == ""


def test_settings_update_body_app_url_defaults_to_empty():
    assert SettingsUpdateBody(ntfy_base_url="https://ntfy.sh").app_url == ""


def test_settings_update_body_accepts_explicit_app_url():
    body = SettingsUpdateBody(ntfy_base_url="https://ntfy.sh", app_url="https://app.example.com")
    assert body.app_url == "https://app.example.com"


def test_settings_response_accepts_explicit_app_url():
    resp = SettingsResponse(ntfy_base_url="https://ntfy.sh", app_url="https://app.example.com")
    assert resp.app_url == "https://app.example.com"


def test_settings_update_body_still_valid_without_app_url():
    # Old PUT bodies that only send ntfy_base_url remain valid.
    body = SettingsUpdateBody(**{"ntfy_base_url": "https://ntfy.sh"})
    assert body.ntfy_base_url == "https://ntfy.sh"
    assert body.app_url == ""