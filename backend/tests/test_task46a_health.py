"""Task 46a: health check service."""

import re
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from all_togetharr.catalog.models import RootFolder
from all_togetharr.downloads.models import DownloadClient, RemotePathMapping
from all_togetharr.indexers.models import Indexer
from all_togetharr.media_server.models import MediaServer
from all_togetharr.platform import health as health_module
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.health import clear_cache, get_report, run_checks

PASSWORD = "correct horse battery"
INDEXER_URL = "/api/v1/indexers"
HEALTH_URL = "/api/v1/health/checks"


@pytest.fixture(autouse=True)
def _clear_health_cache():
    clear_cache()
    yield
    clear_cache()


def login_as(client, role, name="Viewer"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def add_indexer(session, name="Idx", enabled=True, consecutive_failures=0,
                last_error_kind=None, disabled_until=None):
    indexer = Indexer(
        name=name,
        base_url="https://example.com/api",
        api_key_encrypted="encrypted",
        categories=[2000],
        enabled=enabled,
        consecutive_failures=consecutive_failures,
        last_error_kind=last_error_kind,
        disabled_until=disabled_until,
    )
    session.add(indexer)
    session.commit()
    return indexer


def add_client(session, enabled=True, consecutive_failures=0, last_error_kind=None):
    client = DownloadClient(
        kind="qbittorrent",
        base_url="https://example.com",
        username="user",
        password_encrypted="encrypted",
        category="all-togetharr",
        enabled=enabled,
        consecutive_failures=consecutive_failures,
        last_error_kind=last_error_kind,
    )
    session.add(client)
    session.commit()
    return client


def add_folder(session, path):
    folder = RootFolder(path=path)
    session.add(folder)
    session.commit()
    return folder


def add_mapping(session, local_path, remote_path="/remote"):
    mapping = RemotePathMapping(remote_path=remote_path, local_path=local_path)
    session.add(mapping)
    session.commit()
    return mapping


def add_media_server(session, enabled=True, consecutive_failures=0, last_error_kind=None):
    server = MediaServer(
        kind="jellyfin",
        base_url="https://example.com",
        api_key_encrypted="encrypted",
        enabled=enabled,
        consecutive_failures=consecutive_failures,
        last_error_kind=last_error_kind,
    )
    session.add(server)
    session.commit()
    return server


def fake_stat_map(devs):
    def _stat(path):
        return SimpleNamespace(st_dev=devs[path])
    return _stat


def fake_disk_usage(free, total):
    def _usage(path):
        return SimpleNamespace(free=free, total=total)
    return _usage


def checks_for(checks, source):
    return [c for c in checks if c.source == source]


# Indexers

def test_no_indexers(session):
    checks = run_checks(session)
    indexer_checks = checks_for(checks, "indexers")
    assert len(indexer_checks) == 1
    assert indexer_checks[0].level == "warning"
    assert indexer_checks[0].message == "No indexers are enabled."
    assert indexer_checks[0].fix == "Add or enable an indexer in Settings > Indexers."


def test_paused_indexer(session):
    until = datetime.now(UTC) + timedelta(hours=1)
    add_indexer(session, "PausedIdx", disabled_until=until)
    checks = run_checks(session)
    indexer_checks = checks_for(checks, "indexers")
    warning = next(c for c in indexer_checks if c.level == "warning")
    assert warning.message.startswith(
        "Indexer PausedIdx is paused after repeated failures until "
    )
    assert any(c.level == "error" and c.message == "All indexers are unavailable."
               for c in indexer_checks)


def test_failing_indexer(session):
    add_indexer(session, "FailIdx", consecutive_failures=3, last_error_kind="network")
    checks = run_checks(session)
    indexer_checks = checks_for(checks, "indexers")
    warning = next(c for c in indexer_checks if c.level == "warning")
    assert warning.message == "Indexer FailIdx is failing (network)."
    assert any(c.level == "error" and c.message == "All indexers are unavailable."
               for c in indexer_checks)


def test_all_unavailable_error(session):
    until = datetime.now(UTC) + timedelta(hours=1)
    add_indexer(session, "PausedIdx", disabled_until=until)
    add_indexer(session, "FailIdx", consecutive_failures=2, last_error_kind="network")
    checks = run_checks(session)
    assert any(c.level == "error" and c.message == "All indexers are unavailable."
               for c in checks)


def test_healthy_indexer_avoids_all_unavailable_error(session):
    add_indexer(session, "HealthyIdx")
    add_indexer(session, "FailIdx", consecutive_failures=2, last_error_kind="network")
    checks = run_checks(session)
    assert not any(c.level == "error" and c.message == "All indexers are unavailable."
                   for c in checks)


def test_disabled_indexers_are_ignored(session):
    add_indexer(session, "DisabledIdx", enabled=False, consecutive_failures=5,
                last_error_kind="network")
    checks = run_checks(session)
    indexer_checks = checks_for(checks, "indexers")
    assert len(indexer_checks) == 1
    assert indexer_checks[0].message == "No indexers are enabled."


def test_disabled_indexer_does_not_block_healthy_indexer(session):
    add_indexer(session, "HealthyIdx")
    add_indexer(session, "DisabledIdx", enabled=False, consecutive_failures=5,
                last_error_kind="network")
    checks = run_checks(session)
    assert checks_for(checks, "indexers") == []


# Download client

def test_no_download_client(session):
    checks = run_checks(session)
    client_checks = checks_for(checks, "download_client")
    assert len(client_checks) == 1
    assert client_checks[0].level == "warning"
    assert client_checks[0].message == "No download client is configured."


def test_disabled_download_client_warns(session):
    add_client(session, enabled=False)
    checks = run_checks(session)
    client_checks = checks_for(checks, "download_client")
    assert len(client_checks) == 1
    assert client_checks[0].level == "warning"
    assert client_checks[0].message == "No download client is configured."


def test_failing_download_client_errors(session):
    add_client(session, consecutive_failures=2, last_error_kind="network")
    checks = run_checks(session)
    client_checks = checks_for(checks, "download_client")
    assert len(client_checks) == 1
    assert client_checks[0].level == "error"
    assert client_checks[0].message == "The download client is unreachable (network)."


# Root folders

def test_missing_root_folder(session):
    add_folder(session, "/nonexistent/path")
    checks = run_checks(session, isdir=lambda p: False)
    folder_checks = checks_for(checks, "root_folders")
    assert any(c.level == "error" and c.message == "Root folder /nonexistent/path is missing."
               for c in folder_checks)


def test_unwritable_root_folder(session):
    add_folder(session, "/some/path")
    checks = run_checks(session, isdir=lambda p: True, access=lambda p, mode: False)
    folder_checks = checks_for(checks, "root_folders")
    assert any(c.level == "error" and c.message == "Root folder /some/path is not writable."
               for c in folder_checks)


def test_low_disk_space_warns(session):
    add_folder(session, "/some/path")
    checks = run_checks(session, isdir=lambda p: True, access=lambda p, mode: True,
                        disk_usage=fake_disk_usage(5, 100))
    folder_checks = checks_for(checks, "root_folders")
    assert any(c.level == "warning"
               and c.message == "Root folder /some/path has less than 10% free space."
               for c in folder_checks)


def test_exactly_ten_percent_free_is_fine(session):
    add_folder(session, "/some/path")
    checks = run_checks(session, isdir=lambda p: True, access=lambda p, mode: True,
                        disk_usage=fake_disk_usage(10, 100))
    assert checks_for(checks, "root_folders") == []


# Hardlinks

def test_different_filesystems_warn(session):
    add_mapping(session, "/downloads")
    add_folder(session, "/library")
    checks = run_checks(
        session,
        stat=fake_stat_map({"/downloads": 1, "/library": 2}),
        isdir=lambda p: True,
    )
    link_checks = checks_for(checks, "hardlinks")
    assert len(link_checks) == 1
    assert link_checks[0].level == "warning"
    assert link_checks[0].message == (
        "/downloads and /library are on different filesystems, "
        "so imports will be copied instead of hardlinked."
    )


def test_same_filesystem_no_warning(session):
    add_mapping(session, "/downloads")
    add_folder(session, "/library")
    checks = run_checks(
        session,
        stat=fake_stat_map({"/downloads": 1, "/library": 1}),
        isdir=lambda p: True,
    )
    assert checks_for(checks, "hardlinks") == []


def test_no_mappings_no_check(session):
    add_folder(session, "/library")
    checks = run_checks(
        session,
        stat=fake_stat_map({"/library": 1}),
        isdir=lambda p: True,
    )
    assert checks_for(checks, "hardlinks") == []


def test_stat_oserror_skips_pair(session):
    add_mapping(session, "/downloads")
    add_folder(session, "/library")

    def raising(path):
        raise OSError("gone")

    checks = run_checks(session, stat=raising, isdir=lambda p: True)
    assert checks_for(checks, "hardlinks") == []


def test_missing_mapping_local_path_is_skipped(session):
    add_mapping(session, "/downloads")
    add_folder(session, "/library")
    checks = run_checks(
        session,
        stat=fake_stat_map({"/downloads": 1, "/library": 2}),
        isdir=lambda p: p == "/library",
    )
    assert checks_for(checks, "hardlinks") == []


# Media server

def test_failing_jellyfin_warns(session):
    add_media_server(session, consecutive_failures=2, last_error_kind="network")
    checks = run_checks(session)
    media_checks = checks_for(checks, "media_server")
    assert len(media_checks) == 1
    assert media_checks[0].level == "warning"
    assert media_checks[0].message == "Jellyfin is unreachable (network)."


def test_no_jellyfin_no_check(session):
    checks = run_checks(session)
    assert checks_for(checks, "media_server") == []


def test_disabled_jellyfin_no_check(session):
    add_media_server(session, enabled=False, consecutive_failures=3,
                     last_error_kind="network")
    checks = run_checks(session)
    assert checks_for(checks, "media_server") == []


# Ordering and exception containment

def test_errors_come_first(session):
    add_client(session, consecutive_failures=2, last_error_kind="network")
    add_indexer(session, "FailIdx", consecutive_failures=2, last_error_kind="network")
    checks = run_checks(session)
    levels = [c.level for c in checks]
    assert levels == sorted(levels, key=lambda lvl: 0 if lvl == "error" else 1)
    errors = [c for c in checks if c.level == "error"]
    assert errors[0].source == "download_client"
    assert errors[1].source == "indexers"


def test_check_group_exception_is_contained(session):
    add_folder(session, "/some/path")

    def raising_usage(path):
        raise OSError("boom")

    checks = run_checks(session, isdir=lambda p: True, access=lambda p, mode: True,
                        disk_usage=raising_usage)
    errors = [c for c in checks if c.level == "error"]
    assert any(c.source == "root_folders"
               and c.message == "Health check failed: OSError"
               for c in errors)
    assert any(c.source == "indexers" for c in checks)


# Fix text tabs

def test_fix_texts_name_real_settings_tabs(session):
    until = datetime.now(UTC) + timedelta(hours=1)
    add_indexer(session, "PausedIdx", disabled_until=until)
    add_indexer(session, "FailIdx", consecutive_failures=2, last_error_kind="network")
    add_client(session, consecutive_failures=2, last_error_kind="network")
    add_folder(session, "/missing/path")
    add_folder(session, "/unwritable/path")
    add_folder(session, "/lowspace/path")
    add_folder(session, "/library")
    add_mapping(session, "/downloads")
    add_media_server(session, consecutive_failures=2, last_error_kind="network")
    checks = run_checks(
        session,
        isdir=lambda p: p != "/missing/path",
        access=lambda p, mode: p != "/unwritable/path",
        disk_usage=fake_disk_usage(5, 100),
        stat=fake_stat_map({
            "/downloads": 1,
            "/unwritable/path": 1,
            "/lowspace/path": 1,
            "/library": 2,
        }),
    )
    for source in ("indexers", "download_client", "root_folders", "hardlinks", "media_server"):
        assert checks_for(checks, source), f"expected a {source} check"
    allowed = ("Media", "Indexers", "Download client", "Media Server", "Profiles")
    for check in checks:
        for match in re.finditer(r"Settings > ", check.fix):
            rest = check.fix[match.end():]
            assert any(rest.startswith(tab) for tab in allowed), check.fix


# Cache

def test_get_checks_uses_cache(session, monkeypatch):
    calls = []
    real = health_module.run_report

    def counting(db, **kwargs):
        calls.append(1)
        return real(db, **kwargs)

    monkeypatch.setattr(health_module, "run_report", counting)
    get_report(session)
    get_report(session)
    assert len(calls) == 1


def test_get_checks_expires_after_60_seconds(session, monkeypatch):
    calls = []
    real = health_module.run_report

    def counting(db, **kwargs):
        calls.append(1)
        return real(db, **kwargs)

    monkeypatch.setattr(health_module, "run_report", counting)
    mono = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: mono[0])
    get_report(session)
    assert len(calls) == 1
    mono[0] += 61
    get_report(session)
    assert len(calls) == 2


