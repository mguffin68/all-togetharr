"""Task 172a: list_titles treats page_size=0 as "no limit"."""

import pytest

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.catalog.service import list_titles


@pytest.fixture(autouse=True)
def _stop_job_runner(client):
    client.app.state.job_runner.stop()


@pytest.fixture
def db(client):
    with client.app.state.session_factory() as session:
        for i in (1, 2, 3):
            session.add(
                Title(
                    type=TitleType.MOVIE,
                    tmdb_id=i,
                    name=f"t{i}",
                    status=TitleStatus.APPROVED,
                )
            )
        session.commit()
        yield session


def test_page_size_zero_returns_every_match(db):
    titles, total = list_titles(db, page=1, page_size=0)
    assert total == 3
    assert len(titles) == 3


def test_page_size_zero_ignores_page(db):
    titles, total = list_titles(db, page=5, page_size=0)
    assert total == 3
    assert len(titles) == 3


def test_page_size_still_limits(db):
    titles, total = list_titles(db, page=2, page_size=2)
    assert total == 3
    assert len(titles) == 1