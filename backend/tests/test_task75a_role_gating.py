"""Task 75a: tighten manager-only GET routes (backend).

Routes that were changed from VIEWER to MANAGER:
  - GET /api/v1/downloads
  - GET /api/v1/titles/{title_id}/history
  - GET /api/v1/titles/{title_id}/downloads
  - GET /api/v1/history
  - GET /api/v1/titles/{title_id}/wanted  (actually /wanted)
  - GET /api/v1/wanted/episodes
  - GET /api/v1/wanted/cutoff
  - GET /api/v1/health/checks

Routes kept at VIEWER:
  - GET /api/v1/titles
  - GET /api/v1/titles/{title_id}
  - GET /api/v1/titles/{title_id}/files
  - GET /api/v1/calendar
"""

import pytest

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"


def login_as(client, role, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def _create_movie(client):
    """Create a movie Title in the DB and return its id."""
    with client.app.state.session_factory() as db_session:
        t = Title(type=TitleType.MOVIE, tmdb_id=12345, name="Test Movie", year=2024)
        db_session.add(t)
        db_session.commit()
        return t.id


# Routes tightened to MANAGER (viewer and requester must get 403, manager gets 200)
MANAGER_URLS = [
    "/api/v1/downloads",
    "/api/v1/history",
    "/api/v1/titles/{title_id}/history",
    "/api/v1/titles/{title_id}/downloads",
    "/api/v1/wanted",
    "/api/v1/wanted/episodes",
    "/api/v1/wanted/cutoff?type=movie",
    "/api/v1/health/checks",
]

# Routes kept at VIEWER (viewer must get 200)
VIEWER_URLS = [
    "/api/v1/titles",
    "/api/v1/titles/{title_id}",
    "/api/v1/titles/{title_id}/files",
]


class TestManagerOnlyRoutes:
    """For tightened routes: viewer and requester get 403, manager gets 200."""

    @pytest.mark.parametrize("role", [Role.VIEWER, Role.REQUESTER])
    def test_viewer_and_requester_get_403(self, client, role):
        login_as(client, role)
        title_id = _create_movie(client)
        for url in MANAGER_URLS:
            path = url.format(title_id=title_id) if "{title_id}" in url else url
            response = client.get(path)
            assert response.status_code == 403, f"{url} should be 403 for {role.value}"

    @pytest.mark.parametrize("role", [Role.MANAGER])
    def test_manager_gets_200(self, client, role):
        login_as(client, role)
        title_id = _create_movie(client)
        for url in MANAGER_URLS:
            path = url.format(title_id=title_id) if "{title_id}" in url else url
            response = client.get(path)
            assert response.status_code == 200, f"{url} should be 200 for {role.value}"


class TestViewerKeptRoutes:
    """For kept-at-viewer routes: viewer must get 200."""

    @pytest.mark.parametrize("role", [Role.VIEWER])
    def test_viewer_gets_200(self, client, role):
        login_as(client, role)
        title_id = _create_movie(client)
        for url in VIEWER_URLS:
            path = url.format(title_id=title_id) if "{title_id}" in url else url
            response = client.get(path)
            assert response.status_code == 200, f"{url} should be 200 for {role.value}"
