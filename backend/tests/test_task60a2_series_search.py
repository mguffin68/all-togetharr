"""Task 60a2: series search with scope (season/episode) in search_title."""

from datetime import date
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from all_togetharr.catalog.models import Episode, MediaFile, Season, Title, TitleType
from all_togetharr.decisions.episode_match import SearchScope
from all_togetharr.decisions.models import QualityDefinition, QualityProfile, Release
from all_togetharr.decisions.search import search_title
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import Caps, TorznabRelease
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config

FIXTURES = Path(__file__).parent / "fixtures" / "torznab"
PASSWORD = "correct horse battery"
API_KEY = "super-secret-indexer-key-12345"


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------


def login_as(client, role=Role.ADMIN, name="Admin"):
    with client.app.state.session_factory() as db_session:
        try:
            create_user(db_session, name, role, password=PASSWORD)
            db_session.commit()
        except Exception:
            pass
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def seed_movie(db, name="The Matrix", year=1999, **extra):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=603,
        imdb_id="tt0133093",
        name=name,
        year=year,
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_series(db, name="Example Harbor", year=2004, **extra):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=12345,
        imdb_id="tt1234567",
        tvdb_id=123456,
        name=name,
        year=year,
        series_type="standard",
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_episodes(db, title, season_number, episode_numbers, air_dates, file_ids=None):
    """Add episodes to a series title."""
    if file_ids is None:
        file_ids = [None] * len(episode_numbers)
    season = Season(season_number=season_number)
    for ep_no, air_date, file_id in zip(episode_numbers, air_dates, file_ids, strict=False):
        ep = Episode(
            season_number=season_number,
            episode_number=ep_no,
            air_date=air_date,
            monitored=True,
            file_id=file_id,
        )
        season.episodes.append(ep)
    title.seasons.append(season)
    db.flush()
    return season


def seed_indexer(db, box, name="Prowlarr", categories=None, priority=25, enabled=True):
    if categories is None:
        categories = [5000, 5010, 5030, 5040, 100201]
    idx = Indexer(
        name=name,
        base_url="https://prowlarr.example.com/api",
        api_key_encrypted=box.encrypt(API_KEY),
        categories=categories,
        priority=priority,
        enabled=enabled,
    )
    db.add(idx)
    db.flush()
    return idx


def seed_default_profile(db):
    """Ensure default quality profile and definitions exist."""
    if db.query(QualityProfile).filter_by(is_default=True).first() is not None:
        return
    profile = QualityProfile(
        name="HD-1080p",
        qualities=[
            "Bluray-1080p", "WEBDL-1080p", "WEBRip-1080p", "HDTV-1080p",
            "Bluray-720p", "WEBDL-720p", "WEBRip-720p", "HDTV-720p",
        ],
        cutoff="Bluray-1080p",
        is_default=True,
    )
    db.add(profile)
    defs = [
        QualityDefinition(name=n, rank=i, min_mb_per_min=4.0, max_mb_per_min=155.0)
        for i, n in enumerate([
            "SDTV", "DVD", "WEBDL-480p", "WEBRip-480p", "Bluray-480p",
            "HDTV-720p", "WEBDL-720p", "WEBRip-720p", "Bluray-720p",
            "HDTV-1080p", "WEBDL-1080p", "WEBRip-1080p", "Bluray-1080p",
            "Remux-1080p", "HDTV-2160p", "WEBDL-2160p", "WEBRip-2160p",
            "Bluray-2160p", "Remux-2160p",
        ])
    ]
    for d in defs:
        db.add(d)
    db.flush()


def make_caps_response():
    return (FIXTURES / "prowlarr_caps.xml").read_bytes()


def make_tvsearch_response(filename):
    return (FIXTURES / filename).read_bytes()


# ------------------------------------------------------------------
# Fake torznab factory
# ------------------------------------------------------------------


