"""Tests for task 162b: the health_watch job passes the opt-in checks."""

import pytest
from fastapi.testclient import TestClient

from all_togetharr.main import create_app
from all_togetharr.notifications import health_watch as health_watch_module
from all_togetharr.platform.health import flaresolverr_ping
from all_togetharr.platform.settings import Settings


@pytest.fixture
def settings(tmp_path):
    # conftest sets DEFINITIONS_BASE_URL="" in the environment, which
    # pydantic-settings would apply over the default; pass it explicitly.
    return Settings(
        config_dir=tmp_path / "config",
        data_dir=tmp_path / "data",
        definitions_base_url="https://definitions.test",
    )


@pytest.fixture
def recorder(monkeypatch):
    calls = []

    def fake(db, **kwargs):
        calls.append(kwargs)
        return []

    monkeypatch.setattr(health_watch_module, "run_checks", fake)
    return calls


def _run_handler(app):
    with TestClient(app):
        # Stop the real runner first: its own tick could run health_watch
        # and add extra calls to the recorder.
        app.state.job_runner.stop()
        session = app.state.session_factory()
        try:
            handler = app.state.job_runner._handlers["health_watch"]
            handler(session, {})
        finally:
            session.close()


def test_job_passes_all_three_checks(settings, recorder):
    app = create_app(settings)
    _run_handler(app)

    assert len(recorder) == 1
    call = recorder[0]
    assert call["definition_exists"] == app.state.definition_store.exists
    assert call["flaresolverr_reachable"] is flaresolverr_ping
    assert call["definitions_updated_at"] == app.state.definition_store.last_success_at


def test_job_skips_definition_age_without_base_url(tmp_path, recorder):
    settings = Settings(
        config_dir=tmp_path / "config",
        data_dir=tmp_path / "data",
        definitions_base_url="",
    )
    assert settings.definitions_base_url == ""
    app = create_app(settings)
    _run_handler(app)

    assert len(recorder) == 1
    call = recorder[0]
    assert call["definitions_updated_at"] is None
    assert call["definition_exists"] == app.state.definition_store.exists
    assert call["flaresolverr_reachable"] is flaresolverr_ping
