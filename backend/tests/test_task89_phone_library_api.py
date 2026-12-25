"""Task #89: Phone Library API enhancements (missing/requested filters & latest_activity)."""

from datetime import UTC, datetime, timedelta

import pytest

from all_togetharr.catalog.history import HistoryEvent, HistoryEventType
from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.requests.models import MediaRequest, RequestStatus

PASSWORD = "correct horse battery"
TITLES_URL = "/api/v1/titles"
BASE_TIME = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

FORBIDDEN_ACTIVITY_KEYS = {
    "path",
    "release_name",
    "indexer_name",
    "reason",
    "error_message",
    "error_kind",
    "user",
    "client_tag",
    "client_hash",
}


def login_as(client, role: Role = Role.VIEWER, name: str = "viewer_user") -> int:
    with client.app.state.session_factory() as db:
        user = create_user(db, name, role, password=PASSWORD)
        db.commit()
        user_id = user.id
    res = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert res.status_code == 200
    return user_id


def _session(client):
    return client.app.state.session_factory()


def _title_names(client, **params) -> list[str]:
    res = client.get(TITLES_URL, params=params)
    assert res.status_code == 200, res.text
    return [item["name"] for item in res.json()["items"]]


def test_missing_filter_movies_and_series(client):
    login_as(client, Role.VIEWER)
    today = datetime.now(UTC).date()
    past = today - timedelta(days=5)
    future = today + timedelta(days=10)

    with _session(client) as db:
        m_missing = Title(
            type=TitleType.MOVIE,
            tmdb_id=1,
            name="Movie Missing",
            status=TitleStatus.APPROVED,
            added_at=BASE_TIME,
        )
        m_has_file = Title(
            type=TitleType.MOVIE,
            tmdb_id=2,
            name="Movie Present",
            status=TitleStatus.AVAILABLE,
            added_at=BASE_TIME,
        )
        m_has_file.files.append(MediaFile(path="/movies/present.mkv", size=1024))

        s_missing = Title(
            type=TitleType.SERIES,
            tmdb_id=3,
            name="Series Missing Aired",
            status=TitleStatus.DOWNLOADING,
            added_at=BASE_TIME,
        )
        s_missing_season = Season(season_number=1, monitored=True)
        s_missing_season.episodes.append(
            Episode(episode_number=1, name="Ep1", air_date=past, monitored=True)
        )
        s_missing.seasons.append(s_missing_season)

        s_unaired = Title(
            type=TitleType.SERIES,
            tmdb_id=4,
            name="Series Unaired Only",
            status=TitleStatus.APPROVED,
            added_at=BASE_TIME,
        )
        s_unaired_season = Season(season_number=1, monitored=True)
        s_unaired_season.episodes.append(
            Episode(episode_number=1, name="Ep1", air_date=future, monitored=True)
        )
        s_unaired.seasons.append(s_unaired_season)

        s_unmonitored = Title(
            type=TitleType.SERIES,
            tmdb_id=5,
            name="Series Unmonitored Only",
            status=TitleStatus.APPROVED,
            added_at=BASE_TIME,
        )
        s_unmonitored_season = Season(season_number=1, monitored=False)
        s_unmonitored_season.episodes.append(
            Episode(episode_number=1, name="Ep1", air_date=past, monitored=False)
        )
        s_unmonitored.seasons.append(s_unmonitored_season)

        s_complete = Title(
            type=TitleType.SERIES,
            tmdb_id=6,
            name="Series Complete",
            status=TitleStatus.AVAILABLE,
            added_at=BASE_TIME,
        )
        complete_file = MediaFile(path="/tv/complete/s01e01.mkv", size=2048)
        s_complete.files.append(complete_file)
        db.add_all([m_missing, m_has_file, s_missing, s_unaired, s_unmonitored, s_complete])
        db.flush()
        s_complete_season = Season(title_id=s_complete.id, season_number=1, monitored=True)
        s_complete_season.episodes.append(
            Episode(
                episode_number=1,
                name="Ep1",
                air_date=past,
                monitored=True,
                file_id=complete_file.id,
            )
        )
        db.add(s_complete_season)
        db.commit()

    assert _title_names(client, status="missing") == ["Movie Missing", "Series Missing Aired"]
    assert _title_names(client, status="missing", type="movie") == ["Movie Missing"]
    assert _title_names(client, status="missing", type="series") == ["Series Missing Aired"]


