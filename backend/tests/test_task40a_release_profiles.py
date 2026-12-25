"""Task 40a: release profiles (must-contain / must-not-contain terms)."""

import dataclasses
from contextlib import contextmanager

import pytest
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy import inspect as sa_inspect

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.decisions.engine import ReleaseCandidate, evaluate
from all_togetharr.decisions.models import ReleaseProfile
from all_togetharr.decisions.terms import term_matches
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import Caps, TorznabRelease
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config, run_migrations

PASSWORD = "correct horse battery"
API_KEY = "release-profile-indexer-key-12345"
PROFILES_URL = "/api/v1/release-profiles"
HD = ["Bluray-1080p", "WEBDL-1080p"]

# ---------------------------------------------------------------------------
# Engine fixtures: dataclasses that mirror the real ORM models
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, slots=True)
class QualityDefinition:
    name: str
    min_mb_per_min: float
    max_mb_per_min: float | None


@dataclasses.dataclass(frozen=True, slots=True)
class Profile:
    qualities: list[str]
    cutoff: str


@dataclasses.dataclass(frozen=True, slots=True)
class Movie:
    name: str
    year: int | None = None


DEFINITIONS: dict[str, QualityDefinition] = {
    "Remux-2160p": QualityDefinition("Remux-2160p", 4.0, None),
    "Bluray-1080p": QualityDefinition("Bluray-1080p", 0.8, 12.0),
    "WEBDL-1080p": QualityDefinition("WEBDL-1080p", 0.3, 6.0),
}

PROFILE = Profile(
    qualities=["Remux-2160p", "Bluray-1080p", "WEBDL-1080p"],
    cutoff="Bluray-1080p",
)

MOVIE = Movie(name="Dune", year=2021)

HDR = dataclasses.make_dataclass(
    "Format",
    [("name", str), ("specifications", list)],
    frozen=True,
)(
    name="hdr",
    specifications=[],
)


def bluray(
    name="Dune.2021.1080p.BluRay.x264-GRP",
    seeders=50,
    flags=(),
):
    return ReleaseCandidate(
        name=name, size_bytes=8 * 1024**3, seeders=seeders, flags=flags
    )


# ---------------------------------------------------------------------------
# Duck-typed release-profile objects
# ---------------------------------------------------------------------------


def _profile(name, must_contain=None, must_not_contain=None, enabled=True):
    @dataclasses.dataclass(frozen=True, slots=True)
    class Profile:
        name: str
        must_contain: list
        must_not_contain: list
        enabled: bool

    return Profile(
        name=name,
        must_contain=must_contain or [],
        must_not_contain=must_not_contain or [],
        enabled=enabled,
    )


# ---------------------------------------------------------------------------
# Pure term_matches tests
# ---------------------------------------------------------------------------


def test_term_matches_substring_case_insensitive():
    assert term_matches("x265", "Movie.2020.X265-GRP")
    assert term_matches("HDR", "Movie.2020.HDR-GRP")


def test_term_matches_regex():
    assert term_matches("/\\b(HDR|DV)\\b/", "Movie.2020.DV.HDR-GRP")


def test_term_matches_bad_regex_returns_false():
    assert not term_matches("/(/", "anything")


def test_term_matches_empty_term_returns_false():
    assert not term_matches("", "anything")
    assert not term_matches("   ", "anything")


def test_term_matches_single_char_not_regex():
    assert term_matches("a", "abc")
    assert not term_matches("z", "abc")


# ---------------------------------------------------------------------------
# Pure check_release_profiles tests
# ---------------------------------------------------------------------------


def _check_release_profiles(profiles, release_name):
    from all_togetharr.decisions.terms import _check_release_profiles as _fn
    return _fn(profiles, release_name)


def test_missing_required_term_rejects():
    p = _profile("Strict", must_contain=["HDR", "DV"])
    rejections = _check_release_profiles([p], "Movie.2020.X264-GRP")

    assert len(rejections) == 1
    assert rejections[0].code == "missing_required_term"
    assert "Strict" in rejections[0].message


def test_one_required_term_matches_passes():
    p = _profile("Strict", must_contain=["HDR", "DV"])
    rejections = _check_release_profiles([p], "Movie.2020.HDR-GRP")

    assert all(r.code != "missing_required_term" for r in rejections)


