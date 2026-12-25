"""Task 69a2: Series library import, adopt (backend)."""

from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent, HistoryEventType
from all_togetharr.catalog.models import (
    MediaFile,
    MonitorOption,
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.importer.probe import MediaInfo
from all_togetharr.media_server.models import MediaServer
from all_togetharr.metadata.tmdb import (
    EpisodeDetails,
    SeasonDetails,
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


def _make_series_dir(root, name, episodes=None):
    """Create a series folder with optional season subfolders.

    *episodes* is a dict mapping season folder name -> list of
    ``(filename, bytes_content)`` tuples.
    """
    series_dir = root / name
    series_dir.mkdir(parents=True, exist_ok=True)
    if episodes:
        for season_name, files in episodes.items():
            season_dir = series_dir / season_name
            season_dir.mkdir(parents=True, exist_ok=True)
            for fname, data in files:
                (season_dir / fname).write_bytes(data)
    return series_dir


class FakeTmdb:
    def __init__(self, details=None, errors=None):
        self._details = details or {}
        self.errors = errors or {}
        self.called_with = []

    def search(self, query, title_type):
        self.called_with.append(("search", query, title_type))
        if query in self.errors:
            raise self.errors[query]
        return []

    def details(self, tmdb_id, title_type):
        self.called_with.append(("details", tmdb_id, title_type))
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


def _make_series_details(
    tmdb_id=603,
    name="Show",
    year=2019,
    seasons_data=None,
):
    if seasons_data is None:
        seasons_data = []
    return TitleDetails(
        tmdb_id=tmdb_id,
        type=TitleType.SERIES,
        name=name,
        year=year,
        overview="overview",
        poster_path="/poster.jpg",
        imdb_id="tt1234567",
        tvdb_id=81189,
        runtime_minutes=60,
        seasons=seasons_data,
        release_dates=None,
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
# Helpers for building season data
# ---------------------------------------------------------------------------


def _season(season_number, episodes):
    """Build a SeasonDetails list from episode_number/name/air_date triples."""
    return SeasonDetails(
        season_number=season_number,
        episodes=[
            EpisodeDetails(
                season_number=season_number,
                episode_number=ep[0],
                name=ep[1],
                air_date=ep[2],
            )
            for ep in episodes
        ],
    )


# ---------------------------------------------------------------------------
# Standard layout
# ---------------------------------------------------------------------------


class TestStandardLayout:
    def _build_seasons(self):
        return [
            _season(0, [(1, "Pilot", date(2019, 1, 1))]),
            _season(1, [
                (1, "Episode 1", date(2019, 9, 1)),
                (2, "Episode 2", date(2019, 9, 8)),
            ]),
            _season(2, [(1, "New Season", date(2020, 9, 1))]),
        ]

    def test_three_media_files_each_episode_file_id_set(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [
                    ("Show.S01E01.1080p.WEB-DL.mkv", b"a" * 100),
                    ("Show.S01E02.1080p.WEB-DL.mkv", b"b" * 200),
                ],
                "Season 02": [
                    ("Show.S02E01.1080p.WEB-DL.mkv", b"c" * 150),
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        details_603 = _make_series_details(603, "Show", 2019, self._build_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert len(results) == 1
        assert results[0]["ok"] is True
        assert results[0]["matched"] == 3
        assert results[0]["unmatched"] == []
        assert results[0]["duplicates"] == []

        title = session.get(Title, results[0]["title_id"])
        assert title.name == "Show"
        assert title.type == TitleType.SERIES
        assert title.monitored is True

        mfs = session.query(MediaFile).filter_by(title_id=title.id).all()
        assert len(mfs) == 3

        # Each episode file has file_id set
        for season in title.seasons:
            for ep in season.episodes:
                if ep.season_number == 1 and ep.episode_number in (1, 2):
                    assert ep.file_id is not None
                elif ep.season_number == 2 and ep.episode_number == 1:
                    assert ep.file_id is not None
                elif ep.season_number == 0:
                    assert ep.file_id is None

        # Probe fields set
        for mf in mfs:
            assert mf.video_codec == "hevc"
            assert mf.resolution == "1080p"
            assert mf.hdr == "HDR10"
            assert mf.audio == [{"codec": "aac", "channels": 2, "language": "eng"}]
            assert mf.subtitle_languages == ["eng"]

        # Quality parsed from filename
        for mf in mfs:
            assert mf.quality is not None

        # Files still at their original paths
        assert (series_dir / "Season 01" / "Show.S01E01.1080p.WEB-DL.mkv").exists()
        assert (series_dir / "Season 01" / "Show.S01E02.1080p.WEB-DL.mkv").exists()
        assert (series_dir / "Season 02" / "Show.S02E01.1080p.WEB-DL.mkv").exists()

        # No new files created (files unchanged, just linked in DB)
        # root.rglob includes series_dir itself, so compare excluding it
        root_excluding_series = set(str(p) for p in root.rglob("*") if str(p) != str(series_dir))
        assert root_excluding_series == set(str(p) for p in series_dir.rglob("*"))

        # History events
        events = session.query(HistoryEvent).filter_by(
            title_id=title.id, type=HistoryEventType.IMPORTED,
        ).all()
        assert len(events) == 3

        # No search job queued
        from all_togetharr.platform.jobs.models import Job
        jobs = session.query(Job).filter_by(name="auto_search_title").all()
        assert jobs == []

        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# Multi-episode file
# ---------------------------------------------------------------------------


class TestMultiEpisode:
    def test_one_mediafile_both_episodes_share_id(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [
                    ("Show.S01E01E02.1080p.WEB-DL.mkv", b"content" * 100),
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        seasons_data = [
            _season(1, [
                (1, "Episode 1", date(2019, 9, 1)),
                (2, "Episode 2", date(2019, 9, 8)),
            ]),
        ]

        tmdb = FakeTmdb(details={603: _make_series_details(603, "Show", 2019, seasons_data)})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True
        assert results[0]["matched"] == 1

        title = session.get(Title, results[0]["title_id"])
        mfs = session.query(MediaFile).filter_by(title_id=title.id).all()
        assert len(mfs) == 1

        # Both episodes share the same file_id
        ep1 = session.query(Title).filter_by(tmdb_id=603).one().seasons[0].episodes[0]
        ep2 = session.query(Title).filter_by(tmdb_id=603).one().seasons[0].episodes[1]
        assert ep1.file_id == mfs[0].id
        assert ep2.file_id == mfs[0].id

        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# Folder fallback
# ---------------------------------------------------------------------------


class TestFolderFallback:
    def test_season_folder_and_specials(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 02": [
                    ("Show - 05.mkv", b"x" * 100),
                    ("E06 - Name.mkv", b"x" * 100),
                ],
                "Specials": [
                    ("Show.E01.mkv", b"x" * 100),
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        seasons_data = [
            _season(0, [(1, "Special", date(2019, 1, 1))]),
            _season(2, [
                (5, "Episode 5", date(2020, 3, 1)),
                (6, "Episode 6", date(2020, 3, 8)),
            ]),
        ]

        tmdb = FakeTmdb(details={603: _make_series_details(603, "Show", 2019, seasons_data)})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True
        assert results[0]["matched"] == 3

        title = session.get(Title, results[0]["title_id"])

        # S02E05 matched via folder fallback + leading number
        s2e5 = None
        for s in title.seasons:
            for e in s.episodes:
                if s.season_number == 2 and e.episode_number == 5:
                    s2e5 = e
        assert s2e5 is not None
        assert s2e5.file_id is not None

        # S02E06 matched via folder fallback + E05 pattern
        s2e6 = None
        for s in title.seasons:
            for e in s.episodes:
                if s.season_number == 2 and e.episode_number == 6:
                    s2e6 = e
        assert s2e6 is not None
        assert s2e6.file_id is not None

        # S00E01 matched via Specials folder + E01 pattern
        s0e1 = None
        for s in title.seasons:
            if s.season_number == 0:
                for e in s.episodes:
                    if e.episode_number == 1:
                        s0e1 = e
        assert s0e1 is not None
        assert s0e1.file_id is not None

        session.close()
        engine.dispose()

    def test_standalone_number_takes_last_after_bracket_strip(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [
                    ("Show 2 - 05.mkv", b"x" * 100),
                    ("03 - Pilot.mkv", b"x" * 100),
                    ("Show - 07 [1080p].mkv", b"x" * 100),
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        seasons_data = [
            _season(1, [
                (3, "Pilot", date(2019, 9, 1)),
                (5, "Episode 5", date(2019, 9, 8)),
                (7, "Episode 7", date(2019, 9, 15)),
            ]),
        ]

        details_603 = _make_series_details(603, "Show", 2019, seasons_data)
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True
        assert results[0]["matched"] == 3

        title = session.get(Title, results[0]["title_id"])

        # "Show 2 - 05.mkv" → strip nothing, last standalone is 5 → S01E05
        s1e5 = None
        for s in title.seasons:
            for e in s.episodes:
                if s.season_number == 1 and e.episode_number == 5:
                    s1e5 = e
        assert s1e5 is not None
        assert s1e5.file_id is not None

        # "03 - Pilot.mkv" → last standalone is 3 → S01E03
        s1e3 = None
        for s in title.seasons:
            for e in s.episodes:
                if s.season_number == 1 and e.episode_number == 3:
                    s1e3 = e
        assert s1e3 is not None
        assert s1e3.file_id is not None

        # "Show - 07 [1080p].mkv" → strip [1080p] → "Show - 07 " → S01E07
        s1e7 = None
        for s in title.seasons:
            for e in s.episodes:
                if s.season_number == 1 and e.episode_number == 7:
                    s1e7 = e
        assert s1e7 is not None
        assert s1e7.file_id is not None

        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# Daily series
# ---------------------------------------------------------------------------


class TestDaily:
    def test_air_date_matching(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [
                    ("Show.2024.03.01.mkv", b"x" * 100),
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        seasons_data = [
            _season(1, [
                (1, "Daily 1", date(2024, 3, 1)),
                (2, "Daily 2", date(2024, 3, 2)),
            ]),
        ]

        tmdb = FakeTmdb(details={603: _make_series_details(603, "Show", 2019, seasons_data)})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True
        assert results[0]["matched"] == 1

        title = session.get(Title, results[0]["title_id"])
        s1e1 = None
        for s in title.seasons:
            for e in s.episodes:
                if s.season_number == 1 and e.episode_number == 1:
                    s1e1 = e
        assert s1e1 is not None
        assert s1e1.file_id is not None

        # S01E02 should not be linked
        s1e2 = None
        for s in title.seasons:
            for e in s.episodes:
                if s.season_number == 1 and e.episode_number == 2:
                    s1e2 = e
        assert s1e2 is not None
        assert s1e2.file_id is None

        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# Unmatched and duplicates
# ---------------------------------------------------------------------------


class TestUnmatchedDuplicates:
    def _build_base_seasons(self):
        return [
            _season(1, [
                (1, "Episode 1", date(2019, 9, 1)),
                (2, "Episode 2", date(2019, 9, 8)),
            ]),
        ]

    def test_unmatched_and_duplicate_paths(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [
                    ("Show.S01E01.1080p.mkv", b"x" * 100),
                    ("Show.S01E01.720p.mkv", b"y" * 100),  # duplicate
                ],
                "Extras": [
                    ("behind the scenes.mkv", b"z" * 100),  # unmatched
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True
        assert results[0]["matched"] == 1
        assert len(results[0]["unmatched"]) == 1
        assert len(results[0]["duplicates"]) == 1

        # Unmatched has series-relative path
        assert "Extras/behind the scenes.mkv" in results[0]["unmatched"]

        # Duplicate has series-relative path
        assert any("Season 01" in d for d in results[0]["duplicates"])

        # Duplicate is NOT linked
        title = session.get(Title, results[0]["title_id"])
        mfs = session.query(MediaFile).filter_by(title_id=title.id).all()
        assert len(mfs) == 1

        session.close()
        engine.dispose()

    def test_video_already_in_media_files_is_duplicate(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [
                    ("Show.S01E01.1080p.mkv", b"x" * 100),
                    ("Show.S01E02.1080p.mkv", b"y" * 100),
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        # Pre-seed a MediaFile with the path of Show.S01E02
        video_path = str(series_dir / "Season 01" / "Show.S01E02.1080p.mkv")
        session.add(MediaFile(title_id=999, path=video_path, size=100, quality="1080p"))
        session.commit()

        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True
        assert results[0]["matched"] == 1
        assert len(results[0]["duplicates"]) == 1
        assert len(results[0]["unmatched"]) == 0

        session.close()
        engine.dispose()

    def _build_base_seasons(self):
        return [
            _season(1, [
                (1, "Episode 1", date(2019, 9, 1)),
                (2, "Episode 2", date(2019, 9, 8)),
            ]),
        ]


# ---------------------------------------------------------------------------
# No match at all
# ---------------------------------------------------------------------------


class TestNoMatch:
    def test_no_matching_files_no_title_left_behind(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Extras": [
                    ("behind the scenes.mkv", b"x" * 100),
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        seasons_data = [
            _season(1, [
                (1, "Episode 1", date(2019, 9, 1)),
                (2, "Episode 2", date(2019, 9, 8)),
            ]),
        ]

        tmdb = FakeTmdb(details={603: _make_series_details(603, "Show", 2019, seasons_data)})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is False
        assert results[0]["error"] == "no_matching_files"

        # No Title left behind
        titles = session.query(Title).filter_by(tmdb_id=603).all()
        assert len(titles) == 0

        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# Validation errors: title_exists, not_in_root_folder, no_video
# ---------------------------------------------------------------------------


class TestValidationErrors:
    def _build_base_seasons(self):
        return [_season(1, [(1, "Episode 1", date(2019, 9, 1))])]

    def test_title_exists(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [("Show.S01E01.mkv", b"x" * 100)],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        # Pre-seed the title
        session.add(Title(
            type=TitleType.SERIES, tmdb_id=603, name="Show", year=2019,
            status=TitleStatus.AVAILABLE, root_folder_id=root_folder.id,
        ))
        session.commit()

        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is False
        assert results[0]["error"] == "title_exists"

        session.close()
        engine.dispose()

    def test_not_in_root_folder(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        outside = tmp_path / "elsewhere" / "Show (2019)"
        outside.mkdir(parents=True)
        (outside / "Show.S01E01.mkv").write_bytes(b"x" * 100)

        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(outside), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is False
        assert results[0]["error"] == "not_in_root_folder"

        session.close()
        engine.dispose()

    def test_no_video(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = root / "Show (2019)"
        series_dir.mkdir(parents=True)
        (series_dir / "notes.txt").write_bytes(b"txt")

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is False
        assert results[0]["error"] == "no_video"

        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# Monitor option
# ---------------------------------------------------------------------------


class TestMonitorOption:
    def _build_base_seasons(self):
        return [
            _season(1, [
                (1, "Episode 1", date(2019, 9, 1)),
                (2, "Episode 2", date(2019, 9, 8)),
            ]),
        ]

    def _make_series_dir(self, root, name, episodes):
        return _make_series_dir(root, name, episodes)

    def test_none_unmonitored(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = self._make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [
                    ("Show.S01E01.1080p.mkv", b"x" * 100),
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.none,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True

        title = session.get(Title, results[0]["title_id"])
        assert title.monitored is False

        # All episodes unmonitored
        for s in title.seasons:
            for e in s.episodes:
                assert e.monitored is False

        session.close()
        engine.dispose()

    def test_all_monitored(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = self._make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [
                    ("Show.S01E01.1080p.mkv", b"x" * 100),
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True

        title = session.get(Title, results[0]["title_id"])
        assert title.monitored is True

        # All episodes monitored
        for s in title.seasons:
            for e in s.episodes:
                assert e.monitored is True

        session.close()
        engine.dispose()

    def test_missing_episodes_with_files_unmonitored(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = self._make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [
                    ("Show.S01E01.1080p.mkv", b"x" * 100),
                ],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.missing,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True

        title = session.get(Title, results[0]["title_id"])

        # Episode 1 has a file -> unmonitored
        s1e1 = None
        for s in title.seasons:
            for e in s.episodes:
                if s.season_number == 1 and e.episode_number == 1:
                    s1e1 = e
        assert s1e1 is not None
        assert s1e1.monitored is False

        # Episode 2 has no file -> monitored
        s1e2 = None
        for s in title.seasons:
            for e in s.episodes:
                if s.season_number == 1 and e.episode_number == 2:
                    s1e2 = e
        assert s1e2 is not None
        assert s1e2.monitored is True

        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# Job enqueueing
# ---------------------------------------------------------------------------


class TestJobEnqueue:
    def _build_base_seasons(self):
        return [_season(1, [(1, "Episode 1", date(2019, 9, 1))])]

    def test_no_jellyfin_sync_when_media_server_disabled(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [("Show.S01E01.mkv", b"x" * 100)],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        # No media server config at all
        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series
        from all_togetharr.platform.jobs.models import Job

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True
        jobs = session.query(Job).filter_by(name="jellyfin_sync").all()
        assert jobs == []

        session.close()
        engine.dispose()

    def test_jellyfin_sync_when_media_server_enabled(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [("Show.S01E01.mkv", b"x" * 100)],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        # Enable media server
        session.add(MediaServer(
            kind="jellyfin",
            base_url="http://localhost:8096",
            api_key_encrypted="fake",
            enabled=True,
        ))
        session.commit()

        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series
        from all_togetharr.platform.jobs.models import Job

        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True
        jobs = session.query(Job).filter_by(name="jellyfin_sync").all()
        assert len(jobs) == 1
        assert jobs[0].max_attempts == 1

        session.close()
        engine.dispose()

    def test_no_search_jobs(self, tmp_path):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, "Show (2019)",
            episodes={
                "Season 01": [("Show.S01E01.mkv", b"x" * 100)],
            },
        )

        engine, factory = _make_db(tmp_path)
        session = factory()
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
        tmdb = FakeTmdb(details={603: details_603})

        from all_togetharr.importer.library_series import adopt_series
        from all_togetharr.platform.jobs.models import Job

        # Media server disabled → jobs table completely empty
        results = adopt_series(
            session, tmdb,
            [{"folder": str(series_dir), "tmdb_id": 603}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results[0]["ok"] is True
        assert session.query(Job).count() == 0

        # Media server enabled → only one jellyfin_sync job
        session.add(MediaServer(
            kind="jellyfin",
            base_url="http://localhost:8096",
            api_key_encrypted="fake",
            enabled=True,
        ))
        session.commit()
        root2 = tmp_path / "shows2"
        root2.mkdir(parents=True, exist_ok=True)
        series_dir2 = _make_series_dir(
            root2, "Show2 (2020)",
            episodes={
                "Season 01": [("Show2.S01E01.mkv", b"x" * 100)],
            },
        )
        root_folder2 = RootFolder(path=str(root2))
        session.add(root_folder2)
        session.commit()
        details_604 = _make_series_details(604, "Show2", 2020, self._build_base_seasons())
        tmdb2 = FakeTmdb(details={604: details_604})

        results2 = adopt_series(
            session, tmdb2,
            [{"folder": str(series_dir2), "tmdb_id": 604}],
            monitor=MonitorOption.all,
            prober=fake_prober,
        )

        assert results2[0]["ok"] is True
        jobs = session.query(Job).all()
        assert len(jobs) == 1
        assert jobs[0].name == "jellyfin_sync"
        assert jobs[0].max_attempts == 1

        session.close()
        engine.dispose()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


class TestLibraryImportRoutes:
    def _setup_root(self, client, tmp_path, name="Show (2019)"):
        root = tmp_path / "shows"
        root.mkdir(parents=True, exist_ok=True)
        series_dir = _make_series_dir(
            root, name,
            episodes={
                "Season 01": [("Show.S01E01.1080p.mkv", b"x" * 100)],
            },
        )
        with client.app.state.session_factory() as session:
            root_folder = RootFolder(path=str(root))
            session.add(root_folder)
            session.commit()
            session.refresh(root_folder)
            root_folder_id = root_folder.id
        return root, series_dir, root_folder_id

    def _build_base_seasons(self):
        return [_season(1, [(1, "Episode 1", date(2019, 9, 1))])]

    def test_series_type_returns_new_fields(self, tmp_path):
        from fastapi.testclient import TestClient

        from all_togetharr.main import create_app
        from all_togetharr.platform.settings import Settings

        cfg = tmp_path / "config"
        cfg.mkdir(parents=True)
        data = tmp_path / "data"
        data.mkdir(parents=True)
        settings = Settings(config_dir=cfg, data_dir=data)

        with TestClient(create_app(settings)) as client:
            _login(client, Role.ADMIN)
            root, series_dir, root_folder_id = self._setup_root(client, tmp_path)

            from all_togetharr.catalog.routes import get_tmdb_client
            from all_togetharr.importer.library_routes import get_prober

            details_603 = _make_series_details(603, "Show", 2019, self._build_base_seasons())
            tmdb = FakeTmdb(details={603: details_603})
            client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
            client.app.dependency_overrides[get_prober] = lambda: fake_prober
            try:
                resp = client.post(
                    "/api/v1/library-import",
                    json={
                        "items": [{"folder": str(series_dir), "tmdb_id": 603}],
                        "type": "series",
                        "monitor": "all",
                    },
                )
            finally:
                client.app.dependency_overrides.clear()

            assert resp.status_code == 200
            data = resp.json()
            assert data["imported"] == 1
            assert data["failed"] == 0
            assert data["items"][0]["ok"] is True
            assert data["items"][0]["matched"] == 1
            assert data["items"][0]["unmatched"] == []
            assert data["items"][0]["duplicates"] == []

    def test_without_type_still_adopts_movie(self, tmp_path):
        from fastapi.testclient import TestClient

        from all_togetharr.main import create_app
        from all_togetharr.platform.settings import Settings

        cfg = tmp_path / "config"
        cfg.mkdir(parents=True)
        data = tmp_path / "data"
        data.mkdir(parents=True)
        settings = Settings(config_dir=cfg, data_dir=data)

        with TestClient(create_app(settings)) as client:
            _login(client, Role.ADMIN)

            # Movie setup
            root = tmp_path / "movies"
            root.mkdir(parents=True, exist_ok=True)
            movie_dir = root / "Heat (1995)"
            movie_dir.mkdir()
            (movie_dir / "Heat (1995) [Bluray-1080p].mkv").write_bytes(b"fake")

            with client.app.state.session_factory() as session:
                root_folder = RootFolder(path=str(root))
                session.add(root_folder)
                session.commit()
                session.refresh(root_folder)

            from all_togetharr.catalog.routes import get_tmdb_client
            from all_togetharr.importer.library_routes import get_prober

            movie_details = TitleDetails(
                tmdb_id=603,
                type=TitleType.MOVIE,
                name="Heat",
                year=1995,
                overview="overview",
                poster_path="/poster.jpg",
                imdb_id="tt0113277",
                tvdb_id=None,
                runtime_minutes=170,
                seasons=[],
                release_dates=None,
            )

            tmdb = FakeTmdb(details={603: movie_details})
            client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
            client.app.dependency_overrides[get_prober] = lambda: fake_prober
            try:
                resp = client.post(
                    "/api/v1/library-import",
                    json={
                        "items": [{"folder": str(movie_dir), "tmdb_id": 603}],
                        "monitored": True,
                    },
                )
            finally:
                client.app.dependency_overrides.clear()

            assert resp.status_code == 200
            data = resp.json()
            assert data["imported"] == 1
            assert data["failed"] == 0
            assert data["items"][0]["ok"] is True
            assert data["items"][0]["title_id"] is not None
            # Movie results don't have matched/unmatched/duplicates
            assert data["items"][0]["matched"] is None
            assert data["items"][0]["unmatched"] is None
            assert data["items"][0]["duplicates"] is None

    def test_viewer_gets_403(self, tmp_path):
        from fastapi.testclient import TestClient

        from all_togetharr.main import create_app
        from all_togetharr.platform.settings import Settings

        cfg = tmp_path / "config"
        cfg.mkdir(parents=True)
        data = tmp_path / "data"
        data.mkdir(parents=True)
        settings = Settings(config_dir=cfg, data_dir=data)

        with TestClient(create_app(settings)) as client:
            _login(client, Role.VIEWER, name="viewer")
            root, series_dir, root_folder_id = self._setup_root(client, tmp_path)

            resp = client.post(
                "/api/v1/library-import",
                json={
                    "items": [{"folder": str(series_dir), "tmdb_id": 603}],
                    "type": "series",
                    "monitor": "all",
                },
            )
            assert resp.status_code == 403
