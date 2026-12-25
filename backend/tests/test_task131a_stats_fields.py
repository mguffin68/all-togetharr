"""Task 131a: stats items carry kind, definition, privacy, protocol and category count."""

from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"


def login_as(client, role, name):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    r = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert r.status_code == 200


def seed_indexers(client, session):
    box = client.app.state.secret_box
    session.add(
        Indexer(
            name="Prowl",
            kind="torznab",
            base_url="https://p.example/api?apikey=SECRET123",
            api_key_encrypted=box.encrypt("k"),
            categories=[2000, 5000, 5040],
            priority=25,
            enabled=True,
        )
    )
    session.add(
        Indexer(
            name="1337x",
            kind="cardigann",
            definition_file="1337x",
            url="https://1337x.to/",
            settings_encrypted=box.encrypt("{}"),
            privacy="public",
            protocol="torrent",
            categories=[2000],
            priority=25,
            enabled=True,
        )
    )
    session.commit()


def get_stats(client):
    r = client.get("/api/v1/indexers/stats?days=7")
    assert r.status_code == 200
    items = {item["name"]: item for item in r.json()["items"]}
    return r, items


def test_manager_sees_full_indexer_fields(client, session):
    seed_indexers(client, session)
    login_as(client, Role.MANAGER, "Mgr")
    r, items = get_stats(client)

    prowl = items["Prowl"]
    assert prowl["kind"] == "torznab"
    assert prowl["definition_file"] is None
    assert prowl["url"] is None
    assert prowl["privacy"] is None
    assert prowl["protocol"] == "torrent"  # model default, as stored on the row
    assert prowl["category_count"] == 3

    x1337 = items["1337x"]
    assert x1337["kind"] == "cardigann"
    assert x1337["definition_file"] == "1337x"
    assert x1337["url"] == "https://1337x.to/"
    assert x1337["privacy"] == "public"
    assert x1337["category_count"] == 1


def test_no_secret_leaks(client, session):
    seed_indexers(client, session)
    login_as(client, Role.MANAGER, "Mgr")
    r = client.get("/api/v1/indexers/stats?days=7")
    assert r.status_code == 200

    for item in r.json()["items"]:
        for secret_key in (
            "api_key",
            "api_key_encrypted",
            "settings",
            "settings_encrypted",
            "base_url",
        ):
            assert secret_key not in item

    assert "api_key" not in r.text
    assert "settings" not in r.text
    assert "SECRET123" not in r.text
    assert "p.example" not in r.text

    # Neither ciphertext nor the plaintext key appears in the response.
    for idx in session.query(Indexer).all():
        if idx.api_key_encrypted:
            assert idx.api_key_encrypted not in r.text
    assert '"k"' not in r.text


def test_viewer_is_forbidden(client, session):
    seed_indexers(client, session)
    login_as(client, Role.VIEWER, "View")
    r = client.get("/api/v1/indexers/stats?days=7")
    assert r.status_code == 403
