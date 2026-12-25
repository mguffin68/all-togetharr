import logging
import os

import pytest
from fastapi.testclient import TestClient

from all_togetharr.main import create_app
from all_togetharr.platform.jobs.runner import JobRunner
from all_togetharr.platform.settings import Settings

# Definition updates are off for every test unless a test opts in explicitly.
os.environ["DEFINITIONS_BASE_URL"] = ""


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "live_job_runner: let JobRunner.start run its background thread in this test",
    )


@pytest.fixture(autouse=True)
def _no_background_job_runner(request, monkeypatch):
    """Tests never get a background JobRunner thread unless they ask for one (#105).

    The app starts its runner on startup; that thread runs due jobs on the test's
    database at random moments. Mark a test or module with
    @pytest.mark.live_job_runner to keep the real start().
    """
    if request.node.get_closest_marker("live_job_runner") is None:
        monkeypatch.setattr(JobRunner, "start", lambda self: None)


SETTINGS_ENV_VARS = (
    "CONFIG_DIR", "DATA_DIR", "DATABASE_URL", "LOG_LEVEL", "TZ", "COOKIE_SECURE", "STATIC_DIR",
    "GEOIP_PATH", "ENGINE_TOKEN",
)


@pytest.fixture(autouse=True)
def clean_settings_env(monkeypatch):
    """Keep the developer's shell environment out of every test."""
    for name in SETTINGS_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def restore_logging():
    """Undo any global logging changes made by the app during a test."""
    names = (None, "uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "httpcore")
    loggers = [logging.getLogger(name) for name in names]
    saved = [(lg, lg.handlers[:], lg.level, lg.propagate, lg.disabled) for lg in loggers]
    yield
    for logger, handlers, level, propagate, disabled in saved:
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate
        logger.disabled = disabled


@pytest.fixture
def settings(tmp_path):
    return Settings(config_dir=tmp_path / "config", data_dir=tmp_path / "data")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session
        db_session.rollback()
