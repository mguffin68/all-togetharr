"""Stage 3 B8: media server settings, test, affected accounts and activate routes."""

import logging
import sqlite3

import pytest
from sqlalchemy import select

from all_togetharr.media_server import routes as routes_mod
from all_togetharr.media_server import sync as sync_mod
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.service import accounts_locked_out
from all_togetharr.platform.auth.models import AuthSource, Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job

MEDIA_URL = "/api/v1/media-server"
PASSWORD = "correct horse battery"
JF_KEY = "jellyfin-key-secret"
SILO_KEY = "sa_silo_key_secret"
SILO_URL = "http://silo.test:8098"
SILO_NATIVE = "http://silo.test:8090"
JF_URL = "http://jellyfin.test:8096"


class FakeClient:
    def __init__(self, version="12.1.0", error=None, on_system_info=None):
        self.version = version
        self.error = error
        self.on_system_info = on_system_info

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def system_info(self):
        if self.on_system_info is not None:
            self.on_system_info()
        if self.error is not None:
            raise self.error
        return self.version


def login_as(client, role=Role.ADMIN, name=None):
    if name is None:
        name = f"user-{role.value}"
    with client.app.state.session_factory() as db:
        create_user(db, name, role, password=PASSWORD)
        db.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200
    return name


def add_user(
    client,
    name,
    *,
    role=Role.REQUESTER,
    auth_source=AuthSource.OIDC,
    password_hash=None,
    silo_user_id=None,
    silo_token=None,
    jellyfin_user_id=None,
    jellyfin_token=None,
):
    with client.app.state.session_factory() as db:
        user = User(
            name=name,
            name_key=name.strip().casefold(),
            role=role,
            auth_source=auth_source,
            password_hash=password_hash,
            silo_user_id=silo_user_id,
            silo_token_encrypted=silo_token,
            jellyfin_user_id=jellyfin_user_id,
            jellyfin_token_encrypted=jellyfin_token,
        )
        db.add(user)
        db.commit()
        return user.id


def put_server(client, kind=None, **fields):
    params = {"kind": kind} if kind is not None else None
    return client.put(MEDIA_URL, params=params, json=fields)


def silo_fields(**overrides):
    fields = {
        "base_url": SILO_URL,
        "native_url": SILO_NATIVE,
        "api_key": SILO_KEY,
    }
    fields.update(overrides)
    return fields


def get_server_row(client, kind):
    with client.app.state.session_factory() as db:
        return db.scalar(select(MediaServer).where(MediaServer.kind == kind))


def get_user_row(client, user_id):
    with client.app.state.session_factory() as db:
        return db.get(User, user_id)


# ---------------------------------------------------------------------------
# Admin only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [Role.MANAGER, Role.REQUESTER, Role.VIEWER])
def test_non_admin_roles_refused_on_every_route(client, role):
    login_as(client, role)
    endpoints = [
        ("GET", MEDIA_URL, None),
        ("PUT", MEDIA_URL, {"base_url": JF_URL, "api_key": JF_KEY}),
        ("DELETE", MEDIA_URL, None),
        ("POST", f"{MEDIA_URL}/test", None),
        ("GET", f"{MEDIA_URL}/servers", None),
        ("GET", f"{MEDIA_URL}/jellyfin/affected-accounts", None),
        ("GET", f"{MEDIA_URL}/silo/affected-accounts", None),
        (
            "POST",
            f"{MEDIA_URL}/jellyfin/activate",
            {"confirmed_account_ids": []},
        ),
        (
            "POST",
            f"{MEDIA_URL}/silo/activate",
            {"confirmed_account_ids": []},
        ),
    ]
    for method, url, body in endpoints:
        response = client.request(method, url, json=body)
        assert response.status_code == 403, (method, url, response.text)


# ---------------------------------------------------------------------------
# Save, get, list, delete and response shape
# ---------------------------------------------------------------------------


