"""Task 66a2: cutoff unmet listing and meets_cutoff helper.

Covers:
- ``meets_cutoff`` unit tests (quality + format score combinations).
- Movie cutoff-unmet listing via ``list_cutoff_unmet``.
- Episode cutoff-unmet listing via ``list_cutoff_unmet``.
- GET /api/v1/wanted/cutoff route validation and pagination.
- Engine integration: engine ``evaluate`` agrees with ``meets_cutoff``.
"""

from __future__ import annotations

import dataclasses
from datetime import date

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.cutoff import meets_cutoff
from all_togetharr.decisions.engine import ReleaseCandidate, evaluate
from all_togetharr.decisions.formats import Format, spec_from_dict
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user


@dataclasses.dataclass(frozen=True, slots=True)
class _Def:
    name: str
    min_mb_per_min: float
    max_mb_per_min: float | None

PASSWORD = "correct horse battery"


def _login(client, role=Role.MANAGER, name="Alice"):
    """Create a user and log in, leaving a session cookie on *client*."""
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})


def _ensure_clean_profile(session):
    """Remove all profiles so the migration's default is the only one."""
    session.query(QualityProfile).delete()
    session.commit()


# ---------------------------------------------------------------------------
# Engine fixtures (mirrors test_task39b_format_scores.py)
# ---------------------------------------------------------------------------


PROFILE = QualityProfile(
    id=1,
    name="Test Profile",
    qualities=["Remux-2160p", "Bluray-1080p", "WEBDL-1080p"],
    cutoff="Bluray-1080p",
    is_default=True,
    format_scores={1: 100},
    min_format_score=0,
    cutoff_format_score=50,
)

DEFINITIONS: dict[str, _Def] = {
    "Remux-2160p": _Def("Remux-2160p", 4.0, None),
    "Bluray-1080p": _Def("Bluray-1080p", 0.8, 12.0),
    "WEBDL-1080p": _Def("WEBDL-1080p", 0.3, 6.0),
}

HDR = Format(
    name="hdr",
    specifications=[spec_from_dict({"name": "hdr", "kind": "indexer_flag", "value": "hdr"})],
)


def bluray(name="Dune.2021.1080p.BluRay.x265-GRP", seeders=50, flags=()):
    return ReleaseCandidate(
        name=name, size_bytes=8 * 1024**3, seeders=seeders, flags=flags
    )


# ---------------------------------------------------------------------------
# meets_cutoff table tests
# ---------------------------------------------------------------------------


def test_meets_cutoff_at_cutoff_quality_and_format():
    """Quality at cutoff AND format_score >= cutoff_format_score."""
    assert meets_cutoff("Bluray-1080p", 50, PROFILE) is True


def test_meets_cutoff_above_cutoff_quality_and_format():
    """Quality above cutoff AND format_score >= cutoff_format_score."""
    assert meets_cutoff("Remux-2160p", 50, PROFILE) is True


def test_meets_cutoff_below_cutoff_quality():
    """Quality below cutoff -> False regardless of format."""
    assert meets_cutoff("WEBDL-1080p", 999, PROFILE) is False


def test_meets_cutoff_quality_not_in_profile():
    """Quality not in profile -> False."""
    assert meets_cutoff("DVD", 999, PROFILE) is False


def test_meets_cutoff_none_quality():
    """None quality -> False."""
    assert meets_cutoff(None, 999, PROFILE) is False


def test_meets_cutoff_format_score_below_cutoff():
    """Quality at cutoff but format_score < cutoff_format_score."""
    assert meets_cutoff("Bluray-1080p", 49, PROFILE) is False


def test_meets_cutoff_format_score_at_cutoff():
    """Quality at cutoff and format_score == cutoff_format_score."""
    assert meets_cutoff("Bluray-1080p", 50, PROFILE) is True


def test_meets_cutoff_format_score_above_cutoff():
    """Quality at cutoff and format_score > cutoff_format_score."""
    assert meets_cutoff("Bluray-1080p", 100, PROFILE) is True


# ---------------------------------------------------------------------------
# Movie cutoff-unmet tests
# ---------------------------------------------------------------------------


def seed_movie_db(session, name="Test Movie", tmdb_id=5000, monitored=True,
                  year=2020, status=TitleStatus.APPROVED, quality_profile_id=None):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        monitored=monitored,
        status=status,
        year=year,
        quality_profile_id=quality_profile_id,
    )
    session.add(title)
    session.flush()
    return title