def test_forbidden_term_rejects():
    p = _profile("Clean", must_not_contain=["RARBG"])
    rejections = _check_release_profiles([p], "Movie.2020.RARBG-GRP")

    assert len(rejections) == 1
    assert rejections[0].code == "contains_forbidden_term"
    assert "RARBG" in rejections[0].message


def test_two_forbidden_hits_two_rejections():
    p = _profile("Clean", must_not_contain=["RARBG", "YTS"])
    rejections = _check_release_profiles([p], "Movie.2020.RARBG.YTS-GRP")

    assert len(rejections) == 2
    codes = {r.code for r in rejections}
    assert codes == {"contains_forbidden_term"}


def test_disabled_profile_ignored():
    p = _profile("Disabled", must_contain=["HDR"], enabled=False)
    rejections = _check_release_profiles([p], "Movie.2020.X264-GRP")

    assert len(rejections) == 0


def test_profile_with_empty_must_contain_checks_forbidden():
    p = _profile("ForbiddenOnly", must_not_contain=["HDR"])
    rejections = _check_release_profiles([p], "Movie.2020.HDR-GRP")

    assert len(rejections) == 1
    assert rejections[0].code == "contains_forbidden_term"


# ---------------------------------------------------------------------------
# Engine: release_profiles integration
# ---------------------------------------------------------------------------


def test_release_profiles_rejects_accepted_release():
    p = _profile("Strict", must_contain=["HDR"])
    result = evaluate(bluray(), MOVIE, PROFILE, DEFINITIONS, release_profiles=[p])

    assert not result.accepted
    assert any(r.code == "missing_required_term" for r in result.rejections)


def test_release_profiles_none_unchanged():
    """Without release_profiles the behaviour is unchanged."""
    result = evaluate(bluray(), MOVIE, PROFILE, DEFINITIONS, release_profiles=None)

    assert result.accepted


def test_release_profiles_empty_list_unchanged():
    """Empty list also means no change."""
    result = evaluate(bluray(), MOVIE, PROFILE, DEFINITIONS, release_profiles=[])

    assert result.accepted


# ---------------------------------------------------------------------------
# API: CRUD happy path
# ---------------------------------------------------------------------------


