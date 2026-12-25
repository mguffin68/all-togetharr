"""Task 64b: RSS sync matches episode releases (series matching)."""

from datetime import UTC, datetime

import pytest

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    RootFolder,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.decisions.rss import rss_sync
from all_togetharr.downloads.blocklist import BlocklistEntry
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
)
from all_togetharr.downloads.models import (
    DownloadClient as DownloadClientModel,
)
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import (
    Caps,
    TorznabRelease,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

API_KEY = "rss-series-key-12345"
PASSWORD = "correct horse battery"


# ---------------------------------------------------------------------------
# Fakes for torznab, the download client and the fetcher
# ---------------------------------------------------------------------------


def make_release(
    name, guid, seeders, magnet=None, download_url=None,
    size=1_073_741_824, published_at=None, imdb_id=None, tmdb_id=None,
):
    return TorznabRelease(
        guid=guid,
        title=name,
        size_bytes=size,
        seeders=seeders,
        peers=1,
        download_url=download_url,
        magnet_url=magnet,
        published_at=published_at,
        info_url=None,
        flags=frozenset(),
        imdb_id=imdb_id,
        tmdb_id=tmdb_id,
    )


class FakeTorznab:
    """Context-manager torznab client that replays a fixed release list."""

    def __init__(self, releases):
        self.releases = releases
        self.last_params = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def caps(self):
        return Caps(
            movie_search_params=frozenset(["q", "imdbid", "tmdbid"]),
            categories=[2000, 5000],
        )

    def search_movie(self, caps, **kwargs):
        return self.releases

    def rss(self, categories=None):
        self.last_params = {"categories": categories}
        return self.releases


def factory_for(releases):
    def factory(base_url, api_key):
        return FakeTorznab(releases)
    return factory


class MockClient:
    def __init__(self, add_requests, fail=False, error_kind=None):
        self.add_requests = add_requests
        self.fail = fail
        self.error_kind = error_kind

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def ensure_category(self, name):
        pass

    def add(self, request):
        if self.fail:
            raise DownloadClientError(self.error_kind or DownloadClientErrorKind.UNREACHABLE)
        self.add_requests.append(request)


def client_factory_for(add_requests, fail=False, error_kind=None):
    class MockClient:
        def __init__(self, *a, **kw):
            self.add_requests = add_requests
            self.fail = fail
            self.error_kind = error_kind
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def ensure_category(self, name):
            pass
        def add(self, request):
            if self.fail:
                raise DownloadClientError(self.error_kind or DownloadClientErrorKind.UNREACHABLE)
            self.add_requests.append(request)
    return lambda u, k, p: MockClient()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session
        db_session.rollback()


def login_as(client, role=Role.MANAGER, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


def seed_movie(db, name="RSS Movie", year=2024, status=TitleStatus.APPROVED,
               monitored=True, tmdb_id=5000, imdb_id=None, **extra):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        year=year,
        status=status,
        monitored=monitored,
        imdb_id=imdb_id,
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_series(
    db,
    name="Test Series",
    tmdb_id=6000,
    monitored=True,
    status=TitleStatus.APPROVED,
    series_type="standard",
    year=None,
    **extra,
):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        name=name,
        year=year,
        monitored=monitored,
        status=status,
        series_type=series_type,
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_season(db, title, season_number, episodes):
    """Add a season with episodes to a series title.

    *episodes* is a list of dicts with keys ``episode_number``,
    ``air_date`` (a ``date``), and optionally ``monitored``.
    """
    season = Season(season_number=season_number)
    for i, ep_data in enumerate(episodes, 1):
        ep = Episode(
            season_number=season_number,
            episode_number=ep_data.get("episode_number", i),
            air_date=ep_data["air_date"],
            monitored=ep_data.get("monitored", True),
        )
        season.episodes.append(ep)
    title.seasons.append(season)
    db.flush()


def seed_profile(db, title=None, name="RSS HD"):
    from sqlalchemy import select as sa_select
    existing = db.scalars(
        sa_select(QualityProfile).where(QualityProfile.name == name)
    ).first()
    if existing is not None:
        if title is not None:
            title.quality_profile_id = existing.id
        return existing
    profile = QualityProfile(
        name=name,
        qualities=["WEBDL-2160p", "WEBDL-1080p"],
        cutoff="WEBDL-1080p",
        is_default=True,
    )
    db.add(profile)
    db.flush()
    if title is not None:
        title.quality_profile_id = profile.id
    return profile


def seed_indexer(db, box, name="RssIdx", enabled=True, categories=None):
    idx = Indexer(
        name=name,
        base_url="https://rss.example.com/api",
        api_key_encrypted=box.encrypt(API_KEY),
        categories=categories or [5000],
        priority=25,
        enabled=enabled,
    )
    db.add(idx)
    db.flush()
    return idx


def seed_client_config(db, box):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=box.encrypt("qbpass"),
        category="shows",
        enabled=True,
    )
    db.add(c)
    db.flush()


def seed_media_file_for_episodes(db, title, episode_ids):
    """Create a MediaFile and link it to the given episode IDs via Episode.file_id."""
    folder = RootFolder(path="/media/shows")
    db.add(folder)
    db.flush()
    mf = MediaFile(
        title_id=title.id,
        path="/media/shows/season/ep.mkv",
        size=500_000_000,
        quality="WEBDL-1080p",
    )
    db.add(mf)
    db.flush()
    for eid in episode_ids:
        ep = db.get(Episode, eid)
        if ep is not None:
            ep.file_id = mf.id
    db.flush()
    return mf


def seed_blocklist_entry(db, title_id, indexer_id, guid, name="", reason=""):
    entry = BlocklistEntry(
        title_id=title_id,
        indexer_id=indexer_id,
        release_guid=guid,
        release_name=name,
        reason=reason or "manual",
    )
    db.add(entry)
    db.flush()
    return entry


# ---------------------------------------------------------------------------
# Test 1: S01E02 matched and grabbed; E01 has a file so not wanted
# ---------------------------------------------------------------------------


def test_rss_series_episode_matched_and_grabbed(client, session):
    """Breaking Bad S01E02 is wanted and gets grabbed.
    E01 already has a file so it's not wanted -> no row for it."""
    title = seed_series(session, name="Breaking Bad", tmdb_id=7000, year=2008)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2008, 1, 20).date()},
            {"episode_number": 2, "air_date": datetime(2008, 1, 27).date()},
            {"episode_number": 3, "air_date": datetime(2008, 2, 3).date()},
        ],
    )
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)

    # E01 has a file -> not wanted
    seed_media_file_for_episodes(session, title, [1])

    session.commit()

    releases = [
        make_release(
            "Breaking.Bad.S01E02.1080p.WEB-DL.x264-GRP", "g-e02",
            seeders=50, magnet="magnet:?xt=urn:btih:e02",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    # One row matched (E02)
    assert result["matched"] == 1
    assert result["grabbed"] == 1
    assert len(add_requests) == 1

    # Verify the row has correct scope and episode_ids
    row = session.query(Release).filter(
        Release.title_id == title.id,
        Release.name == "Breaking.Bad.S01E02.1080p.WEB-DL.x264-GRP",
    ).first()
    assert row is not None
    assert row.search_season == 1
    assert row.search_episode == 2
    assert row.episode_ids == [2]
    assert row.accepted is True


# ---------------------------------------------------------------------------
# Test 2: S01E1 (already has a file) -> no row stored
# ---------------------------------------------------------------------------


def test_rss_series_episode_with_file_not_matched(client, session):
    """Breaking Bad S01E01 already has a file -> not wanted -> no row."""
    title = seed_series(session, name="Breaking Bad", tmdb_id=7001, year=2008)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2008, 1, 20).date()},
            {"episode_number": 2, "air_date": datetime(2008, 1, 27).date()},
        ],
    )
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)

    # E01 has a file -> not wanted
    seed_media_file_for_episodes(session, title, [1])
    session.commit()

    releases = [
        make_release(
            "Breaking.Bad.S01E01.1080p.WEB-DL.x264-GRP", "g-e01",
            seeders=50, magnet="magnet:?xt=urn:btih:e01",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["matched"] == 0
    assert result["grabbed"] == 0
    assert len(add_requests) == 0


# ---------------------------------------------------------------------------
# Test 3: Season pack while all episodes are wanted
# ---------------------------------------------------------------------------


def test_rss_series_season_pack_all_wanted(client, session):
    """Breaking Bad S01 season pack while E01-E03 are all wanted ->
    row with season_pack=True, search_episode=None; grabbed all three."""
    title = seed_series(session, name="Breaking Bad", tmdb_id=7002, year=2008)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2008, 1, 20).date()},
            {"episode_number": 2, "air_date": datetime(2008, 1, 27).date()},
            {"episode_number": 3, "air_date": datetime(2008, 2, 3).date()},
        ],
    )
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    releases = [
        make_release(
            "Breaking.Bad.S01.1080p.WEB-DL.x264-GRP", "g-s1pack",
            seeders=50, magnet="magnet:?xt=urn:btih:s1pack",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    # One row matched (season pack)
    assert result["matched"] == 1
    # All three episodes grabbed
    assert result["grabbed"] == 1
    assert len(add_requests) == 1

    row = session.query(Release).filter(
        Release.title_id == title.id,
        Release.name == "Breaking.Bad.S01.1080p.WEB-DL.x264-GRP",
    ).first()
    assert row is not None
    assert row.search_season == 1
    assert row.search_episode is None
    assert row.season_pack is True
    assert set(row.episode_ids) == {1, 2, 3}


# ---------------------------------------------------------------------------
# Test 4: Ambiguous series name (The Office US and UK)
# ---------------------------------------------------------------------------


def test_rss_series_ambiguous_name_skipped(client, session):
    """Two series named 'The Office' (2001 and 2005), item without year -> no row."""
    us_office = seed_series(session, name="The Office", tmdb_id=7010, year=2005)
    uk_office = seed_series(session, name="The Office", tmdb_id=7011, year=2001)
    seed_season(
        session, us_office, 1,
        [{"episode_number": 1, "air_date": datetime(2005, 3, 24).date()}],
    )
    seed_season(
        session, uk_office, 1,
        [{"episode_number": 1, "air_date": datetime(2001, 7, 9).date()}],
    )
    seed_profile(session, us_office)
    seed_profile(session, uk_office)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    releases = [
        make_release(
            "The.Office.S01E01.1080p.WEB-DL.x264-GRP", "g-office",
            seeders=30, magnet="magnet:?xt=urn:btih:office",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["matched"] == 0
    assert result["grabbed"] == 0


def test_rss_series_ambiguous_name_with_year_matches_correct(client, session):
    """Item 'The.Office.2005.S01E01.1080p...' matches only the 2005 Office."""
    us_office = seed_series(session, name="The Office", tmdb_id=7020, year=2005)
    uk_office = seed_series(session, name="The Office", tmdb_id=7021, year=2001)
    seed_season(
        session, us_office, 1,
        [{"episode_number": 1, "air_date": datetime(2005, 3, 24).date()}],
    )
    seed_season(
        session, uk_office, 1,
        [{"episode_number": 1, "air_date": datetime(2001, 7, 9).date()}],
    )
    seed_profile(session, us_office)
    seed_profile(session, uk_office)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    releases = [
        make_release(
            "The.Office.2005.S01E01.1080p.WEB-DL.x264-GRP", "g-office-2005",
            seeders=30, magnet="magnet:?xt=urn:btih:office2005",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["matched"] == 1
    assert result["grabbed"] == 1

    row = session.query(Release).filter(
        Release.title_id == us_office.id,
    ).first()
    assert row is not None


# ---------------------------------------------------------------------------
# Test 5: Daily series
# ---------------------------------------------------------------------------


def test_rss_series_daily(client, session):
    """Daily show: item 'Show.2024.03.05.1080p...' matches the episode
    that aired 2024-03-05."""
    title = seed_series(session, name="Daily Show", tmdb_id=7030,
                        series_type="daily")
    seed_season(
        session, title, 1,
        [
            {"episode_number": 100, "air_date": datetime(2024, 3, 4).date()},
            {"episode_number": 101, "air_date": datetime(2024, 3, 5).date()},
            {"episode_number": 102, "air_date": datetime(2024, 3, 6).date()},
        ],
    )
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    releases = [
        make_release(
            "Daily.Show.2024.03.05.1080p.WEB-DL.x264-GRP", "g-daily",
            seeders=30, magnet="magnet:?xt=urn:btih:daily",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["matched"] == 1
    assert result["grabbed"] == 1

    row = session.query(Release).filter(
        Release.title_id == title.id,
    ).first()
    assert row is not None
    assert row.search_season == 1
    assert row.search_episode == 101


# ---------------------------------------------------------------------------
# Test 6: Movie RSS item still matches while series is also wanted
# ---------------------------------------------------------------------------


def test_rss_movie_still_matches_with_series_wanted(client, session):
    """A movie RSS item still matches its movie as before while a series
    is also wanted. Movie behaviour unchanged."""
    movie = seed_movie(session, name="RSS Movie", year=2024, tmdb_id=5000,
                       status=TitleStatus.APPROVED)
    seed_profile(session, movie)

    series = seed_series(session, name="Breaking Bad", tmdb_id=7040, year=2008)
    seed_season(
        session, series, 1,
        [{"episode_number": 1, "air_date": datetime(2008, 1, 20).date()}],
    )
    seed_profile(session, series)

    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    releases = [
        make_release(
            "RSS.Movie.2024.1080p.WEB-DL.x264", "g-movie",
            seeders=50, magnet="magnet:?xt=urn:btih:movie",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["matched"] == 1
    assert result["grabbed"] == 1

    row = session.query(Release).filter(
        Release.title_id == movie.id,
    ).first()
    assert row is not None
    assert row.search_season is None
    assert row.search_episode is None


# ---------------------------------------------------------------------------
# Test 7: Rejected row (quality not in profile) — row stored, not grabbed
# ---------------------------------------------------------------------------


def test_rss_series_rejected_row_grab_not_attempted(client, session):
    """Quality not in profile -> row stored with accepted=False, grabbed==0."""
    title = seed_series(session, name="Breaking Bad", tmdb_id=7050, year=2008)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2008, 1, 20).date()},
            {"episode_number": 2, "air_date": datetime(2008, 1, 27).date()},
        ],
    )
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    # Release with CAM quality which is NOT in the profile
    releases = [
        make_release(
            "Breaking.Bad.S01E02.CAM.x264-GRP", "g-rejected",
            seeders=50, magnet="magnet:?xt=urn:btih:rejected",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    # Row is stored (matched counts all rows, accepted or not)
    assert result["matched"] == 1
    assert result["grabbed"] == 0
    assert len(add_requests) == 0

    # Release row exists but is rejected
    rows = session.query(Release).filter(
        Release.title_id == title.id,
    ).all()
    assert len(rows) == 1
    assert rows[0].accepted is False


# ---------------------------------------------------------------------------
# Test 8: Blocklisted release — row stored rejected, not grabbed
# ---------------------------------------------------------------------------


def test_rss_series_blocklisted_release(client, session):
    """Blocklisted S01E02 gives a row with accepted=False, grabbed==0."""
    title = seed_series(session, name="Breaking Bad", tmdb_id=7060, year=2008)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2008, 1, 20).date()},
            {"episode_number": 2, "air_date": datetime(2008, 1, 27).date()},
        ],
    )
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx = seed_indexer(session, box)
    seed_client_config(session, box)

    # Blocklist the release guid for this indexer
    seed_blocklist_entry(
        session, title.id, idx.id, "g-blocked",
        "Breaking.Bad.S01E02.1080p.WEB-DL.x264-GRP",
    )

    session.commit()

    releases = [
        make_release(
            "Breaking.Bad.S01E02.1080p.WEB-DL.x264-GRP", "g-blocked",
            seeders=50, magnet="magnet:?xt=urn:btih:blocked",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    # Row is stored but rejected (blocklisted)
    assert result["matched"] == 1
    assert result["grabbed"] == 0
    assert len(add_requests) == 0

    rows = session.query(Release).filter(
        Release.title_id == title.id,
    ).all()
    assert len(rows) == 1
    assert rows[0].accepted is False


# ---------------------------------------------------------------------------
# Test: release with an unmatched imdb_id still matches the series
# ---------------------------------------------------------------------------


def test_rss_series_matched_with_unmatched_imdb_id(client, session):
    """A TV release carrying an imdb_id that no wanted movie has is still
    parsed and matched to the series."""
    title = seed_series(session, name="Breaking Bad", tmdb_id=7100, year=2008)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2008, 1, 20).date()},
            {"episode_number": 2, "air_date": datetime(2008, 1, 27).date()},
        ],
    )
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    seed_media_file_for_episodes(session, title, [1])
    session.commit()

    releases = [
        make_release(
            "Breaking.Bad.S01E02.1080p.WEB-DL.x264-GRP", "g-imdb-e02",
            seeders=50, magnet="magnet:?xt=urn:btih:imdbe02",
            imdb_id="tt0903747",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["matched"] == 1
    assert result["grabbed"] == 1
    assert len(add_requests) == 1

    row = session.query(Release).filter(Release.title_id == title.id).one()
    assert row.search_season == 1
    assert row.search_episode == 2
    assert row.episode_ids == [2]


# ---------------------------------------------------------------------------
# Test: each release is parsed afresh (no stale parse from a previous item)
# ---------------------------------------------------------------------------


def test_rss_series_no_stale_parse_between_items(client, session):
    """An id-less item for another show followed by an imdb-tagged
    Breaking Bad item yields exactly one series row, for Breaking Bad E02."""
    title = seed_series(session, name="Breaking Bad", tmdb_id=7101, year=2008)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2008, 1, 20).date()},
            {"episode_number": 2, "air_date": datetime(2008, 1, 27).date()},
            {"episode_number": 3, "air_date": datetime(2008, 2, 3).date()},
        ],
    )
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    seed_media_file_for_episodes(session, title, [1])
    session.commit()

    releases = [
        make_release(
            "Other.Show.S01E03.720p.WEB-DL.x264-GRP", "g-other-e03",
            seeders=50, magnet="magnet:?xt=urn:btih:othere03",
        ),
        make_release(
            "Breaking.Bad.S01E02.1080p.WEB-DL.x264-GRP", "g-bb-e02",
            seeders=50, magnet="magnet:?xt=urn:btih:bbe02",
            imdb_id="tt0903747",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["items"] == 2
    assert result["matched"] == 1
    assert result["grabbed"] == 1

    rows = session.query(Release).all()
    assert len(rows) == 1
    assert rows[0].title_id == title.id
    assert rows[0].name == "Breaking.Bad.S01E02.1080p.WEB-DL.x264-GRP"
    assert rows[0].search_season == 1
    assert rows[0].search_episode == 2
    assert rows[0].episode_ids == [2]
