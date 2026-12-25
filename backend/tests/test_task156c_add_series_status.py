import httpx

from all_togetharr.catalog.models import TitleType
from all_togetharr.catalog.service import add_title
from tests.test_task12_tmdb import FakeTmdb, client_for


def _status_rewriter(status, base=None):
    """Handler that rewrites the /3/tv/1396 body's status, else delegates."""
    base = base or FakeTmdb()

    def handler(request):
        response = base(request)
        if request.url.path == "/3/tv/1396" and response.status_code == 200:
            body = response.json()
            body["status"] = status
            return httpx.Response(200, json=body)
        return response

    return handler


def test_add_series_stores_ended(session):
    title = add_title(session, client_for(FakeTmdb()), 1396, TitleType.SERIES)
    session.commit()
    assert title.series_status == "ended"
    session.expire_all()
    assert session.get(type(title), title.id).series_status == "ended"


def test_add_series_stores_continuing(session):
    handler = _status_rewriter("Returning Series")
    title = add_title(session, client_for(handler), 1396, TitleType.SERIES)
    session.commit()
    assert title.series_status == "continuing"


def test_add_series_unknown_status_is_none(session):
    handler = _status_rewriter("Rumored")
    title = add_title(session, client_for(handler), 1396, TitleType.SERIES)
    session.commit()
    assert title.series_status is None


def test_add_movie_has_no_series_status(session):
    title = add_title(session, client_for(FakeTmdb()), 603, TitleType.MOVIE)
    session.commit()
    assert title.series_status is None