def test_put_get_list_delete_round_trip_and_shapes(client):
    login_as(client)

    resp = put_server(
        client,
        base_url=JF_URL,
        api_key=JF_KEY,
        path_mappings=[{"app_path": "/movies/", "jellyfin_path": "/data/media/movies/"}],
        public_url="https://jf.public.test/",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "id": body["id"],
        "kind": "jellyfin",
        "base_url": JF_URL,
        "has_api_key": True,
        "enabled": True,
        "path_mappings": [{"app_path": "/movies", "jellyfin_path": "/data/media/movies"}],
        "public_url": "https://jf.public.test",
        "is_active": True,
        "native_url": None,
    }

    resp = client.get(MEDIA_URL)
    assert resp.status_code == 200
    assert resp.json() == body

    resp = put_server(
        client,
        "silo",
        **silo_fields(native_url=f"{SILO_NATIVE}/"),
    )
    assert resp.status_code == 200
    silo_body = resp.json()
    assert silo_body["kind"] == "silo"
    assert silo_body["is_active"] is False
    assert silo_body["native_url"] == SILO_NATIVE
    assert silo_body["has_api_key"] is True

    resp = client.get(MEDIA_URL, params={"kind": "silo"})
    assert resp.status_code == 200
    assert resp.json() == silo_body

    resp = client.get(f"{MEDIA_URL}/servers")
    assert resp.status_code == 200
    servers = resp.json()
    assert [row["kind"] for row in servers] == ["jellyfin", "silo"]
    assert [row["is_active"] for row in servers] == [True, False]
    assert servers[0] == body
    assert servers[1] == silo_body

    # Without kind, GET is still the active server.
    assert client.get(MEDIA_URL).json()["kind"] == "jellyfin"

    assert client.delete(MEDIA_URL, params={"kind": "silo"}).status_code == 204
    assert client.get(MEDIA_URL, params={"kind": "silo"}).status_code == 404
    assert client.get(MEDIA_URL).json()["kind"] == "jellyfin"

    assert client.delete(MEDIA_URL).status_code == 204
    assert client.get(MEDIA_URL).status_code == 404
    assert client.get(f"{MEDIA_URL}/servers").json() == []


def test_invalid_kind_query_and_missing_kinded_rows_404(client):
    login_as(client)
    assert client.get(MEDIA_URL, params={"kind": "plex"}).status_code == 422
    assert client.get(MEDIA_URL, params={"kind": "silo"}).status_code == 404
    assert client.delete(MEDIA_URL, params={"kind": "silo"}).status_code == 404
    assert client.post(f"{MEDIA_URL}/test", params={"kind": "silo"}).status_code == 404


# ---------------------------------------------------------------------------
# native_url rules
# ---------------------------------------------------------------------------


def test_put_native_url_required_for_silo_and_refused_for_jellyfin(client):
    login_as(client)

    resp = put_server(client, "silo", base_url=SILO_URL, api_key=SILO_KEY)
    assert resp.status_code == 422
    resp = put_server(
        client,
        "silo",
        base_url=SILO_URL,
        native_url=None,
        api_key=SILO_KEY,
    )
    assert resp.status_code == 422
    resp = put_server(
        client,
        "silo",
        base_url=SILO_URL,
        native_url="ftp://silo.test:8090",
        api_key=SILO_KEY,
    )
    assert resp.status_code == 422
    resp = put_server(
        client,
        "silo",
        base_url=SILO_URL,
        native_url="silo.test:8090",
        api_key=SILO_KEY,
    )
    assert resp.status_code == 422
    assert client.get(MEDIA_URL, params={"kind": "silo"}).status_code == 404

    resp = put_server(client, "silo", **silo_fields(native_url=f"{SILO_NATIVE}/"))
    assert resp.status_code == 200
    assert resp.json()["native_url"] == SILO_NATIVE

    # Omitting native_url on an update keeps the saved value.
    resp = put_server(client, "silo", base_url=SILO_URL)
    assert resp.status_code == 200
    assert resp.json()["native_url"] == SILO_NATIVE
    # Explicitly clearing it is refused for Silo.
    resp = put_server(client, "silo", base_url=SILO_URL, native_url=None)
    assert resp.status_code == 422
    assert client.get(MEDIA_URL, params={"kind": "silo"}).json()["native_url"] == (SILO_NATIVE)

    resp = put_server(
        client,
        base_url=JF_URL,
        api_key=JF_KEY,
        native_url=SILO_NATIVE,
    )
    assert resp.status_code == 422
    resp = put_server(
        client,
        "jellyfin",
        base_url=JF_URL,
        api_key=JF_KEY,
        native_url=SILO_NATIVE,
    )
    assert resp.status_code == 422

    resp = put_server(client, base_url=JF_URL, api_key=JF_KEY)
    assert resp.status_code == 200
    assert resp.json()["native_url"] is None


