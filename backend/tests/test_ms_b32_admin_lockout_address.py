"""Refusing a sign-in address change that could lock every admin out."""

import pytest
from sqlalchemy import select

from all_togetharr.media_server.models import MediaServer
from tests.test_ms_b30_admin_sign_in_guard import (
    JF_URL,
    MEDIA_URL,
    MESSAGE,
    SILO_URL,
    add_linked_user,
    add_requester_with_password,
    add_server,
    login_admin,
    server_state,
    session_factory,
    user_state,
)


def _base_for(kind):
    return JF_URL if kind == "jellyfin" else SILO_URL


def _set_saved_base_url(client, kind, url):
    with session_factory(client)() as db:
        row = db.scalar(select(MediaServer).where(MediaServer.kind == kind))
        row.base_url = url
        db.commit()


def _saved_public_url(client, kind):
    with session_factory(client)() as db:
        row = db.scalar(select(MediaServer).where(MediaServer.kind == kind))
        return row.public_url if row is not None else None


def _put(client, kind, body):
    return client.put(MEDIA_URL, params={"kind": kind}, json=body)


def _refusal_body():
    return {"detail": MESSAGE, "code": "no_admin_password"}


def _changed_address(kind, case):
    saved = _base_for(kind)
    if case == "host":
        return saved.replace("jellyfin.test", "new-jellyfin.test").replace(
            "silo.test", "new-silo.test"
        )
    if case == "port":
        return saved.replace(":8096", ":8097").replace(":8098", ":8099")
    if case == "https":
        return "https://" + saved[7:]
    if case == "wrong_path":
        return saved + "/wrong"
    if case == "userinfo":
        return "http://u:p@" + saved[7:]
    if case == "tab":
        return "http://" + saved[7:].replace(".", "\t.", 1)
    if case == "dotdot":
        return saved + "///a/.."
    if case == "query":
        return saved + "?x=1"
    if case == "fragment":
        return saved + "#frag"
    if case == "trailing_space":
        return saved + "/ "
    if case == "bad_ipv6":
        return "http://[::1"
    raise AssertionError(case)


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
@pytest.mark.parametrize(
    "case",
    [
        "host",
        "port",
        "https",
        "wrong_path",
        "userinfo",
        "tab",
        "dotdot",
        "query",
        "fragment",
        "trailing_space",
        "bad_ipv6",
    ],
)
def test_address_change_refused_without_admin_password(client, kind, case):
    login_admin(client, with_password=False, linked_kind=kind)
    add_server(client, kind, active=True, enabled=True)
    linked_user_id = add_linked_user(client)
    add_requester_with_password(client)

    before_server = server_state(client, kind)
    before_user = user_state(client, linked_user_id)

    response = _put(
        client,
        kind,
        {"base_url": _changed_address(kind, case), "api_key": "new-key"},
    )

    assert response.status_code == 409
    assert response.json() == _refusal_body()
    assert server_state(client, kind) == before_server
    assert user_state(client, linked_user_id) == before_user


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
@pytest.mark.parametrize(
    "variant,expected_status",
    [("capital_path", 409), ("no_path", 409), ("trailing_slash", 200)],
)
def test_path_compared_case_sensitively(client, kind, variant, expected_status):
    login_admin(client, with_password=False, linked_kind=kind)
    add_server(client, kind, active=True, enabled=True)
    _set_saved_base_url(client, kind, _base_for(kind) + "/media")

    if variant == "capital_path":
        new_url = _base_for(kind) + "/Media"
    elif variant == "no_path":
        new_url = _base_for(kind)
    else:
        new_url = _base_for(kind) + "/media/"

    response = _put(client, kind, {"base_url": new_url, "api_key": "new-key"})

    assert response.status_code == expected_status
    if expected_status == 409:
        assert response.json() == _refusal_body()
    else:
        assert server_state(client, kind)["base_url"] == new_url.rstrip("/")


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
def test_same_address_other_spelling_allowed(client, kind):
    login_admin(client, with_password=False, linked_kind=kind)
    add_server(client, kind, active=True, enabled=True)
    _set_saved_base_url(client, kind, "http://host.test")

    response = _put(
        client, kind, {"base_url": "http://HOST.test:80/", "api_key": "new-key"}
    )

    assert response.status_code == 200
    assert server_state(client, kind)["base_url"] == "http://HOST.test:80"


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
def test_saved_trailing_slash_other_spelling_allowed(client, kind):
    login_admin(client, with_password=False, linked_kind=kind)
    add_server(client, kind, active=True, enabled=True)
    _set_saved_base_url(client, kind, "http://host.test/")

    response = _put(
        client, kind, {"base_url": "http://HOST.test:80", "api_key": "new-key"}
    )

    assert response.status_code == 200
    assert server_state(client, kind)["base_url"] == "http://HOST.test:80"


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
@pytest.mark.parametrize("variant", ["plain", "api_key", "public_url", "path_mappings"])
def test_harmless_changes_allowed(client, kind, variant):
    login_admin(client, with_password=False, linked_kind=kind)
    add_server(client, kind, active=True, enabled=True)

    before = server_state(client, kind)
    body = {"base_url": _base_for(kind)}
    if variant == "api_key":
        body["api_key"] = "new-key"
    elif variant == "public_url":
        body["public_url"] = "http://public.test"
    elif variant == "path_mappings":
        body["path_mappings"] = [
            {"app_path": "/media", "jellyfin_path": "/srv/media"}
        ]

    response = _put(client, kind, body)

    assert response.status_code == 200
    after = server_state(client, kind)
    assert after["base_url"] == _base_for(kind)
    if variant == "api_key":
        assert after["api_key_encrypted"] != before["api_key_encrypted"]
    elif variant == "public_url":
        assert _saved_public_url(client, kind) == "http://public.test"
    elif variant == "path_mappings":
        assert after["path_mappings"] == [
            {"app_path": "/media", "jellyfin_path": "/srv/media"}
        ]


