"""A change says whose page it was made on, and is refused when someone else is signed in (#156)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from all_togetharr.catalog.models import RootFolder, Title
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.main import create_app
from all_togetharr.media_server.models import MediaServer
from all_togetharr.metadata.tmdb import TitleDetails
from all_togetharr.platform.auth import linking
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.routes import get_jellyfin_auth, get_silo_auth
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.settings_store import SettingsStore
from all_togetharr.requests.models import MediaRequest

PASSWORD = "correct horse battery"
REFUSED = "Someone else is signed in now. Nothing was saved."
SILO_LINK = "/api/v1/auth/me/silo-link"
JELLYFIN_LINK = "/api/v1/auth/me/jellyfin-link"
REQUESTS = "/api/v1/requests"
SIGN_IN = {"username": "someone", "password": "secret"}
MOVIE = {"tmdb_id": 603, "type": "movie"}
CHANGES = [
    ("POST", SILO_LINK, SIGN_IN),
    ("POST", JELLYFIN_LINK, SIGN_IN),
    ("DELETE", SILO_LINK, None),
    ("DELETE", JELLYFIN_LINK, None),
    ("POST", REQUESTS, MOVIE),
]


class House:
    """The app with Ann and Bob, both linked to both media servers, and everything it sends out."""

    def __init__(self, client, monkeypatch, tmp_path):
        self.client = client
        self.outside = []
        app = client.app

        def media_server(base_url, username, password):
            self.outside.append((base_url, username))
            return "c" * 32, username, "new-token"

        class Tmdb:
            def details(_, tmdb_id, title_type):
                self.outside.append(("tmdb", tmdb_id))
                return TitleDetails(
                    tmdb_id=tmdb_id, type=title_type, name="The Matrix", year=1999,
                    overview="", poster_path=None, imdb_id=None, tvdb_id=None,
                    runtime_minutes=136, seasons=[], release_dates=None,
                )

        app.dependency_overrides[get_silo_auth] = lambda: media_server
        app.dependency_overrides[get_jellyfin_auth] = lambda: media_server
        app.dependency_overrides[get_tmdb_client] = Tmdb
        monkeypatch.setattr(
            linking, "sign_out_silo", lambda url, token: self.outside.append((url, token))
        )
        with app.state.session_factory() as db:
            for kind in ("silo", "jellyfin"):
                db.add(MediaServer(
                    kind=kind, base_url=f"http://{kind}.test", api_key_encrypted="key",
                    enabled=True, is_active=kind == "silo",
                ))
            folder = RootFolder(path=str(tmp_path))
            db.add(folder)
            db.flush()
            store = SettingsStore(db, app.state.secret_box)
            store.set("requests.movie_quality_profile_id", db.scalar(select(QualityProfile.id)))
            store.set("requests.movie_root_folder_id", folder.id)
            db.commit()
        self.ann = self.add("Ann", "a")
        self.bob = self.add("Bob", "b")

    def add(self, name, link, role=Role.REQUESTER):
        with self.client.app.state.session_factory() as db:
            user = create_user(
                db, name, role, password=PASSWORD,
                silo_user_id=link * 32, jellyfin_user_id=link * 32,
            )
            user.silo_token_encrypted = self.client.app.state.secret_box.encrypt(f"{name}-token")
            db.commit()
            return user.id

    def sign_in(self, name):
        answer = self.client.post(
            "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
        )
        assert answer.status_code == 200

    def send(self, change, page_user=None):
        method, path, body = change
        headers = {} if page_user is None else {"X-Page-User": str(page_user)}
        return self.client.request(method, path, json=body, headers=headers)

    def stored(self):
        with self.client.app.state.session_factory() as db:
            users = db.execute(select(
                User.name, User.silo_user_id, User.silo_token_encrypted,
                User.jellyfin_user_id, User.jellyfin_token_encrypted,
            ).order_by(User.id)).all()
            requests = db.scalars(select(MediaRequest.user_id)).all()
            return users, requests, db.scalar(select(func.count()).select_from(Title))


@pytest.fixture
def house(settings, monkeypatch, tmp_path):
    with TestClient(create_app(settings)) as client:
        yield House(client, monkeypatch, tmp_path)


@pytest.mark.parametrize("change", CHANGES, ids=lambda c: f"{c[0]} {c[1]}")
class TestChange:
    def test_from_the_page_of_someone_else_is_refused(self, house, change):
        """Another tab signed in Bob while Ann's page was still open."""
        house.sign_in("Ann")
        house.sign_in("Bob")
        before = house.stored()

        answer = house.send(change, house.ann)

        assert (answer.status_code, answer.json()["detail"]) == (409, REFUSED)
        assert house.stored() == before
        assert house.outside == []

    @pytest.mark.parametrize("named", [True, False])
    def test_works_with_the_right_user_and_with_none_named(self, house, change, named):
        house.sign_in("Bob")
        before = house.stored()

        answer = house.send(change, house.bob if named else None)

        assert answer.status_code in (200, 201), answer.text
        after = house.stored()
        assert after != before
        assert after[0][0] == before[0][0], "Ann's links stay"
        assert house.ann not in after[1]

    @pytest.mark.parametrize("value", ["", "0", "abc", "null", "1, 2"])
    def test_with_a_name_that_is_nobody_is_refused(self, house, change, value):
        house.sign_in("Bob")

        assert house.send(change, value).status_code == 409
        assert house.outside == []

    def test_signed_out_or_deleted_is_not_let_in_by_a_name(self, house, change):
        assert house.send(change, house.bob).status_code == 401
        house.sign_in("Bob")
        with house.client.app.state.session_factory() as db:
            db.execute(delete(User).where(User.id == house.bob))
            db.commit()

        assert house.send(change, house.bob).status_code == 401
        assert house.outside == []


def test_a_name_gives_no_role(house):
    root = house.add("Root", "d", Role.ADMIN)
    house.add("Vic", "e", Role.VIEWER)
    house.sign_in("Vic")

    assert house.send(("POST", REQUESTS, MOVIE)).status_code == 403
    assert house.send(("POST", REQUESTS, MOVIE), root).status_code == 409
    assert house.send(("GET", "/api/v1/users", None), root).status_code == 409
    assert house.outside == []


def test_a_lowered_role_counts_at_once(house):
    house.sign_in("Bob")
    with house.client.app.state.session_factory() as db:
        db.get(User, house.bob).role = Role.VIEWER
        db.commit()

    answer = house.send(("POST", REQUESTS, MOVIE), house.bob)

    assert (answer.status_code, answer.json()["detail"]) == (403, "Insufficient role")


def test_an_admin_still_changes_someone_else(house):
    root = house.add("Root", "d", Role.ADMIN)
    house.sign_in("Root")

    answer = house.send(
        ("PATCH", f"/api/v1/users/{house.ann}", {"silo_user_id": None}), root
    )

    assert (answer.status_code, answer.json()["silo_linked"]) == (200, False)