# ---------------------------------------------------------------------------
# Active server rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "first_kind,second_kind",
    [("jellyfin", "silo"), ("silo", "jellyfin")],
)
def test_first_saved_server_is_active_and_saving_never_switches(client, first_kind, second_kind):
    login_as(client)

    def fields_for(kind):
        if kind == "silo":
            return "silo", silo_fields()
        return "jellyfin", {"base_url": JF_URL, "api_key": JF_KEY}

    kind, fields = fields_for(first_kind)
    resp = put_server(client, kind, **fields)
    assert resp.status_code == 200
    assert resp.json()["is_active"] is True

    kind, fields = fields_for(second_kind)
    resp = put_server(client, kind, **fields)
    assert resp.status_code == 200
    assert resp.json()["is_active"] is False

    # Updating either saved server never changes which one is active.
    resp = put_server(client, kind, **{**fields, "enabled": False})
    assert resp.status_code == 200
    assert resp.json()["is_active"] is False

    first_kind_again, first_fields = fields_for(first_kind)
    resp = put_server(client, first_kind_again, **{**first_fields, "path_mappings": []})
    assert resp.status_code == 200
    assert resp.json()["is_active"] is True

    active = client.get(MEDIA_URL).json()
    assert active["kind"] == first_kind
    servers = client.get(f"{MEDIA_URL}/servers").json()
    assert {row["kind"]: row["is_active"] for row in servers} == {
        first_kind: True,
        second_kind: False,
    }


# ---------------------------------------------------------------------------
# Host changes and tokens
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "new_base_url",
    [
        "https://silo.test:8098",
        "http://other.test:8098",
        "http://silo.test:8099",
    ],
)
def test_silo_host_change_clears_only_silo_tokens_and_requires_new_key(client, new_base_url):
    login_as(client)
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    box = client.app.state.secret_box
    alice_id = add_user(
        client,
        "Alice",
        auth_source=AuthSource.SILO,
        silo_user_id="same-id",
        silo_token=box.encrypt("alice-silo-token"),
        jellyfin_user_id="same-id",
        jellyfin_token=box.encrypt("alice-jelly-token"),
    )
    bob_id = add_user(
        client,
        "Bob",
        auth_source=AuthSource.SILO,
        silo_user_id="bob-id",
        silo_token=box.encrypt("bob-silo-token"),
    )
    before = get_server_row(client, "silo")
    encrypted_key_before = before.api_key_encrypted
    encrypted_jelly_token = get_user_row(client, alice_id).jellyfin_token_encrypted

    refused = put_server(
        client,
        "silo",
        base_url=new_base_url,
        native_url=SILO_NATIVE,
    )
    assert refused.status_code == 422
    assert SILO_KEY not in refused.text
    unchanged = get_server_row(client, "silo")
    assert unchanged.base_url == SILO_URL
    assert unchanged.api_key_encrypted == encrypted_key_before
    assert get_user_row(client, alice_id).silo_token_encrypted is not None
    assert get_user_row(client, bob_id).silo_token_encrypted is not None

    new_key = "sa_new_key_after_host_change"
    resp = put_server(
        client,
        "silo",
        base_url=new_base_url,
        native_url=SILO_NATIVE,
        api_key=new_key,
    )
    assert resp.status_code == 200
    assert SILO_KEY not in resp.text
    assert new_key not in resp.text
    body = resp.json()
    assert body["base_url"] == new_base_url
    assert body["is_active"] is True
    assert body["has_api_key"] is True

    alice = get_user_row(client, alice_id)
    bob = get_user_row(client, bob_id)
    assert alice.silo_token_encrypted is None
    assert bob.silo_token_encrypted is None
    assert alice.silo_user_id == "same-id"
    assert bob.silo_user_id == "bob-id"
    assert alice.jellyfin_token_encrypted == encrypted_jelly_token
    assert alice.jellyfin_user_id == "same-id"


def test_silo_path_native_or_public_url_change_keeps_tokens_and_key(client):
    login_as(client)
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    box = client.app.state.secret_box
    user_id = add_user(
        client,
        "Alice",
        auth_source=AuthSource.SILO,
        silo_user_id="alice-id",
        silo_token=box.encrypt("alice-silo-token"),
    )
    encrypted_key = get_server_row(client, "silo").api_key_encrypted
    encrypted_token = get_user_row(client, user_id).silo_token_encrypted

    for updates in [
        {"base_url": f"{SILO_URL}/prefix"},
        {"base_url": "http://SILO.TEST:8098"},
        {"base_url": SILO_URL, "native_url": f"{SILO_NATIVE}/prefix"},
        {"base_url": SILO_URL, "public_url": "https://silo.public.test"},
        {
            "base_url": SILO_URL,
            "path_mappings": [{"app_path": "/movies", "jellyfin_path": "/mnt/media/movies"}],
        },
    ]:
        resp = put_server(client, "silo", **updates)
        assert resp.status_code == 200, (updates, resp.text)
        row = get_server_row(client, "silo")
        assert row.api_key_encrypted == encrypted_key
        assert get_user_row(client, user_id).silo_token_encrypted == encrypted_token