def test_clear_cache_forces_rerun(session, monkeypatch):
    calls = []
    real = health_module.run_report

    def counting(db, **kwargs):
        calls.append(1)
        return real(db, **kwargs)

    monkeypatch.setattr(health_module, "run_report", counting)
    get_report(session)
    clear_cache()
    get_report(session)
    assert len(calls) == 2


def test_create_indexer_clears_cache(client, monkeypatch):
    login_as(client, Role.ADMIN, "Admin")
    calls = []
    real = health_module.run_report

    def counting(db, **kwargs):
        calls.append(1)
        return real(db, **kwargs)

    monkeypatch.setattr(health_module, "run_report", counting)
    response = client.get(HEALTH_URL)
    assert response.status_code == 200
    assert len(calls) == 1
    response = client.post(INDEXER_URL, json={
        "name": "NewIdx",
        "base_url": "https://example.com/api",
        "api_key": "key-12345",
        "categories": [2000],
        "priority": 25,
        "enabled": True,
    })
    assert response.status_code == 201
    response = client.get(HEALTH_URL)
    assert response.status_code == 200
    assert len(calls) == 2


# Route

def test_viewer_forbidden(client):
    login_as(client, Role.VIEWER)
    response = client.get(HEALTH_URL)
    assert response.status_code == 403


