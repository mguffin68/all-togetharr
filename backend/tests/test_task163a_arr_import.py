"""Task 163a: reading Radarr/Sonarr root folders and planning the import."""

import os
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.arr_import import (
    ArrImportError,
    RootFolderRow,
    apply_root_folders,
    default_fetcher,
    fetch_root_folders,
    plan_root_folders,
)
from all_togetharr.catalog.models import RootFolder
from all_togetharr.catalog.service import add_root_folder
from all_togetharr.platform.db import Base

API_KEY = "SECRETKEY"
BASE_URL = "https://radarr.example.test"


@pytest.fixture()
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session


def responder(status: int, body):
    def fetcher(base_url: str, api_key: str) -> httpx.Response:
        return httpx.Response(status, json=body)

    return fetcher


def raiser(exc: Exception):
    def fetcher(base_url: str, api_key: str) -> httpx.Response:
        raise exc

    return fetcher


def stored_paths(session) -> list[str]:
    return sorted(row.path for row in session.execute(select(RootFolder)).scalars())


def bad_response(exc_info) -> None:
    exc = exc_info.value
    assert exc.app == "radarr"
    assert exc.kind == "bad_response"
    assert API_KEY not in str(exc)
    assert BASE_URL not in str(exc)


class TestFetch:
    def test_paths_in_reply_order(self):
        body = [{"id": 1, "path": "/movies", "accessible": True}, {"id": 2, "path": "/data"}]
        assert fetch_root_folders("radarr", BASE_URL, API_KEY, fetcher=responder(200, body)) == [
            "/movies",
            "/data",
        ]

    def test_fetcher_receives_key_and_base_url(self):
        seen = {}

        def fetcher(base_url: str, api_key: str) -> httpx.Response:
            seen["base_url"] = base_url
            seen["api_key"] = api_key
            return httpx.Response(200, json=[{"path": "/movies"}])

        fetch_root_folders("sonarr", BASE_URL, API_KEY, fetcher=fetcher)
        assert seen == {"base_url": BASE_URL, "api_key": API_KEY}

    def test_default_fetcher_puts_key_in_header_only_and_no_redirects(self, monkeypatch):
        captured = {}

        def fake_get(url, **kwargs):
            captured["url"] = url
            captured.update(kwargs)
            return httpx.Response(200, json=[{"path": "/movies"}])

        monkeypatch.setattr(httpx, "get", fake_get)
        response = default_fetcher(BASE_URL + "/", API_KEY)
        assert response.status_code == 200
        assert captured["url"] == f"{BASE_URL}/api/v3/rootfolder"
        assert captured["headers"] == {"X-Api-Key": API_KEY}
        assert captured["follow_redirects"] is False
        assert captured["timeout"] == 10.0
        assert API_KEY not in captured["url"]
        assert API_KEY in captured["headers"]["X-Api-Key"]

    def test_default_fetcher_is_used_by_fetch_root_folders(self, monkeypatch):
        captured = {}

        def fake_get(url, **kwargs):
            captured["url"] = url
            return httpx.Response(200, json=[{"path": "/movies"}])

        monkeypatch.setattr(httpx, "get", fake_get)
        assert fetch_root_folders("radarr", BASE_URL, API_KEY) == ["/movies"]
        assert captured["url"] == f"{BASE_URL}/api/v3/rootfolder"


class TestFetchErrors:
    @pytest.mark.parametrize(
        "exc",
        [httpx.ConnectError("x"), httpx.InvalidURL("x"), UnicodeError("x")],
    )
    def test_transport_error_is_unreachable(self, exc):
        with pytest.raises(ArrImportError) as exc_info:
            fetch_root_folders("radarr", BASE_URL, API_KEY, fetcher=raiser(exc))
        assert (exc_info.value.app, exc_info.value.kind) == ("radarr", "unreachable")
        assert API_KEY not in str(exc_info.value)
        assert BASE_URL not in str(exc_info.value)

    @pytest.mark.parametrize("status", [401, 403, 500, 302, 301, 204])
    def test_status_codes(self, status):
        with pytest.raises(ArrImportError) as exc_info:
            fetch_root_folders("radarr", BASE_URL, API_KEY, fetcher=responder(status, []))
        expected = "unauthorized" if status in (401, 403) else "bad_response"
        assert exc_info.value.kind == expected
        assert API_KEY not in str(exc_info.value)
        assert BASE_URL not in str(exc_info.value)

    @pytest.mark.parametrize(
        "body",
        [{"a": 1}, [{"id": 1}], [{"path": ""}], [{"path": None}], ["nope"], [{"path": 3}]],
    )
    def test_bad_body_shapes(self, body):
        with pytest.raises(ArrImportError) as exc_info:
            fetch_root_folders("radarr", BASE_URL, API_KEY, fetcher=responder(200, body))
        bad_response(exc_info)

    def test_non_json_body(self):
        def fetcher(base_url: str, api_key: str) -> httpx.Response:
            return httpx.Response(200, content=b"not json")

        with pytest.raises(ArrImportError) as exc_info:
            fetch_root_folders("radarr", BASE_URL, API_KEY, fetcher=fetcher)
        bad_response(exc_info)

    def test_errors_do_not_chain_the_cause(self):
        request = httpx.Request(
            "GET",
            "http://radarr:7878/api/v3/rootfolder",
            headers={"X-Api-Key": API_KEY},
        )

        def bad_json(base_url: str, api_key: str) -> httpx.Response:
            return httpx.Response(200, content=b"not json")

        cases = [
            raiser(httpx.ConnectError("x", request=request)),
            bad_json,
        ]
        for fetcher in cases:
            with pytest.raises(ArrImportError) as exc_info:
                fetch_root_folders("radarr", BASE_URL, API_KEY, fetcher=fetcher)
            assert exc_info.value.__cause__ is None
            assert exc_info.value.__suppress_context__ is True

    def test_error_string_is_app_and_kind_only(self):
        with pytest.raises(ArrImportError) as exc_info:
            fetch_root_folders("sonarr", BASE_URL, API_KEY, fetcher=responder(401, []))
        assert str(exc_info.value) == "sonarr: unauthorized"