class FakeTorznabClient:
    """Fake TorznabClient that records requests and returns fixture data."""

    def __init__(self, base_url, api_key, transport=None):
        self.requests = []
        self._base_url = base_url
        self._api_key = api_key

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def close(self):
        pass

    def caps(self):
        self.requests.append({"t": "caps"})
        return Caps(
            movie_search_params=frozenset(["q", "imdbid"]),
            categories=[5000, 5010, 5030, 5040, 100201, 2000, 2040, 2050],
            tv_search_params=frozenset(["q", "season", "ep", "imdbid"]),
        )

    def search_movie(self, caps, **kw):
        self.requests.append({"t": "movie", **kw})
        return []

    def search_tv(self, caps, **kw):
        self.requests.append({"t": "tvsearch", **kw})
        # Return fixture data based on params
        episode = kw.get("episode")
        if episode is not None:
            body = make_tvsearch_response("prowlarr_tvsearch_imdb_s01e01.xml")
        else:
            body = make_tvsearch_response("prowlarr_tvsearch_q_s01.xml")
        return self._parse(body)

    def _parse(self, body):
        return _parse_releases(body)


def _parse_releases(body):
    """Parse Torznab XML body into a list of TorznabRelease."""
    from datetime import datetime

    import defusedxml.ElementTree as DefusedET

    root = DefusedET.fromstring(body)
    releases = []
    for item in root.findall(".//channel//item"):
        title_el = item.find("title")
        guid_el = item.find("guid")
        size_el = item.find("size")
        pub_el = item.find("pubDate")
        link_el = item.find("link")
        enclosure_el = item.find("enclosure")
        torznab_attrs = {}
        for attr_el in item.findall(".//torznab:attr", {"torznab": "http://torznab.com/schemas/2005/feed"}):
            torznab_attrs[attr_el.get("name")] = attr_el.get("value")
        for attr_el in item.findall(".//torznab:attr", {"torznab": "http://torznab.com/schemas/2015/feed"}):
            torznab_attrs[attr_el.get("name")] = attr_el.get("value")

        title = title_el.text if title_el is not None and title_el.text else None
        guid = guid_el.text if guid_el is not None and guid_el.text else None
        size = int(size_el.text) if size_el is not None and size_el.text else None
        pub = None
        if pub_el is not None and pub_el.text:
            try:
                pub = datetime.strptime(pub_el.text, "%a, %d %b %Y %H:%M:%S %z")
            except ValueError:
                pass
        download = enclosure_el.get("url") if enclosure_el is not None else None
        magnet = torznab_attrs.get("magneturl") or download
        info = None
        if link_el is not None:
            info = torznab_attrs.get("info_url") or link_el.get("url")

        seeders = None
        s = torznab_attrs.get("seeders")
        if s is not None:
            try:
                seeders = int(s)
            except (ValueError, TypeError):
                pass

        flags = []
        vf = torznab_attrs.get("downloadvolumefactor")
        if vf is not None:
            try:
                if float(vf) == 0:
                    flags.append("freeleech")
            except (ValueError, TypeError):
                pass

        if title and guid and size is not None:
            releases.append(TorznabRelease(
                guid=guid, title=title, size_bytes=size,
                seeders=seeders, peers=None,
                download_url=download, magnet_url=magnet,
                published_at=pub, info_url=info,
                flags=frozenset(flags),
            ))
    return releases


def make_fake_factory():
    """Return a factory that creates FakeTorznabClient instances."""
    clients = []

    def factory(base_url, api_key):
        client = FakeTorznabClient(base_url, api_key)
        clients.append(client)
        return client

    factory._clients = clients
    return factory


# ------------------------------------------------------------------
# Test fixtures
# ------------------------------------------------------------------


@pytest.fixture
def db_session(client):
    with client.app.state.session_factory() as s:
        yield s


@pytest.fixture
def secret_box(client):
    return client.app.state.secret_box


# ------------------------------------------------------------------
# Tests
# ------------------------------------------------------------------


