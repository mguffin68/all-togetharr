"""Task 44b: Wanted list (missing movies) and manual auto-search endpoint."""

from all_togetharr.catalog.models import MediaFile, Title, TitleStatus, TitleType
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"


def login_as(client, role=Role.MANAGER, name="Alice"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def seed_movie(db, name="Test Movie", year=2024, monitored=True, tmdb_id=5000, **extra):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        year=year,
        monitored=monitored,
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_series(db, name="Test Series", tmdb_id=6000, monitored=True, status=TitleStatus.APPROVED):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        name=name,
        monitored=monitored,
        status=status,
    )
    db.add(title)
    db.flush()
    return title


# ---------------------------------------------------------------------------
# GET /api/v1/wanted
# ---------------------------------------------------------------------------


def test_wanted_lists_only_monitored_movies_without_files(client, session):
    """Wanted includes monitored movies without files; excludes: has file,
    unmonitored, series."""
    t1 = seed_movie(session, name="Alpha Movie", tmdb_id=5001)
    t1_id = t1.id
    # Monitored movie with file -> should NOT appear
    t2 = seed_movie(session, name="Beta Movie", tmdb_id=5002)
    session.add(MediaFile(title_id=t2.id, path="/movies/beta.mkv", size=100))
    # Unmonitored movie -> should NOT appear
    seed_movie(session, name="Gamma Movie", tmdb_id=5003, monitored=False)
    # Series -> should NOT appear
    seed_series(session, name="Delta Series", tmdb_id=6001)
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["name"] == "Alpha Movie"
    assert body["items"][0]["id"] == t1_id


def test_wanted_ordered_by_name_then_id(client, session):
    """Items are ordered by name ascending, then id."""
    seed_movie(session, name="Zebra", tmdb_id=5010)
    seed_movie(session, name="Alpha", tmdb_id=5011)
    seed_movie(session, name="Alpha", tmdb_id=5012)
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    names = [item["name"] for item in body["items"]]
    assert names == ["Alpha", "Alpha", "Zebra"]


def test_wanted_includes_available_field(client, session):
    """TitleResponse fields available and available_on are present."""
    seed_movie(session, name="Avail Movie", tmdb_id=5020)
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted")
    assert resp.status_code == 200
    body = resp.json()
    assert "available" in body["items"][0]
    assert "available_on" in body["items"][0]


def test_wanted_viewer_forbidden(client, session):
    """VIEWER cannot access the wanted endpoint."""
    login_as(client, Role.VIEWER)
    resp = client.get("/api/v1/wanted")
    assert resp.status_code == 403


def test_wanted_paging(client, session):
    """Paging works: page_size=2 returns 2 items, page=2 returns remaining."""
    for i in range(5):
        seed_movie(session, name=f"P{i} Movie", tmdb_id=5030 + i)
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted?page=1&page_size=2")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 5
    assert body["page"] == 1
    assert body["page_size"] == 2
    assert len(body["items"]) == 2

    resp2 = client.get("/api/v1/wanted?page=2&page_size=2")
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert len(body2["items"]) == 2


def test_wanted_page_size_bounds(client, session):
    """page_size must be 1..200."""
    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted?page_size=0")
    assert resp.status_code == 422
    resp2 = client.get("/api/v1/wanted?page_size=201")
    assert resp2.status_code == 422


# ---------------------------------------------------------------------------
# POST /api/v1/titles/{id}/auto-search
# ---------------------------------------------------------------------------


def test_auto_search_queues_once_then_returns_false(client, session):
    """First call enqueues the job and returns queued=true; second returns queued=false."""
    login_as(client, Role.MANAGER)
    title = seed_movie(session, tmdb_id=5040)
    title_id = title.id
    session.commit()

    resp1 = client.post(f"/api/v1/titles/{title_id}/auto-search")
    assert resp1.status_code == 202
    assert resp1.json()["queued"] is True

    resp2 = client.post(f"/api/v1/titles/{title_id}/auto-search")
    assert resp2.status_code == 202
    assert resp2.json()["queued"] is False


def test_auto_search_404_missing(client, session):
    """Non-existent title -> 404."""
    login_as(client, Role.MANAGER)
    resp = client.post("/api/v1/titles/999999/auto-search")
    assert resp.status_code == 404


def test_auto_search_series_queues_searches(client, session):
    """Series -> 202, first call (no episodes) queues nothing, second call queues."""
    login_as(client, Role.MANAGER)
    series = seed_series(session, tmdb_id=6010, status=TitleStatus.APPROVED)
    series_id = series.id
    session.commit()

    # First call: no episodes yet, should queue nothing.
    resp = client.post(f"/api/v1/titles/{series_id}/auto-search")
    assert resp.status_code == 202
    assert resp.json()["queued"] is False

    from datetime import date

    from all_togetharr.catalog.models import Episode, Season

    with client.app.state.session_factory() as ep_session:
        season = Season(title_id=series_id, season_number=1)
        ep_session.add(season)
        ep = Episode(
            title_id=series_id,
            season_number=1,
            episode_number=1,
            air_date=date(2020, 1, 1),
            monitored=True,
        )
        ep_session.add(ep)
        ep_session.commit()

    # Second call: should queue at least one episode job.
    resp2 = client.post(f"/api/v1/titles/{series_id}/auto-search")
    assert resp2.status_code == 202
    assert resp2.json()["queued"] is True

    # Third call: dedupe, should queue nothing.
    resp3 = client.post(f"/api/v1/titles/{series_id}/auto-search")
    assert resp3.status_code == 202
    assert resp3.json()["queued"] is False


def test_auto_search_viewer_403(client, session):
    """VIEWER gets 403."""
    login_as(client, Role.VIEWER)
    resp = client.post("/api/v1/titles/1/auto-search")
    assert resp.status_code == 403