class TestPlan:
    def test_status_per_path(self, session, tmp_path: Path):
        movies = tmp_path / "movies"
        tv = tmp_path / "tv"
        ro = tmp_path / "ro"
        for directory in (movies, tv, ro):
            directory.mkdir()

        add_root_folder(session, str(movies))
        session.commit()

        def access(path, mode):
            return False if str(ro) == path else os.access(path, mode)

        rows = plan_root_folders(
            session,
            {"radarr": [str(movies), str(tv), "/nonexistent/x", "relative/path", str(ro)]},
            access=access,
        )
        assert {row.path: row.status for row in rows} == {
            str(movies): "exists",
            str(tv): "add",
            "/nonexistent/x": "missing_here",
            "relative/path": "missing_here",
            str(ro): "not_writable",
        }
        assert rows == sorted(rows, key=lambda row: row.path)
        assert all(row.sources == ("radarr",) for row in rows)

    def test_normalises_trailing_slash(self, session, tmp_path: Path):
        movies = tmp_path / "movies"
        movies.mkdir()
        rows = plan_root_folders(
            session, {"radarr": [str(movies)], "sonarr": [str(movies) + "/"]}
        )
        assert len(rows) == 1
        assert rows[0].path == str(movies)
        assert rows[0].sources == ("radarr", "sonarr")
        assert rows[0].status == "add"

    def test_same_path_twice_in_one_app(self, session, tmp_path: Path):
        tv = tmp_path / "tv"
        tv.mkdir()
        rows = plan_root_folders(session, {"radarr": [str(tv), str(tv), str(tv) + "/"]})
        assert len(rows) == 1
        assert rows[0].sources == ("radarr",)

    def test_exists_wins_over_missing_here(self, session, tmp_path: Path):
        movies = tmp_path / "movies"
        movies.mkdir()
        add_root_folder(session, str(movies))
        session.commit()
        rows = plan_root_folders(session, {"radarr": [str(movies)]}, isdir=lambda p: False)
        assert rows[0].status == "exists"


class TestApply:
    def test_only_add_rows_are_stored(self, session, tmp_path: Path):
        movies = tmp_path / "movies"
        tv = tmp_path / "tv"
        movies.mkdir()
        tv.mkdir()
        rows = plan_root_folders(session, {"radarr": [str(movies), str(tv), "/gone"]})
        added = apply_root_folders(session, rows)
        assert [row.path for row in added] == [str(movies), str(tv)]
        assert stored_paths(session) == [str(movies), str(tv)]

        again = plan_root_folders(session, {"radarr": [str(movies), str(tv), "/gone"]})
        assert {row.path: row.status for row in again}[str(movies)] == "exists"
        assert apply_root_folders(session, again) == []
        assert stored_paths(session) == [str(movies), str(tv)]

    def test_apply_ignores_non_add_rows(self, session, tmp_path: Path):
        movies = tmp_path / "movies"
        movies.mkdir()
        rows = plan_root_folders(
            session,
            {"radarr": [str(movies), "/nonexistent/x", "relative/path", ""]},
        )
        assert apply_root_folders(session, rows) == [
            RootFolderRow(path=str(movies), sources=("radarr",), status="add")
        ]
        assert stored_paths(session) == [str(movies)]

    def test_skips_raced_rows(self, session, tmp_path: Path):
        movies = tmp_path / "movies"
        movies.mkdir()
        rows = [RootFolderRow(path=str(movies), sources=("radarr",), status="add")]
        add_root_folder(session, str(movies))
        session.commit()
        assert apply_root_folders(session, rows) == []
        assert stored_paths(session) == [str(movies)]

    def test_conflict_keeps_earlier_adds(self, session, tmp_path: Path):
        a = tmp_path / "a"
        b = tmp_path / "b"
        c = tmp_path / "c"
        for directory in (a, b, c):
            directory.mkdir()
        rows = plan_root_folders(session, {"radarr": [str(a), str(b), str(c)]})
        assert [row.status for row in rows] == ["add", "add", "add"]
        session.add(RootFolder(path=str(b)))
        session.flush()
        added = apply_root_folders(session, rows)
        assert [row.path for row in added] == [str(a), str(c)]
        session.commit()
        assert stored_paths(session) == sorted([str(a), str(b), str(c)])

    def test_skips_invalid_rows(self, session):
        rows = [RootFolderRow(path="/gone", sources=("sonarr",), status="add")]
        assert apply_root_folders(session, rows) == []
        assert stored_paths(session) == []