def seed_profile_db(session, name="HD", qualities=None, cutoff="Bluray-1080p",
                    is_default=False, cutoff_format_score=0):
    if qualities is None:
        qualities = ["Bluray-1080p", "WEBDL-1080p"]
    profile = QualityProfile(
        name=name,
        qualities=qualities,
        cutoff=cutoff,
        is_default=is_default,
        cutoff_format_score=cutoff_format_score,
    )
    session.add(profile)
    session.flush()
    return profile


def test_movie_below_cutoff_file_is_listed(client, session):
    """A movie with a below-cutoff file appears in cutoff unmet."""
    _ensure_clean_profile(session)
    seed_profile_db(session, qualities=["Bluray-1080p", "WEBDL-1080p"],
                    cutoff="Bluray-1080p", cutoff_format_score=50, is_default=True)
    movie = seed_movie_db(session, tmdb_id=5001, name="Below Movie")
    session.add(MediaFile(title_id=movie.id, path="/below.mkv", size=100,
                          quality="WEBDL-1080p", custom_format_score=30))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=movie")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["title_id"] == movie.id
    assert item["name"] == "Below Movie"
    assert item["quality"] == "WEBDL-1080p"
    assert item["format_score"] == 30
    assert item["cutoff"] == "Bluray-1080p"


def test_movie_at_cutoff_file_not_listed(client, session):
    """A movie with an at-cutoff file does NOT appear."""
    _ensure_clean_profile(session)
    seed_profile_db(session, qualities=["Bluray-1080p", "WEBDL-1080p"],
                    cutoff="Bluray-1080p", cutoff_format_score=50, is_default=True)
    movie = seed_movie_db(session, tmdb_id=5002, name="At Movie")
    session.add(MediaFile(title_id=movie.id, path="/at.mkv", size=100,
                          quality="Bluray-1080p", custom_format_score=50))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=movie")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_movie_no_file_not_listed(client, session):
    """A movie without a file does NOT appear."""
    _ensure_clean_profile(session)
    seed_profile_db(session, is_default=True)
    seed_movie_db(session, tmdb_id=5003, name="No File Movie")
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=movie")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_movie_unmonitored_not_listed(client, session):
    """An unmonitored movie does NOT appear."""
    _ensure_clean_profile(session)
    seed_profile_db(session, is_default=True)
    movie = seed_movie_db(session, tmdb_id=5004, name="Unmonitored Movie", monitored=False)
    session.add(MediaFile(title_id=movie.id, path="/um.mkv", size=100,
                          quality="WEBDL-1080p", custom_format_score=0))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=movie")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_movie_requested_not_listed(client, session):
    """A REQUESTED movie does NOT appear."""
    _ensure_clean_profile(session)
    seed_profile_db(session, is_default=True)
    movie = seed_movie_db(session, tmdb_id=5005, name="Requested Movie",
                          status=TitleStatus.REQUESTED)
    session.add(MediaFile(title_id=movie.id, path="/req.mkv", size=100,
                          quality="WEBDL-1080p", custom_format_score=0))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=movie")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_movie_custom_profile_used(client, session):
    """A title with its own quality_profile_id uses that profile, not the default."""
    _ensure_clean_profile(session)
    seed_profile_db(session, name="Default",
                    qualities=["Bluray-1080p", "WEBDL-1080p"],
                    cutoff="Bluray-1080p", cutoff_format_score=50,
                    is_default=True)
    custom_profile = seed_profile_db(session, name="Custom",
                                      qualities=["WEBDL-1080p", "Bluray-1080p"],
                                      cutoff="WEBDL-1080p", cutoff_format_score=0,
                                      is_default=False)
    movie = seed_movie_db(session, tmdb_id=5006, name="Custom Profile Movie",
                          quality_profile_id=custom_profile.id)
    # WEBDL-1080p is AT cutoff for the custom profile (cutoff=WEBDL-1080p, format=0)
    session.add(MediaFile(title_id=movie.id, path="/cp.mkv", size=100,
                          quality="WEBDL-1080p", custom_format_score=0))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=movie")
    assert resp.status_code == 200
    body = resp.json()
    # Custom profile cutoff is WEBDL-1080p, file is WEBDL-1080p with format 0 => meets cutoff
    assert body["total"] == 0


