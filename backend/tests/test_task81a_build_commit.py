"""Task 81a: the build commit exposed through settings and /api/health."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from all_togetharr.main import create_app
from all_togetharr.platform.settings import Settings

VALID_SHA = "36cd11e"


def _settings_without_git_sha(monkeypatch, tmp_path, value: str | None):
    if value is None:
        monkeypatch.delenv("GIT_SHA", raising=False)
    else:
        monkeypatch.setenv("GIT_SHA", value)
    return Settings(config_dir=tmp_path / "config", data_dir=tmp_path / "data")


def _client_for(settings):
    return TestClient(create_app(settings))


def test_health_reports_the_build_commit(monkeypatch, tmp_path):
    settings = _settings_without_git_sha(monkeypatch, tmp_path, VALID_SHA)

    with _client_for(settings) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["commit"] == VALID_SHA


def test_health_reports_null_commit_without_git_sha(monkeypatch, tmp_path):
    settings = _settings_without_git_sha(monkeypatch, tmp_path, None)

    with _client_for(settings) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["commit"] is None


def test_health_503_also_reports_the_build_commit(monkeypatch, tmp_path):
    settings = _settings_without_git_sha(monkeypatch, tmp_path, VALID_SHA)

    with _client_for(settings) as client:
        client.app.state.engine = create_engine("sqlite:////nonexistent-dir/broken.db")
        response = client.get("/api/health")

    assert response.status_code == 503
    assert response.json()["commit"] == VALID_SHA


@pytest.mark.parametrize("raw", ["", "not-a-sha", "36cd11", "0" * 41, "36cd11ez"])
def test_settings_discard_an_invalid_git_sha(monkeypatch, tmp_path, raw):
    settings = _settings_without_git_sha(monkeypatch, tmp_path, raw)

    assert settings.git_sha is None


def test_settings_lowercase_the_git_sha(monkeypatch, tmp_path):
    settings = _settings_without_git_sha(monkeypatch, tmp_path, "36CD11E")

    assert settings.git_sha == VALID_SHA


def test_settings_strip_the_git_sha(monkeypatch, tmp_path):
    settings = _settings_without_git_sha(monkeypatch, tmp_path, " 36cd11e ")

    assert settings.git_sha == VALID_SHA


def test_settings_keep_a_full_length_git_sha(monkeypatch, tmp_path):
    full_sha = "0123456789abcdef0123456789abcdef01234567"
    settings = _settings_without_git_sha(monkeypatch, tmp_path, full_sha)

    assert settings.git_sha == full_sha