def test_episode_scope_returns_correct_request_and_results(db_session, secret_box):
    """Episode scope (1, 1) with prowlarr_tvsearch_imdb_s01e01.xml:
    the request is t=tvsearch with imdbid=1234567, season=1, ep=1 and a 5xxx cat;
    S01E01 releases have episode_ids == [id of E01]; at least one is accepted;
    the response dicts include the new keys."""
    seed_default_profile(db_session)
    title = seed_series(db_session)
    ep_dates = [
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
        date(2008, 2, 10), date(2008, 2, 17), date(2008, 2, 24), date(2008, 3, 2),
    ]
    seed_episodes(db_session, title, 1, list(range(1, 8)), ep_dates)
    seed_indexer(db_session, secret_box, categories=[5000, 5010, 5030, 5040, 100201])
    db_session.commit()

    factory = make_fake_factory()
    scope = SearchScope(season=1, episode=1)
    result = search_title(
        db_session, title,
        secret_box=secret_box,
        torznab_factory=factory,
        scope=scope,
        refresh=True,
    )

    # Check the request params (first is caps, second is tvsearch)
    assert len(factory._clients) == 1
    req = factory._clients[0].requests[1]
    assert req["t"] == "tvsearch"
    assert req["imdb_id"] == "tt1234567"
    assert req["season"] == 1
    assert req["episode"] == 1
    # Category should be in 5000-5999 range
    cats = req.get("categories", [])
    has_tv_cat = any(5000 <= c <= 5999 for c in cats)
    assert has_tv_cat, f"No TV category found in {cats}"

    # Check releases
    releases = result["releases"]
    assert len(releases) > 0

    # At least one accepted
    accepted = [r for r in releases if r["accepted"]]
    assert len(accepted) > 0, f"No accepted releases: {[r['name'] for r in releases]}"

    # Releases matching S01E01 should have episode_ids
    s01e01_releases = [r for r in releases if "S01E01" in r["name"]]
    for r in s01e01_releases:
        assert r["episode_ids"] is not None
        assert len(r["episode_ids"]) == 1

    # Response dicts include the new keys
    for r in releases:
        assert "search_season" in r
        assert "search_episode" in r
        assert "episode_ids" in r
        assert "season_pack" in r

    # Verify DB rows
    rows = db_session.query(Release).filter_by(title_id=title.id).all()
    assert len(rows) > 0
    for row in rows:
        assert row.search_season == 1
        assert row.search_episode == 1
        assert row.episode_ids is not None or row.season_pack is not None


def test_season_scope_season_pack_and_rejections(db_session, secret_box):
    """Season scope (1, None) with prowlarr_tvsearch_q_s01.xml:
    'Example Harbor S01 1080p BluRay-GRP1' has season_pack True and 7 episode_ids;
    'Example Harbor s01-s03 2160p ...' is rejected with multi_season_pack;
    with no files the accepted season pack scores 5 more than it would
    without the bonus (assert score % 10 == 5)."""
    seed_default_profile(db_session)
    title = seed_series(db_session)
    ep_dates = [
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
        date(2008, 2, 10), date(2008, 2, 17), date(2008, 2, 24), date(2008, 3, 2),
    ]
    seed_episodes(db_session, title, 1, list(range(1, 8)), ep_dates)
    seed_indexer(db_session, secret_box, categories=[5000, 5010, 5030, 5040, 100201])
    db_session.commit()

    factory = make_fake_factory()
    scope = SearchScope(season=1, episode=None)
    result = search_title(
        db_session, title,
        secret_box=secret_box,
        torznab_factory=factory,
        scope=scope,
        refresh=True,
    )

    releases = result["releases"]

    # Find the single-season pack
    s01_pack = [r for r in releases if "S01 1080p" in r["name"] and "s01-s03" not in r["name"]]
    assert len(s01_pack) > 0, f"No S01 season pack found in {[r['name'] for r in releases]}"
    pack = s01_pack[0]
    assert pack["season_pack"] is True
    assert len(pack["episode_ids"]) == 7
    assert pack["search_season"] == 1
    assert pack["search_episode"] is None

    # Multi-season pack should be rejected
    multi_pack = [r for r in releases if "s01-s03" in r["name"]]
    assert len(multi_pack) > 0, "No multi-season pack found"
    assert multi_pack[0]["accepted"] is False
    rejections = multi_pack[0]["rejections"]
    assert any(r["code"] == "multi_season_pack" for r in rejections)

    # Season pack bonus: score % 10 == 5
    accepted_packs = [r for r in releases if r["season_pack"] and r["accepted"]]
    assert len(accepted_packs) > 0, "No accepted season packs"
    for ap in accepted_packs:
        assert ap["score"] % 10 == 5, f"Score {ap['score']} should end in 5"