def test_silo_native_url_change_allowed_with_key(client):
    login_admin(client, with_password=False, linked_kind="silo")
    add_server(client, "silo", active=True, enabled=True)

    response = _put(
        client,
        "silo",
        {
            "base_url": SILO_URL,
            "native_url": "http://silo.test:8091",
            "api_key": "new-key",
        },
    )

    assert response.status_code == 200
    assert server_state(client, "silo")["native_url"] == "http://silo.test:8091"


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
@pytest.mark.parametrize("state", ["inactive", "already_disabled"])
def test_address_change_allowed_for_inactive_or_disabled(client, kind, state):
    login_admin(client, with_password=False, linked_kind=kind)
    active = state == "already_disabled"
    enabled = state == "inactive"
    add_server(client, kind, active=active, enabled=enabled)

    new_url = _base_for(kind).replace("jellyfin.test", "new-jellyfin.test").replace(
        "silo.test", "new-silo.test"
    )
    response = _put(
        client, kind, {"base_url": new_url, "api_key": "new-key", "enabled": enabled}
    )

    assert response.status_code == 200
    after = server_state(client, kind)
    assert after["base_url"] == new_url
    assert after["enabled"] == enabled


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
def test_reenabling_disabled_active_server_address_change_allowed(client, kind):
    login_admin(client, with_password=False, linked_kind=kind)
    add_server(client, kind, active=True, enabled=False)

    new_url = _base_for(kind).replace("jellyfin.test", "new-jellyfin.test").replace(
        "silo.test", "new-silo.test"
    )
    response = _put(
        client,
        kind,
        {"base_url": new_url, "api_key": "new-key", "enabled": True},
    )

    assert response.status_code == 200
    after = server_state(client, kind)
    assert after["base_url"] == new_url
    assert after["enabled"] is True


def test_jellyfin_address_change_without_kind_refused(client):
    login_admin(client, with_password=False, linked_kind="jellyfin")
    add_server(client, "jellyfin", active=True, enabled=True)
    before_server = server_state(client, "jellyfin")

    response = client.put(
        MEDIA_URL,
        json={"base_url": _changed_address("jellyfin", "host"), "api_key": "new-key"},
    )

    assert response.status_code == 409
    assert response.json() == _refusal_body()
    assert server_state(client, "jellyfin") == before_server


def test_silo_missing_key_checked_before_guard(client):
    login_admin(client, with_password=False, linked_kind="silo")
    add_server(client, "silo", active=True, enabled=True)
    before_server = server_state(client, "silo")

    response = _put(
        client,
        "silo",
        {"base_url": "http://new-silo.test:8098", "native_url": "http://silo.test:8090"},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "api_key must be provided when the Silo address host changes"
    )
    assert server_state(client, "silo") == before_server


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
def test_switch_off_same_address_refused_without_admin_password(client, kind):
    login_admin(client, with_password=False, linked_kind=kind)
    add_server(client, kind, active=True, enabled=True)
    before_server = server_state(client, kind)

    response = _put(
        client, kind, {"base_url": _base_for(kind), "enabled": False}
    )

    assert response.status_code == 409
    assert response.json() == _refusal_body()
    assert server_state(client, kind) == before_server


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
def test_address_change_allowed_with_admin_password(client, kind):
    login_admin(client)
    add_server(client, kind, active=True, enabled=True)

    new_url = _base_for(kind).replace("jellyfin.test", "new-jellyfin.test").replace(
        "silo.test", "new-silo.test"
    )
    response = _put(client, kind, {"base_url": new_url, "api_key": "new-key"})

    assert response.status_code == 200
    assert server_state(client, kind)["base_url"] == new_url
