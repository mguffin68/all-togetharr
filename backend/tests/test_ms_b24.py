"""Stage 3 B24: health media server warning names the active server."""

import pytest

from all_togetharr.media_server.models import MediaServer
from all_togetharr.platform.health import _check_media_server, run_checks


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db:
        yield db
        db.rollback()


def _add_server(
    db,
    kind,
    *,
    active,
    enabled=True,
    consecutive_failures=0,
    last_error_kind=None,
):
    row = MediaServer(
        kind=kind,
        base_url=f"http://{kind}.internal:8096",
        native_url=f"http://{kind}.internal:8090" if kind == "silo" else None,
        api_key_encrypted="enc-key",
        enabled=enabled,
        path_mappings=[],
        is_active=active,
        consecutive_failures=consecutive_failures,
        last_error_kind=last_error_kind,
    )
    db.add(row)
    db.commit()
    return row


def test_jellyfin_warning_uses_its_name_and_media_server_tab(session):
    _add_server(
        session,
        "jellyfin",
        active=True,
        consecutive_failures=2,
        last_error_kind="network",
    )
    checks = _check_media_server(session)
    assert len(checks) == 1
    assert checks[0].level == "warning"
    assert checks[0].message == "Jellyfin is unreachable (network)."
    assert "Check that Jellyfin is running" in checks[0].fix
    assert "Settings > Media Server" in checks[0].fix
    assert "Settings > Jellyfin" not in checks[0].fix


def test_silo_warning_names_silo_even_with_lower_id_inactive_jellyfin(session):
    _add_server(
        session,
        "jellyfin",
        active=False,
        consecutive_failures=4,
        last_error_kind="network",
    )
    _add_server(
        session,
        "silo",
        active=True,
        consecutive_failures=3,
        last_error_kind="timeout",
    )
    checks = _check_media_server(session)
    assert len(checks) == 1
    assert checks[0].message == "Silo is unreachable (timeout)."
    assert "Check that Silo is running" in checks[0].fix
    assert "Settings > Media Server" in checks[0].fix
    assert "Jellyfin" not in checks[0].message
    assert "Jellyfin" not in checks[0].fix


def test_jellyfin_active_ignores_lower_id_failing_silo(session):
    _add_server(
        session,
        "silo",
        active=False,
        consecutive_failures=4,
        last_error_kind="timeout",
    )
    _add_server(
        session,
        "jellyfin",
        active=True,
        consecutive_failures=0,
        last_error_kind=None,
    )
    assert [c for c in run_checks(session) if c.source == "media_server"] == []


def test_nothing_saved_gives_no_warning(session):
    assert [c for c in run_checks(session) if c.source == "media_server"] == []


def test_disabled_active_server_gives_no_warning(session):
    _add_server(
        session,
        "jellyfin",
        active=True,
        enabled=False,
        consecutive_failures=3,
        last_error_kind="network",
    )
    assert [c for c in run_checks(session) if c.source == "media_server"] == []


def test_disabled_silo_gives_no_warning_even_if_jellyfin_failing(session):
    _add_server(
        session,
        "jellyfin",
        active=False,
        consecutive_failures=3,
        last_error_kind="network",
    )
    _add_server(
        session,
        "silo",
        active=True,
        enabled=False,
        consecutive_failures=3,
        last_error_kind="network",
    )
    assert [c for c in run_checks(session) if c.source == "media_server"] == []