def test_requested_filter_and_desktop_backward_compat(client):
    user_id = login_as(client, Role.VIEWER)

    with _session(client) as db:
        legacy_req = Title(
            type=TitleType.MOVIE,
            tmdb_id=10,
            name="Legacy Requested",
            status=TitleStatus.REQUESTED,
            added_at=BASE_TIME,
        )
        open_req = Title(
            type=TitleType.MOVIE,
            tmdb_id=11,
            name="Open Request Approved",
            status=TitleStatus.APPROVED,
            added_at=BASE_TIME,
        )
        completed_req = Title(
            type=TitleType.MOVIE,
            tmdb_id=12,
            name="Completed Request",
            status=TitleStatus.AVAILABLE,
            added_at=BASE_TIME,
        )
        stale_open_on_available = Title(
            type=TitleType.MOVIE,
            tmdb_id=13,
            name="Available With Stale Request",
            status=TitleStatus.AVAILABLE,
            added_at=BASE_TIME,
        )
        manual_approved = Title(
            type=TitleType.MOVIE,
            tmdb_id=14,
            name="Manual Approved",
            status=TitleStatus.APPROVED,
            added_at=BASE_TIME,
        )
        dl_title = Title(
            type=TitleType.MOVIE,
            tmdb_id=15,
            name="Currently Downloading",
            status=TitleStatus.DOWNLOADING,
            added_at=BASE_TIME,
        )
        db.add_all(
            [
                legacy_req,
                open_req,
                completed_req,
                stale_open_on_available,
                manual_approved,
                dl_title,
            ]
        )
        db.flush()
        db.add_all(
            [
                MediaRequest(
                    user_id=user_id,
                    title_id=open_req.id,
                    status=RequestStatus.requested,
                    created_at=BASE_TIME,
                ),
                MediaRequest(
                    user_id=user_id,
                    title_id=completed_req.id,
                    status=RequestStatus.available,
                    created_at=BASE_TIME,
                ),
                MediaRequest(
                    user_id=user_id,
                    title_id=stale_open_on_available.id,
                    status=RequestStatus.requested,
                    created_at=BASE_TIME,
                ),
            ]
        )
        db.commit()

    assert _title_names(client, status="requested") == [
        "Legacy Requested",
        "Open Request Approved",
    ]
    assert _title_names(client, status="approved") == ["Manual Approved", "Open Request Approved"]
    assert _title_names(client, status="available") == [
        "Available With Stale Request",
        "Completed Request",
    ]
    assert _title_names(client, status="downloading") == ["Currently Downloading"]
    assert client.get(TITLES_URL, params={"status": "wanted"}).status_code == 422


