"""Task 74b: mark_available_requests - unit and integration tests."""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    RootFolder,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.models import QualityDefinition, QualityProfile
from all_togetharr.importer.service import import_episode_file, import_file
from all_togetharr.metadata.tmdb import (
    EpisodeDetails,
    SeasonDetails,
    TitleDetails,
    TmdbError,
    TmdbErrorKind,
)
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.requests.models import MediaRequest, RequestStatus

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def root_folder(db_session, tmp_path):
    folder = RootFolder(path=str(tmp_path / "library"))
    db_session.add(folder)
    db_session.commit()
    db_session.refresh(folder)
    return folder


@pytest.fixture()
def movie_title(db_session, root_folder):
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=603,
        name="Heat",
        year=1995,
        status=TitleStatus.AVAILABLE,
        root_folder_id=root_folder.id,
        imdb_id="tt0113277",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture()
def series_title(db_session, root_folder):
    t = Title(
        type=TitleType.SERIES,
        tmdb_id=1396,
        name="Lost",
        year=2004,
        status=TitleStatus.AVAILABLE,
        root_folder_id=root_folder.id,
        imdb_id="tt0411008",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture()
def user(db_session):
    return create_user(db_session, "Alice", Role.REQUESTER,
                       password="correcthorse")


@pytest.fixture()
def user2(db_session):
    return create_user(db_session, "Bob", Role.REQUESTER,
                       password="correcthorse")


def _write_video(path: Path, content: bytes = b"fake video"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _make_media_request(db, user_id: int, title_id: int, seasons=None):
    row = MediaRequest(
        user_id=user_id,
        title_id=title_id,
        seasons=seasons,
        status=RequestStatus.requested,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# ---------------------------------------------------------------------------
# Unit tests for mark_available_requests
# ---------------------------------------------------------------------------


class TestMarkAvailableMovie:
    """Movie: complete when title has at least one MediaFile."""

    def test_movie_no_file_stays_requested(self, db_session, movie_title):
        from all_togetharr.requests.service import mark_available_requests

        row = _make_media_request(db_session, 1, movie_title.id)
        result = mark_available_requests(db_session, movie_title)
        assert result == []
        db_session.refresh(row)
        assert row.status == RequestStatus.requested
        assert row.available_at is None

    def test_movie_with_file_becomes_available(
        self, db_session, movie_title, tmp_path
    ):
        from all_togetharr.requests.service import mark_available_requests

        row = _make_media_request(db_session, 1, movie_title.id)
        video_path = _write_video(tmp_path / "heat.mkv")
        mf = MediaFile(
            title_id=movie_title.id,
            path=str(video_path),
            size=1000,
            quality="Bluray-1080p",
            custom_format_score=0,
        )
        db_session.add(mf)
        db_session.commit()

        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)
        result = mark_available_requests(db_session, movie_title, now=now)
        assert len(result) == 1
        assert result[0].id == row.id
        db_session.refresh(row)
        assert row.status == RequestStatus.available
        assert row.available_at == now

    def test_movie_stale_files_collection(
        self, db_session, movie_title, tmp_path
    ):
        """title.files is stale (touched while empty) but DB query works."""
        from all_togetharr.requests.service import mark_available_requests

        # Touch the files collection while it is empty so it becomes stale
        _ = len(movie_title.files)

        row = _make_media_request(db_session, 1, movie_title.id)
        video_path = _write_video(tmp_path / "heat.mkv")
        mf = MediaFile(
            title_id=movie_title.id,
            path=str(video_path),
            size=1000,
            quality="Bluray-1080p",
            custom_format_score=0,
        )
        db_session.add(mf)
        db_session.commit()

        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)
        result = mark_available_requests(db_session, movie_title, now=now)
        assert len(result) == 1
        db_session.refresh(row)
        assert row.status == RequestStatus.available

    def test_movie_second_call_returns_empty(
        self, db_session, movie_title, tmp_path
    ):
        from all_togetharr.requests.service import mark_available_requests

        video_path = _write_video(tmp_path / "heat.mkv")
        mf = MediaFile(
            title_id=movie_title.id,
            path=str(video_path),
            size=1000,
            quality="Bluray-1080p",
            custom_format_score=0,
        )
        db_session.add(mf)

        row = _make_media_request(db_session, 1, movie_title.id)
        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)
        mark_available_requests(db_session, movie_title, now=now)

        old_available_at = row.available_at
        result2 = mark_available_requests(db_session, movie_title)
        assert result2 == []
        db_session.refresh(row)
        assert row.status == RequestStatus.available
        assert row.available_at == old_available_at