def test_movie_multiple_files_one_item(client, session):
    """A movie with several files produces one item using the first file with quality."""
    _ensure_clean_profile(session)
    seed_profile_db(session, qualities=["Bluray-1080p", "WEBDL-1080p"],
                    cutoff="Bluray-1080p", cutoff_format_score=50, is_default=True)
    movie = seed_movie_db(session, tmdb_id=5008, name="Multi File Movie")
    # First file has quality (this is the one used by _get_existing_file)
    session.add(MediaFile(title_id=movie.id, path="/first.mkv", size=100,
                          quality="WEBDL-1080p", custom_format_score=30))
    # Second file also has quality but should be ignored
    session.add(MediaFile(title_id=movie.id, path="/second.mkv", size=100,
                          quality="Bluray-1080p", custom_format_score=80))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=movie")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    item = body["items"][0]
    # Should use the first file with quality (WEBDL-1080p, score 30)
    assert item["quality"] == "WEBDL-1080p"
    assert item["format_score"] == 30


def test_movie_null_quality_not_listed(client, session):
    """A movie whose only files have quality None is not listed."""
    _ensure_clean_profile(session)
    seed_profile_db(session, is_default=True)
    movie = seed_movie_db(session, tmdb_id=5009, name="Null Quality Movie")
    session.add(MediaFile(title_id=movie.id, path="/null.mkv", size=100,
                          quality=None, custom_format_score=0))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=movie")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


# ---------------------------------------------------------------------------
# Episode cutoff-unmet tests
# ---------------------------------------------------------------------------


def seed_series_db(session, name="Test Series", tmdb_id=6000, monitored=True,
                   status=TitleStatus.APPROVED, quality_profile_id=None):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        name=name,
        monitored=monitored,
        status=status,
        quality_profile_id=quality_profile_id,
    )
    session.add(title)
    session.flush()
    return title


def test_episode_below_cutoff_file_is_listed(client, session):
    """A monitored, aired episode with below-cutoff file appears."""
    _ensure_clean_profile(session)
    seed_profile_db(session, qualities=["Bluray-1080p", "WEBDL-1080p"],
                    cutoff="Bluray-1080p", cutoff_format_score=50, is_default=True)
    series = seed_series_db(session, tmdb_id=6001, name="Alpha Series")
    season = Season(season_number=1)
    ep = Episode(episode_number=1, air_date=date(2020, 1, 1), monitored=True)
    season.episodes.append(ep)
    series.seasons.append(season)
    session.flush()

    session.add(MediaFile(title_id=series.id, path="/shows/alpha/s01e01.mkv", size=100,
                          quality="WEBDL-1080p", custom_format_score=30,
                          episodes=[ep]))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=episode")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] >= 1
    found = [i for i in body["items"] if i["episode_id"] == ep.id]
    assert len(found) == 1
    item = found[0]
    assert item["quality"] == "WEBDL-1080p"
    assert item["cutoff"] == "Bluray-1080p"


def test_episode_at_cutoff_not_listed(client, session):
    """An episode with at-cutoff file does NOT appear."""
    _ensure_clean_profile(session)
    seed_profile_db(session, qualities=["Bluray-1080p", "WEBDL-1080p"],
                    cutoff="Bluray-1080p", cutoff_format_score=50, is_default=True)
    series = seed_series_db(session, tmdb_id=6002, name="Beta Series")
    season = Season(season_number=1)
    ep = Episode(episode_number=1, air_date=date(2020, 1, 1), monitored=True)
    season.episodes.append(ep)
    series.seasons.append(season)
    session.flush()

    session.add(MediaFile(title_id=series.id, path="/shows/beta/s01e01.mkv", size=100,
                          quality="Bluray-1080p", custom_format_score=50,
                          episodes=[ep]))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=episode")
    assert resp.status_code == 200
    body = resp.json()
    found = [i for i in body["items"] if i["episode_id"] == ep.id]
    assert len(found) == 0


def test_episode_no_file_not_listed(client, session):
    """An episode without a file does NOT appear."""
    _ensure_clean_profile(session)
    seed_profile_db(session, is_default=True)
    series = seed_series_db(session, tmdb_id=6003, name="Gamma Series")
    season = Season(season_number=1)
    ep = Episode(episode_number=1, air_date=date(2020, 1, 1), monitored=True)
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=episode")
    assert resp.status_code == 200
    body = resp.json()
    found = [i for i in body["items"] if i.get("episode_id") == ep.id]
    assert len(found) == 0


