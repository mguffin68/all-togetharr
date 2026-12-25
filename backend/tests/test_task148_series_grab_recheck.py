"""Task 148: series coverage for the post-fetch grab re-check (follow-up to #106).

grab_release re-runs _check_title_conflicts after the fetch (after db.refresh(title)),
before the download client's add. For series, an active Download linked through
DownloadEpisode to one of the release's episode_ids must raise
GrabConflict("S..E.. already has an active download").
"""

import uuid

import pytest
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Episode
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.fetch import FetchedRelease
from all_togetharr.downloads.grab import GrabConflict, grab_release
from all_togetharr.downloads.models import Download, DownloadEpisode
from tests.test_task61a1_series_grab import (  # noqa: F401
    client_config,
    db_session,
    indexer_encrypted,
    secret_box,
    series_title,
    user,
)


class RecordingClient:
    def __init__(self):
        self.added = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def ensure_category(self, name):
        pass

    def add(self, request):
        self.added.append(request)


def _episodes(session, title):
    return (
        session.query(Episode)
        .filter(Episode.title_id == title.id)
        .order_by(Episode.episode_number)
        .all()
    )


def _make_release(session, title, indexer, box, episode_id, guid):
    rel = Release(
        title_id=title.id,
        indexer_id=indexer.id,
        indexer_name="TestIndexer",
        guid=guid,
        name="Breaking Bad S01E01 1080p",
        size_bytes=1_000_000_000,
        seeders=10,
        accepted=True,
        rejections=[],
        flags=[],
        magnet_url=None,
        download_url_encrypted=box.encrypt("https://indexer.example.com/dl?apikey=***"),
        episode_ids=[episode_id],
        season_pack=False,
    )
    session.add(rel)
    session.commit()
    session.refresh(rel)
    return rel


def _rival_fetcher_for(session, title, indexer, episode_id, state="downloading"):
    def fetcher(url):
        other = sessionmaker(bind=session.get_bind())()
        dl = Download(
            title_id=title.id,
            client_kind="qbittorrent",
            client_tag=f"at-{uuid.uuid4().hex}",
            release_name="Rival",
            indexer_id=indexer.id,
            indexer_name="TestIndexer",
            size_bytes=1,
            state=state,
        )
        other.add(dl)
        other.flush()
        other.add(DownloadEpisode(download_id=dl.id, episode_id=episode_id))
        other.commit()
        other.close()
        return FetchedRelease(magnet="magnet:?xt=urn:btih:mine")

    return fetcher


def test_rival_same_episode_during_fetch_blocks_series_grab(
    db_session, series_title, indexer_encrypted, secret_box, user, client_config,  # noqa: F811
):
    e01_id = _episodes(db_session, series_title)[0].id
    rel = _make_release(
        db_session, series_title, indexer_encrypted, secret_box, e01_id, "guid-148-1"
    )
    client = RecordingClient()
    fetcher = _rival_fetcher_for(db_session, series_title, indexer_encrypted, e01_id)

    with pytest.raises(GrabConflict) as exc:
        grab_release(
            db_session,
            rel,
            user=user,
            secret_box=secret_box,
            client_factory=lambda u, k, p: client,
            fetcher=fetcher,
        )
    assert "S01E01 already has an active download" in str(exc.value)
    assert client.added == []

    fresh = sessionmaker(bind=db_session.get_bind())()
    try:
        count = fresh.query(Download).filter(Download.title_id == series_title.id).count()
    finally:
        fresh.close()
    assert count == 1


def test_rival_other_episode_during_fetch_does_not_block(
    db_session, series_title, indexer_encrypted, secret_box, user, client_config,  # noqa: F811
):
    episodes = _episodes(db_session, series_title)
    e01_id = episodes[0].id
    e02_id = episodes[1].id
    rel = _make_release(
        db_session, series_title, indexer_encrypted, secret_box, e01_id, "guid-148-2"
    )
    client = RecordingClient()
    fetcher = _rival_fetcher_for(db_session, series_title, indexer_encrypted, e02_id)

    result = grab_release(
        db_session,
        rel,
        user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        fetcher=fetcher,
    )
    download = result[0] if isinstance(result, tuple) else result
    assert isinstance(download, Download)
    assert len(client.added) == 1
    assert client.added[0].magnet == "magnet:?xt=urn:btih:mine"


def test_rival_finished_download_does_not_block(
    db_session, series_title, indexer_encrypted, secret_box, user, client_config,  # noqa: F811
):
    e01_id = _episodes(db_session, series_title)[0].id
    rel = _make_release(
        db_session, series_title, indexer_encrypted, secret_box, e01_id, "guid-148-3"
    )
    client = RecordingClient()
    fetcher = _rival_fetcher_for(
        db_session, series_title, indexer_encrypted, e01_id, state="completed"
    )

    result = grab_release(
        db_session,
        rel,
        user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        fetcher=fetcher,
    )
    download = result[0] if isinstance(result, tuple) else result
    assert isinstance(download, Download)
    assert len(client.added) == 1


def test_no_rival_series_grab_fetches_once(
    db_session, series_title, indexer_encrypted, secret_box, user, client_config,  # noqa: F811
):
    e01_id = _episodes(db_session, series_title)[0].id
    rel = _make_release(
        db_session, series_title, indexer_encrypted, secret_box, e01_id, "guid-148-4"
    )
    client = RecordingClient()
    calls = []

    def counting_fetcher(url):
        calls.append(url)
        return FetchedRelease(magnet="magnet:?xt=urn:btih:mine")

    result = grab_release(
        db_session,
        rel,
        user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        fetcher=counting_fetcher,
    )
    download = result[0] if isinstance(result, tuple) else result
    assert isinstance(download, Download)
    assert len(calls) == 1
    assert len(client.added) == 1