class TestMarkAvailableSeries:
    """Series: complete when all monitored aired episodes have files."""

    def _add_season(self, db, title, season_number, monitored=True):
        s = Season(
            title_id=title.id,
            season_number=season_number,
            monitored=monitored,
        )
        db.add(s)
        db.commit()
        db.refresh(s)
        return s

    def _add_episode(self, db, title, season, episode_number, name, air_date,
                     monitored=True, file_id=None):
        e = Episode(
            title_id=title.id,
            season_number=season.season_number,
            episode_number=episode_number,
            name=name,
            air_date=air_date,
            monitored=monitored,
            file_id=file_id,
            season=season,
        )
        db.add(e)
        db.commit()
        db.refresh(e)
        return e

    def test_season_list_one_missing_file(
        self, db_session, series_title, tmp_path
    ):
        from all_togetharr.requests.service import mark_available_requests

        s1 = self._add_season(db_session, series_title, 1)
        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)
        e1 = self._add_episode(
            db_session, series_title, s1, 1, "Pilot", date(2004, 9, 22)
        )
        self._add_episode(
            db_session, series_title, s1, 2, "Cat's in the Bag",
            date(2004, 9, 29)
        )

        video_path = _write_video(tmp_path / "s01e01.mkv")
        mf = MediaFile(
            title_id=series_title.id,
            path=str(video_path),
            size=1000,
            quality="Bluray-1080p",
            custom_format_score=0,
        )
        db_session.add(mf)
        db_session.commit()
        db_session.refresh(mf)

        e1.file_id = mf.id
        db_session.commit()

        row = _make_media_request(db_session, 1, series_title.id, seasons=[1])
        result = mark_available_requests(db_session, series_title, now=now)
        assert result == []
        db_session.refresh(row)
        assert row.status == RequestStatus.requested

    def test_season_list_all_have_files(
        self, db_session, series_title, tmp_path
    ):
        from all_togetharr.requests.service import mark_available_requests

        s1 = self._add_season(db_session, series_title, 1)
        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)
        e1 = self._add_episode(
            db_session, series_title, s1, 1, "Pilot", date(2004, 9, 22)
        )
        e2 = self._add_episode(
            db_session, series_title, s1, 2, "Cat's in the Bag",
            date(2004, 9, 29)
        )

        video_path = _write_video(tmp_path / "s01e01.mkv")
        mf = MediaFile(
            title_id=series_title.id,
            path=str(video_path),
            size=1000,
            quality="Bluray-1080p",
            custom_format_score=0,
        )
        db_session.add(mf)
        db_session.commit()
        db_session.refresh(mf)

        e1.file_id = mf.id
        e2.file_id = mf.id
        db_session.commit()

        row = _make_media_request(db_session, 1, series_title.id, seasons=[1])
        result = mark_available_requests(db_session, series_title, now=now)
        assert len(result) == 1
        db_session.refresh(row)
        assert row.status == RequestStatus.available

    def test_unmonitored_episode_does_not_block(
        self, db_session, series_title, tmp_path
    ):
        from all_togetharr.requests.service import mark_available_requests

        s1 = self._add_season(db_session, series_title, 1)
        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)

        # e1 and e2 are monitored and aired with files
        e1 = self._add_episode(
            db_session, series_title, s1, 1, "Pilot", date(2004, 9, 22)
        )
        e2 = self._add_episode(
            db_session, series_title, s1, 2, "Cat's in the Bag",
            date(2004, 9, 29)
        )

        video_path = _write_video(tmp_path / "s01e01.mkv")
        mf = MediaFile(
            title_id=series_title.id,
            path=str(video_path),
            size=1000,
            quality="Bluray-1080p",
            custom_format_score=0,
        )
        db_session.add(mf)
        db_session.commit()
        db_session.refresh(mf)

        e1.file_id = mf.id
        e2.file_id = mf.id
        db_session.commit()

        # e3 is aired but unmonitored - should not block
        self._add_episode(
            db_session, series_title, s1, 3,
            "...And the Bag's in the River", date(2004, 10, 6),
            monitored=False,
        )

        row = _make_media_request(db_session, 1, series_title.id, seasons=[1])
        result = mark_available_requests(db_session, series_title, now=now)
        assert len(result) == 1
        db_session.refresh(row)
        assert row.status == RequestStatus.available

    def test_future_episodes_not_complete(self, db_session, series_title):
        from all_togetharr.requests.service import mark_available_requests

        s2 = self._add_season(db_session, series_title, 2)
        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)

        # S2 episodes air in the future
        self._add_episode(
            db_session, series_title, s2, 1,
            "Man of Science, Man of Faith", date(2026, 1, 1)
        )

        row = _make_media_request(db_session, 1, series_title.id, seasons=[2])
        result = mark_available_requests(db_session, series_title, now=now)
        assert result == []
        db_session.refresh(row)
        assert row.status == RequestStatus.requested

    def test_seasons_none_s1_complete_s2_future(
        self, db_session, series_title, tmp_path
    ):
        from all_togetharr.requests.service import mark_available_requests

        s1 = self._add_season(db_session, series_title, 1)
        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)

        e1 = self._add_episode(
            db_session, series_title, s1, 1, "Pilot", date(2004, 9, 22)
        )
        e2 = self._add_episode(
            db_session, series_title, s1, 2, "Cat's in the Bag",
            date(2004, 9, 29)
        )

        video_path = _write_video(tmp_path / "s01e01.mkv")
        mf = MediaFile(
            title_id=series_title.id,
            path=str(video_path),
            size=1000,
            quality="Bluray-1080p",
            custom_format_score=0,
        )
        db_session.add(mf)
        db_session.commit()
        db_session.refresh(mf)

        e1.file_id = mf.id
        e2.file_id = mf.id
        db_session.commit()

        # S2 episodes air in the future - should be ignored
        s2 = self._add_season(db_session, series_title, 2)
        self._add_episode(
            db_session, series_title, s2, 1, "Man of Science",
            date(2026, 1, 1)
        )

        row = _make_media_request(db_session, 1, series_title.id,
                                  seasons=None)
        result = mark_available_requests(db_session, series_title, now=now)
        assert len(result) == 1
        db_session.refresh(row)
        assert row.status == RequestStatus.available

    def test_seasons_none_s1_complete_s2_gap(
        self, db_session, series_title, tmp_path
    ):
        from all_togetharr.requests.service import mark_available_requests

        s1 = self._add_season(db_session, series_title, 1)
        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)

        e1 = self._add_episode(
            db_session, series_title, s1, 1, "Pilot", date(2004, 9, 22)
        )
        e2 = self._add_episode(
            db_session, series_title, s1, 2, "Cat's in the Bag",
            date(2004, 9, 29)
        )

        video_path = _write_video(tmp_path / "s01e01.mkv")
        mf = MediaFile(
            title_id=series_title.id,
            path=str(video_path),
            size=1000,
            quality="Bluray-1080p",
            custom_format_score=0,
        )
        db_session.add(mf)
        db_session.commit()
        db_session.refresh(mf)

        e1.file_id = mf.id
        e2.file_id = mf.id
        db_session.commit()

        # S2E1 is aired, monitored, but has no file
        s2 = self._add_season(db_session, series_title, 2)
        self._add_episode(
            db_session, series_title, s2, 1, "Man of Science",
            date(2004, 10, 6)
        )

        row = _make_media_request(db_session, 1, series_title.id,
                                  seasons=None)
        result = mark_available_requests(db_session, series_title, now=now)
        assert result == []
        db_session.refresh(row)
        assert row.status == RequestStatus.requested

    def test_seasons_none_no_aired_episodes(self, db_session, series_title):
        from all_togetharr.requests.service import mark_available_requests

        s1 = self._add_season(db_session, series_title, 1)
        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)

        # All episodes air in the future
        self._add_episode(
            db_session, series_title, s1, 1, "Pilot", date(2026, 1, 1)
        )

        row = _make_media_request(db_session, 1, series_title.id,
                                  seasons=None)
        result = mark_available_requests(db_session, series_title, now=now)
        assert result == []
        db_session.refresh(row)
        assert row.status == RequestStatus.requested

    def test_two_users_same_title_both_flip(
        self, db_session, series_title, tmp_path
    ):
        from all_togetharr.requests.service import mark_available_requests

        alice = create_user(
            db_session, "Alice", Role.REQUESTER, password="correcthorse"
        )
        bob = create_user(
            db_session, "Bob", Role.REQUESTER, password="correcthorse"
        )

        s1 = self._add_season(db_session, series_title, 1)
        now = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)

        e1 = self._add_episode(
            db_session, series_title, s1, 1, "Pilot", date(2004, 9, 22)
        )
        e2 = self._add_episode(
            db_session, series_title, s1, 2, "Cat's in the Bag",
            date(2004, 9, 29)
        )

        video_path = _write_video(tmp_path / "s01e01.mkv")
        mf = MediaFile(
            title_id=series_title.id,
            path=str(video_path),
            size=1000,
            quality="Bluray-1080p",
            custom_format_score=0,
        )
        db_session.add(mf)
        db_session.commit()
        db_session.refresh(mf)

        e1.file_id = mf.id
        e2.file_id = mf.id
        db_session.commit()

        row_alice = _make_media_request(
            db_session, alice.id, series_title.id, seasons=[1]
        )
        row_bob = _make_media_request(
            db_session, bob.id, series_title.id, seasons=[1]
        )

        result = mark_available_requests(db_session, series_title, now=now)
        assert len(result) == 2
        db_session.refresh(row_alice)
        db_session.refresh(row_bob)
        assert row_alice.status == RequestStatus.available
        assert row_bob.status == RequestStatus.available