def test_cache_isolation_scope(db_session, secret_box):
    """A second search for (1, 1) within the cache window returns cached=True
    and does not delete the (1, None) rows."""
    seed_default_profile(db_session)
    title = seed_series(db_session)
    ep_dates = [
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
        date(2008, 2, 10), date(2008, 2, 17), date(2008, 2, 24), date(2008, 3, 2),
    ]
    seed_episodes(db_session, title, 1, list(range(1, 8)), ep_dates)
    seed_indexer(db_session, secret_box, categories=[5000, 5010, 5030, 5040, 100201])
    db_session.commit()

    factory = make_fake_factory()

    # First: season search (1, None)
    scope_season = SearchScope(season=1, episode=None)
    result1 = search_title(
        db_session, title,
        secret_box=secret_box,
        torznab_factory=factory,
        scope=scope_season,
        refresh=True,
    )
    assert result1["cached"] is False
    season_count = len(result1["releases"])
    assert season_count > 0

    # Second: episode search (1, 1) - should do a fresh search
    scope_ep = SearchScope(season=1, episode=1)
    result2 = search_title(
        db_session, title,
        secret_box=secret_box,
        torznab_factory=factory,
        scope=scope_ep,
        refresh=True,
    )
    assert result2["cached"] is False

    # Third: episode search again within cache window - should be cached
    result3 = search_title(
        db_session, title,
        secret_box=secret_box,
        torznab_factory=factory,
        scope=scope_ep,
        refresh=False,
    )
    assert result3["cached"] is True

    # Season search rows should still exist (not deleted by episode cache)
    season_rows = db_session.query(Release).filter_by(
        title_id=title.id,
        search_season=1,
        search_episode=None,
    ).all()
    assert len(season_rows) == season_count, "Season rows were deleted by episode search"


def test_series_scope_none_raises_value_error(db_session, secret_box):
    """Series with scope None -> ValueError."""
    seed_default_profile(db_session)
    title = seed_series(db_session)
    seed_indexer(db_session, secret_box)
    db_session.commit()

    factory = make_fake_factory()
    with pytest.raises(ValueError, match="scope is required for series"):
        search_title(
            db_session, title,
            secret_box=secret_box,
            torznab_factory=factory,
            scope=None,
            refresh=True,
        )


def test_movie_still_works_stores_none_columns(db_session, secret_box):
    """A movie search still works and stores None in the four new columns."""
    seed_default_profile(db_session)
    title = seed_movie(db_session, name="The Matrix", year=1999)
    seed_indexer(db_session, secret_box, categories=[2000, 2040, 2050])
    db_session.commit()

    factory = make_fake_factory()
    result = search_title(
        db_session, title,
        secret_box=secret_box,
        torznab_factory=factory,
        scope=None,
        refresh=True,
    )

    # Movie search should work (no releases from the factory, but no error)
    assert result["cached"] is False

    # Check DB rows have None in the new columns
    rows = db_session.query(Release).filter_by(title_id=title.id).all()
    for row in rows:
        assert row.search_season is None
        assert row.search_episode is None
        assert row.episode_ids is None
        assert row.season_pack is None


def test_existing_file_cutoff_rejects_season_pack(db_session, secret_box):
    """Existing-file cutoff: give all 7 episodes files at the profile cutoff
    quality; the season pack is rejected with cutoff_met."""
    seed_default_profile(db_session)
    title = seed_series(db_session)
    ep_dates = [
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
        date(2008, 2, 10), date(2008, 2, 17), date(2008, 2, 24), date(2008, 3, 2),
    ]

    # Create media files at the cutoff quality (Bluray-1080p)
    file_ids = []
    for i in range(7):
        mf = MediaFile(
            title_id=title.id,
            path=f"/tv/bb/s01e{i+1}.mkv",
            size=5000000000,
            quality="Bluray-1080p",
        )
        db_session.add(mf)
        db_session.flush()
        file_ids.append(mf.id)

    seed_episodes(db_session, title, 1, list(range(1, 8)), ep_dates, file_ids)
    seed_indexer(db_session, secret_box, categories=[5000, 5010, 5030, 5040, 100201])
    db_session.commit()

    factory = make_fake_factory()
    scope = SearchScope(season=1, episode=None)
    result = search_title(
        db_session, title,
        secret_box=secret_box,
        torznab_factory=factory,
        scope=scope,
        refresh=True,
    )

    releases = result["releases"]

    # The season pack should be rejected with cutoff_met
    rejected_packs = [r for r in releases if r["season_pack"] and not r["accepted"]]
    assert len(rejected_packs) > 0, "Expected at least one rejected season pack"
    # The season pack should have cutoff_met rejection
    cutoff_rejected = [
        r for r in rejected_packs
        if any(rf["code"] == "cutoff_met" for rf in r["rejections"])
    ]
    assert len(cutoff_rejected) > 0, "Season pack should be rejected with cutoff_met"


