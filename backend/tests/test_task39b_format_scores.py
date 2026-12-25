"""Task 39b: custom format scores, profile thresholds, format-aware search."""

import dataclasses
from contextlib import contextmanager

import pytest
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy import inspect as sa_inspect

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.decisions.engine import ReleaseCandidate, evaluate, rank
from all_togetharr.decisions.formats import Format, spec_from_dict
from all_togetharr.decisions.models import CustomFormat, QualityProfile
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import Caps, TorznabRelease
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config, run_migrations

PASSWORD = "correct horse battery"
API_KEY = "format-score-indexer-key-12345"
FORMATS_URL = "/api/v1/custom-formats"
PROFILES_URL = "/api/v1/quality-profiles"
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
    format_scores: dict[int, int] = dataclasses.field(default_factory=dict)
    min_format_score: int = 0
    cutoff_format_score: int = 0


@dataclasses.dataclass(frozen=True, slots=True)
class Movie:
    name: str
    year: int | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class ExistingFile:
    quality: str
    custom_format_score: int = 0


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

HDR = Format(
    name="hdr",
    specifications=[spec_from_dict({"name": "hdr", "kind": "indexer_flag", "value": "hdr"})],
)
X265 = Format(
    name="x265",
    specifications=[spec_from_dict({"name": "x265", "kind": "codec", "value": "x265"})],
)


def bluray(name="Dune.2021.1080p.BluRay.x265-GRP", seeders=50, flags=()):
    return ReleaseCandidate(
        name=name, size_bytes=8 * 1024**3, seeders=seeders, flags=flags
    )


# ---------------------------------------------------------------------------
# Engine: format scoring
# ---------------------------------------------------------------------------


def test_formats_none_disables_scoring():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff,
        format_scores={1: 100}, min_format_score=50,
    )
    result = evaluate(bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS)

    assert result.accepted
    assert result.format_score == 0
    assert result.matched_formats == ()


def test_matching_format_earns_its_points():
    profile = Profile(qualities=PROFILE.qualities, cutoff=PROFILE.cutoff, format_scores={1: 100})
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS, formats={1: HDR}
    )

    assert result.accepted
    assert result.format_score == 100
    assert result.matched_formats == ("hdr",)


def test_non_matching_format_scores_zero():
    profile = Profile(qualities=PROFILE.qualities, cutoff=PROFILE.cutoff, format_scores={1: 100})
    result = evaluate(bluray(), MOVIE, profile, DEFINITIONS, formats={1: HDR})

    assert result.accepted
    assert result.format_score == 0
    assert result.matched_formats == ()


def test_multiple_matching_formats_sum():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff, format_scores={1: 100, 2: 50}
    )
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS, formats={1: HDR, 2: X265}
    )

    assert result.format_score == 150
    assert result.matched_formats == ("hdr", "x265")


def test_negative_points_reduce_the_score():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff,
        format_scores={1: -100}, min_format_score=-200,
    )
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS, formats={1: HDR}
    )

    assert result.accepted
    assert result.format_score == -100


def test_negative_points_below_the_minimum_are_rejected():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff,
        format_scores={1: -100}, min_format_score=0,
    )
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS, formats={1: HDR}
    )

    assert not result.accepted
    assert any(r.code == "format_score_below_minimum" for r in result.rejections)


def test_min_format_score_rejects():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff,
        format_scores={1: 100}, min_format_score=50,
    )
    result = evaluate(bluray(), MOVIE, profile, DEFINITIONS, formats={1: HDR})

    assert not result.accepted
    assert any(r.code == "format_score_below_minimum" for r in result.rejections)


def test_min_format_score_met_accepts():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff,
        format_scores={1: 100}, min_format_score=50,
    )
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS, formats={1: HDR}
    )

    assert result.accepted
    assert not any(r.code == "format_score_below_minimum" for r in result.rejections)


def test_empty_formats_mapping_enables_the_minimum_check():
    """An empty mapping is not the same as None: the minimum applies."""
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff, min_format_score=50
    )
    result = evaluate(bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS, formats={})

    assert not result.accepted
    assert any(r.code == "format_score_below_minimum" for r in result.rejections)


def test_string_keys_in_format_scores_are_handled():
    """JSON round-trips turn keys into strings; the engine normalises them."""
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff,
        format_scores={"1": 100}, min_format_score=50,
    )
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS, formats={1: HDR}
    )

    assert result.accepted
    assert result.format_score == 100


# ---------------------------------------------------------------------------
# Engine: existing-file checks with format scores
# ---------------------------------------------------------------------------