# ---------------------------------------------------------------------------
# Integration tests: import_file
# ---------------------------------------------------------------------------


class TestIntegrationImportFile:
    """import_file marks requests available for movies."""

    def _fake_prober(self, path):
        return None

    def test_movie_import_flips_requested_to_available(
        self, db_session, movie_title, tmp_path
    ):
        recycle_dir = tmp_path / "recycle"
        recycle_dir.mkdir()
        video_path = _write_video(tmp_path / "heat.mkv")

        row = _make_media_request(db_session, 1, movie_title.id)

        result = import_file(
            db_session, movie_title, video_path,
            quality="Bluray-1080p",
            format_score=0,
            release_name="Heat.1995.1080p.BluRay.x264",
            recycle_dir=recycle_dir,
            now=datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC),
            prober=self._fake_prober,
        )

        db_session.refresh(row)
        assert row.status == RequestStatus.available
        assert row.available_at is not None
        assert result.path is not None

    def test_movie_import_no_request_row_no_error(
        self, db_session, movie_title, tmp_path
    ):
        recycle_dir = tmp_path / "recycle"
        recycle_dir.mkdir()
        video_path = _write_video(tmp_path / "heat.mkv")

        result = import_file(
            db_session, movie_title, video_path,
            quality="Bluray-1080p",
            format_score=0,
            release_name="Heat.1995.1080p.BluRay.x264",
            recycle_dir=recycle_dir,
            now=datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC),
            prober=self._fake_prober,
        )

        assert result.path is not None
        # No request rows exist, so nothing to mark
        count = db_session.query(MediaRequest).count()
        assert count == 0