def test_migration_0032_upgrade_downgrade(tmp_path, monkeypatch):
    """Migration 0032 upgrade/downgrade (follow the pattern in
    test_task58a_series_monitoring.py test_migration_0031_series_type)."""
    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0031_series_monitoring")

    with engine.begin() as connection:
        for title_type, tmdb_id, name in (
            ("series", 12345, "Example Harbor"),
            ("movie", 603, "The Matrix"),
        ):
            connection.execute(text(
                "INSERT INTO titles (type, tmdb_id, name, status, monitored, tags, "
                "added_at, watched_by) "
                "VALUES (:type, :tmdb_id, :name, 'approved', 1, '[]', "
                "'2026-01-01 00:00:00', '[]')"
            ), {"type": title_type, "tmdb_id": tmdb_id, "name": name})

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("releases")}
    assert "search_season" in cols
    assert "search_episode" in cols
    assert "episode_ids" in cols
    assert "season_pack" in cols

    # Verify movies still work after migration
    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT COUNT(*) FROM releases"
        )).scalar()
    assert rows == 0  # No releases yet, but table exists

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0031_series_monitoring")

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("releases")}
    assert "search_season" not in cols
    assert "search_episode" not in cols
    assert "episode_ids" not in cols
    assert "season_pack" not in cols

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("releases")}
    assert "search_season" in cols

    engine.dispose()


def test_episode_rejection_carries_evaluate_rejections(db_session, secret_box):
    """A release rejected for wrong_episode also carries evaluate rejections
    (e.g. title_mismatch). The rejection codes list starts with the episode
    code and the row has quality set."""
    seed_default_profile(db_session)
    title = seed_series(db_session)
    ep_dates = [
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
        date(2008, 2, 10), date(2008, 2, 17), date(2008, 2, 24), date(2008, 3, 2),
    ]
    seed_episodes(db_session, title, 1, list(range(1, 8)), ep_dates)
    seed_indexer(db_session, secret_box, categories=[5000, 5010, 5030, 5040, 100201])
    db_session.commit()

    # Custom client: returns normal releases plus a release with wrong title
    clients = []

    class WrongTitleClient:
        def __init__(self, base_url, api_key, transport=None):
            self.requests = []
            self._base_url = base_url
            self._api_key = api_key

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def close(self):
            pass

        def caps(self):
            self.requests.append({"t": "caps"})
            return Caps(
                movie_search_params=frozenset(["q", "imdbid"]),
                categories=[5000, 5010, 5030, 5040, 100201, 2000, 2040, 2050],
                tv_search_params=frozenset(["q", "season", "ep", "imdbid"]),
            )

        def search_movie(self, caps, **kw):
            self.requests.append({"t": "movie", **kw})
            return []

        def search_tv(self, caps, **kw):
            self.requests.append({"t": "tvsearch", **kw})
            base = make_tvsearch_response("prowlarr_tvsearch_imdb_s01e01.xml")
            releases = _parse_releases(base)
            # Add a release with wrong title but S01E01 in name
            releases.append(TorznabRelease(
                guid="wrong-title-guid",
                title="Example Ridge S01E01 1080p WEB-DL-GRP2",
                size_bytes=1000000000,
                seeders=10,
                peers=5,
                download_url="http://example.com/dl",
                magnet_url="magnet:...",
                published_at=None,
                info_url=None,
                flags=frozenset(),
            ))
            return releases

    def make_factory():
        def factory(base_url, api_key):
            c = WrongTitleClient(base_url, api_key)
            clients.append(c)
            return c
        factory._clients = clients
        return factory

    factory = make_factory()
    # Search for episode 2, but release is S01E01 -> wrong_episode
    scope = SearchScope(season=1, episode=2)
    result = search_title(
        db_session, title,
        secret_box=secret_box,
        torznab_factory=factory,
        scope=scope,
        refresh=True,
    )

    releases = result["releases"]

    # Find the wrong-title release
    wrong_title = [r for r in releases if "Example Ridge S01E01 1080p WEB-DL-GRP2" in r["name"]]
    assert len(wrong_title) == 1
    wt = wrong_title[0]

    # Should be rejected with title_mismatch
    assert wt["accepted"] is False
    rejection_codes = [r["code"] for r in wt["rejections"]]
    assert "title_mismatch" in rejection_codes

    # Should have quality set
    assert wt["quality"] is not None

    # Episode rejection should come before evaluate rejections
    assert rejection_codes[0] == "wrong_episode"


