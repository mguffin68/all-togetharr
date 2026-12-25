"""Task 69a1: Series library import, scan and match (backend)."""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import (
    MediaFile,
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.importer.library import (
    parse_series_folder_name,
    scan_series_root,
    suggest_matches,
)
from all_togetharr.metadata.tmdb import (
    SearchResult,
    TitleDetails,
    TmdbError,
    TmdbErrorKind,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import run_migrations

PASSWORD = "correct horse battery"


def _make_db(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    return engine, factory


def _make_series_folder(root, name, episodes=None):
    series_dir = root / name
    series_dir.mkdir(parents=True, exist_ok=True)
    if episodes:
        for ep_name, content in episodes:
            ep_dir = series_dir / ep_name
            ep_dir.mkdir(parents=True, exist_ok=True)
            for fname, data in content:
                (ep_dir / fname).write_bytes(data)
    return series_dir


def _make_details(tmdb_id=603, name="The Matrix", year=1999, poster_path="/poster.jpg",
                  tvdb_id=81189):
    return TitleDetails(
        tmdb_id=tmdb_id,
        type=TitleType.SERIES,
        name=name,
        year=year,
        overview="overview",
        poster_path=poster_path,
        imdb_id="tt0133093",
        tvdb_id=tvdb_id,
        runtime_minutes=136,
        seasons=[],
        release_dates=None,
    )


def _make_search_result(tmdb_id, name, year, poster_path="/poster.jpg"):
    return SearchResult(
        tmdb_id=tmdb_id,
        type=TitleType.SERIES,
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
        self.called_with = []

    def search(self, query, title_type):
        self.called_with.append(("search", query, title_type))
        if query in self.errors:
            raise self.errors[query]
        return self.search_results.get(query, [])

    def details(self, tmdb_id, title_type):
        self.called_with.append(("details", tmdb_id, title_type))
        if tmdb_id in self.errors:
            raise self.errors[tmdb_id]
        if tmdb_id not in self._details:
            raise TmdbError(TmdbErrorKind.NOT_FOUND)
        return self._details[tmdb_id]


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
# parse_series_folder_name
# ---------------------------------------------------------------------------


class TestParseSeriesFolderName:
    def test_tvdbid_tag_brackets(self):
        result = parse_series_folder_name("Harbour Lights (2019) [tvdbid-361753]")
        assert result["title"] == "Harbour Lights"
        assert result["year"] == 2019
        assert result["tvdb_id"] == 361753
        assert result["tmdb_id"] is None
        assert result["imdb_id"] is None

    def test_tvdb_tag_braces(self):
        result = parse_series_folder_name("Harbour Lights {tvdb-361753}")
        assert result["tvdb_id"] == 361753

    def test_tmdb_tag(self):
        result = parse_series_folder_name("Harbour Lights (2019) {tmdb-1234}")
        assert result["title"] == "Harbour Lights"
        assert result["year"] == 2019
        assert result["tmdb_id"] == 1234
        assert result["tvdb_id"] is None

    def test_plain_name(self):
        result = parse_series_folder_name("The Twilight Zone")
        assert result["title"] == "The Twilight Zone"
        assert result["year"] is None
        assert result["tmdb_id"] is None
        assert result["tvdb_id"] is None

    def test_both_tvdb_and_tmdb_tags(self):
        result = parse_series_folder_name("Breaking Bad (2008) [tvdbid-121361] {tmdb-1396}")
        assert result["title"] == "Breaking Bad"
        assert result["year"] == 2008
        assert result["tvdb_id"] == 121361
        assert result["tmdb_id"] == 1396

    def test_tvdbid_uppercase(self):
        result = parse_series_folder_name("Show [TVDBID-999]")
        assert result["tvdb_id"] == 999

    def test_quality_bracket_still_parsed(self):
        result = parse_series_folder_name("Show (2020) [tvdbid-123] [4K-UHD]")
        assert result["title"] == "Show"
        assert result["year"] == 2020
        assert result["tvdb_id"] == 123


# ---------------------------------------------------------------------------
# scan_series_root
# ---------------------------------------------------------------------------


class TestScanSeriesRoot:
    def _setup_db(self, tmp_path):
        engine, factory = _make_db(tmp_path)
        session = factory()
        return engine, session

    def test_lists_series_with_video_count_and_size(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        _make_series_folder(
            root, "Harbour Lights",
            episodes=[
                ("Season 01", [
                    ("Show.S01E01.1080p.mkv", b"a" * 100),
                    ("Show.S01E02.1080p.mkv", b"b" * 200),
                ]),
            ],
        )
        # Add a sample file and .nfo that should NOT be counted
        (root / "Harbour Lights" / "Season 01" / "sample.mkv").write_bytes(b"sample")
        (root / "Harbour Lights" / "info.nfo").write_bytes(b"<nfo/>")

        engine, session = self._setup_db(tmp_path)
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        items = scan_series_root(session, root_folder)
        session.close()
        engine.dispose()

        assert len(items) == 1
        s = items[0]
        assert s["name"] == "Harbour Lights"
        assert s["video_count"] == 2
        assert s["size"] == 300
        assert s["video_path"] is None
        assert s["quality"] is None
        assert s["status"] == "new"

    def test_skips_folder_with_no_videos(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        empty = root / "Empty (2020)"
        empty.mkdir()
        (empty / "notes.txt").write_bytes(b"txt")

        engine, session = self._setup_db(tmp_path)
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        items = scan_series_root(session, root_folder)
        session.close()
        engine.dispose()

        assert len(items) == 0

    def test_skips_hidden_folders(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        _make_series_folder(
            root, "Visible Show",
            episodes=[("Season 01", [("Ep1.mkv", b"x" * 50)])],
        )
        hidden = root / ".hidden_series"
        hidden.mkdir()
        (hidden / "ep.mkv").write_bytes(b"x")

        engine, session = self._setup_db(tmp_path)
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        items = scan_series_root(session, root_folder)
        session.close()
        engine.dispose()

        names = [i["name"] for i in items]
        assert ".hidden_series" not in names
        assert len(items) == 1

    def test_sort_order_case_insensitive(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        _make_series_folder(root, "alpha show", episodes=[("S01", [("E01.mkv", b"x")])])
        _make_series_folder(root, "Beta show", episodes=[("S01", [("E01.mkv", b"x")])])
        _make_series_folder(root, "charlie show", episodes=[("S01", [("E01.mkv", b"x")])])

        engine, session = self._setup_db(tmp_path)
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        items = scan_series_root(session, root_folder)
        session.close()
        engine.dispose()

        names = [i["name"] for i in items]
        assert names == ["alpha show", "Beta show", "charlie show"]

    def test_in_library_by_tmdb_id_series(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        _make_series_folder(
            root, "Show {tmdb-789}",
            episodes=[("Season 01", [("E01.mkv", b"x" * 50)])],
        )

        engine, session = self._setup_db(tmp_path)
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        # Seed a SERIES title with tmdb_id 789
        session.add(Title(type=TitleType.SERIES, tmdb_id=789, name="Show", year=2020,
                          status=TitleStatus.AVAILABLE, root_folder_id=root_folder.id))
        session.commit()

        items = scan_series_root(session, root_folder)
        session.close()
        engine.dispose()

        assert items[0]["status"] == "in_library"

    def test_movie_tmdb_id_does_not_make_series_in_library(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        _make_series_folder(
            root, "Show {tmdb-789}",
            episodes=[("Season 01", [("E01.mkv", b"x" * 50)])],
        )

        engine, session = self._setup_db(tmp_path)
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        # Seed a MOVIE title with tmdb_id 789
        session.add(Title(type=TitleType.MOVIE, tmdb_id=789, name="Show", year=2020,
                          status=TitleStatus.AVAILABLE, root_folder_id=root_folder.id))
        session.commit()

        items = scan_series_root(session, root_folder)
        session.close()
        engine.dispose()

        assert items[0]["status"] == "new"

    def test_in_library_by_existing_media_file_path(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_folder(
            root, "My Show",
            episodes=[("Season 01", [("E01.mkv", b"x" * 50)])],
        )
        video = series_dir / "Season 01" / "E01.mkv"

        engine, session = self._setup_db(tmp_path)
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        session.add(MediaFile(title_id=999, path=str(video.resolve()), size=50,
                              quality="1080p"))
        session.commit()

        items = scan_series_root(session, root_folder)
        session.close()
        engine.dispose()

        assert items[0]["status"] == "in_library"

    def test_tvdb_id_returned_in_scan(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        _make_series_folder(
            root, "Show [tvdbid-555]",
            episodes=[("Season 01", [("E01.mkv", b"x" * 50)])],
        )

        engine, session = self._setup_db(tmp_path)
        session.add(RootFolder(path=str(root)))
        session.commit()
        root_folder = session.query(RootFolder).first()

        items = scan_series_root(session, root_folder)
        session.close()
        engine.dispose()

        assert items[0]["tvdb_id"] == 555


# ---------------------------------------------------------------------------
# suggest_matches with title_type
# ---------------------------------------------------------------------------


class TestSuggestMatchesSeries:
    def test_title_type_passed_to_search(self):
        tmdb = FakeTmdb(search_results={
            "Heat": [_make_search_result(1, "Heat", 1995)],
        })
        items = [{"folder": "/x", "title": "Heat", "year": 1995, "tmdb_id": None}]
        results = suggest_matches(tmdb, items, title_type=TitleType.SERIES)
        assert len(results) == 1
        assert len(results[0]["candidates"]) == 1
        calls = tmdb.called_with
        assert any(c[0] == "search" and c[2] == TitleType.SERIES for c in calls)

    def test_title_type_passed_to_details(self):
        tmdb = FakeTmdb(details={603: _make_details(603, "The Matrix", 1999)})
        items = [{"folder": "/x", "title": "The Matrix", "year": 1999, "tmdb_id": 603}]
        results = suggest_matches(tmdb, items, title_type=TitleType.SERIES)
        assert results[0]["confident"] is True
        calls = tmdb.called_with
        assert any(c[0] == "details" and c[2] == TitleType.SERIES for c in calls)

    def test_default_title_type_is_movie(self):
        tmdb = FakeTmdb(search_results={
            "Heat": [_make_search_result(1, "Heat", 1995)],
        })
        items = [{"folder": "/x", "title": "Heat", "year": 1995, "tmdb_id": None}]
        suggest_matches(tmdb, items)
        calls = tmdb.called_with
        assert any(c[0] == "search" and c[2] == TitleType.MOVIE for c in calls)

    def test_confident_true_when_name_and_year_match(self):
        tmdb = FakeTmdb(search_results={
            "Breaking Bad": [_make_search_result(1, "Breaking Bad", 2008)],
        })
        items = [{"folder": "/x", "title": "Breaking Bad", "year": 2008, "tmdb_id": None}]
        results = suggest_matches(tmdb, items, title_type=TitleType.SERIES)
        assert results[0]["confident"] is True

    def test_confident_false_when_name_mismatch(self):
        tmdb = FakeTmdb(search_results={
            "Breaking Bad": [_make_search_result(1, "Not Breaking Bad", 2008)],
        })
        items = [{"folder": "/x", "title": "Breaking Bad", "year": 2008, "tmdb_id": None}]
        results = suggest_matches(tmdb, items, title_type=TitleType.SERIES)
        assert results[0]["confident"] is False


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


class TestSeriesRoutes:
    def _setup_root(self, client, tmp_path, name="Harbour Lights"):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        _make_series_folder(
            root, name,
            episodes=[
                ("Season 01", [
                    ("Show.S01E01.1080p.mkv", b"a" * 100),
                    ("Show.S01E02.1080p.mkv", b"b" * 200),
                ]),
            ],
        )
        with client.app.state.session_factory() as session:
            root_folder = RootFolder(path=str(root))
            session.add(root_folder)
            session.commit()
            session.refresh(root_folder)
            root_folder_id = root_folder.id
        return root, root_folder_id

    def test_scan_series_200(self, client, tmp_path):
        _login(client, Role.ADMIN)
        root, root_folder_id = self._setup_root(client, tmp_path)
        resp = client.get("/api/v1/library-import/scan",
                          params={"root_folder_id": root_folder_id, "type": "series"})
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["name"] == "Harbour Lights"
        assert data["items"][0]["video_count"] == 2
        assert data["items"][0]["tvdb_id"] is None
        assert data["items"][0]["video_path"] is None
        assert data["items"][0]["quality"] is None
        assert data["loose_files"] == 0

    def test_scan_default_is_movie(self, client, tmp_path):
        _login(client, Role.ADMIN)
        root, movie_dir, video = _make_library(tmp_path, name="Heat (1995)")
        with client.app.state.session_factory() as session:
            root_folder = RootFolder(path=str(root))
            session.add(root_folder)
            session.commit()
            session.refresh(root_folder)
            root_folder_id = root_folder.id

        resp = client.get("/api/v1/library-import/scan",
                          params={"root_folder_id": root_folder_id})
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["name"] == "Heat (1995)"
        assert data["items"][0]["video_path"] is not None
        assert data["items"][0]["quality"] is not None

    def test_scan_series_type_bogus_422(self, client, tmp_path):
        _login(client, Role.ADMIN)
        root, root_folder_id = self._setup_root(client, tmp_path)
        resp = client.get("/api/v1/library-import/scan",
                          params={"root_folder_id": root_folder_id, "type": "bogus"})
        assert resp.status_code == 422

    def test_non_admin_403_on_series_scan(self, client, tmp_path):
        _login(client, Role.VIEWER, name="viewer")
        root, root_folder_id = self._setup_root(client, tmp_path)
        resp = client.get("/api/v1/library-import/scan",
                          params={"root_folder_id": root_folder_id, "type": "series"})
        assert resp.status_code == 403

    def test_match_series_type(self, client, tmp_path):
        _login(client, Role.ADMIN)
        from all_togetharr.catalog.routes import get_tmdb_client

        tmdb = FakeTmdb(search_results={
            "Breaking Bad": [_make_search_result(1, "Breaking Bad", 2008)],
        })
        client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
        try:
            resp = client.post(
                "/api/v1/library-import/match",
                json={
                    "items": [{"folder": "/x", "title": "Breaking Bad", "year": 2008}],
                    "type": "series",
                },
            )
        finally:
            client.app.dependency_overrides.clear()

        assert resp.status_code == 200
        calls = tmdb.called_with
        assert any(c[0] == "search" and c[2] == TitleType.SERIES for c in calls)

    def test_match_default_type_is_movie(self, client, tmp_path):
        _login(client, Role.ADMIN)
        from all_togetharr.catalog.routes import get_tmdb_client

        tmdb = FakeTmdb(search_results={
            "Heat": [_make_search_result(1, "Heat", 1995)],
        })
        client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
        try:
            resp = client.post(
                "/api/v1/library-import/match",
                json={
                    "items": [{"folder": "/x", "title": "Heat", "year": 1995}],
                },
            )
        finally:
            client.app.dependency_overrides.clear()

        assert resp.status_code == 200
        calls = tmdb.called_with
        assert any(c[0] == "search" and c[2] == TitleType.MOVIE for c in calls)

    def test_match_series_details_type(self, client, tmp_path):
        _login(client, Role.ADMIN)
        from all_togetharr.catalog.routes import get_tmdb_client

        tmdb = FakeTmdb(details={603: _make_details(603, "The X-Files", 1993)})
        client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
        try:
            resp = client.post(
                "/api/v1/library-import/match",
                json={
                    "items": [{"folder": "/x", "title": "The X-Files", "year": 1993,
                               "tmdb_id": 603}],
                    "type": "series",
                },
            )
        finally:
            client.app.dependency_overrides.clear()

        assert resp.status_code == 200
        calls = tmdb.called_with
        assert any(c[0] == "details" and c[2] == TitleType.SERIES for c in calls)


def _make_library(tmp_path, name="Heat (1995)", video_name="Heat (1995) [Bluray-1080p].mkv"):
    root = tmp_path / "movies"
    root.mkdir(parents=True, exist_ok=True)
    movie_dir = root / name
    movie_dir.mkdir()
    video = movie_dir / video_name
    video.write_bytes(b"fake video content")
    return root, movie_dir, video