# ---------------------------------------------------------------------------
# Integration tests: import_episode_file
# ---------------------------------------------------------------------------


class TestIntegrationImportEpisodeFile:
    """import_episode_file marks requests available when series is complete."""

    def _setup_series_with_episodes(self, db_session, root_folder, tmp_path):
        t = Title(
            type=TitleType.SERIES,
            tmdb_id=1396,
            name="Breaking Bad",
            year=2008,
            status=TitleStatus.AVAILABLE,
            root_folder_id=root_folder.id,
            imdb_id="tt0903747",
        )
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)

        s1 = Season(title_id=t.id, season_number=1, monitored=True)
        db_session.add(s1)
        db_session.commit()
        db_session.refresh(s1)

        eps = []
        episode_defs = [
            (1, "Pilot"),
            (2, "Cat's in the Bag..."),
            (3, "...And the Bag's in the River"),
        ]
        for no, name in episode_defs:
            e = Episode(
                title_id=t.id, season_number=1, episode_number=no,
                name=name, air_date=date(2008, 1, 1),
                monitored=True, season=s1,
            )
            db_session.add(e)
            eps.append(e)
        db_session.commit()
        for e in eps:
            db_session.refresh(e)

        t.seasons = [s1]
        s1.episodes = eps
        db_session.commit()
        return t, eps

    def _fake_prober(self, path):
        return None

    def test_import_last_episode_flips_available(
        self, db_session, root_folder, tmp_path
    ):
        recycle_dir = tmp_path / "recycle"
        recycle_dir.mkdir()

        title, (e1, e2, e3) = self._setup_series_with_episodes(
            db_session, root_folder, tmp_path
        )
        row = _make_media_request(db_session, 1, title.id, seasons=[1])

        # Import first episode
        video1 = _write_video(tmp_path / "S01E01.mkv")
        import_episode_file(
            db_session, title, video1, [e1],
            quality="Bluray-1080p",
            format_score=0,
            release_name="Breaking.Bad.S01E01.1080p.BluRay.x264",
            recycle_dir=recycle_dir,
            now=datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC),
            prober=self._fake_prober,
        )

        db_session.refresh(row)
        assert row.status == RequestStatus.requested

        # Import second episode
        video2 = _write_video(tmp_path / "S01E02.mkv")
        import_episode_file(
            db_session, title, video2, [e2],
            quality="Bluray-1080p",
            format_score=0,
            release_name="Breaking.Bad.S01E02.1080p.BluRay.x264",
            recycle_dir=recycle_dir,
            now=datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC),
            prober=self._fake_prober,
        )

        db_session.refresh(row)
        assert row.status == RequestStatus.requested

        # Import third (last) episode - should flip to available
        video3 = _write_video(tmp_path / "S01E03.mkv")
        import_episode_file(
            db_session, title, video3, [e3],
            quality="Bluray-1080p",
            format_score=0,
            release_name="Breaking.Bad.S01E03.1080p.BluRay.x264",
            recycle_dir=recycle_dir,
            now=datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC),
            prober=self._fake_prober,
        )

        db_session.refresh(row)
        assert row.status == RequestStatus.available
        assert row.available_at is not None

    def test_import_partial_stays_requested(
        self, db_session, root_folder, tmp_path
    ):
        recycle_dir = tmp_path / "recycle"
        recycle_dir.mkdir()

        title, (e1, e2, e3) = self._setup_series_with_episodes(
            db_session, root_folder, tmp_path
        )
        row = _make_media_request(db_session, 1, title.id, seasons=[1])

        # Import only first episode
        video1 = _write_video(tmp_path / "S01E01.mkv")
        import_episode_file(
            db_session, title, video1, [e1],
            quality="Bluray-1080p",
            format_score=0,
            release_name="Breaking.Bad.S01E01.1080p.BluRay.x264",
            recycle_dir=recycle_dir,
            now=datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC),
            prober=self._fake_prober,
        )

        db_session.refresh(row)
        assert row.status == RequestStatus.requested
        assert row.available_at is None


