"""Issue #128: the health check list, statuses and report."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from all_togetharr.catalog.models import RootFolder
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.downloads.models import DownloadClient, RemotePathMapping
from all_togetharr.indexers.models import Indexer
from all_togetharr.media_server.models import MediaServer
from all_togetharr.notifications.health_watch import watch_health
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.notifications.service import SEND_JOB
from all_togetharr.platform import health as health_module
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.health import clear_cache, run_checks, run_report
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.settings_store import Setting

PASSWORD = "correct horse battery"
HEALTH_URL = "/api/v1/health/checks"
NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)

TABLE_ORDER = [
    "indexers",
    "download_client",
    "root_folders",
    "hardlinks",
    "media_server",
    "tmdb",
    "requests",
    "indexer_definitions",
    "flaresolverr",
    "definition_updates",
]

EXPECTED_META = {
    "indexers": (
        "Indexers",
        "Checks that at least one is enabled and that none was paused or failing "
        "at its last contact.",
    ),
    "download_client": (
        "Download client",
        "Checks that one is set up and enabled, and that the last contact with it worked.",
    ),
    "root_folders": (
        "Root folders",
        "Checks that at least one is set, and that each one exists, can be written to "
        "and has at least 10% free space.",
    ),
    "hardlinks": (
        "Hardlinks",
        "Checks that downloads and library folders are on the same filesystem.",
    ),
    "media_server": (
        "Media server",
        "Checks that the last contact with the active server worked.",
    ),
    "tmdb": (
        "TMDB",
        "Checks that an API key is saved. The key itself isn't tested.",
    ),
    "requests": (
        "Requests",
        "Checks that a quality profile and a root folder are chosen for movies and "
        "for series.",
    ),
    "indexer_definitions": (
        "Indexer definitions",
        "Checks that each enabled Cardigann indexer has its definition file.",
    ),
    "flaresolverr": (
        "FlareSolverr",
        "Checks that it can be reached at its saved address.",
    ),
    "definition_updates": (
        "Definition updates",
        "Checks that indexer definitions were downloaded in the last 7 days.",
    ),
}


@pytest.fixture(autouse=True)
def _clear_health_cache():
    clear_cache()
    yield
    clear_cache()


def login_as(client, role=Role.MANAGER, name="Manager"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def add_indexer(
    session,
    name="Idx",
    *,
    kind="torznab",
    enabled=True,
    consecutive_failures=0,
    last_error_kind=None,
    disabled_until=None,
    last_success_at=None,
    definition_file=None,
):
    if kind == "cardigann":
        indexer = Indexer(
            kind="cardigann",
            name=name,
            definition_file=definition_file or "tracker.yml",
            settings_encrypted="encrypted",
            url=f"https://{name.lower()}.test/",
            enabled=enabled,
            categories=[2000],
            consecutive_failures=consecutive_failures,
            last_error_kind=last_error_kind,
            disabled_until=disabled_until,
            last_success_at=last_success_at,
        )
    else:
        indexer = Indexer(
            name=name,
            base_url="https://example.com/api",
            api_key_encrypted="encrypted",
            categories=[2000],
            enabled=enabled,
            consecutive_failures=consecutive_failures,
            last_error_kind=last_error_kind,
            disabled_until=disabled_until,
            last_success_at=last_success_at,
        )
    session.add(indexer)
    session.commit()
    return indexer


def add_client(
    session,
    *,
    enabled=True,
    consecutive_failures=0,
    last_error_kind=None,
    last_success_at=None,
):
    client = DownloadClient(
        kind="qbittorrent",
        base_url="https://example.com",
        username="user",
        password_encrypted="encrypted",
        category="all-togetharr",
        enabled=enabled,
        consecutive_failures=consecutive_failures,
        last_error_kind=last_error_kind,
        last_success_at=last_success_at,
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


def add_media_server(
    session,
    *,
    enabled=True,
    active=True,
    consecutive_failures=0,
    last_error_kind=None,
    last_success_at=None,
):
    server = MediaServer(
        kind="jellyfin",
        base_url="https://example.com",
        api_key_encrypted="encrypted",
        enabled=enabled,
        is_active=active,
        consecutive_failures=consecutive_failures,
        last_error_kind=last_error_kind,
        last_success_at=last_success_at,
    )
    session.add(server)
    session.commit()
    return server


def set_setting(session, key, value):
    session.add(Setting(key=key, value=json.dumps(value)))
    session.commit()


def fake_stat_map(devs):
    def _stat(path):
        return SimpleNamespace(st_dev=devs[path])
    return _stat


def fake_disk_usage(free, total):
    def _usage(path):
        return SimpleNamespace(free=free, total=total)
    return _usage


def check_for(report, source):
    return next(c for c in report.checks if c.source == source)


def statuses(report):
    return {c.source: c.status for c in report.checks}


def configure_healthy(session):
    folder = add_folder(session, "/library")
    add_indexer(
        session,
        "Card",
        kind="cardigann",
        definition_file="tracker.yml",
        last_success_at=NOW,
    )
    add_client(session, last_success_at=NOW)
    add_mapping(session, "/downloads", remote_path="/remote")
    add_media_server(session, last_success_at=NOW)
    set_setting(session, "tmdb.api_key", "tmdb-key")
    create_user(session, "Requester", Role.REQUESTER, password=PASSWORD)
    session.commit()
    profile = QualityProfile(name="HD", qualities=[], cutoff="Bluray-1080p")
    session.add(profile)
    session.commit()
    for kind in ("movie", "series"):
        set_setting(session, f"requests.{kind}_quality_profile_id", profile.id)
        set_setting(session, f"requests.{kind}_root_folder_id", folder.id)
    set_setting(session, "indexers.flaresolverr_url", "http://flaresolverr:8191")
    return folder


def healthy_kwargs():
    return {
        "isdir": lambda path: True,
        "access": lambda path, mode: True,
        "disk_usage": fake_disk_usage(50, 100),
        "stat": fake_stat_map({"/downloads": 1, "/library": 1}),
        "definition_exists": lambda file: True,
        "flaresolverr_reachable": lambda url: True,
        "definitions_updated_at": lambda: NOW,
    }


# Empty database and names/descriptions


def test_empty_database_route_lists_ten_checks_with_exact_statuses(client):
    login_as(client)
    response = client.get(HEALTH_URL)
    assert response.status_code == 200
    data = response.json()

    checks = data["checks"]
    assert len(checks) == 10
    assert [c["source"] for c in checks] == [
        "tmdb",
        "indexers",
        "download_client",
        "root_folders",
        "hardlinks",
        "media_server",
        "requests",
        "indexer_definitions",
        "flaresolverr",
        "definition_updates",
    ]
    assert {c["source"]: (c["name"], c["description"]) for c in checks} == EXPECTED_META
    assert {c["source"]: c["status"] for c in checks} == {
        "indexers": "warning",
        "download_client": "warning",
        "root_folders": "warning",
        "hardlinks": "not_needed",
        "media_server": "not_set_up",
        "tmdb": "error",
        "requests": "not_needed",
        "indexer_definitions": "not_needed",
        "flaresolverr": "not_set_up",
        "definition_updates": "not_needed",
    }
    for check in checks:
        if check["status"] in {"error", "warning"}:
            assert check["detail"] is None
            assert check["problems"]
        else:
            assert check["detail"]
            assert check["problems"] == []


# Everything healthy


def test_all_healthy_checks_are_passed(session):
    configure_healthy(session)
    report = run_report(session, now=NOW, **healthy_kwargs())

    assert len(report.checks) == 10
    assert [c.source for c in report.checks] == TABLE_ORDER
    assert {c.source: (c.name, c.description) for c in report.checks} == EXPECTED_META
    assert all(c.status == "passed" for c in report.checks)
    assert all(c.detail is None and c.problems == [] for c in report.checks)
    assert report.problems == []
    assert run_checks(session, now=NOW, **healthy_kwargs()) == []


# Grey cases


def test_indexers_never_contacted_is_not_checked(session):
    add_indexer(session, "Never", last_success_at=None)
    report = run_report(session, now=NOW)
    check = check_for(report, "indexers")

    assert check.status == "not_checked"
    assert check.detail == "1 of 1 enabled indexers haven't been contacted yet."
    assert check.problems == []
    assert [
        c for c in run_checks(session, now=NOW) if c.source == "indexers"
    ] == []


def test_indexers_one_of_two_contacted_is_not_checked(session):
    add_indexer(session, "Contacted", last_success_at=NOW)
    add_indexer(session, "Never", last_success_at=None)
    report = run_report(session, now=NOW)
    check = check_for(report, "indexers")

    assert check.status == "not_checked"
    assert check.detail == "1 of 2 enabled indexers haven't been contacted yet."
    assert check.problems == []


def test_indexers_all_contacted_is_passed(session):
    add_indexer(session, "One", last_success_at=NOW)
    add_indexer(session, "Two", last_success_at=NOW)
    report = run_report(session, now=NOW)
    check = check_for(report, "indexers")

    assert check.status == "passed"
    assert check.detail is None
    assert check.problems == []


def test_download_client_never_contacted_is_not_checked(session):
    add_client(session, last_success_at=None)
    report = run_report(session, now=NOW)
    check = check_for(report, "download_client")

    assert check.status == "not_checked"
    assert check.detail == "There has been no contact with it yet."
    assert check.problems == []
    assert [
        c for c in run_checks(session, now=NOW) if c.source == "download_client"
    ] == []


def test_hardlinks_no_mapping_is_not_needed(session):
    report = run_report(session, now=NOW)
    check = check_for(report, "hardlinks")

    assert check.status == "not_needed"
    assert check.detail == "No path mapping is set."
    assert check.problems == []


def test_hardlinks_no_mapping_wins_over_no_root_folder(session):
    report = run_report(session, now=NOW, isdir=lambda path: False)
    check = check_for(report, "hardlinks")

    assert check.status == "not_needed"
    assert check.detail == "No path mapping is set."


def test_hardlinks_no_root_folder_is_not_set_up(session):
    add_mapping(session, "/downloads")
    report = run_report(session, now=NOW, isdir=lambda path: False)
    check = check_for(report, "hardlinks")

    assert check.status == "not_set_up"
    assert check.detail == "No root folder is set."
    assert check.problems == []


def test_hardlinks_skipped_folder_is_not_checked(session):
    add_mapping(session, "/downloads")
    add_folder(session, "/library")
    report = run_report(
        session,
        now=NOW,
        isdir=lambda path: path == "/downloads",
    )
    check = check_for(report, "hardlinks")

    assert check.status == "not_checked"
    assert check.detail == "Some folders couldn't be read, so they weren't compared."
    assert check.problems == []
    assert [
        c
        for c in run_checks(
            session, now=NOW, isdir=lambda path: path == "/downloads"
        )
        if c.source == "hardlinks"
    ] == []


def test_hardlinks_missing_local_path_is_not_checked(session):
    add_mapping(session, "/downloads")
    add_folder(session, "/library")
    report = run_report(
        session,
        now=NOW,
        isdir=lambda path: path == "/library",
    )
    check = check_for(report, "hardlinks")

    assert check.status == "not_checked"
    assert check.detail == "Some folders couldn't be read, so they weren't compared."
    assert check.problems == []
    assert [
        c
        for c in run_checks(
            session, now=NOW, isdir=lambda path: path == "/library"
        )
        if c.source == "hardlinks"
    ] == []


def test_hardlinks_stat_oserror_is_not_checked(session):
    add_mapping(session, "/downloads")
    add_folder(session, "/library")

    def raising_stat(path):
        raise OSError("gone")

    report = run_report(
        session,
        now=NOW,
        isdir=lambda path: True,
        stat=raising_stat,
    )
    check = check_for(report, "hardlinks")

    assert check.status == "not_checked"
    assert check.detail == "Some folders couldn't be read, so they weren't compared."
    assert check.problems == []


def test_hardlinks_skipped_folder_plus_mismatch_is_warning(session):
    add_mapping(session, "/downloads")
    add_folder(session, "/missing")
    add_folder(session, "/library")
    report = run_report(
        session,
        now=NOW,
        isdir=lambda path: path != "/missing",
        stat=fake_stat_map({"/downloads": 1, "/library": 2}),
    )
    check = check_for(report, "hardlinks")

    assert check.status == "warning"
    assert check.detail is None
    assert len(check.problems) == 1
    assert check.problems[0].level == "warning"
    assert "are on different filesystems" in check.problems[0].message
    assert check.problems == [p for p in report.problems if p.source == "hardlinks"]


def test_media_server_none_is_not_set_up(session):
    report = run_report(session, now=NOW)
    check = check_for(report, "media_server")

    assert check.status == "not_set_up"
    assert check.detail == "No media server is turned on."
    assert check.problems == []


def test_media_server_disabled_is_not_set_up(session):
    add_media_server(session, enabled=False, last_success_at=NOW)
    report = run_report(session, now=NOW)
    check = check_for(report, "media_server")

    assert check.status == "not_set_up"
    assert check.detail == "No media server is turned on."
    assert check.problems == []


def test_media_server_never_contacted_is_not_checked(session):
    add_media_server(session, last_success_at=None)
    report = run_report(session, now=NOW)
    check = check_for(report, "media_server")

    assert check.status == "not_checked"
    assert check.detail == "There has been no contact with it yet."
    assert check.problems == []


def test_requests_without_requester_is_not_needed(session):
    report = run_report(session, now=NOW)
    check = check_for(report, "requests")

    assert check.status == "not_needed"
    assert check.detail == "Nobody has the Requester role."
    assert check.problems == []


def test_indexer_definitions_without_enabled_cardigann_is_not_needed(session):
    add_indexer(session, "DisabledCard", kind="cardigann", enabled=False)
    add_indexer(session, "Torz", kind="torznab", enabled=True, last_success_at=NOW)
    report = run_report(session, now=NOW, definition_exists=lambda file: True)
    check = check_for(report, "indexer_definitions")

    assert check.status == "not_needed"
    assert check.detail == "No enabled indexer uses a definition file."
    assert check.problems == []


def test_flaresolverr_without_address_is_not_set_up(session):
    report = run_report(session, now=NOW, flaresolverr_reachable=lambda url: True)
    check = check_for(report, "flaresolverr")

    assert check.status == "not_set_up"
    assert check.detail == "No FlareSolverr address is saved."
    assert check.problems == []


def test_flaresolverr_blank_address_is_not_set_up(session):
    set_setting(session, "indexers.flaresolverr_url", "   ")
    report = run_report(session, now=NOW, flaresolverr_reachable=lambda url: True)
    check = check_for(report, "flaresolverr")

    assert check.status == "not_set_up"
    assert check.detail == "No FlareSolverr address is saved."


def test_definition_updates_off_is_not_needed(session):
    report = run_report(session, now=NOW)
    check = check_for(report, "definition_updates")

    assert check.status == "not_needed"
    assert check.detail == "Downloading definitions is turned off."
    assert check.problems == []


def test_optional_checks_without_callables_are_not_checked(session):
    report = run_report(session, now=NOW)

    for source in ("indexer_definitions", "flaresolverr"):
        check = check_for(report, source)
        assert check.status == "not_checked"
        assert check.detail == "This check wasn't run."
        assert check.problems == []


# Problems, crashes and ordering


def test_mixed_indexer_problems_status_error_and_problems_match_items(client, session):
    login_as(client)
    until = datetime.now(UTC) + timedelta(hours=1)
    add_indexer(session, "Paused", disabled_until=until)
    add_indexer(session, "Failing", consecutive_failures=2, last_error_kind="network")

    response = client.get(HEALTH_URL)
    assert response.status_code == 200
    data = response.json()
    indexers_items = [item for item in data["items"] if item["source"] == "indexers"]
    check = next(c for c in data["checks"] if c["source"] == "indexers")

    assert check["status"] == "error"
    assert check["detail"] is None
    assert check["problems"] == indexers_items
    assert len(check["problems"]) == 3
    assert {p["level"] for p in check["problems"]} == {"error", "warning"}


def test_status_is_worst_problem_not_last(session):
    add_folder(session, "/missing")
    add_folder(session, "/lowspace")
    report = run_report(
        session,
        now=NOW,
        isdir=lambda path: path != "/missing",
        access=lambda path, mode: True,
        disk_usage=fake_disk_usage(5, 100),
    )
    check = check_for(report, "root_folders")

    assert [p.level for p in check.problems] == ["error", "warning"]
    assert check.status == "error"
    assert check.detail is None


def test_crashed_group_is_error_and_other_nine_are_listed(session):
    add_folder(session, "/some/path")

    def raising_usage(path):
        raise OSError("boom")

    report = run_report(
        session,
        now=NOW,
        isdir=lambda path: True,
        access=lambda path, mode: True,
        disk_usage=raising_usage,
    )

    assert len(report.checks) == 10
    assert {c.source for c in report.checks} == set(TABLE_ORDER)
    check = check_for(report, "root_folders")
    assert check.status == "error"
    assert check.detail is None
    assert len(check.problems) == 1
    assert check.problems[0].level == "error"
    assert check.problems[0].message == "Health check failed: OSError"
    assert check.problems == [p for p in report.problems if p.source == "root_folders"]


def test_checks_order_is_error_warning_passed_grey_then_table(session):
    add_indexer(session, "Healthy", last_success_at=NOW)
    add_folder(session, "/missing")
    set_setting(session, "tmdb.api_key", "tmdb-key")

    report = run_report(
        session,
        now=NOW,
        isdir=lambda path: False,
        definition_exists=lambda file: True,
        flaresolverr_reachable=lambda url: True,
    )

    assert [c.source for c in report.checks] == [
        "root_folders",
        "download_client",
        "indexers",
        "tmdb",
        "hardlinks",
        "media_server",
        "requests",
        "indexer_definitions",
        "flaresolverr",
        "definition_updates",
    ]
    assert [c.status for c in report.checks] == [
        "error",
        "warning",
        "passed",
        "passed",
        "not_needed",
        "not_set_up",
        "not_needed",
        "not_needed",
        "not_set_up",
        "not_needed",
    ]


# run_checks and notifications


def test_run_checks_and_watch_health_ignore_grey_and_passed(client, session, tmp_path):
    add_indexer(session, "Healthy", last_success_at=NOW)
    add_client(session, last_success_at=NOW)
    add_folder(session, str(tmp_path))
    set_setting(session, "tmdb.api_key", "tmdb-key")

    report = run_report(
        session,
        now=NOW,
        disk_usage=fake_disk_usage(50, 100),
        definition_exists=lambda file: True,
        flaresolverr_reachable=lambda url: True,
    )
    report_statuses = statuses(report)
    assert set(report_statuses.values()) == {"passed", "not_needed", "not_set_up"}
    assert "passed" in report_statuses.values()
    assert "not_needed" in report_statuses.values()
    assert "not_set_up" in report_statuses.values()
    assert run_checks(
        session,
        now=NOW,
        disk_usage=fake_disk_usage(50, 100),
    ) == []

    session.add(NotificationChannel(
        type="ntfy",
        name="alerts",
        enabled=True,
        events=["health_issue"],
        settings={"topic": "t"},
    ))
    session.commit()

    def deterministic_run(db, **kwargs):
        return run_checks(
            db,
            disk_usage=fake_disk_usage(50, 100),
            **kwargs,
        )

    secret_box = client.app.state.secret_box
    assert watch_health(session, secret_box=secret_box, run=deterministic_run) == 0
    assert watch_health(session, secret_box=secret_box, run=deterministic_run) == 0
    session.expire_all()
    jobs = list(session.execute(select(Job).where(Job.name == SEND_JOB)).scalars())
    assert jobs == []


# FlareSolverr contact and cache


def test_route_contacts_flaresolverr_once_and_caches(client, session, monkeypatch):
    login_as(client)
    set_setting(session, "indexers.flaresolverr_url", "http://flaresolverr:8191")
    calls = []

    def fake_ping(url, **kwargs):
        calls.append(url)
        return True

    monkeypatch.setattr(health_module, "flaresolverr_ping", fake_ping)

    first = client.get(HEALTH_URL)
    second = client.get(HEALTH_URL)
    assert first.status_code == 200
    assert second.status_code == 200
    assert calls == ["http://flaresolverr:8191"]
    check = next(c for c in second.json()["checks"] if c["source"] == "flaresolverr")
    assert check["status"] == "passed"
    assert check["detail"] is None

    refreshed = client.get(HEALTH_URL + "?refresh=true")
    assert refreshed.status_code == 200
    assert len(calls) == 2