def login_as(client, role, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN)
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def test_release_profile_crud_round_trip(admin, session):
    created = admin.post(PROFILES_URL, json={
        "name": "HDR",
        "must_contain": ["HDR"],
        "must_not_contain": ["RARBG"],
        "enabled": True,
    })

    assert created.status_code == 201
    body = created.json()
    pid = body["id"]
    assert body["name"] == "HDR"
    assert body["must_contain"] == ["HDR"]
    assert body["must_not_contain"] == ["RARBG"]
    assert body["enabled"] is True
    assert body["created_at"] and body["updated_at"]

    listed = admin.get(PROFILES_URL).json()["items"]
    assert any(item["id"] == pid for item in listed)

    updated = admin.put(
        f"{PROFILES_URL}/{pid}",
        json={
            "name": "HDR2",
            "must_contain": ["HDR", "DV"],
            "must_not_contain": [],
            "enabled": False,
        },
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "HDR2"
    assert updated.json()["must_contain"] == ["HDR", "DV"]
    assert updated.json()["enabled"] is False

    assert admin.delete(f"{PROFILES_URL}/{pid}").status_code == 204
    assert admin.get(PROFILES_URL).json()["items"] == []
    assert session.get(ReleaseProfile, pid) is None


def test_release_profiles_list_ordered_by_name(admin):
    admin.post(PROFILES_URL, json={"name": "Zulu"})
    admin.post(PROFILES_URL, json={"name": "Alpha"})

    names = [item["name"] for item in admin.get(PROFILES_URL).json()["items"]]
    assert names == ["Alpha", "Zulu"]


def test_duplicate_name_is_409(admin):
    admin.post(PROFILES_URL, json={"name": "Dup"})
    assert admin.post(PROFILES_URL, json={"name": "Dup"}).status_code == 409


def test_bad_regex_term_is_422(admin):
    response = admin.post(PROFILES_URL, json={
        "name": "BadRegex",
        "must_contain": ["/(unclosed/"],
    })
    assert response.status_code == 422


def test_unknown_profile_is_404(admin):
    assert admin.put(f"{PROFILES_URL}/999", json={"name": "Nope"}).status_code == 404
    assert admin.delete(f"{PROFILES_URL}/999").status_code == 404


def test_non_admin_post_returns_403(client):
    login_as(client, Role.MANAGER)
    assert client.post(PROFILES_URL, json={"name": "Nope"}).status_code == 403


def test_terms_are_stripped_and_empty_dropped(admin):
    created = admin.post(PROFILES_URL, json={
        "name": "Strip",
        "must_contain": ["  HDR  ", "", "  "],
        "must_not_contain": [],
    })
    assert created.status_code == 201
    assert created.json()["must_contain"] == ["HDR"]


# ---------------------------------------------------------------------------
# Search: forbidden term causes accepted=false
# ---------------------------------------------------------------------------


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


def seed_indexer(db, box):
    idx = Indexer(
        name="RpIdx",
        base_url="https://example.com/api",
        api_key_encrypted=box.encrypt(API_KEY),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    db.add(idx)
    db.flush()
    return idx


def torznab_release(guid, name, seeders=10):
    return TorznabRelease(
        guid=guid,
        title=name,
        size_bytes=1073741824,
        seeders=seeders,
        peers=5,
        download_url="http://ex.com/dl",
        magnet_url="magnet:...",
        published_at=None,
        info_url="http://ex.com/i",
        flags=frozenset(),
    )


@contextmanager
def mock_search(admin, releases):
    import all_togetharr.indexers.routes as routes_mod

    original = routes_mod.TorznabClient

    class MockClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def caps(self):
            return Caps(movie_search_params=frozenset(["q"]), categories=[2000])

        def search_movie(self, *a, **kw):
            return releases

    routes_mod.TorznabClient = MockClient  # type: ignore
    try:
        yield
    finally:
        routes_mod.TorznabClient = original


def setup_release_profile_search(admin, session, profile_name, must_contain, must_not_contain):
    """Movie + indexer + release profile wired to the movie."""
    title = seed_movie(session, name="TestMovie", year=2024)
    seed_indexer(session, admin.app.state.secret_box)
    session.commit()

    admin.post(PROFILES_URL, json={
        "name": profile_name,
        "must_contain": must_contain,
        "must_not_contain": must_not_contain,
    })

    return title


def test_search_forbidden_term_accepted_false(admin, session):
    title = setup_release_profile_search(
        admin, session, "Clean", [], ["RARBG"]
    )
    releases = [
        torznab_release("g-clean", "TestMovie 2024 1080p WEB-DL x264"),
        torznab_release("g-bad", "TestMovie 2024 1080p WEB-DL x264 RARBG"),
    ]
    with mock_search(admin, releases):
        response = admin.get(f"/api/v1/titles/{title.id}/releases")

    assert response.status_code == 200
    body = response.json()
    by_name = {r["name"]: r for r in body["releases"]}

    clean = by_name["TestMovie 2024 1080p WEB-DL x264"]
    bad = by_name["TestMovie 2024 1080p WEB-DL x264 RARBG"]
    assert clean["accepted"] is True
    assert bad["accepted"] is False
    assert any(r["code"] == "contains_forbidden_term" for r in bad["rejections"])


def test_search_missing_required_term_accepted_false(admin, session):
    title = setup_release_profile_search(
        admin, session, "Strict", ["HDR"], []
    )
    releases = [
        torznab_release("g-nohdr", "TestMovie 2024 1080p WEB-DL x264"),
        torznab_release("g-hdr", "TestMovie 2024 1080p WEB-DL x264 HDR"),
    ]
    with mock_search(admin, releases):
        response = admin.get(f"/api/v1/titles/{title.id}/releases")

    assert response.status_code == 200
    body = response.json()
    by_name = {r["name"]: r for r in body["releases"]}

    nohdr = by_name["TestMovie 2024 1080p WEB-DL x264"]
    hdr = by_name["TestMovie 2024 1080p WEB-DL x264 HDR"]
    assert nohdr["accepted"] is False
    assert any(r["code"] == "missing_required_term" for r in nohdr["rejections"])
    assert hdr["accepted"] is True


# ---------------------------------------------------------------------------
# Migration 0024
# ---------------------------------------------------------------------------


def test_migration_0024_upgrade_downgrade(settings, tmp_path, monkeypatch):
    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)

    insp = sa_inspect(engine)
    assert "release_profiles" in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("release_profiles")}
    required_cols = {"name", "must_contain", "must_not_contain",
                     "enabled", "created_at", "updated_at"}
    assert required_cols <= cols

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0023_download_format_score")

    insp = sa_inspect(engine)
    assert "release_profiles" not in insp.get_table_names()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    assert "release_profiles" in insp.get_table_names()

    engine.dispose()