# ---------------------------------------------------------------------------
# Integration tests: POST /api/v1/requests
# ---------------------------------------------------------------------------


class TestIntegrationPostRequest:
    """POST /api/v1/requests marks requests available when title is complete."""

    FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
    PASSWORD = "correct horse battery"
    REQUESTS_URL = "/api/v1/requests"

    ROUTES = {
        "/3/movie/603": "movie_603.json",
        "/3/tv/1396": "tv_1396.json",
        "/3/tv/1396/season/0": "tv_1396_season_0.json",
        "/3/tv/1396/season/1": "tv_1396_season_1.json",
    }

    def _fixture(self, name):
        return json.loads((self.FIXTURES / name).read_text())

    def _make_tmdb(self, client):
        from all_togetharr.catalog.routes import get_tmdb_client

        class FakeTmdb:
            def __init__(self):
                self.requests = []

            def __call__(self, request):
                self.requests.append(request)
                name = self.ROUTES.get(request.url.path)
                if name is None:
                    return httpx.Response(
                        404, json=self._fixture("error_404.json")
                    )
                return httpx.Response(200, json=self._fixture(name))

            def details(self, tmdb_id, title_type):
                self.requests.append(("details", tmdb_id, title_type))
                if tmdb_id == 603:
                    m = self._fixture("movie_603.json")
                    return TitleDetails(
                        tmdb_id=603, type=TitleType.MOVIE,
                        name=m.get("title", "Heat"),
                        year=m.get("year"),
                        overview=m.get("overview", ""),
                        poster_path=m.get("poster_path"),
                        imdb_id=m.get("imdb_id"),
                        tvdb_id=m.get("tvdb_id"),
                        runtime_minutes=m.get("runtime"),
                        seasons=[], release_dates=None,
                    )
                if tmdb_id == 1396:
                    t = self._fixture("tv_1396.json")
                    seasons = []
                    for s in t.get("seasons", []):
                        sn = s.get("season_number", 0)
                        ep_count = s.get("episode_count", 0)
                        episodes = [
                            EpisodeDetails(
                                season_number=sn,
                                episode_number=i + 1,
                                name=f"Episode {i + 1}",
                                air_date=date(2004, 9, 22),
                            )
                            for i in range(ep_count)
                        ]
                        seasons.append(SeasonDetails(
                            season_number=sn, episodes=episodes,
                        ))
                    seasons.append(SeasonDetails(
                        season_number=2,
                        episodes=[
                            EpisodeDetails(
                                season_number=2,
                                episode_number=i + 1,
                                name=f"Episode {i + 1}",
                                air_date=date(2009, 1, 1),
                            )
                            for i in range(13)
                        ],
                    ))
                    first_air = t.get("first_air_date", "")
                    year = first_air[:4] if first_air else None
                    return TitleDetails(
                        tmdb_id=1396, type=TitleType.SERIES,
                        name=t.get("name", "Lost"),
                        year=year,
                        overview=t.get("overview", ""),
                        poster_path=t.get("poster_path"),
                        imdb_id=t.get("imdb_id"),
                        tvdb_id=t.get("tvdb_id"),
                        runtime_minutes=t.get("runtime"),
                        seasons=seasons, release_dates=None,
                    )
                raise TmdbError(TmdbErrorKind.NOT_FOUND)

        fake = FakeTmdb()
        client.app.dependency_overrides[get_tmdb_client] = lambda: fake
        return fake

    def _login(self, client, role=Role.ADMIN, name="admin"):
        with client.app.state.session_factory() as db_session:
            existing = db_session.scalar(
                select(User.id).where(User.name_key == name.casefold())
            )
            if existing is None:
                create_user(db_session, name, role, password=self.PASSWORD)
            db_session.commit()
        resp = client.post(
            "/api/v1/auth/login",
            json={"name": name, "password": self.PASSWORD},
        )
        assert resp.status_code == 200

    def _make_profile(self, session, name="HD", quality_names=None):
        if quality_names is None:
            quality_names = ["Bluray-1080p", "WEBDL-1080p"]
        for qn in quality_names:
            if not session.query(QualityDefinition).filter_by(
                name=qn
            ).first():
                qd = QualityDefinition(
                    name=qn, rank=1,
                    min_mb_per_min=0.3, max_mb_per_min=6.0,
                )
                session.add(qd)
        if not session.query(QualityProfile).filter_by(
            name=name
        ).first():
            profile = QualityProfile(
                name=name,
                qualities=quality_names,
                cutoff="Bluray-1080p",
            )
            session.add(profile)
        session.flush()
        return session.query(QualityProfile).filter_by(
            name=name
        ).first()

    def _make_root(self, session, tmp_path, name="data"):
        root = tmp_path / name
        root.mkdir(parents=True, exist_ok=True)
        rf = RootFolder(path=str(root))
        session.add(rf)
        session.flush()
        return root, rf

    def _setup_defaults(self, client, tmp_path):
        with client.app.state.session_factory() as session:
            root, rf = self._make_root(session, tmp_path)
            profile = self._make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        self._login(client, Role.ADMIN)
        resp = client.put(
            self.REQUESTS_URL + "/settings",
            json={
                "movie_quality_profile_id": profile_id,
                "movie_root_folder_id": folder_id,
                "series_quality_profile_id": profile_id,
                "series_root_folder_id": folder_id,
                "series_monitor": "all",
            },
        )
        assert resp.status_code == 200, resp.text

    def _write_video(self, path: Path, content: bytes = b"fake video"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_post_series_already_complete_returns_available(
        self, client, tmp_path
    ):
        """A series whose requested season is fully on disk
        returns status=available."""
        self._setup_defaults(client, tmp_path)
        self._make_tmdb(client)
        self._login(client, Role.REQUESTER, name="Alice")

        # Create the series title directly in the DB with episodes
        # and files
        with client.app.state.session_factory() as db_session:
            root, rf = self._make_root(db_session, tmp_path, "shows")
            t = Title(
                type=TitleType.SERIES,
                tmdb_id=1396,
                name="Lost",
                year=2004,
                status=TitleStatus.AVAILABLE,
                root_folder_id=rf.id,
                imdb_id="tt0411008",
            )
            db_session.add(t)
            db_session.commit()
            db_session.refresh(t)

            s1 = Season(title_id=t.id, season_number=1, monitored=True)
            db_session.add(s1)
            db_session.commit()
            db_session.refresh(s1)

            # Add two episodes with air dates in the past
            e1 = Episode(
                title_id=t.id, season_number=1, episode_number=1,
                name="Pilot", air_date=date(2004, 9, 22),
                monitored=True, season=s1,
            )
            e2 = Episode(
                title_id=t.id, season_number=1, episode_number=2,
                name="Cat's in the Bag", air_date=date(2004, 9, 29),
                monitored=True, season=s1,
            )
            db_session.add(e1)
            db_session.add(e2)
            db_session.commit()
            db_session.refresh(e1)
            db_session.refresh(e2)

            t.seasons = [s1]
            s1.episodes = [e1, e2]

            # Create video files
            video1 = self._write_video(tmp_path / "Lost.S01E01.mkv")
            video2 = self._write_video(tmp_path / "Lost.S01E02.mkv")

            mf1 = MediaFile(
                title_id=t.id, path=str(video1), size=1000,
                quality="Bluray-1080p", custom_format_score=0,
            )
            mf2 = MediaFile(
                title_id=t.id, path=str(video2), size=1000,
                quality="Bluray-1080p", custom_format_score=0,
            )
            db_session.add(mf1)
            db_session.add(mf2)
            db_session.commit()
            db_session.refresh(mf1)
            db_session.refresh(mf2)

            e1.file_id = mf1.id
            e2.file_id = mf2.id
            db_session.commit()

        # Login as Alice
        resp = client.post(
            "/api/v1/auth/login",
            json={"name": "Alice", "password": self.PASSWORD},
        )
        assert resp.status_code == 200

        # POST a request for season 1 of the series
        resp = client.post(
            self.REQUESTS_URL,
            json={
                "tmdb_id": 1396,
                "type": "series",
                "seasons": [1],
            },
        )
        assert resp.status_code in (200, 201), resp.text
        data = resp.json()
        assert data["request"]["status"] == RequestStatus.available
        assert data["request"]["seasons"] == [1]