@pytest.mark.parametrize("role", [Role.VIEWER, Role.REQUESTER, Role.MANAGER, Role.ADMIN])
def test_latest_activity_all_roles_and_sanitization(client, role):
    login_as(client, role, name=f"user_{role.value}")

    with _session(client) as db:
        # 1. Series with active download (wins over history) + sensitive fields
        s_dl = Title(
            type=TitleType.SERIES,
            tmdb_id=20,
            name="Active Series",
            status=TitleStatus.DOWNLOADING,
            added_at=BASE_TIME,
        )
        season = Season(season_number=1, monitored=True)
        ep = Episode(episode_number=2, name="Two", monitored=True)
        season.episodes.append(ep)
        s_dl.seasons.append(season)

        # 2. Movie with clamped over-1.0 download progress
        m_clamp = Title(
            type=TitleType.MOVIE,
            tmdb_id=21,
            name="Clamped Movie",
            status=TitleStatus.DOWNLOADING,
            added_at=BASE_TIME,
        )

        # 2b. Movie with clamped negative download progress
        m_neg = Title(
            type=TitleType.MOVIE,
            tmdb_id=24,
            name="Negative Progress Movie",
            status=TitleStatus.DOWNLOADING,
            added_at=BASE_TIME,
        )

        # 3. Movie with history events (grabbed newest, requested older)
        m_hist = Title(
            type=TitleType.MOVIE,
            tmdb_id=22,
            name="History Movie",
            status=TitleStatus.AVAILABLE,
            added_at=BASE_TIME,
        )

        # 4. Movie with no downloads and no history -> fallback to added
        m_plain = Title(
            type=TitleType.MOVIE,
            tmdb_id=23,
            name="Plain Movie",
            status=TitleStatus.APPROVED,
            added_at=BASE_TIME + timedelta(hours=1),
        )
        db.add_all([s_dl, m_clamp, m_neg, m_hist, m_plain])
        db.flush()

        dl = Download(
            title_id=s_dl.id,
            client_kind="qbittorrent",
            client_tag="SECRET-CLIENT-TAG",
            client_hash="SECRET-HASH",
            release_name="Secret.Release.1080p.WEB-DL-GRP",
            indexer_id=1,
            indexer_name="PrivateTrackerXYZ",
            size_bytes=1000,
            state="downloading",
            progress=0.42,
            error_kind="SECRET-ERR",
            grabbed_at=BASE_TIME + timedelta(hours=2),
            updated_at=BASE_TIME + timedelta(hours=3),
        )
        dl_clamp = Download(
            title_id=m_clamp.id,
            client_kind="qbittorrent",
            client_tag="TAG-CLAMP",
            release_name="Clamp.Release",
            indexer_id=1,
            indexer_name="TrackerABC",
            size_bytes=500,
            state="stalled",
            progress=1.75,
            grabbed_at=BASE_TIME + timedelta(hours=2),
            updated_at=BASE_TIME + timedelta(hours=2),
        )
        dl_neg = Download(
            title_id=m_neg.id,
            client_kind="qbittorrent",
            client_tag="TAG-NEG",
            release_name="Neg.Release",
            indexer_id=1,
            indexer_name="TrackerABC",
            size_bytes=500,
            state="downloading",
            progress=-0.25,
            grabbed_at=BASE_TIME + timedelta(hours=2),
            updated_at=BASE_TIME + timedelta(hours=2),
        )
        db.add_all([dl, dl_clamp, dl_neg])
        db.flush()
        db.add(DownloadEpisode(download_id=dl.id, episode_id=ep.id))

        db.add_all(
            [
                HistoryEvent(
                    title_id=s_dl.id,
                    type=HistoryEventType.GRABBED,
                    payload={
                        "release_name": "Secret.History.Release",
                        "indexer_name": "SecretIndexer",
                        "path": "/mnt/secret/file.mkv",
                    },
                    created_at=BASE_TIME + timedelta(hours=4),
                ),
                HistoryEvent(
                    title_id=m_hist.id,
                    type=HistoryEventType.REQUESTED,
                    payload={"user": "secret_user"},
                    created_at=BASE_TIME + timedelta(hours=1),
                ),
                HistoryEvent(
                    title_id=m_hist.id,
                    type=HistoryEventType.IMPORTED,
                    payload={
                        "path": "/srv/media/Movies/History.mkv",
                        "release_name": "Secret.Imported.Release",
                        "reason": "secret reason",
                        "episode_label": "S01E03",
                    },
                    created_at=BASE_TIME + timedelta(hours=5),
                ),
            ]
        )
        db.commit()

        ids = {
            "dl": s_dl.id,
            "clamp": m_clamp.id,
            "neg": m_neg.id,
            "hist": m_hist.id,
            "plain": m_plain.id,
        }

    # List endpoint omits latest_activity on items
    list_res = client.get(TITLES_URL)
    assert list_res.status_code == 200
    for item in list_res.json()["items"]:
        assert "latest_activity" not in item

    # Active download wins over newer history event, no secrets leaked
    res_dl = client.get(f"{TITLES_URL}/{ids['dl']}")
    assert res_dl.status_code == 200
    act_dl = res_dl.json()["latest_activity"]
    assert act_dl["kind"] == "downloading"
    assert act_dl["state"] == "downloading"
    assert act_dl["progress"] == pytest.approx(0.42)
    assert act_dl["episode_label"] == "S01E02"
    assert FORBIDDEN_ACTIVITY_KEYS.isdisjoint(act_dl.keys())
    serialized_dl = str(act_dl)
    for secret in (
        "SECRET-CLIENT-TAG",
        "SECRET-HASH",
        "Secret.Release",
        "PrivateTrackerXYZ",
        "SECRET-ERR",
        "/mnt/secret",
    ):
        assert secret not in serialized_dl

    # Over-1.0 progress clamps to 1.0
    res_clamp = client.get(f"{TITLES_URL}/{ids['clamp']}")
    assert res_clamp.status_code == 200
    act_clamp = res_clamp.json()["latest_activity"]
    assert act_clamp["kind"] == "downloading"
    assert act_clamp["state"] == "stalled"
    assert act_clamp["progress"] == pytest.approx(1.0)
    assert FORBIDDEN_ACTIVITY_KEYS.isdisjoint(act_clamp.keys())

    # Negative progress clamps to 0.0
    res_neg = client.get(f"{TITLES_URL}/{ids['neg']}")
    assert res_neg.status_code == 200
    act_neg = res_neg.json()["latest_activity"]
    assert act_neg["kind"] == "downloading"
    assert act_neg["state"] == "downloading"
    assert act_neg["progress"] == pytest.approx(0.0)
    assert FORBIDDEN_ACTIVITY_KEYS.isdisjoint(act_neg.keys())

    # History event when no active download exists
    res_hist = client.get(f"{TITLES_URL}/{ids['hist']}")
    assert res_hist.status_code == 200
    act_hist = res_hist.json()["latest_activity"]
    assert act_hist["kind"] == "imported"
    assert act_hist["progress"] is None
    assert act_hist["state"] is None
    assert act_hist["episode_label"] == "S01E03"
    assert FORBIDDEN_ACTIVITY_KEYS.isdisjoint(act_hist.keys())
    serialized_hist = str(act_hist)
    for secret in ("/srv/media", "Secret.Imported.Release", "secret reason", "secret_user"):
        assert secret not in serialized_hist

    # Fallback to added
    res_plain = client.get(f"{TITLES_URL}/{ids['plain']}")
    assert res_plain.status_code == 200
    act_plain = res_plain.json()["latest_activity"]
    assert act_plain["kind"] == "added"
    assert act_plain["progress"] is None
    assert act_plain["state"] is None
    assert act_plain["episode_label"] is None
    assert act_plain["at"].startswith("2026-12-01T13:00:00")