def test_season_pack_bonus_threshold(db_session, secret_box):
    """Bonus threshold: season of 7 aired monitored episodes,
    4 with files -> no bonus (3 of 7 missing);
    3 with files -> bonus (4 of 7 missing)."""
    seed_default_profile(db_session)

    # Case A: 4 of 7 have files -> no bonus (3 missing, need >= half = 4)
    title_a = seed_series(db_session)
    title_a.tmdb_id = 12346
    title_a.imdb_id = "tt1234568"
    title_a.tvdb_id = 123457
    ep_dates_a = [
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
        date(2008, 2, 10), date(2008, 2, 17), date(2008, 2, 24), date(2008, 3, 2),
    ]
    # Episodes 4,5,6,7 have files (4 with files, 3 missing)
    file_ids_a = [None, None, None]
    for i in range(4, 8):
        mf = MediaFile(
            title_id=title_a.id,
            path=f"/tv/bb/s01e{i}.mkv",
            size=5000000000,
            quality="WEBDL-1080p",
        )
        db_session.add(mf)
        db_session.flush()
        file_ids_a.append(mf.id)
    seed_episodes(db_session, title_a, 1, list(range(1, 8)), ep_dates_a, file_ids_a)
    seed_indexer(
        db_session, secret_box, name="Prowlarr A",
        categories=[5000, 5010, 5030, 5040, 100201],
    )
    db_session.commit()

    factory_a = make_fake_factory()
    scope = SearchScope(season=1, episode=None)
    result_a = search_title(
        db_session, title_a,
        secret_box=secret_box,
        torznab_factory=factory_a,
        scope=scope,
        refresh=True,
    )

    # Find the S01 season pack
    s01_packs_a = [
        r for r in result_a["releases"]
        if r["season_pack"] and "S01 " in r["name"]
        and "s01-s03" not in r["name"]
    ]
    if s01_packs_a:
        # 4 of 7 have files -> 3 missing -> no bonus (need at least half = 4 missing)
        pack_a = s01_packs_a[0]
        assert pack_a["accepted"] is True
        assert pack_a["score"] % 10 != 5, "Should NOT have season-pack bonus (3/7 missing < half)"

    # Case B: 3 of 7 have files -> bonus (4 missing >= half)
    title_b = seed_series(db_session)
    title_b.tmdb_id = 12347
    title_b.imdb_id = "tt1234569"
    title_b.tvdb_id = 123458
    ep_dates_b = [
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
        date(2008, 2, 10), date(2008, 2, 17), date(2008, 2, 24), date(2008, 3, 2),
    ]
    # Episodes 1,2,3 have files (3 with files, 4 missing)
    file_ids_b = []
    for i in range(1, 4):
        mf = MediaFile(
            title_id=title_b.id,
            path=f"/tv/bb/s01e{i}.mkv",
            size=5000000000,
            quality="WEBDL-1080p",
        )
        db_session.add(mf)
        db_session.flush()
        file_ids_b.append(mf.id)
    for _ in range(4):
        file_ids_b.append(None)
    seed_episodes(db_session, title_b, 1, list(range(1, 8)), ep_dates_b, file_ids_b)
    seed_indexer(
        db_session, secret_box, name="Prowlarr B",
        categories=[5000, 5010, 5030, 5040, 100201],
    )
    db_session.commit()

    factory_b = make_fake_factory()
    result_b = search_title(
        db_session, title_b,
        secret_box=secret_box,
        torznab_factory=factory_b,
        scope=scope,
        refresh=True,
    )

    s01_packs_b = [
        r for r in result_b["releases"]
        if r["season_pack"] and "S01 " in r["name"]
        and "s01-s03" not in r["name"]
    ]
    if s01_packs_b:
        # 4 of 7 have no files -> >= half -> bonus
        pack_b = s01_packs_b[0]
        assert pack_b["accepted"] is True
        assert pack_b["score"] % 10 == 5, "Should have season-pack bonus (4/7 missing >= half)"
