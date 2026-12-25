"""Task 126c: Cardigann definition and FlareSolverr health checks."""

import json

import httpx
import pytest

from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.health import (
    clear_cache,
    definition_file_exists,
    flaresolverr_ping,
    run_checks,
)
from all_togetharr.platform.settings_store import Setting

PASSWORD = "correct horse battery"
HEALTH_URL = "/api/v1/health/checks"

MISSING_MESSAGE = "Indexer Cardigann uses definition gone, which is missing."
MISSING_FIX = "Pick the definition again or remove the indexer in Settings > Indexers."
FLARE_MESSAGE = "FlareSolverr can't be reached."
FLARE_FIX = (
    "Check that FlareSolverr is running and that its URL in "
    "Settings > Indexers is correct."
)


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


def add_cardigann(session, name="Cardigann", definition_file="gone", enabled=True):
    indexer = Indexer(
        kind="cardigann",
        name=name,
        definition_file=definition_file,
        settings_encrypted="encrypted",
        url=f"https://{name}.test/",
        enabled=enabled,
        categories=[2000],
    )
    session.add(indexer)
    session.commit()
    return indexer


def add_torznab(session, name="Torz"):
    indexer = Indexer(
        kind="torznab",
        name=name,
        base_url="https://example.com/api",
        api_key_encrypted="encrypted",
        enabled=True,
        categories=[2000],
    )
    session.add(indexer)
    session.commit()
    return indexer


def set_flaresolverr(session, value):
    session.add(Setting(key="indexers.flaresolverr_url", value=json.dumps(value)))
    session.commit()


def for_source(checks, source):
    return [c for c in checks if c.source == source]


# 1. Missing/present definition file

def test_missing_definition_warns_with_exact_text(session):
    add_cardigann(session, "Cardigann", "gone")

    checks = for_source(
        run_checks(session, definition_exists=lambda file: False),
        "indexer_definitions",
    )

    assert len(checks) == 1
    assert checks[0].level == "warning"
    assert checks[0].message == MISSING_MESSAGE
    assert checks[0].fix == MISSING_FIX


def test_definition_warning_disappears_when_file_is_back(session):
    add_cardigann(session, "Cardigann", "gone")

    missing = for_source(
        run_checks(session, definition_exists=lambda file: False),
        "indexer_definitions",
    )
    present = for_source(
        run_checks(session, definition_exists=lambda file: True),
        "indexer_definitions",
    )

    assert len(missing) == 1
    assert present == []


# 2. Disabled cardigann and torznab indexers

def test_disabled_cardigann_and_torznab_are_not_checked(session):
    add_cardigann(session, "Cardigann", "gone", enabled=False)
    add_cardigann(session, "Healthy", "present")
    add_torznab(session, "Torz")
    seen = []

    def definition_exists(file):
        seen.append(file)
        return file == "present"

    checks = for_source(run_checks(session, definition_exists=definition_exists),
                        "indexer_definitions")

    assert checks == []
    assert "Torz" not in seen
    assert seen == ["present"]


# 3. Definition file predicate

def test_definition_file_exists_finds_11_definition_only(tmp_path):
    path = tmp_path / "definitions" / "11" / "x.yml"
    path.parent.mkdir(parents=True)
    path.write_text("id: x\n")

    exists = definition_file_exists(tmp_path)

    assert exists("x") is True
    assert exists("missing") is False


def test_definition_file_exists_finds_custom_definition_only(tmp_path):
    path = tmp_path / "definitions" / "custom" / "y.yml"
    path.parent.mkdir(parents=True)
    path.write_text("id: y\n")

    exists = definition_file_exists(tmp_path)

    assert exists("y") is True
    assert exists("missing") is False


def test_definition_file_exists_rejects_traversal(tmp_path):
    # custom/../x.yml resolves to this file; only the name regex rejects it.
    decoy = tmp_path / "definitions" / "x.yml"
    decoy.parent.mkdir(parents=True)
    decoy.write_text("id: x\n")
    slashy = tmp_path / "definitions" / "custom" / "a" / "b.yml"
    slashy.parent.mkdir(parents=True)
    slashy.write_text("id: b\n")

    exists = definition_file_exists(tmp_path)

    assert exists("../x") is False
    assert exists("a/b") is False
    assert exists("/etc/passwd") is False


# 4. FlareSolverr health check

def test_unreachable_flaresolverr_warns_without_leaking_url(session):
    set_flaresolverr(session, "http://user:secret@example.com:8191")

    checks = for_source(
        run_checks(session, flaresolverr_reachable=lambda url: False),
        "flaresolverr",
    )

    assert len(checks) == 1
    assert checks[0].level == "warning"
    assert checks[0].message == FLARE_MESSAGE
    assert "http://" not in checks[0].message
    assert "user:secret" not in checks[0].message
    assert checks[0].fix == FLARE_FIX


def test_reachable_flaresolverr_has_no_check(session):
    set_flaresolverr(session, "http://localhost:8191")

    checks = for_source(
        run_checks(session, flaresolverr_reachable=lambda url: True),
        "flaresolverr",
    )

    assert checks == []


def test_unset_flaresolverr_never_calls_reachable(session):
    called = []

    def reachable(url):
        called.append(url)
        return False

    checks = for_source(run_checks(session, flaresolverr_reachable=reachable),
                        "flaresolverr")

    assert checks == []
    assert called == []


def test_null_flaresolverr_setting_is_not_configured(session):
    set_flaresolverr(session, None)
    called = []
    checks = for_source(
        run_checks(session,
                   flaresolverr_reachable=lambda url: called.append(url) or False),
        "flaresolverr",
    )
    assert checks == []
    assert called == []


# 5. FlareSolverr ping

def test_ping_accepts_any_http_response(monkeypatch):
    seen = {}

    def fake_get(url, **kwargs):
        seen.update(url=url, **kwargs)
        return httpx.Response(500, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)

    assert flaresolverr_ping("http://example.com:8191") is True
    assert seen == {"url": "http://example.com:8191", "timeout": 3.0}


@pytest.mark.parametrize("error", [
    httpx.ConnectError("no route"),
    httpx.ReadTimeout("too slow"),
])
def test_ping_returns_false_on_http_errors(monkeypatch, error):
    def fake_get(url, **kwargs):
        raise error

    monkeypatch.setattr(httpx, "get", fake_get)

    assert flaresolverr_ping("http://example.com:8191") is False


# 6. Backwards compatibility: no new kwargs

def test_default_run_checks_omits_new_sources(session):
    add_cardigann(session, "Cardigann", "gone")
    set_flaresolverr(session, "http://localhost:8191")

    checks = run_checks(session)

    assert for_source(checks, "indexer_definitions") == []
    assert for_source(checks, "flaresolverr") == []


# 7. Route integration

def test_route_reports_missing_definition(client, session, settings):
    login_as(client, Role.MANAGER)
    definition = settings.config_dir / "definitions" / "custom" / "gone.yml"
    assert not definition.exists()
    add_cardigann(session, "Cardigann", "gone")
    clear_cache()

    response = client.get(HEALTH_URL + "?refresh=true")

    assert response.status_code == 200
    items = [i for i in response.json()["items"]
             if i["source"] == "indexer_definitions"]
    assert len(items) == 1
    assert items[0]["level"] == "warning"
    assert items[0]["message"] == MISSING_MESSAGE
    assert items[0]["fix"] == MISSING_FIX
