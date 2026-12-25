"""Task 44a: Manual import API."""

import os
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent, HistoryEventType
from all_togetharr.catalog.models import MediaFile, RootFolder, Title, TitleStatus, TitleType
from all_togetharr.downloads.models import RemotePathMapping
from all_togetharr.importer.manual import allowed_roots, is_allowed
from all_togetharr.media_server.models import MediaServer
from all_togetharr.platform.migrations import run_migrations


def _make_db(tmp_path):
    """Create a test database engine and session factory."""
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    return engine, factory


def login_manager(client):
    """Log in as a manager user."""
    from all_togetharr.platform.auth.models import Role
    from all_togetharr.platform.auth.users import create_user

    with client.app.state.session_factory() as db_session:
        create_user(db_session, "manager", Role.MANAGER, password="correct horse battery")
        db_session.commit()
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"name": "manager", "password": "correct horse battery"},
    )
    assert login_resp.status_code == 200


def _setup_movie_title(session, root_dir=None):
    """Create a movie title with a root folder in the given session.
    Returns (title, title_id, root_folder_id)."""
    if root_dir is None:
        # Use a temp dir that will exist
        import tempfile
        root_dir = Path(tempfile.mkdtemp())
    folder = RootFolder(path=str(root_dir))
    session.add(folder)
    session.commit()
    session.refresh(folder)
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=1234,
        name="The Matrix",
        year=1999,
        status=TitleStatus.AVAILABLE,
        root_folder_id=folder.id,
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t, t.id, folder.id


# ---------------------------------------------------------------------------
# is_allowed (unit tests — no API)
# ---------------------------------------------------------------------------


class TestIsAllowed:
    def test_inside_root(self, tmp_path):
        folder_dir = tmp_path / "movies"
        folder_dir.mkdir()
        engine, factory = _make_db(tmp_path)
        session = factory()
        session.add(RootFolder(path=str(folder_dir)))
        session.commit()
        inside = folder_dir / "sub"
        inside.mkdir(parents=True)
        roots = allowed_roots(session)
        session.close()
        engine.dispose()
        assert is_allowed(inside, roots) is True

    def test_root_itself(self, tmp_path):
        folder_dir = tmp_path / "movies"
        folder_dir.mkdir()
        engine, factory = _make_db(tmp_path)
        session = factory()
        session.add(RootFolder(path=str(folder_dir)))
        session.commit()
        roots = allowed_roots(session)
        session.close()
        engine.dispose()
        assert is_allowed(folder_dir, roots) is True

    def test_outside(self, tmp_path):
        folder_dir = tmp_path / "movies"
        folder_dir.mkdir()
        engine, factory = _make_db(tmp_path)
        session = factory()
        session.add(RootFolder(path=str(folder_dir)))
        session.commit()
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        roots = allowed_roots(session)
        session.close()
        engine.dispose()
        assert is_allowed(outside, roots) is False

    def test_escape_via_dotdot(self, tmp_path):
        folder_dir = tmp_path / "movies"
        folder_dir.mkdir()
        engine, factory = _make_db(tmp_path)
        session = factory()
        session.add(RootFolder(path=str(folder_dir)))
        session.commit()
        escape = folder_dir / ".." / "elsewhere"
        roots = allowed_roots(session)
        session.close()
        engine.dispose()
        assert is_allowed(escape, roots) is False

    def test_symlink_pointing_outside(self, tmp_path):
        folder_dir = tmp_path / "movies"
        folder_dir.mkdir()
        engine, factory = _make_db(tmp_path)
        session = factory()
        session.add(RootFolder(path=str(folder_dir)))
        session.commit()
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()
        symlink = folder_dir / "link"
        symlink.symlink_to(outside_dir)
        roots = allowed_roots(session)
        session.close()
        engine.dispose()
        assert is_allowed(symlink, roots) is False


# ---------------------------------------------------------------------------
# GET /api/v1/manual-import
# ---------------------------------------------------------------------------


