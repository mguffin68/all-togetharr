"""Task 49a: Library import API (adopt an existing movie library in place)."""

import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent, HistoryEventType
from all_togetharr.catalog.models import (
    MediaFile,
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.importer.library import (
    adopt,
    file_quality,
    loose_file_count,
    parse_folder_name,
    scan_root,
    suggest_matches,
)
from all_togetharr.importer.probe import MediaInfo
from all_togetharr.media_server.models import MediaServer
from all_togetharr.metadata.tmdb import (
    SearchResult,
    TitleDetails,
    TmdbError,
    TmdbErrorKind,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.migrations import run_migrations

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def _stop_job_runner(request):
    """Stop the job runner in tests that start the app, so it cannot touch their rows (#102)."""
    if "client" in request.fixturenames:
        request.getfixturevalue("client").app.state.job_runner.stop()


def _make_db(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    return engine, factory


def _make_library(tmp_path, name="Heat (1995)", video_name="Heat (1995) [Bluray-1080p].mkv"):
    root = tmp_path / "movies"
    root.mkdir(parents=True, exist_ok=True)
    movie_dir = root / name
    movie_dir.mkdir()
    video = movie_dir / video_name
    video.write_bytes(b"fake video content")
    return root, movie_dir, video


def _make_details(tmdb_id=603, name="The Matrix", year=1999, poster_path="/poster.jpg",
                  imdb_id="tt0133093"):
    return TitleDetails(
        tmdb_id=tmdb_id,
        type=TitleType.MOVIE,
        name=name,
        year=year,
        overview="overview",
        poster_path=poster_path,
        imdb_id=imdb_id,
        tvdb_id=None,
        runtime_minutes=136,
        seasons=[],
        release_dates=None,
    )


def _make_search_result(tmdb_id, name, year, poster_path="/poster.jpg"):
    return SearchResult(
        tmdb_id=tmdb_id,
        type=TitleType.MOVIE,
        name=name,
        year=year,
        overview="overview",
        poster_path=poster_path,
    )


class FakeTmdb:
    def __init__(self, search_results=None, details=None, errors=None):
        self.search_results = search_results or {}
        self._details = details or {}
        self.errors = errors or {}

    def search(self, query, title_type):
        if query in self.errors:
            raise self.errors[query]
        return self.search_results.get(query, [])

    def details(self, tmdb_id, title_type):
        if tmdb_id in self.errors:
            raise self.errors[tmdb_id]
        if tmdb_id not in self._details:
            raise TmdbError(TmdbErrorKind.NOT_FOUND)
        return self._details[tmdb_id]


def fake_prober(path):
    return MediaInfo(
        video_codec="hevc",
        resolution="1080p",
        hdr="HDR10",
        audio=[{"codec": "aac", "channels": 2, "language": "eng"}],
        subtitle_languages=["eng"],
    )


def _login(client, role=Role.ADMIN, name="admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    resp = client.post(
        "/api/v1/auth/login",
        json={"name": name, "password": PASSWORD},
    )
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# parse_folder_name
# ---------------------------------------------------------------------------


class TestParseFolderName:
    def test_plain(self):
        result = parse_folder_name("Heat (1995)")
        assert result == {"title": "Heat", "year": 1995, "tmdb_id": None, "imdb_id": None}

    def test_tmdb_tag(self):
        result = parse_folder_name("The Matrix (1999) {tmdb-603}")
        assert result["title"] == "The Matrix"
        assert result["year"] == 1999
        assert result["tmdb_id"] == 603

    def test_tmdbid_tag(self):
        result = parse_folder_name("The Matrix (1999) [tmdbid-603]")
        assert result["title"] == "The Matrix"
        assert result["year"] == 1999
        assert result["tmdb_id"] == 603

    def test_imdbid_tag(self):
        result = parse_folder_name("Heat (1995) [imdbid-tt0133093]")
        assert result["title"] == "Heat"
        assert result["year"] == 1995
        assert result["imdb_id"] == "tt0133093"

    def test_extra_bracket_group_removed(self):
        result = parse_folder_name("Heat (1995) [Bluray-1080p]")
        assert result["title"] == "Heat"
        assert result["year"] == 1995

    def test_title_with_number(self):
        result = parse_folder_name("2001 A Space Odyssey (1968)")
        assert result["title"] == "2001 A Space Odyssey"
        assert result["year"] == 1968

    def test_title_with_number_2(self):
        result = parse_folder_name("Blade Runner 2049 (2017)")
        assert result["title"] == "Blade Runner 2049"
        assert result["year"] == 2017


# ---------------------------------------------------------------------------
# file_quality
# ---------------------------------------------------------------------------


class TestFileQuality:
    def test_release_style_name(self):
        assert file_quality("The.Matrix.1999.1080p.BluRay.x264-GRP.mkv") == "Bluray-1080p"

    def test_bracket_naming(self):
        assert file_quality("Heat (1995) [Bluray-1080p].mkv") == "Bluray-1080p"

    def test_unknown(self):
        assert file_quality("Some Movie (2020).mkv") == "Unknown"


# ---------------------------------------------------------------------------
# scan_root
# ---------------------------------------------------------------------------


class TestScanRoot:
    def _setup(self, tmp_path):
        root, _, _ = _make_library(tmp_path)
        engine, factory = _make_db(tmp_path)
        return root, engine, factory

    def test_lists_subfolders_sorted_with_video_size_quality(self, tmp_path):
        root, _, _ = _make_library(tmp_path)
        other = root / "Alpha (2001)"
        other.mkdir()
        (other / "Alpha (2001) [Bluray-720p].mkv").write_bytes(b"x" * 42)
        engine, factory = _make_db(tmp_path)
        session = factory()
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        items = scan_root(session, root_folder)
        session.close()
        engine.dispose()

        names = [i["name"] for i in items]
        assert names == ["Alpha (2001)", "Heat (1995)"]
        alpha = items[0]
        assert alpha["video_path"] == str(other / "Alpha (2001) [Bluray-720p].mkv")
        assert alpha["size"] == 42
        assert alpha["quality"] == "Bluray-720p"
        assert alpha["status"] == "new"
        heat = items[1]
        assert heat["parsed_title"] == "Heat"
        assert heat["parsed_year"] == 1995

    def test_skips_folder_with_no_video(self, tmp_path):
        root, _, _ = _make_library(tmp_path)
        empty = root / "Empty (2020)"
        empty.mkdir()
        (empty / "notes.txt").write_bytes(b"txt")
        engine, factory = _make_db(tmp_path)
        session = factory()
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        items = scan_root(session, root_folder)
        session.close()
        engine.dispose()

        names = [i["name"] for i in items]
        assert "Empty (2020)" not in names
        assert len(items) == 1

    def test_skips_hidden_folders_and_sample_files(self, tmp_path):
        root, _, _ = _make_library(tmp_path)
        hidden = root / ".hidden"
        hidden.mkdir()
        (hidden / "Hidden (2020).mkv").write_bytes(b"x")
        sample_folder = root / "Sample (2020)"
        sample_folder.mkdir()
        (sample_folder / "sample.mkv").write_bytes(b"x")
        engine, factory = _make_db(tmp_path)
        session = factory()
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        items = scan_root(session, root_folder)
        session.close()
        engine.dispose()

        names = [i["name"] for i in items]
        assert ".hidden" not in names
        assert "Sample (2020)" not in names
        assert len(items) == 1

    def test_loose_file_count(self, tmp_path):
        root, _, _ = _make_library(tmp_path)
        (root / "Loose (2020).mkv").write_bytes(b"x")
        (root / "Loose.sample.mkv").write_bytes(b"x")
        (root / "notes.txt").write_bytes(b"x")
        assert loose_file_count(root) == 1

    def test_marks_in_library_by_media_file_path(self, tmp_path):
        root, movie_dir, video = _make_library(tmp_path)
        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        t = Title(type=TitleType.MOVIE, tmdb_id=603, name="Heat", year=1995,
                  status=TitleStatus.AVAILABLE, root_folder_id=root_folder.id)
        session.add(t)
        session.commit()
        session.refresh(t)
        session.add(MediaFile(title_id=t.id, path=str(video.resolve()), size=10,
                              quality="Bluray-1080p"))
        session.commit()

        items = scan_root(session, root_folder)
        session.close()
        engine.dispose()

        assert items[0]["status"] == "in_library"

    def test_marks_in_library_by_tmdb_id(self, tmp_path):
        root, _, _ = _make_library(tmp_path, name="Heat (1995) {tmdb-603}")
        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.add(Title(type=TitleType.MOVIE, tmdb_id=603, name="Heat", year=1995,
                          status=TitleStatus.AVAILABLE, root_folder_id=root_folder.id))
        session.commit()

        items = scan_root(session, root_folder)
        session.close()
        engine.dispose()

        assert items[0]["status"] == "in_library"

    def test_oserror_folder_skipped_and_rest_returned(self, tmp_path, monkeypatch):
        root, _, _ = _make_library(tmp_path, name="Heat (1995)")
        bad = root / "Bad (2020)"
        bad.mkdir()
        (bad / "Bad (2020).mkv").write_bytes(b"x")
        good = root / "Good (2021)"
        good.mkdir()
        (good / "Good (2021).mkv").write_bytes(b"x")
        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()

        from all_togetharr.importer import library
        real = library.pick_main_video

        def fake(path):
            if path.name == "Bad (2020)":
                raise OSError("boom")
            return real(path)

        monkeypatch.setattr(library, "pick_main_video", fake)

        items = scan_root(session, root_folder)
        session.close()
        engine.dispose()

        names = [i["name"] for i in items]
        assert "Bad (2020)" not in names
        assert "Good (2021)" in names
        assert "Heat (1995)" in names


# ---------------------------------------------------------------------------
# suggest_matches
# ---------------------------------------------------------------------------


class TestSuggestMatches:
    def test_tmdb_id_in_folder_name_returns_single_candidate(self):
        tmdb = FakeTmdb(details={603: _make_details(603, "The Matrix", 1999)})
        items = [{"folder": "/x/The Matrix (1999) {tmdb-603}", "title": "The Matrix",
                  "year": 1999, "tmdb_id": 603}]
        results = suggest_matches(tmdb, items)
        assert len(results) == 1
        assert len(results[0]["candidates"]) == 1
        assert results[0]["candidates"][0]["tmdb_id"] == 603
        assert results[0]["candidates"][0]["name"] == "The Matrix"
        assert results[0]["confident"] is True

    def test_ranking_by_year(self):
        tmdb = FakeTmdb(search_results={
            "Heat": [
                _make_search_result(1, "Heat", 1990),
                _make_search_result(2, "Heat", 1998),
                _make_search_result(3, "Heat", 1999),
                _make_search_result(4, "Heat", 2000),
            ],
        })
        items = [{"folder": "/x", "title": "Heat", "year": 1999, "tmdb_id": None}]
        results = suggest_matches(tmdb, items)
        candidates = results[0]["candidates"]
        assert [c["tmdb_id"] for c in candidates] == [3, 2, 4]

    def test_confident_true_and_false(self):
        tmdb = FakeTmdb(search_results={
            "Heat": [_make_search_result(1, "Heat", 1995)],
            "Mismatch": [_make_search_result(2, "Totally Different", 1995)],
            "YearMismatch": [_make_search_result(3, "Year Mismatch", 1994)],
        })
        items = [
            {"folder": "/x", "title": "Heat", "year": 1995, "tmdb_id": None},
            {"folder": "/y", "title": "Mismatch", "year": 1995, "tmdb_id": None},
            {"folder": "/z", "title": "Year Mismatch", "year": 1995, "tmdb_id": None},
        ]
        results = suggest_matches(tmdb, items)
        assert results[0]["confident"] is True
        assert results[1]["confident"] is False
        assert results[2]["confident"] is False

    def test_tmdb_error_does_not_stop_others(self):
        tmdb = FakeTmdb(
            search_results={"Heat": [_make_search_result(1, "Heat", 1995)]},
            errors={"Bad": TmdbError(TmdbErrorKind.NETWORK)},
        )
        items = [
            {"folder": "/bad", "title": "Bad", "year": 2020, "tmdb_id": None},
            {"folder": "/good", "title": "Heat", "year": 1995, "tmdb_id": None},
        ]
        results = suggest_matches(tmdb, items)
        assert results[0]["error"] == "network"
        assert results[0]["candidates"] == []
        assert results[1]["error"] is None
        assert len(results[1]["candidates"]) == 1


# ---------------------------------------------------------------------------
# adopt
# ---------------------------------------------------------------------------


class TestAdopt:
    def _setup(self, tmp_path):
        root, movie_dir, video = _make_library(tmp_path)
        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)
        return root, movie_dir, video, engine, session, root_folder

    def test_creates_title_and_media_file_in_place(self, tmp_path):
        root, movie_dir, video, engine, session, root_folder = self._setup(tmp_path)
        inode_before = os.stat(video).st_ino
        files_before = sorted(str(p) for p in root.rglob("*"))

        tmdb = FakeTmdb(details={603: _make_details(603, "Heat", 1995)})
        results = adopt(
            session, tmdb,
            [{"folder": str(movie_dir), "tmdb_id": 603}],
            monitored=True,
            prober=fake_prober,
        )

        assert len(results) == 1
        assert results[0]["ok"] is True
        assert results[0]["folder"] == str(movie_dir)
        assert results[0]["title_id"] is not None

        title = session.get(Title, results[0]["title_id"])
        assert title.status == TitleStatus.AVAILABLE
        assert title.monitored is True
        assert title.root_folder_id == root_folder.id
        assert title.tmdb_id == 603

        mf = session.query(MediaFile).filter_by(title_id=title.id).first()
        assert mf is not None
        assert mf.path == str(video)
        assert mf.size == video.stat().st_size
        assert mf.quality == "Bluray-1080p"
        assert mf.custom_format_score == 0
        assert mf.video_codec == "hevc"
        assert mf.resolution == "1080p"
        assert mf.hdr == "HDR10"
        assert mf.audio == [{"codec": "aac", "channels": 2, "language": "eng"}]
        assert mf.subtitle_languages == ["eng"]

        # File on disk unchanged: same path, same inode, no new files
        assert video.exists()
        assert os.stat(video).st_ino == inode_before
        files_after = sorted(str(p) for p in root.rglob("*"))
        assert files_after == files_before

        events = session.query(HistoryEvent).filter_by(
            title_id=title.id, type=HistoryEventType.IMPORTED
        ).all()
        assert len(events) == 1
        assert events[0].payload["mode"] == "existing"
        assert events[0].payload["path"] == str(video)
        assert events[0].payload["quality"] == "Bluray-1080p"

        # No auto_search_title job enqueued
        jobs = session.query(Job).filter_by(name="auto_search_title").all()
        assert jobs == []

        session.close()
        engine.dispose()

    def test_jellyfin_sync_enqueued_only_when_media_server_enabled(self, tmp_path):
        root, movie_dir, video, engine, session, root_folder = self._setup(tmp_path)
        tmdb = FakeTmdb(details={603: _make_details(603, "Heat", 1995)})

        # No media server -> no job
        results = adopt(session, tmdb, [{"folder": str(movie_dir), "tmdb_id": 603}],
                        monitored=False, prober=fake_prober)
        assert results[0]["ok"] is True
        jobs = session.query(Job).filter_by(name="jellyfin_sync").all()
        assert jobs == []

        # Media server enabled -> one jellyfin_sync job
        session.add(MediaServer(kind="jellyfin", base_url="http://localhost:8096",
                                api_key_encrypted="fake", enabled=True))
        session.commit()
        root2, movie_dir2, video2 = _make_library(tmp_path / "second", name="Heat (1996)",
                                                  video_name="Heat (1996) [Bluray-1080p].mkv")
        root_folder2 = RootFolder(path=str(root2))
        session.add(root_folder2)
        session.commit()
        session.refresh(root_folder2)
        results2 = adopt(session, tmdb, [{"folder": str(movie_dir2), "tmdb_id": 604}],
                         monitored=False, prober=fake_prober)
        # tmdb_id 604 has no details -> error, no job
        assert results2[0]["ok"] is False
        jobs = session.query(Job).filter_by(name="jellyfin_sync").all()
        assert jobs == []

        # Now a successful adopt with the media server enabled
        root3, movie_dir3, video3 = _make_library(tmp_path / "third", name="Heat (1997)",
                                                  video_name="Heat (1997) [Bluray-1080p].mkv")
        root_folder3 = RootFolder(path=str(root3))
        session.add(root_folder3)
        session.commit()
        session.refresh(root_folder3)
        tmdb2 = FakeTmdb(details={605: _make_details(605, "Heat", 1997)})
        results3 = adopt(session, tmdb2, [{"folder": str(movie_dir3), "tmdb_id": 605}],
                         monitored=False, prober=fake_prober)
        assert results3[0]["ok"] is True
        jobs = session.query(Job).filter_by(name="jellyfin_sync").all()
        assert len(jobs) == 1
        assert jobs[0].max_attempts == 1

        session.close()
        engine.dispose()

    def test_already_imported(self, tmp_path):
        root, movie_dir, video, engine, session, root_folder = self._setup(tmp_path)
        t = Title(type=TitleType.MOVIE, tmdb_id=603, name="Heat", year=1995,
                  status=TitleStatus.AVAILABLE, root_folder_id=root_folder.id)
        session.add(t)
        session.commit()
        session.refresh(t)
        session.add(MediaFile(title_id=t.id, path=str(video.resolve()), size=10,
                              quality="Bluray-1080p"))
        session.commit()

        tmdb = FakeTmdb(details={604: _make_details(604, "Heat", 1995)})
        results = adopt(session, tmdb, [{"folder": str(movie_dir), "tmdb_id": 604}],
                        monitored=False, prober=fake_prober)
        assert results[0]["ok"] is False
        assert results[0]["error"] == "already_imported"

        session.close()
        engine.dispose()

    def test_title_exists(self, tmp_path):
        root, movie_dir, video, engine, session, root_folder = self._setup(tmp_path)
        session.add(Title(type=TitleType.MOVIE, tmdb_id=603, name="Heat", year=1995,
                          status=TitleStatus.AVAILABLE, root_folder_id=root_folder.id))
        session.commit()

        tmdb = FakeTmdb(details={603: _make_details(603, "Heat", 1995)})
        results = adopt(session, tmdb, [{"folder": str(movie_dir), "tmdb_id": 603}],
                        monitored=False, prober=fake_prober)
        assert results[0]["ok"] is False
        assert results[0]["error"] == "title_exists"

        session.close()
        engine.dispose()

    def test_not_in_root_folder(self, tmp_path):
        root, movie_dir, video, engine, session, root_folder = self._setup(tmp_path)
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        (outside / "Outside (2020)").mkdir()
        (outside / "Outside (2020)" / "Outside (2020).mkv").write_bytes(b"x")

        tmdb = FakeTmdb(details={603: _make_details(603, "Heat", 1995)})
        outside_folder = str(outside / "Outside (2020)")
        results = adopt(session, tmdb, [{"folder": outside_folder, "tmdb_id": 603}],
                        monitored=False, prober=fake_prober)
        assert results[0]["ok"] is False
        assert results[0]["error"] == "not_in_root_folder"

        session.close()
        engine.dispose()

    def test_no_video(self, tmp_path):
        root, movie_dir, video, engine, session, root_folder = self._setup(tmp_path)
        video.unlink()

        tmdb = FakeTmdb(details={603: _make_details(603, "Heat", 1995)})
        results = adopt(session, tmdb, [{"folder": str(movie_dir), "tmdb_id": 603}],
                        monitored=False, prober=fake_prober)
        assert results[0]["ok"] is False
        assert results[0]["error"] == "no_video"

        session.close()
        engine.dispose()

    def test_one_failing_item_does_not_roll_back_others(self, tmp_path):
        root, movie_dir, video, engine, session, root_folder = self._setup(tmp_path)
        good_dir = root / "Good (2021)"
        good_dir.mkdir()
        (good_dir / "Good (2021).mkv").write_bytes(b"x")
        dup_dir = root / "Duplicate (2022)"
        dup_dir.mkdir()
        (dup_dir / "Duplicate (2022).mkv").write_bytes(b"x")

        tmdb = FakeTmdb(details={
            603: _make_details(603, "Heat", 1995),
            604: _make_details(604, "Good", 2021),
        })
        results = adopt(
            session, tmdb,
            [
                {"folder": str(movie_dir), "tmdb_id": 603},
                {"folder": str(dup_dir), "tmdb_id": 603},  # duplicate tmdb_id -> title_exists
                {"folder": str(good_dir), "tmdb_id": 604},
            ],
            monitored=False,
            prober=fake_prober,
        )
        assert [r["ok"] for r in results] == [True, False, True]
        assert results[1]["error"] == "title_exists"

        titles = session.query(Title).all()
        assert len(titles) == 2

        session.close()
        engine.dispose()

    def test_duplicate_folder_in_one_batch(self, tmp_path):
        root, movie_dir, video, engine, session, root_folder = self._setup(tmp_path)

        tmdb = FakeTmdb(details={
            603: _make_details(603, "Heat", 1995),
            604: _make_details(604, "Heat", 1995),
        })
        results = adopt(
            session, tmdb,
            [
                {"folder": str(movie_dir), "tmdb_id": 603},
                {"folder": str(movie_dir), "tmdb_id": 604},
            ],
            monitored=False,
            prober=fake_prober,
        )
        assert [r["ok"] for r in results] == [True, False]
        assert results[1]["error"] == "already_imported"

        titles = session.query(Title).all()
        assert len(titles) == 1
        files = session.query(MediaFile).all()
        assert len(files) == 1

        session.close()
        engine.dispose()

    def test_unexpected_error_does_not_leak_details(self, tmp_path, monkeypatch):
        root, movie_dir, video, engine, session, root_folder = self._setup(tmp_path)
        good_dir = root / "Good (2021)"
        good_dir.mkdir()
        (good_dir / "Good (2021).mkv").write_bytes(b"x")

        from all_togetharr.importer import library
        real_record_event = library.record_event

        calls = []

        def flaky_record_event(db, title_id, event_type, payload=None):
            calls.append(title_id)
            if len(calls) == 1:
                raise RuntimeError("secret detail")
            return real_record_event(db, title_id, event_type, payload)

        monkeypatch.setattr(library, "record_event", flaky_record_event)

        tmdb = FakeTmdb(details={
            603: _make_details(603, "Heat", 1995),
            604: _make_details(604, "Good", 2021),
        })
        results = adopt(
            session, tmdb,
            [
                {"folder": str(movie_dir), "tmdb_id": 603},
                {"folder": str(good_dir), "tmdb_id": 604},
            ],
            monitored=False,
            prober=fake_prober,
        )
        assert [r["ok"] for r in results] == [False, True]
        assert results[0]["error"] == "unexpected_error"
        assert "secret detail" not in str(results[0])

        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


class TestLibraryImportRoutes:
    def _setup_root(self, client, tmp_path, name="Heat (1995)"):
        root, movie_dir, video = _make_library(tmp_path, name=name)
        with client.app.state.session_factory() as session:
            root_folder = RootFolder(path=str(root))
            session.add(root_folder)
            session.commit()
            session.refresh(root_folder)
            root_folder_id = root_folder.id
        return root, movie_dir, video, root_folder_id

    def test_scan_200(self, client, tmp_path):
        _login(client, Role.ADMIN)
        root, movie_dir, video, root_folder_id = self._setup_root(client, tmp_path)
        resp = client.get("/api/v1/library-import/scan", params={"root_folder_id": root_folder_id})
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["name"] == "Heat (1995)"
        assert data["items"][0]["status"] == "new"
        assert data["loose_files"] == 0

    def test_scan_404(self, client):
        _login(client, Role.ADMIN)
        resp = client.get("/api/v1/library-import/scan", params={"root_folder_id": 9999})
        assert resp.status_code == 404

    def test_scan_400_missing_path(self, client, tmp_path):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root_folder = RootFolder(path=str(tmp_path / "does-not-exist"))
            session.add(root_folder)
            session.commit()
            session.refresh(root_folder)
            root_folder_id = root_folder.id
        resp = client.get("/api/v1/library-import/scan", params={"root_folder_id": root_folder_id})
        assert resp.status_code == 400

    def test_match_limit_422(self, client):
        _login(client, Role.ADMIN)
        from all_togetharr.catalog.routes import get_tmdb_client

        client.app.dependency_overrides[get_tmdb_client] = lambda: FakeTmdb()
        try:
            items = [{"folder": f"/x/{i}", "title": "Heat", "year": 1995} for i in range(26)]
            resp = client.post("/api/v1/library-import/match", json={"items": items})
        finally:
            client.app.dependency_overrides.clear()
        assert resp.status_code == 422

    def test_post_import_as_admin(self, client, tmp_path):
        _login(client, Role.ADMIN)
        root, movie_dir, video, root_folder_id = self._setup_root(client, tmp_path)

        from all_togetharr.catalog.routes import get_tmdb_client
        from all_togetharr.importer.library_routes import get_prober

        tmdb = FakeTmdb(details={603: _make_details(603, "Heat", 1995)})
        client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
        client.app.dependency_overrides[get_prober] = lambda: fake_prober
        try:
            resp = client.post(
                "/api/v1/library-import",
                json={"items": [{"folder": str(movie_dir), "tmdb_id": 603}],
                      "monitored": True},
            )
        finally:
            client.app.dependency_overrides.clear()

        assert resp.status_code == 200
        data = resp.json()
        assert data["imported"] == 1
        assert data["failed"] == 0
        assert data["items"][0]["ok"] is True
        assert data["items"][0]["title_id"] is not None

        with client.app.state.session_factory() as session:
            title = session.get(Title, data["items"][0]["title_id"])
            assert title.status == TitleStatus.AVAILABLE
            assert title.monitored is True
            assert title.root_folder_id == root_folder_id
            mf = session.query(MediaFile).filter_by(title_id=title.id).first()
            assert mf.path == str(video)

    def test_viewer_gets_403_on_all_three(self, client, tmp_path):
        _login(client, Role.VIEWER, name="viewer")
        root, movie_dir, video, root_folder_id = self._setup_root(client, tmp_path)

        resp = client.get("/api/v1/library-import/scan", params={"root_folder_id": root_folder_id})
        assert resp.status_code == 403

        resp = client.post(
            "/api/v1/library-import/match",
            json={"items": [{"folder": str(movie_dir), "title": "Heat", "year": 1995}]},
        )
        assert resp.status_code == 403

        resp = client.post("/api/v1/library-import",
                           json={"items": [{"folder": str(movie_dir), "tmdb_id": 603}]})
        assert resp.status_code == 403