def test_existing_file_at_both_cutoffs_is_final():
    """At or above the quality cutoff AND the format cutoff: cutoff_met only."""
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff,
        format_scores={1: 100}, cutoff_format_score=50,
    )
    existing = ExistingFile(quality="Bluray-1080p", custom_format_score=50)
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS,
        existing_file=existing, formats={1: HDR},
    )

    assert not result.accepted
    assert {r.code for r in result.rejections} == {"cutoff_met"}


def test_existing_file_below_format_cutoff_stays_an_upgrade_target():
    """At or above the quality cutoff but under cutoff_format_score: rescued."""
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff,
        format_scores={1: 100}, cutoff_format_score=50,
    )
    existing = ExistingFile(quality="Bluray-1080p", custom_format_score=30)
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS,
        existing_file=existing, formats={1: HDR},
    )

    assert result.accepted
    assert not any(r.code == "cutoff_met" for r in result.rejections)


def test_zero_cutoff_format_score_never_triggers():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff, cutoff_format_score=0
    )
    existing = ExistingFile(quality="WEBDL-1080p", custom_format_score=999)
    result = evaluate(bluray(), MOVIE, profile, DEFINITIONS, existing_file=existing)

    assert result.accepted
    assert not any(r.code == "cutoff_met" for r in result.rejections)


def test_same_quality_without_format_improvement_is_not_an_upgrade():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff, format_scores={1: 50}
    )
    existing = ExistingFile(quality="Bluray-1080p", custom_format_score=100)
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS,
        existing_file=existing, formats={1: HDR},
    )

    assert not result.accepted
    assert any(r.code == "not_an_upgrade" for r in result.rejections)


def test_format_improvement_cannot_replace_a_file_at_the_cutoff():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff, format_scores={1: 100}
    )
    existing = ExistingFile(quality="Bluray-1080p", custom_format_score=50)
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS,
        existing_file=existing, formats={1: HDR},
    )

    assert not result.accepted
    assert any(r.code == "cutoff_met" for r in result.rejections)


def test_format_improvement_below_the_cutoff_is_an_upgrade():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff="Remux-2160p", format_scores={1: 100}
    )
    existing = ExistingFile(quality="Bluray-1080p", custom_format_score=50)
    result = evaluate(
        bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS,
        existing_file=existing, formats={1: HDR},
    )

    assert result.accepted
    assert not any(r.code == "cutoff_met" for r in result.rejections)


# ---------------------------------------------------------------------------
# Engine: rank() with format scores
# ---------------------------------------------------------------------------


def test_rank_orders_by_format_score_within_equal_quality_score():
    profile = Profile(
        qualities=PROFILE.qualities, cutoff=PROFILE.cutoff, format_scores={1: 100}
    )
    decisions = [
        evaluate(
            bluray(flags=("HDR",)), MOVIE, profile, DEFINITIONS, formats={1: HDR}
        ),
        evaluate(bluray(), MOVIE, profile, DEFINITIONS, formats={1: HDR}),
    ]

    ranked = rank(decisions)

    assert ranked[0].format_score == 100
    assert ranked[1].format_score == 0


def test_rank_format_score_tie_falls_back_to_seeders():
    decisions = [
        evaluate(bluray(seeders=5), MOVIE, PROFILE, DEFINITIONS),
        evaluate(bluray(seeders=10), MOVIE, PROFILE, DEFINITIONS),
    ]

    ranked = rank(decisions)

    assert ranked[0].release.seeders == 10
    assert ranked[1].release.seeders == 5


# ---------------------------------------------------------------------------
# API: custom format CRUD
# ---------------------------------------------------------------------------


def login_as(client, role, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN, "Admin")
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def hdr_body(name="hdr"):
    return {
        "name": name,
        "include_when_renaming": True,
        "specifications": [
            {"name": "hdr", "kind": "indexer_flag", "value": "hdr"}
        ],
    }


