import httpx

from all_togetharr.catalog.models import Title
from all_togetharr.catalog.series_refresh import refresh_series
from all_togetharr.metadata.tmdb import TmdbClient
from tests.test_task58a2_series_refresh import FakeTmdb, fixture, store_title


def handler_with_status(status):
    fake = FakeTmdb()

    def handler(request):
        if request.url.path == "/3/tv/1396":
            body = fixture("tv_1396.json")
            if status is None:
                body.pop("status", None)
            else:
                body["status"] = status
            return httpx.Response(200, json=body)
        return fake(request)

    return handler


def test_refresh_sets_status(session):
    title = store_title(session)
    fake = FakeTmdb()
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as client:
        refresh_series(session, client)
    session.commit()
    assert session.get(Title, title.id).series_status == "ended"


def test_refresh_updates_changed_status(session):
    title = store_title(session)
    title.series_status = "continuing"
    session.commit()
    with TmdbClient(
        "key", transport=httpx.MockTransport(handler_with_status("Ended"))
    ) as client:
        refresh_series(session, client)
    session.commit()
    assert session.get(Title, title.id).series_status == "ended"


def test_unknown_status_keeps_stored_value(session):
    title = store_title(session)
    title.series_status = "continuing"
    session.commit()
    with TmdbClient(
        "key", transport=httpx.MockTransport(handler_with_status(None))
    ) as client:
        refresh_series(session, client)
    session.commit()
    assert session.get(Title, title.id).series_status == "continuing"

    with TmdbClient(
        "key", transport=httpx.MockTransport(handler_with_status("Rumored"))
    ) as client:
        refresh_series(session, client)
    session.commit()
    assert session.get(Title, title.id).series_status == "continuing"


def test_counts_unchanged(session):
    store_title(session)
    fake = FakeTmdb()
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as client:
        counts = refresh_series(session, client)
    assert counts["checked"] == 1
    assert counts["failed"] == 0