class TestGetManualImport:
    def _setup_download_folder(self, client, tmp_path):
        """Set up a download folder with RemotePathMapping in the API's db."""
        downloads_dir = tmp_path / "downloads"
        downloads_dir.mkdir()
        with client.app.state.session_factory() as session:
            session.add(RemotePathMapping(
                remote_path="/remote/movies",
                local_path=str(downloads_dir),
            ))
            session.commit()
        return downloads_dir

    def test_lists_videos_under_download_folder(self, client, tmp_path):
        login_manager(client)
        downloads_dir = self._setup_download_folder(client, tmp_path)

        video = downloads_dir / "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv"
        video.write_bytes(b"fake video")

        sample_dir = downloads_dir / "Sample"
        sample_dir.mkdir()
        (sample_dir / "sample.mkv").write_bytes(b"sample")

        (downloads_dir / "movie.sample.mkv").write_bytes(b"sample file")
        (downloads_dir / "readme.nfo").write_bytes(b"nfo")
        (downloads_dir / "notes.txt").write_bytes(b"txt")

        resp = client.get("/api/v1/manual-import", params={"path": str(downloads_dir)})
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) == 1
        item = data["items"][0]
        assert item["name"] == "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv"
        assert item["parsed_title"] == "The Matrix"
        assert item["parsed_year"] == 1999
        assert item["quality"] == "Bluray-1080p"

    def test_suggestions_order(self, client, tmp_path):
        login_manager(client)
        downloads_dir = self._setup_download_folder(client, tmp_path)
        video = downloads_dir / "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv"
        video.write_bytes(b"fake video")

        with client.app.state.session_factory() as session:
            t1999, t1999_id, _ = _setup_movie_title(session)
            t2000 = Title(
                type=TitleType.MOVIE,
                tmdb_id=5678,
                name="The Matrix",
                year=2000,
                status=TitleStatus.AVAILABLE,
                root_folder_id=t1999.root_folder_id,
            )
            session.add(t2000)
            session.commit()
            session.refresh(t2000)
            t2000_id = t2000.id
            t_no_year = Title(
                type=TitleType.MOVIE,
                tmdb_id=9999,
                name="The Matrix",
                year=None,
                status=TitleStatus.AVAILABLE,
                root_folder_id=t1999.root_folder_id,
            )
            session.add(t_no_year)
            session.commit()
            session.refresh(t_no_year)
            t_no_year_id = t_no_year.id

        resp = client.get("/api/v1/manual-import", params={"path": str(downloads_dir)})
        assert resp.status_code == 200
        data = resp.json()
        suggestions = data["items"][0]["suggestions"]

        assert len(suggestions) >= 1
        assert suggestions[0]["title_id"] == t1999_id
        assert suggestions[0]["year"] == 1999
        assert len(suggestions) >= 2
        assert suggestions[1]["title_id"] == t2000_id
        assert suggestions[1]["year"] == 2000
        assert len(suggestions) >= 3
        assert suggestions[2]["title_id"] == t_no_year_id

    def test_already_imported_true(self, client, tmp_path):
        login_manager(client)
        downloads_dir = self._setup_download_folder(client, tmp_path)

        with client.app.state.session_factory() as session:
            movie_title, title_id, _ = _setup_movie_title(session)

        video = downloads_dir / "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv"
        video.write_bytes(b"fake video")

        with client.app.state.session_factory() as session:
            mf = MediaFile(
                title_id=title_id,
                path=str(video.resolve()),
                size=10,
                quality="Bluray-1080p",
            )
            session.add(mf)
            session.commit()

        resp = client.get("/api/v1/manual-import", params={"path": str(downloads_dir)})
        assert resp.status_code == 200
        data = resp.json()
        assert data["items"][0]["already_imported"] is True

    def test_path_outside_returns_400(self, client, tmp_path):
        login_manager(client)
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        resp = client.get("/api/v1/manual-import", params={"path": str(outside)})
        assert resp.status_code == 400

    def test_missing_path_returns_404(self, client, tmp_path):
        login_manager(client)
        # Register the movies directory as a root folder so the path is "allowed"
        # but doesn't exist → 404
        movies = tmp_path / "movies"
        movies.mkdir()
        with client.app.state.session_factory() as session:
            session.add(RootFolder(path=str(movies)))
            session.commit()
        missing = movies / "subdir"
        resp = client.get("/api/v1/manual-import", params={"path": str(missing)})
        assert resp.status_code == 404

    def test_viewer_gets_403(self, client, settings, tmp_path):
        from all_togetharr.platform.auth.models import Role
        from all_togetharr.platform.auth.users import create_user

        with client.app.state.session_factory() as db_session:
            create_user(db_session, "viewer", Role.VIEWER, password="correct horse battery")
            db_session.commit()

        login_resp = client.post(
            "/api/v1/auth/login",
            json={"name": "viewer", "password": "correct horse battery"},
        )
        assert login_resp.status_code == 200

        folder = tmp_path / "movies"
        folder.mkdir()
        resp = client.get("/api/v1/manual-import", params={"path": str(folder)})
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# POST /api/v1/manual-import
# ---------------------------------------------------------------------------


