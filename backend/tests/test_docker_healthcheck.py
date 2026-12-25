"""Unit tests for docker/healthcheck.py (no container needed)."""

from __future__ import annotations

import importlib.util
import urllib.error
from pathlib import Path
from typing import Any

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "docker" / "healthcheck.py"


def load_script():
    spec = importlib.util.spec_from_file_location("docker_healthcheck", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, status: int = 200) -> None:
        self.status = status

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def write_cmdline(tmp_path: Path, args: list[str]) -> Path:
    path = tmp_path / "cmdline"
    path.write_bytes(b"\x00".join(arg.encode("utf-8") for arg in args) + b"\x00")
    return path


def patch_urlopen(monkeypatch: pytest.MonkeyPatch, module: Any, seen: list[str], status: int = 200):
    def fake_urlopen(url: str, timeout: float = 2):
        seen.append(url)
        return FakeResponse(status)

    monkeypatch.setattr(module.urllib.request, "urlopen", fake_urlopen)


@pytest.fixture()
def script():
    return load_script()


def test_app_process_checks_app_port(tmp_path, monkeypatch, script):
    cmdline = write_cmdline(tmp_path, ["python", "-m", "all_togetharr.serve"])
    seen: list[str] = []
    patch_urlopen(monkeypatch, script, seen)

    assert script.check(cmdline_path=str(cmdline), environ={}) == 0
    assert seen == ["http://127.0.0.1:8080/api/health"]


def test_engine_process_checks_engine_port(tmp_path, monkeypatch, script):
    cmdline = write_cmdline(tmp_path, ["python", "-m", "all_togetharr.engine"])
    seen: list[str] = []
    patch_urlopen(monkeypatch, script, seen)

    assert script.check(cmdline_path=str(cmdline), environ={}) == 0
    assert seen == ["http://127.0.0.1:8081/engine/v1/health"]


def test_engine_under_docker_init_checks_engine_port(tmp_path, monkeypatch, script):
    cmdline = write_cmdline(
        tmp_path, ["/sbin/docker-init", "--", "/entrypoint.sh", "engine"]
    )
    seen: list[str] = []
    patch_urlopen(monkeypatch, script, seen)

    assert script.check(cmdline_path=str(cmdline), environ={}) == 0
    assert seen == ["http://127.0.0.1:8081/engine/v1/health"]


def test_app_under_docker_init_checks_app_port(tmp_path, monkeypatch, script):
    cmdline = write_cmdline(tmp_path, ["/sbin/docker-init", "--", "/entrypoint.sh"])
    seen: list[str] = []
    patch_urlopen(monkeypatch, script, seen)

    assert script.check(cmdline_path=str(cmdline), environ={}) == 0
    assert seen == ["http://127.0.0.1:8080/api/health"]


def test_engine_port_set_overrides_engine_port(tmp_path, monkeypatch, script):
    cmdline = write_cmdline(tmp_path, ["python", "-m", "all_togetharr.engine"])
    seen: list[str] = []
    patch_urlopen(monkeypatch, script, seen)

    assert script.check(cmdline_path=str(cmdline), environ={"ENGINE_PORT": "9091"}) == 0
    assert seen == ["http://127.0.0.1:9091/engine/v1/health"]


def test_engine_port_set_does_not_change_app_port(tmp_path, monkeypatch, script):
    cmdline = write_cmdline(tmp_path, ["python", "-m", "all_togetharr.serve"])
    seen: list[str] = []
    patch_urlopen(monkeypatch, script, seen)

    assert script.check(cmdline_path=str(cmdline), environ={"ENGINE_PORT": "9091"}) == 0
    assert seen == ["http://127.0.0.1:8080/api/health"]


def test_blank_engine_port_falls_back_to_8081(tmp_path, monkeypatch, script):
    cmdline = write_cmdline(tmp_path, ["python", "-m", "all_togetharr.engine"])
    seen: list[str] = []
    patch_urlopen(monkeypatch, script, seen)

    assert script.check(cmdline_path=str(cmdline), environ={"ENGINE_PORT": ""}) == 0
    assert seen == ["http://127.0.0.1:8081/engine/v1/health"]


def test_engine_that_does_not_answer_exits_1(tmp_path, monkeypatch, script):
    cmdline = write_cmdline(tmp_path, ["python", "-m", "all_togetharr.engine"])
    seen: list[str] = []

    def fake_urlopen(url: str, timeout: float = 2):
        seen.append(url)
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(script.urllib.request, "urlopen", fake_urlopen)

    assert script.check(cmdline_path=str(cmdline), environ={}) == 1
    assert seen == ["http://127.0.0.1:8081/engine/v1/health"]


def test_non_200_status_exits_1(tmp_path, monkeypatch, script):
    cmdline = write_cmdline(tmp_path, ["python", "-m", "all_togetharr.serve"])
    seen: list[str] = []
    patch_urlopen(monkeypatch, script, seen, status=503)

    assert script.check(cmdline_path=str(cmdline), environ={}) == 1


def test_splits_on_null_and_matches_exact_arguments(tmp_path, monkeypatch, script):
    # A path containing "engine" or a longer module name is not the engine.
    cases = [
        ["/usr/local/bin/engine", "-m", "all_togetharr.serve"],
        ["python", "-m", "all_togetharr.engine.extra"],
        ["python", "-m", "all_togetharr.serve", "--engine"],
        ["/sbin/docker-init", "--", "/entrypoint.sh", "serve"],
    ]
    for args in cases:
        cmdline = write_cmdline(tmp_path, args)
        seen: list[str] = []
        patch_urlopen(monkeypatch, script, seen)
        assert script.check(cmdline_path=str(cmdline), environ={}) == 0, args
        assert seen == ["http://127.0.0.1:8080/api/health"], args


def test_missing_cmdline_file_checks_app_port(tmp_path, monkeypatch, script):
    seen: list[str] = []
    patch_urlopen(monkeypatch, script, seen)

    assert script.check(cmdline_path=str(tmp_path / "missing"), environ={}) == 0
    assert seen == ["http://127.0.0.1:8080/api/health"]


def test_dockerfile_copies_and_runs_healthcheck_script():
    dockerfile = SCRIPT_PATH.with_name("Dockerfile").read_text(encoding="utf-8")
    assert "COPY docker/healthcheck.py /healthcheck.py" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "/healthcheck.py" in dockerfile.split("HEALTHCHECK", 1)[1]
    # The old inline 8080 check must be gone.
    assert "127.0.0.1:8080/api/health', timeout=2" not in dockerfile