def test_unauthenticated_gets_401(client):
    response = client.get(HEALTH_URL)
    assert response.status_code == 401


def test_refresh_bypasses_cache(client, session):
    login_as(client, Role.MANAGER)
    response = client.get(HEALTH_URL)
    assert response.status_code == 200
    assert not any("is failing" in i["message"] for i in response.json()["items"])

    add_indexer(session, name="Failing", consecutive_failures=1, last_error_kind="timeout")

    response = client.get(HEALTH_URL)
    assert response.status_code == 200
    assert not any("is failing" in i["message"] for i in response.json()["items"])

    response = client.get(HEALTH_URL + "?refresh=true")
    assert response.status_code == 200
    assert any("is failing" in i["message"] for i in response.json()["items"])


# To-do flag

def test_setup_problems_are_todo(session):
    checks = run_checks(session)
    by_message = {c.message: c for c in checks}
    assert by_message["No indexers are enabled."].todo is True
    assert by_message["No download client is configured."].todo is True
    assert by_message["No root folder is set."].todo is True
    assert by_message[
        "No TMDB API key is set, so adding and matching movies won't work."
    ].todo is True


def test_requests_not_set_up_is_todo(session):
    create_user(session, "Requester", Role.REQUESTER, password=PASSWORD)
    session.commit()
    checks = run_checks(session)
    request_checks = checks_for(checks, "requests")
    assert len(request_checks) == 1
    assert request_checks[0].message == (
        "Requests aren't set up, so requesters can't request titles."
    )
    assert request_checks[0].todo is True


def test_missing_on_disk_is_not_todo(session):
    add_folder(session, "/nonexistent/path")
    checks = run_checks(session, isdir=lambda p: False)
    folder_checks = checks_for(checks, "root_folders")
    missing = next(
        c for c in folder_checks if c.message == "Root folder /nonexistent/path is missing."
    )
    assert missing.todo is False


def test_other_problems_are_not_todo(session):
    until = datetime.now(UTC) + timedelta(hours=1)
    add_indexer(session, "PausedIdx", disabled_until=until)
    checks = run_checks(session)
    assert all(not c.todo for c in checks if c.message.startswith("Indexer PausedIdx"))


def test_health_response_includes_todo_flag(client):
    login_as(client, Role.MANAGER)
    response = client.get(HEALTH_URL)
    assert response.status_code == 200
    data = response.json()
    assert all("todo" in item for item in data["items"])
    assert all("todo" in problem for check in data["checks"] for problem in check["problems"])
    by_message = {item["message"]: item for item in data["items"]}
    assert by_message["No indexers are enabled."]["todo"] is True
    assert by_message["No download client is configured."]["todo"] is True
    assert by_message["No root folder is set."]["todo"] is True