def test_custom_format_crud_round_trip(admin, session):
    created = admin.post(FORMATS_URL, json=hdr_body())

    assert created.status_code == 201
    body = created.json()
    fmt_id = body["id"]
    assert body["name"] == "hdr"
    assert body["include_when_renaming"] is True
    assert body["specifications"] == [
        {"name": "hdr", "kind": "indexer_flag", "value": "hdr"}
    ]
    assert body["created_at"] and body["updated_at"]

    listed = admin.get(FORMATS_URL).json()["items"]
    assert [item["id"] for item in listed] == [fmt_id]

    updated = admin.put(
        f"{FORMATS_URL}/{fmt_id}",
        json={
            "name": "hdr2",
            "include_when_renaming": False,
            "specifications": [
                {"name": "codec", "kind": "codec", "value": "x265"}
            ],
        },
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "hdr2"
    assert updated.json()["include_when_renaming"] is False

    assert admin.delete(f"{FORMATS_URL}/{fmt_id}").status_code == 204
    assert admin.get(FORMATS_URL).json()["items"] == []
    assert session.get(CustomFormat, fmt_id) is None


def test_custom_formats_list_in_name_order(admin):
    admin.post(FORMATS_URL, json=hdr_body("zeta"))
    admin.post(FORMATS_URL, json=hdr_body("alpha"))

    names = [item["name"] for item in admin.get(FORMATS_URL).json()["items"]]
    assert names == ["alpha", "zeta"]


def test_duplicate_format_name_is_a_conflict(admin):
    admin.post(FORMATS_URL, json=hdr_body())

    assert admin.post(FORMATS_URL, json=hdr_body()).status_code == 409


def test_renaming_onto_another_format_name_is_a_conflict(admin):
    first = admin.post(FORMATS_URL, json=hdr_body("one")).json()["id"]
    admin.post(FORMATS_URL, json=hdr_body("two"))

    response = admin.put(
        f"{FORMATS_URL}/{first}",
        json=hdr_body("two"),
    )
    assert response.status_code == 409


@pytest.mark.parametrize(
    "body",
    [
        {"name": "x", "specifications": [{"name": "t", "kind": "bogus", "value": "v"}]},
        {"name": "x", "specifications": [{"name": "t", "value": "v"}]},
        {"name": "x", "specifications": ["not-a-dict"]},
        {"name": "", "specifications": []},
    ],
    ids=["unknown-kind", "missing-kind", "non-dict-spec", "empty-name"],
)
def test_invalid_format_bodies_are_rejected(admin, body):
    assert admin.post(FORMATS_URL, json=body).status_code == 422


def test_invalid_release_title_regex_is_rejected(admin):
    body = {
        "name": "title",
        "include_when_renaming": False,
        "specifications": [
            {"name": "title", "kind": "release_title", "value": "(unclosed"}
        ],
    }
    assert admin.post(FORMATS_URL, json=body).status_code == 422


def test_put_with_invalid_regex_keeps_stored_format(admin, session):
    fmt_id = admin.post(FORMATS_URL, json=hdr_body()).json()["id"]

    response = admin.put(
        f"{FORMATS_URL}/{fmt_id}",
        json={
            "name": "hdr",
            "include_when_renaming": True,
            "specifications": [
                {"name": "title", "kind": "release_title", "value": "(unclosed"}
            ],
        },
    )

    assert response.status_code == 422
    stored = session.get(CustomFormat, fmt_id)
    assert stored.specifications == [
        {"name": "hdr", "kind": "indexer_flag", "value": "hdr"}
    ]


def test_unknown_format_is_not_found(admin):
    assert admin.put(f"{FORMATS_URL}/999", json=hdr_body()).status_code == 404
    assert admin.delete(f"{FORMATS_URL}/999").status_code == 404


@pytest.mark.parametrize(
    ("role", "get_status", "post_status"),
    [
        (Role.VIEWER, 403, 403),
        (Role.REQUESTER, 403, 403),
        (Role.MANAGER, 200, 403),
    ],
)
def test_custom_format_roles(client, role, get_status, post_status):
    login_as(client, role)

    assert client.get(FORMATS_URL).status_code == get_status
    assert client.post(FORMATS_URL, json=hdr_body()).status_code == post_status


# ---------------------------------------------------------------------------
# API: profile format-score fields
# ---------------------------------------------------------------------------


def test_profile_round_trips_format_scores(admin):
    fmt_id = admin.post(FORMATS_URL, json=hdr_body()).json()["id"]

    created = admin.post(
        PROFILES_URL,
        json={
            "name": "Fmt",
            "qualities": HD,
            "cutoff": "Bluray-1080p",
            "format_scores": {str(fmt_id): 100},
            "min_format_score": 10,
            "cutoff_format_score": 20,
        },
    )

    assert created.status_code == 201
    body = created.json()
    assert body["format_scores"] == {str(fmt_id): 100}
    assert body["min_format_score"] == 10
    assert body["cutoff_format_score"] == 20

    listed = [
        item
        for item in admin.get(PROFILES_URL).json()["items"]
        if item["id"] == body["id"]
    ][0]
    assert listed["format_scores"] == {str(fmt_id): 100}
    assert listed["min_format_score"] == 10
    assert listed["cutoff_format_score"] == 20


def test_profile_without_format_fields_uses_defaults(admin):
    created = admin.post(
        PROFILES_URL, json={"name": "Plain", "qualities": HD, "cutoff": "Bluray-1080p"}
    )

    assert created.status_code == 201
    body = created.json()
    assert body["format_scores"] == {}
    assert body["min_format_score"] == 0
    assert body["cutoff_format_score"] == 0


def test_profile_with_unknown_format_is_rejected(admin):
    response = admin.post(
        PROFILES_URL,
        json={
            "name": "Fmt",
            "qualities": HD,
            "cutoff": "Bluray-1080p",
            "format_scores": {"999": 100},
        },
    )

    assert response.status_code == 422


def test_deleting_a_format_strips_it_from_profiles(admin, session):
    fmt_a = admin.post(FORMATS_URL, json=hdr_body("a")).json()["id"]
    fmt_b = admin.post(FORMATS_URL, json=hdr_body("b")).json()["id"]
    profile_id = admin.post(
        PROFILES_URL,
        json={
            "name": "Fmt",
            "qualities": HD,
            "cutoff": "Bluray-1080p",
            "format_scores": {str(fmt_a): 10, str(fmt_b): 20},
        },
    ).json()["id"]

    assert admin.delete(f"{FORMATS_URL}/{fmt_a}").status_code == 204

    profile = session.get(QualityProfile, profile_id)
    assert profile.format_scores == {str(fmt_b): 20}
    listed = [
        item
        for item in admin.get(PROFILES_URL).json()["items"]
        if item["id"] == profile_id
    ][0]
    assert listed["format_scores"] == {str(fmt_b): 20}


# ---------------------------------------------------------------------------
# Search: format scores in the response and in ordering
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
        name="FmtIdx",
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


def setup_search(admin, session, fmt_specs, points):
    """Movie + indexer + format + profile wired to the movie."""
    title = seed_movie(session)
    seed_indexer(session, admin.app.state.secret_box)
    # Release the write transaction so the app's own sessions can write.
    session.commit()
    fmt_id = admin.post(
        FORMATS_URL,
        json={
            "name": "fmt",
            "include_when_renaming": False,
            "specifications": fmt_specs,
        },
    ).json()["id"]
    profile = QualityProfile(
        name="Fmt HD",
        qualities=HD,
        cutoff="WEBDL-1080p",
        format_scores={fmt_id: points},
    )
    session.add(profile)
    session.flush()
    title.quality_profile_id = profile.id
    session.commit()
    return title


def test_search_reports_format_score_and_matched_formats(admin, session):
    title = setup_search(
        admin,
        session,
        [{"name": "x265", "kind": "codec", "value": "x265"}],
        100,
    )
    releases = [
        torznab_release("g-x265", "The Matrix 1999 1080p WEB-DL x265"),
        torznab_release("g-x264", "The Matrix 1999 1080p WEB-DL x264"),
    ]
    with mock_search(admin, releases):
        response = admin.get(f"/api/v1/titles/{title.id}/releases")

    assert response.status_code == 200
    body = response.json()
    assert body["cached"] is False
    by_name = {r["name"]: r for r in body["releases"]}

    x265 = by_name["The Matrix 1999 1080p WEB-DL x265"]
    x264 = by_name["The Matrix 1999 1080p WEB-DL x264"]
    assert x265["format_score"] == 100
    assert x265["matched_formats"] == ["fmt"]
    assert x264["format_score"] == 0
    assert x264["matched_formats"] == []


def test_search_orders_by_format_score_on_quality_ties(admin, session):
    title = setup_search(
        admin,
        session,
        [{"name": "x265", "kind": "codec", "value": "x265"}],
        100,
    )
    releases = [
        torznab_release("g-x264", "The Matrix 1999 1080p WEB-DL x264"),
        torznab_release("g-x265", "The Matrix 1999 1080p WEB-DL x265"),
    ]
    with mock_search(admin, releases):
        response = admin.get(f"/api/v1/titles/{title.id}/releases")

    assert response.status_code == 200
    names = [r["name"] for r in response.json()["releases"]]
    assert names == [
        "The Matrix 1999 1080p WEB-DL x265",
        "The Matrix 1999 1080p WEB-DL x264",
    ]


# ---------------------------------------------------------------------------
# Migration 0022
# ---------------------------------------------------------------------------


def test_migration_0022_upgrade_downgrade(settings, tmp_path, monkeypatch):
    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)

    insp = sa_inspect(engine)
    profile_cols = {c["name"] for c in insp.get_columns("quality_profiles")}
    assert {"format_scores", "min_format_score", "cutoff_format_score"} <= profile_cols
    release_cols = {c["name"] for c in insp.get_columns("releases")}
    assert {"format_score", "matched_formats"} <= release_cols

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0021_custom_formats")

    insp = sa_inspect(engine)
    profile_cols = {c["name"] for c in insp.get_columns("quality_profiles")}
    assert not {"format_scores", "min_format_score", "cutoff_format_score"} & profile_cols
    release_cols = {c["name"] for c in insp.get_columns("releases")}
    assert not {"format_score", "matched_formats"} & release_cols

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    profile_cols = {c["name"] for c in insp.get_columns("quality_profiles")}
    assert {"format_scores", "min_format_score", "cutoff_format_score"} <= profile_cols

    engine.dispose()