def test_episode_unaired_not_listed(client, session):
    """An unaired episode does NOT appear."""
    _ensure_clean_profile(session)
    seed_profile_db(session, is_default=True)
    series = seed_series_db(session, tmdb_id=6004, name="Delta Series")
    season = Season(season_number=1)
    ep = Episode(episode_number=1, air_date=date(2030, 1, 1), monitored=True)
    season.episodes.append(ep)
    series.seasons.append(season)
    session.flush()

    session.add(MediaFile(title_id=series.id, path="/shows/delta/s01e01.mkv", size=100,
                          quality="WEBDL-1080p", custom_format_score=0,
                          episodes=[ep]))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=episode")
    assert resp.status_code == 200
    body = resp.json()
    found = [i for i in body["items"] if i.get("episode_id") == ep.id]
    assert len(found) == 0


def test_episode_unmonitored_not_listed(client, session):
    """An unmonitored episode does NOT appear."""
    _ensure_clean_profile(session)
    seed_profile_db(session, is_default=True)
    series = seed_series_db(session, tmdb_id=6005, name="Epsilon Series")
    season = Season(season_number=1)
    ep = Episode(episode_number=1, air_date=date(2020, 1, 1), monitored=False)
    season.episodes.append(ep)
    series.seasons.append(season)
    session.flush()

    session.add(MediaFile(title_id=series.id, path="/shows/eps/s01e01.mkv", size=100,
                          quality="WEBDL-1080p", custom_format_score=0,
                          episodes=[ep]))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=episode")
    assert resp.status_code == 200
    body = resp.json()
    found = [i for i in body["items"] if i.get("episode_id") == ep.id]
    assert len(found) == 0


def test_unmonitored_series_not_listed(client, session):
    """An episode of an unmonitored series does NOT appear."""
    _ensure_clean_profile(session)
    seed_profile_db(session, is_default=True)
    series = seed_series_db(session, tmdb_id=6006, name="Zeta Series", monitored=False)
    season = Season(season_number=1)
    ep = Episode(episode_number=1, air_date=date(2020, 1, 1), monitored=True)
    season.episodes.append(ep)
    series.seasons.append(season)
    session.flush()

    session.add(MediaFile(title_id=series.id, path="/shows/zeta/s01e01.mkv", size=100,
                          quality="WEBDL-1080p", custom_format_score=0,
                          episodes=[ep]))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=episode")
    assert resp.status_code == 200
    body = resp.json()
    found = [i for i in body["items"] if i.get("episode_id") == ep.id]
    assert len(found) == 0


def test_multi_episode_file_below_cutoff_lists_both(client, session):
    """A multi-episode file below cutoff lists both episodes."""
    _ensure_clean_profile(session)
    seed_profile_db(session, qualities=["Bluray-1080p", "WEBDL-1080p"],
                    cutoff="Bluray-1080p", cutoff_format_score=50, is_default=True)
    series = seed_series_db(session, tmdb_id=6007, name="Eta Series")
    season = Season(season_number=1)
    ep1 = Episode(episode_number=1, air_date=date(2020, 1, 1), monitored=True)
    ep2 = Episode(episode_number=2, air_date=date(2020, 1, 8), monitored=True)
    season.episodes.append(ep1)
    season.episodes.append(ep2)
    series.seasons.append(season)
    session.flush()

    session.add(MediaFile(title_id=series.id, path="/shows/eta/s01e01-e02.mkv", size=200,
                          quality="WEBDL-1080p", custom_format_score=30,
                          episodes=[ep1, ep2]))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=episode")
    assert resp.status_code == 200
    body = resp.json()
    ids = {i["episode_id"] for i in body["items"]}
    assert ep1.id in ids
    assert ep2.id in ids


def test_episode_null_quality_not_listed(client, session):
    """An episode whose file has quality None is not listed."""
    _ensure_clean_profile(session)
    seed_profile_db(session, is_default=True)
    series = seed_series_db(session, tmdb_id=6008, name="Null Quality Series")
    season = Season(season_number=1)
    ep = Episode(episode_number=1, air_date=date(2020, 1, 1), monitored=True)
    season.episodes.append(ep)
    series.seasons.append(season)
    session.flush()

    session.add(MediaFile(title_id=series.id, path="/shows/null.mkv", size=100,
                          quality=None, custom_format_score=0,
                          episodes=[ep]))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=episode")
    assert resp.status_code == 200
    body = resp.json()
    found = [i for i in body["items"] if i.get("episode_id") == ep.id]
    assert len(found) == 0