class TestPostManualImport:
    def _setup_download_folder(self, client, tmp_path):
        downloads_dir = tmp_path / "downloads"
        downloads_dir.mkdir()
        with client.app.state.session_factory() as session:
            session.add(RemotePathMapping(
                remote_path="/remote",
                local_path=str(downloads_dir),
            ))
            session.commit()
        return downloads_dir

    def test_imports_file_with_naming_template(self, client, tmp_path):
        login_manager(client)
        downloads_dir = self._setup_download_folder(client, tmp_path)

        with client.app.state.session_factory() as session:
            movie_title, title_id, _ = _setup_movie_title(session)

        video = downloads_dir / "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv"
        video.write_bytes(b"fake video content")

        resp = client.post(
            "/api/v1/manual-import",
            json={"items": [{"path": str(video), "title_id": title_id}]},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["results"]) == 1
        result = data["results"][0]
        assert result["ok"] is True
        assert result["error"] is None
        assert result["dest"] is not None

        dest_path = Path(result["dest"])
        assert dest_path.exists()
        assert os.path.samefile(video, dest_path)

        with client.app.state.session_factory() as session:
            mf = session.query(MediaFile).filter_by(title_id=title_id).first()
            assert mf is not None
            assert mf.path == str(dest_path)

            title = session.get(Title, title_id)
            assert title.status == TitleStatus.AVAILABLE

            events = session.query(HistoryEvent).filter_by(
                title_id=title_id, type=HistoryEventType.IMPORTED
            ).all()
            assert len(events) == 1
            assert events[0].payload["manual"] is True
            assert events[0].payload["source_path"] == str(video)

    def test_enqueues_jellyfin_refresh(self, client, tmp_path):
        login_manager(client)
        downloads_dir = self._setup_download_folder(client, tmp_path)

        with client.app.state.session_factory() as session:
            movie_title, title_id, _ = _setup_movie_title(session)
            ms = MediaServer(
                kind="jellyfin",
                base_url="http://localhost:8096",
                api_key_encrypted="fake",
                enabled=True,
            )
            session.add(ms)
            session.commit()

        video = downloads_dir / "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv"
        video.write_bytes(b"fake video content")

        resp = client.post(
            "/api/v1/manual-import",
            json={"items": [{"path": str(video), "title_id": title_id}]},
        )
        assert resp.status_code == 200

        from all_togetharr.platform.jobs.models import Job
        with client.app.state.session_factory() as session:
            jobs = session.query(Job).filter_by(name="jellyfin_refresh").all()
            assert len(jobs) >= 1

    def test_mixed_batch(self, client, tmp_path):
        login_manager(client)
        downloads_dir = self._setup_download_folder(client, tmp_path)

        with client.app.state.session_factory() as session:
            movie_title, title_id, _ = _setup_movie_title(session)

        video = downloads_dir / "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv"
        video.write_bytes(b"fake video content")

        outside = tmp_path / "outside"
        outside.mkdir()
        bad_file = outside / "bad.mkv"
        bad_file.write_bytes(b"bad")

        resp = client.post(
            "/api/v1/manual-import",
            json={
                "items": [
                    {"path": str(video), "title_id": title_id},
                    {"path": str(video), "title_id": 99999},
                    {"path": str(bad_file), "title_id": title_id},
                ]
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["results"]) == 3

        assert data["results"][0]["ok"] is True
        assert data["results"][0]["error"] is None
        assert data["results"][1]["ok"] is False
        assert data["results"][1]["error"] == "title_not_found"
        assert data["results"][2]["ok"] is False
        assert data["results"][2]["error"] == "not_allowed"

        with client.app.state.session_factory() as session:
            mf = session.query(MediaFile).filter_by(title_id=title_id).first()
            assert mf is not None

    def test_title_no_root_folder_error(self, client, tmp_path):
        login_manager(client)
        downloads_dir = self._setup_download_folder(client, tmp_path)

        with client.app.state.session_factory() as session:
            movie_title, title_id, folder_id = _setup_movie_title(session)
            movie_title.root_folder_id = None
            session.commit()

        video = downloads_dir / "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv"
        video.write_bytes(b"fake video content")

        resp = client.post(
            "/api/v1/manual-import",
            json={"items": [{"path": str(video), "title_id": title_id}]},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["results"][0]["ok"] is False
        assert data["results"][0]["error"] == "no_root_folder"

    def test_0_items_422(self, client):
        login_manager(client)
        resp = client.post(
            "/api/v1/manual-import",
            json={"items": []},
        )
        assert resp.status_code == 422

    def test_101_items_422(self, client):
        login_manager(client)
        items = [{"path": f"/fake/{i}.mkv", "title_id": 1} for i in range(101)]
        resp = client.post(
            "/api/v1/manual-import",
            json={"items": items},
        )
        assert resp.status_code == 422

    def test_viewer_gets_403(self, client, settings, tmp_path):
        from all_togetharr.platform.auth.models import Role
        from all_togetharr.platform.auth.users import create_user

        with client.app.state.session_factory() as db_session:
            create_user(db_session, "viewer", Role.VIEWER, password="correct horse battery")
            db_session.commit()

        login_resp = client.post(
            "/api/v1/auth/login",
            json={"name": "viewer", "password": "correct horse battery"},
        )
        assert login_resp.status_code == 200

        resp = client.post(
            "/api/v1/manual-import",
            json={"items": [{"path": "/fake.mkv", "title_id": 1}]},
        )
        assert resp.status_code == 403