@pytest.mark.parametrize(
    "new_native_url",
    [
        "http://new-native.test:8090",
        "http://silo.test:8091",
        "https://silo.test:8090",
    ],
)
def test_silo_native_host_change_requires_new_key_and_keeps_tokens(
    client, new_native_url
):
    login_as(client)
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    box = client.app.state.secret_box
    user_id = add_user(
        client,
        "Alice",
        auth_source=AuthSource.SILO,
        silo_user_id="alice-id",
        silo_token=box.encrypt("alice-silo-token"),
    )
    encrypted_key = get_server_row(client, "silo").api_key_encrypted
    encrypted_token = get_user_row(client, user_id).silo_token_encrypted

    refused = put_server(
        client,
        "silo",
        base_url=SILO_URL,
        native_url=new_native_url,
    )
    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "api_key must be provided when the Silo address host changes"
    )
    unchanged = get_server_row(client, "silo")
    assert unchanged.native_url == SILO_NATIVE
    assert unchanged.api_key_encrypted == encrypted_key
    assert get_user_row(client, user_id).silo_token_encrypted == encrypted_token

    new_key = "sa_new_key_after_native_host_change"
    changed = put_server(
        client,
        "silo",
        base_url=SILO_URL,
        native_url=new_native_url,
        api_key=new_key,
    )
    assert changed.status_code == 200
    assert changed.json()["native_url"] == new_native_url
    assert new_key not in changed.text
    row = get_server_row(client, "silo")
    assert row.api_key_encrypted != encrypted_key
    assert row.base_url == SILO_URL
    assert get_user_row(client, user_id).silo_token_encrypted == encrypted_token


def test_silo_missing_saved_native_host_requires_key(client):
    login_as(client)
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    with client.app.state.session_factory() as db:
        row = db.scalar(select(MediaServer).where(MediaServer.kind == "silo"))
        row.native_url = None
        db.commit()

    refused = put_server(
        client,
        "silo",
        base_url=SILO_URL,
        native_url="http://silo.test:8090",
    )
    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "api_key must be provided when the Silo address host changes"
    )
    assert get_server_row(client, "silo").native_url is None

    saved = put_server(
        client,
        "silo",
        base_url=SILO_URL,
        native_url="http://silo.test:8090",
        api_key=SILO_KEY,
    )
    assert saved.status_code == 200
    assert saved.json()["native_url"] == "http://silo.test:8090"


def test_jellyfin_host_change_keeps_key_and_tokens(client):
    login_as(client)
    assert put_server(client, base_url=JF_URL, api_key=JF_KEY).status_code == 200
    box = client.app.state.secret_box
    user_id = add_user(
        client,
        "Alice",
        auth_source=AuthSource.JELLYFIN,
        jellyfin_user_id="alice-jf",
        jellyfin_token=box.encrypt("alice-jf-token"),
        silo_user_id="alice-silo",
        silo_token=box.encrypt("alice-silo-token"),
    )
    encrypted_key = get_server_row(client, "jellyfin").api_key_encrypted
    resp = put_server(client, base_url="http://other-jf.test:8096")
    assert resp.status_code == 200
    row = get_server_row(client, "jellyfin")
    assert row.base_url == "http://other-jf.test:8096"
    assert row.api_key_encrypted == encrypted_key
    user = get_user_row(client, user_id)
    assert user.jellyfin_token_encrypted is not None
    assert user.silo_token_encrypted is not None