def test_episode_pagination(client, session):
    """3 below-cutoff + 2 at-cutoff episodes, page_size=2 -> page1 has 2, page2 has 1, total 3."""
    _ensure_clean_profile(session)
    seed_profile_db(session, qualities=["Bluray-1080p", "WEBDL-1080p"],
                    cutoff="Bluray-1080p", cutoff_format_score=50, is_default=True)
    series = seed_series_db(session, tmdb_id=6009, name="Pagination Series")
    season = Season(title_id=series.id, season_number=1)

    # 3 below-cutoff episodes
    for i in range(1, 4):
        ep = Episode(episode_number=i, air_date=date(2020, 1, i), monitored=True)
        season.episodes.append(ep)
        session.add(MediaFile(title_id=series.id, path=f"/shows/pag/s01e{i}.mkv", size=100,
                              quality="WEBDL-1080p", custom_format_score=30,
                              episodes=[ep]))

    # 2 at-cutoff episodes
    for i in range(4, 6):
        ep = Episode(episode_number=i, air_date=date(2020, 1, i), monitored=True)
        season.episodes.append(ep)
        session.add(MediaFile(title_id=series.id, path=f"/shows/pag/s01e{i}.mkv", size=100,
                              quality="Bluray-1080p", custom_format_score=50,
                              episodes=[ep]))

    series.seasons.append(season)
    session.commit()

    _login(client, Role.MANAGER)

    # Page 1
    resp = client.get("/api/v1/wanted/cutoff?type=episode&page=1&page_size=2")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    assert len(body["items"]) == 2

    # Page 2
    resp = client.get("/api/v1/wanted/cutoff?type=episode&page=2&page_size=2")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 1


# ---------------------------------------------------------------------------
# Route validation tests
# ---------------------------------------------------------------------------


def test_type_bad_returns_422(client, session):
    """Invalid type -> 422."""
    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=bad")
    assert resp.status_code == 422


def test_type_missing_returns_422(client, session):
    """Missing type -> 422."""
    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff")
    assert resp.status_code == 422


def test_movie_pagination_works(client, session):
    """Pagination returns correct items and total."""
    _ensure_clean_profile(session)
    seed_profile_db(session, qualities=["Bluray-1080p", "WEBDL-1080p"],
                    cutoff="Bluray-1080p", cutoff_format_score=50, is_default=True)
    for i in range(5):
        movie = seed_movie_db(session, tmdb_id=5100 + i, name=f"Movie {i}")
        session.add(MediaFile(title_id=movie.id, path=f"/movie{i}.mkv", size=100,
                              quality="WEBDL-1080p", custom_format_score=30))
    session.commit()

    _login(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/cutoff?type=movie&page=1&page_size=2")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 5
    assert len(body["items"]) == 2
    assert body["page"] == 1
    assert body["page_size"] == 2

    resp2 = client.get("/api/v1/wanted/cutoff?type=movie&page=3&page_size=2")
    body2 = resp2.json()
    assert len(body2["items"]) == 1
    assert body2["page"] == 3


def test_viewer_forbidden(client, session):
    """VIEWER role cannot access the endpoint."""
    _login(client, Role.VIEWER)
    resp = client.get("/api/v1/wanted/cutoff?type=movie")
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Engine integration test
# ---------------------------------------------------------------------------


def test_engine_evaluate_agrees_with_meets_cutoff():
    """engine.evaluate with existing_file should agree with meets_cutoff."""
    profile = QualityProfile(
        id=1,
        name="Profile",
        qualities=["Remux-2160p", "Bluray-1080p", "WEBDL-1080p"],
        cutoff="Bluray-1080p",
        is_default=True,
        format_scores={1: 100},
        cutoff_format_score=50,
    )

    # Case 1: meets_cutoff=True -> engine should reject with cutoff_met
    assert meets_cutoff("Bluray-1080p", 50, profile) is True
    result = evaluate(
        bluray(flags=("HDR",)),
        type("Movie", (), {"name": "Dune", "year": 2021}),
        profile,
        DEFINITIONS,
        existing_file=type("File", (), {"quality": "Bluray-1080p", "custom_format_score": 50})(),
        formats={1: HDR},
    )
    assert not result.accepted
    assert any(r.code == "cutoff_met" for r in result.rejections)

    # Case 2: meets_cutoff=False -> engine should NOT reject with cutoff_met
    assert meets_cutoff("WEBDL-1080p", 30, profile) is False
    result2 = evaluate(
        bluray(flags=("HDR",)),
        type("Movie", (), {"name": "Dune", "year": 2021}),
        profile,
        DEFINITIONS,
        existing_file=type("File", (), {"quality": "WEBDL-1080p", "custom_format_score": 30})(),
        formats={1: HDR},
    )
    assert not any(r.code == "cutoff_met" for r in result2.rejections)