def test_delete_silo_clears_silo_tokens_and_keeps_ids_and_jellyfin_tokens(client):
    login_as(client)
    assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    box = client.app.state.secret_box
    alice_id = add_user(
        client,
        "Alice",
        auth_source=AuthSource.SILO,
        silo_user_id="same-id",
        silo_token=box.encrypt("alice-silo-token"),
        jellyfin_user_id="same-id",
        jellyfin_token=box.encrypt("alice-jelly-token"),
    )
    encrypted_jelly_token = get_user_row(client, alice_id).jellyfin_token_encrypted

    # Delete the inactive Silo server with an explicit kind.
    assert client.delete(MEDIA_URL, params={"kind": "silo"}).status_code == 204
    assert get_server_row(client, "silo") is None
    alice = get_user_row(client, alice_id)
    assert alice.silo_token_encrypted is None
    assert alice.silo_user_id == "same-id"
    assert alice.jellyfin_token_encrypted == encrypted_jelly_token
    assert client.get(MEDIA_URL).json()["kind"] == "jellyfin"

    # Make Silo active again and delete it with no kind (active server).
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    with client.app.state.session_factory() as db:
        row = db.scalar(select(MediaServer).where(MediaServer.kind == "jellyfin"))
        row.is_active = False
        db.flush()
        silo = db.scalar(select(MediaServer).where(MediaServer.kind == "silo"))
        silo.is_active = True
        db.commit()
    with client.app.state.session_factory() as db:
        user = db.get(User, alice_id)
        user.silo_token_encrypted = box.encrypt("alice-silo-token-2")
        db.commit()
    assert client.delete(MEDIA_URL).status_code == 204
    assert get_server_row(client, "silo") is None
    alice = get_user_row(client, alice_id)
    assert alice.silo_token_encrypted is None
    assert alice.silo_user_id == "same-id"


def test_delete_jellyfin_leaves_tokens_untouched(client):
    login_as(client)
    assert put_server(client, base_url=JF_URL, api_key=JF_KEY).status_code == 200
    box = client.app.state.secret_box
    user_id = add_user(
        client,
        "Alice",
        auth_source=AuthSource.JELLYFIN,
        jellyfin_user_id="alice-jf",
        jellyfin_token=box.encrypt("alice-jf-token"),
        silo_user_id="alice-silo",
        silo_token=box.encrypt("alice-silo-token"),
    )
    encrypted_jf = get_user_row(client, user_id).jellyfin_token_encrypted
    encrypted_silo = get_user_row(client, user_id).silo_token_encrypted
    assert client.delete(MEDIA_URL).status_code == 204
    user = get_user_row(client, user_id)
    assert user.jellyfin_token_encrypted == encrypted_jf
    assert user.silo_token_encrypted == encrypted_silo


# ---------------------------------------------------------------------------
# Calls without kind keep old behaviour
# ---------------------------------------------------------------------------


def test_old_calls_without_kind_mean_active_except_put_jellyfin(client, monkeypatch):
    login_as(client)
    assert put_server(client, "silo", **silo_fields()).status_code == 200

    # PUT without kind still saves a Jellyfin row, now inactive.
    resp = client.put(MEDIA_URL, json={"base_url": JF_URL, "api_key": JF_KEY})
    assert resp.status_code == 200
    assert resp.json()["kind"] == "jellyfin"
    assert resp.json()["is_active"] is False

    # GET without kind returns the active Silo server.
    assert client.get(MEDIA_URL).json()["kind"] == "silo"
    assert client.get(MEDIA_URL, params={"kind": "jellyfin"}).json()["kind"] == "jellyfin"

    calls = []

    def factory(server, api_key):
        calls.append((server.kind, server.base_url))
        return FakeClient(version="ok")

    monkeypatch.setattr(routes_mod, "build_client", factory)
    resp = client.post(f"{MEDIA_URL}/test")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "version": "ok", "error_kind": None}
    assert calls == [("silo", SILO_URL)]
    assert get_server_row(client, "silo").last_success_at is not None
    assert get_server_row(client, "jellyfin").last_success_at is None

    resp = client.post(f"{MEDIA_URL}/test", params={"kind": "jellyfin"})
    assert resp.status_code == 200
    assert calls[-1] == ("jellyfin", JF_URL)

    # DELETE without kind deletes the active Silo server; Jellyfin remains.
    assert client.delete(MEDIA_URL).status_code == 204
    assert get_server_row(client, "silo") is None
    assert get_server_row(client, "jellyfin") is not None
    assert client.get(MEDIA_URL).status_code == 404
    assert client.get(MEDIA_URL, params={"kind": "jellyfin"}).status_code == 200


# ---------------------------------------------------------------------------
# POST /test
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("error_kind", ["not_silo", "key_scope"])
def test_test_endpoint_uses_build_client_records_only_tested_and_passes_kinds(
    client, monkeypatch, error_kind
):
    login_as(client)
    assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    assert put_server(client, "silo", **silo_fields()).status_code == 200

    calls = []
    failure = {"error": None}

    def factory(server, api_key):
        calls.append((server.kind, server.base_url, api_key))
        return FakeClient(version="12.1.0", error=failure["error"])

    monkeypatch.setattr(routes_mod, "build_client", factory)

    resp = client.post(f"{MEDIA_URL}/test", params={"kind": "silo"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "version": "12.1.0", "error_kind": None}
    assert calls == [("silo", SILO_URL, SILO_KEY)]
    silo = get_server_row(client, "silo")
    jellyfin = get_server_row(client, "jellyfin")
    assert silo.last_success_at is not None
    assert silo.last_error_kind is None
    assert jellyfin.last_success_at is None
    assert jellyfin.last_error_kind is None
    assert jellyfin.consecutive_failures == 0

    failure["error"] = JellyfinError(error_kind)
    resp = client.post(f"{MEDIA_URL}/test", params={"kind": "silo"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": False, "version": None, "error_kind": error_kind}
    silo = get_server_row(client, "silo")
    jellyfin = get_server_row(client, "jellyfin")
    assert silo.last_error_kind == error_kind
    assert silo.consecutive_failures >= 1
    assert jellyfin.last_success_at is None
    assert jellyfin.last_error_kind is None
    assert jellyfin.consecutive_failures == 0


def test_test_endpoint_decrypt_failure_only_records_tested_server(client):
    login_as(client)
    assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    with client.app.state.session_factory() as db:
        row = db.scalar(select(MediaServer).where(MediaServer.kind == "silo"))
        row.api_key_encrypted = "not-decryptable"
        db.commit()

    resp = client.post(f"{MEDIA_URL}/test", params={"kind": "silo"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": False, "version": None, "error_kind": "unauthorized"}
    silo = get_server_row(client, "silo")
    jellyfin = get_server_row(client, "jellyfin")
    assert silo.last_error_kind == "unauthorized"
    assert silo.consecutive_failures == 1
    assert jellyfin.last_error_kind is None
    assert jellyfin.consecutive_failures == 0


# ---------------------------------------------------------------------------
# Affected accounts
# ---------------------------------------------------------------------------


def test_affected_accounts_lists_locked_out_and_admin_can_sign_in(client):
    login_as(client)
    alice_id = add_user(client, "Alice No Link", auth_source=AuthSource.OIDC)
    bob_id = add_user(
        client,
        "Bob Silo Linked",
        auth_source=AuthSource.SILO,
        silo_user_id="bob-silo",
    )
    add_user(
        client,
        "Carol Password",
        auth_source=AuthSource.LOCAL,
        password_hash="hash-carol",
    )
    dave_id = add_user(
        client,
        "Dave Jellyfin Linked",
        auth_source=AuthSource.JELLYFIN,
        jellyfin_user_id="dave-jf",
    )

    resp = client.get(f"{MEDIA_URL}/jellyfin/affected-accounts")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "accounts": [
            {"id": alice_id, "name": "Alice No Link"},
            {"id": bob_id, "name": "Bob Silo Linked"},
        ],
        "admin_can_sign_in": True,
    }

    resp = client.get(f"{MEDIA_URL}/silo/affected-accounts")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "accounts": [
            {"id": alice_id, "name": "Alice No Link"},
            {"id": dave_id, "name": "Dave Jellyfin Linked"},
        ],
        "admin_can_sign_in": True,
    }

    # Remove the only admin's password and any link to the target kind.
    with client.app.state.session_factory() as db:
        admin = db.scalar(select(User).where(User.name == "user-admin"))
        admin.password_hash = None
        admin.auth_source = AuthSource.OIDC
        db.commit()
        admin_id = admin.id

    resp = client.get(f"{MEDIA_URL}/silo/affected-accounts")
    assert resp.status_code == 200
    body = resp.json()
    assert body["admin_can_sign_in"] is False
    assert {"id": admin_id, "name": "user-admin"} in body["accounts"]


# ---------------------------------------------------------------------------
# Activate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "start_kind,new_kind",
    [("jellyfin", "silo"), ("silo", "jellyfin")],
)
def test_activate_tests_connection_switches_returns_server_and_clears_cache(
    client, monkeypatch, start_kind, new_kind
):
    login_as(client)
    if start_kind == "jellyfin":
        assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
        assert put_server(client, "silo", **silo_fields()).status_code == 200
    else:
        assert put_server(client, "silo", **silo_fields()).status_code == 200
        assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    locked_id = add_user(client, "Locked Person", auth_source=AuthSource.OIDC)
    with client.app.state.session_factory() as db:
        confirmed = [user.id for user in accounts_locked_out(db, new_kind)]
    assert confirmed == [locked_id]

    calls = []

    def factory(server, api_key):
        calls.append((server.kind, server.base_url, api_key))
        return FakeClient(version="12.1.0")

    cache_cleared = []
    monkeypatch.setattr(routes_mod, "build_client", factory)
    monkeypatch.setattr(routes_mod, "clear_cache", lambda: cache_cleared.append(True))

    resp = client.post(
        f"{MEDIA_URL}/{new_kind}/activate",
        json={"confirmed_account_ids": confirmed},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["kind"] == new_kind
    assert body["is_active"] is True
    assert body["has_api_key"] is True
    assert body["native_url"] == (SILO_NATIVE if new_kind == "silo" else None)
    assert calls == [
        (
            new_kind,
            SILO_URL if new_kind == "silo" else JF_URL,
            SILO_KEY if new_kind == "silo" else JF_KEY,
        )
    ]
    assert cache_cleared == [True]
    active = client.get(MEDIA_URL).json()
    assert active["kind"] == new_kind
    assert get_server_row(client, start_kind).is_active is False
    assert get_server_row(client, new_kind).is_active is True
    with client.app.state.session_factory() as db:
        assert db.query(Job).filter_by(name="jellyfin_sync").count() == 1


def test_activate_not_saved_is_404(client):
    login_as(client)
    resp = client.post(f"{MEDIA_URL}/silo/activate", json={"confirmed_account_ids": []})
    assert resp.status_code == 404


def test_activate_disabled_server_is_409_without_contacting_it(client, monkeypatch):
    login_as(client)
    assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    assert put_server(client, "silo", **silo_fields(enabled=False)).status_code == 200

    def factory(server, api_key):
        pytest.fail("disabled server must not be contacted")

    monkeypatch.setattr(routes_mod, "build_client", factory)
    resp = client.post(f"{MEDIA_URL}/silo/activate", json={"confirmed_account_ids": []})
    assert resp.status_code == 409
    assert resp.json()["code"] == routes_mod.SERVER_DISABLED_CODE
    assert client.get(MEDIA_URL).json()["kind"] == "jellyfin"


def test_activate_no_admin_left_is_409(client, monkeypatch):
    login_as(client)
    assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    with client.app.state.session_factory() as db:
        admin = db.scalar(select(User).where(User.name == "user-admin"))
        admin.password_hash = None
        admin.auth_source = AuthSource.OIDC
        db.commit()
        admin_id = admin.id
        confirmed = [user.id for user in accounts_locked_out(db, "silo")]
    assert confirmed == [admin_id]

    monkeypatch.setattr(
        routes_mod, "build_client", lambda server, key: FakeClient(version="12.1.0")
    )
    resp = client.post(
        f"{MEDIA_URL}/silo/activate",
        json={"confirmed_account_ids": confirmed},
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == routes_mod.NO_ADMIN_LEFT_CODE
    assert client.get(MEDIA_URL).json()["kind"] == "jellyfin"


def test_activate_changed_locked_out_list_is_409_with_new_list(client, monkeypatch):
    login_as(client)
    assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    monkeypatch.setattr(
        routes_mod, "build_client", lambda server, key: FakeClient(version="12.1.0")
    )

    with client.app.state.session_factory() as db:
        confirmed = [user.id for user in accounts_locked_out(db, "silo")]
    assert confirmed == []
    new_id = add_user(client, "Newly Locked Out", auth_source=AuthSource.OIDC)

    resp = client.post(
        f"{MEDIA_URL}/silo/activate",
        json={"confirmed_account_ids": confirmed},
    )
    assert resp.status_code == 409
    body = resp.json()
    assert body["code"] == routes_mod.ACCOUNTS_CHANGED_CODE
    assert body["accounts"] == [{"id": new_id, "name": "Newly Locked Out"}]
    assert client.get(MEDIA_URL).json()["kind"] == "jellyfin"
    with client.app.state.session_factory() as db:
        assert db.query(Job).count() == 0


def test_activation_conflict_codes_are_distinct():
    codes = {
        routes_mod.SERVER_DISABLED_CODE,
        routes_mod.SERVER_CHANGED_CODE,
        routes_mod.NO_ADMIN_LEFT_CODE,
        routes_mod.ACCOUNTS_CHANGED_CODE,
    }
    assert len(codes) == 4
    assert all(isinstance(code, str) and code for code in codes)


def test_activate_server_edited_after_test_is_409_and_test_holds_no_lock(client, monkeypatch):
    login_as(client)
    assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    db_path = client.app.state.engine.url.database
    edited = {"ok": False}

    def edit_during_test():
        connection = sqlite3.connect(db_path, timeout=0, isolation_level=None)
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE media_servers SET public_url = ? WHERE kind = ?",
                ("http://edited-during-test.test", "silo"),
            )
            connection.execute("COMMIT")
            edited["ok"] = True
        finally:
            connection.close()

    monkeypatch.setattr(
        routes_mod,
        "build_client",
        lambda server, key: FakeClient(version="12.1.0", on_system_info=edit_during_test),
    )
    resp = client.post(f"{MEDIA_URL}/silo/activate", json={"confirmed_account_ids": []})
    assert edited["ok"] is True
    assert resp.status_code == 409
    body = resp.json()
    assert body["code"] == routes_mod.SERVER_CHANGED_CODE
    assert client.get(MEDIA_URL).json()["kind"] == "jellyfin"
    with client.app.state.session_factory() as db:
        assert db.query(Job).count() == 0


def test_activate_connection_failure_is_502_with_error_kind_and_changes_nothing(
    client, monkeypatch
):
    login_as(client)
    assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    monkeypatch.setattr(
        routes_mod,
        "build_client",
        lambda server, key: FakeClient(error=JellyfinError("not_silo")),
    )
    resp = client.post(f"{MEDIA_URL}/silo/activate", json={"confirmed_account_ids": []})
    assert resp.status_code == 502
    body = resp.json()
    assert body["error_kind"] == "not_silo"
    assert body["detail"] == "not_silo"
    assert client.get(MEDIA_URL).json()["kind"] == "jellyfin"
    silo = get_server_row(client, "silo")
    jellyfin = get_server_row(client, "jellyfin")
    assert silo.last_error_kind == "not_silo"
    assert silo.consecutive_failures == 1
    assert jellyfin.last_error_kind is None
    assert jellyfin.consecutive_failures == 0
    with client.app.state.session_factory() as db:
        assert db.query(Job).count() == 0


# ---------------------------------------------------------------------------
# Key never returned or logged
# ---------------------------------------------------------------------------


def test_api_key_never_in_any_response_or_log(client, monkeypatch, caplog):
    login_as(client)
    secret = "super-secret-media-server-key-xyz"
    caplog.set_level(logging.DEBUG)
    responses = []

    responses.append(
        put_server(
            client,
            "silo",
            base_url=SILO_URL,
            native_url=SILO_NATIVE,
            api_key=secret,
        )
    )
    responses.append(client.get(MEDIA_URL))
    responses.append(client.get(MEDIA_URL, params={"kind": "silo"}))
    responses.append(client.get(f"{MEDIA_URL}/servers"))

    monkeypatch.setattr(
        routes_mod,
        "build_client",
        lambda server, key: FakeClient(error=JellyfinError("not_silo")),
    )
    responses.append(client.post(f"{MEDIA_URL}/test", params={"kind": "silo"}))
    responses.append(client.post(f"{MEDIA_URL}/silo/activate", json={"confirmed_account_ids": []}))

    monkeypatch.setattr(
        routes_mod,
        "build_client",
        lambda server, key: FakeClient(version="12.1.0"),
    )
    responses.append(client.post(f"{MEDIA_URL}/silo/activate", json={"confirmed_account_ids": []}))
    responses.append(client.get(f"{MEDIA_URL}/silo/affected-accounts"))
    responses.append(client.delete(MEDIA_URL, params={"kind": "silo"}))

    for response in responses:
        assert secret not in response.text
    assert secret not in caplog.text
    assert responses[0].json()["has_api_key"] is True


def test_sync_route_uses_silo_client_by_default(client, monkeypatch):
    login_as(client)
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    calls = []

    class FakeAdminSiloClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def list_movies(self):
            return []

        def list_series(self):
            return []

        def list_episodes(self):
            return []

    def build(server, api_key, *, transport=None):
        calls.append((server.kind, api_key, transport))
        return FakeAdminSiloClient()

    from all_togetharr.media_server.routes import get_jellyfin_factory

    def fail_jellyfin_factory(url, key):
        pytest.fail("Jellyfin client factory used while Silo is active")

    client.app.dependency_overrides[get_jellyfin_factory] = lambda: fail_jellyfin_factory
    monkeypatch.setattr(sync_mod, "build_client", build)
    try:
        resp = client.post(f"{MEDIA_URL}/sync")
    finally:
        client.app.dependency_overrides.pop(get_jellyfin_factory, None)

    assert resp.status_code == 200
    assert resp.json()["skipped"] is False
    assert calls == [("silo", SILO_KEY, None)]
