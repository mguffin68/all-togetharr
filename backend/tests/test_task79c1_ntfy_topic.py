"""Task 79c1: users.ntfy_topic and PATCH /api/v1/auth/me/ntfy-topic."""

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from all_togetharr.main import create_app
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config

PASSWORD = "correct horse battery"
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
NTFY_TOPIC = "/api/v1/auth/me/ntfy-topic"
BAD_TOPIC_DETAIL = "Use 1 to 64 letters, numbers, - or _."


def session_factory(client):
    return client.app.state.session_factory


def add_user(client, name="Mike", role=Role.ADMIN, password=PASSWORD):
    with session_factory(client)() as session:
        user_id = create_user(session, name, role, password=password).id
        session.commit()
    return user_id


def sign_in(client, name="Mike", password=PASSWORD):
    """Log in on a client with its own cookie jar."""
    response = client.post(LOGIN, json={"name": name, "password": password})
    assert response.status_code == 200, response.text
    return response


def user_topic(client, user_id):
    with session_factory(client)() as session:
        return session.scalar(select(User.ntfy_topic).where(User.id == user_id))


# ── Migration ───────────────────────────────────────────────────────────


def test_migration_adds_and_drops_the_users_ntfy_topic_column(
    client, settings, monkeypatch
):
    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    engine = client.app.state.engine

    columns = {item["name"] for item in inspect(engine).get_columns("users")}
    assert "ntfy_topic" in columns

    command.downgrade(config, "0037_notification_channels")
    columns = {item["name"] for item in inspect(engine).get_columns("users")}
    assert "ntfy_topic" not in columns

    command.upgrade(config, "head")
    columns = {item["name"] for item in inspect(engine).get_columns("users")}
    assert "ntfy_topic" in columns


# ── Reading ─────────────────────────────────────────────────────────────


def test_me_has_a_null_ntfy_topic_by_default(client):
    add_user(client)
    sign_in(client)

    response = client.get(ME)

    assert response.status_code == 200
    assert response.json()["ntfy_topic"] is None


def test_login_and_setup_responses_include_ntfy_topic(settings):
    app = create_app(settings)
    with TestClient(app) as client:
        setup = client.post(
            "/api/v1/auth/setup", json={"name": "Mike", "password": PASSWORD}
        )
        assert setup.status_code == 201
        assert setup.json()["ntfy_topic"] is None

        login = sign_in(client)

        assert login.json()["ntfy_topic"] is None


# ── Saving ──────────────────────────────────────────────────────────────


def test_patch_saves_a_valid_topic_and_me_shows_it(client):
    user_id = add_user(client)
    sign_in(client)

    response = client.patch(NTFY_TOPIC, json={"ntfy_topic": "family-media_2"})

    assert response.status_code == 200
    assert response.json()["ntfy_topic"] == "family-media_2"
    assert user_topic(client, user_id) == "family-media_2"
    assert client.get(ME).json()["ntfy_topic"] == "family-media_2"


def test_patch_trims_surrounding_whitespace(client):
    user_id = add_user(client)
    sign_in(client)

    response = client.patch(NTFY_TOPIC, json={"ntfy_topic": "  abc  "})

    assert response.status_code == 200
    assert response.json()["ntfy_topic"] == "abc"
    assert user_topic(client, user_id) == "abc"


@pytest.mark.parametrize("cleared", [None, "", "   "])
def test_null_and_empty_clear_the_topic(client, cleared):
    user_id = add_user(client)
    sign_in(client)
    client.patch(NTFY_TOPIC, json={"ntfy_topic": "abc"})
    assert user_topic(client, user_id) == "abc"

    response = client.patch(NTFY_TOPIC, json={"ntfy_topic": cleared})

    assert response.status_code == 200
    assert response.json()["ntfy_topic"] is None
    assert user_topic(client, user_id) is None


@pytest.mark.parametrize(
    "bad_topic",
    [
        "a b",
        "a" * 65,
        "https://evil.local/x",
        "../x",
        "a.b",
        "a:b",
    ],
)
def test_invalid_topics_are_rejected_with_the_exact_detail(client, bad_topic):
    user_id = add_user(client)
    sign_in(client)

    response = client.patch(NTFY_TOPIC, json={"ntfy_topic": bad_topic})

    assert response.status_code == 422
    assert response.json()["detail"] == BAD_TOPIC_DETAIL
    assert user_topic(client, user_id) is None


def test_a_rejected_topic_leaves_the_saved_one_alone(client):
    user_id = add_user(client)
    sign_in(client)
    client.patch(NTFY_TOPIC, json={"ntfy_topic": "keepme"})

    response = client.patch(NTFY_TOPIC, json={"ntfy_topic": "a b"})

    assert response.status_code == 422
    assert user_topic(client, user_id) == "keepme"


# ── Who may call it ─────────────────────────────────────────────────────


@pytest.mark.parametrize("role", [Role.VIEWER, Role.REQUESTER])
def test_viewer_and_requester_can_set_their_own_topic(settings, role):
    app = create_app(settings)
    with TestClient(app) as client:
        user_id = add_user(client, name="Lowly", role=role)
        sign_in(client, name="Lowly")

        response = client.patch(NTFY_TOPIC, json={"ntfy_topic": "mine"})

        assert response.status_code == 200
        assert response.json()["ntfy_topic"] == "mine"
        assert user_topic(client, user_id) == "mine"


def test_one_users_patch_never_changes_another_users_topic(settings):
    app = create_app(settings)
    with TestClient(app) as admin_client, TestClient(app) as second_client:
        first_id = add_user(admin_client, name="Mike", role=Role.ADMIN)
        second_id = add_user(admin_client, name="Ana", role=Role.ADMIN)
        sign_in(admin_client, name="Mike")
        sign_in(second_client, name="Ana")

        admin_client.patch(NTFY_TOPIC, json={"ntfy_topic": "mikes-topic"})
        second_client.patch(NTFY_TOPIC, json={"ntfy_topic": "anas-topic"})

        assert user_topic(admin_client, first_id) == "mikes-topic"
        assert user_topic(admin_client, second_id) == "anas-topic"
        assert second_client.get(ME).json()["ntfy_topic"] == "anas-topic"


def test_without_a_session_the_patch_is_rejected(client):
    add_user(client)

    response = client.patch(NTFY_TOPIC, json={"ntfy_topic": "abc"})

    assert response.status_code == 401


def test_a_missing_body_field_is_rejected(client):
    add_user(client)
    sign_in(client)

    response = client.patch(NTFY_TOPIC, json={})

    assert response.status_code == 422


# ── Whose topic it is ───────────────────────────────────────────────────


@pytest.mark.parametrize("topic", ["anas-secret", None, "a b"])
def test_a_topic_typed_by_someone_else_is_refused(client, topic):
    """Another tab signed in Mike while Ana's page was still open."""
    ana = add_user(client, name="Ana", role=Role.REQUESTER)
    mike = add_user(client, name="Mike")
    sign_in(client, name="Ana")
    client.patch(NTFY_TOPIC, json={"ntfy_topic": "anas-topic"})
    sign_in(client, name="Mike")
    client.patch(NTFY_TOPIC, json={"ntfy_topic": "mikes-topic"})

    response = client.patch(NTFY_TOPIC, json={"ntfy_topic": topic, "user_id": ana})

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Someone else is signed in now. Nothing was saved."
    )
    assert user_topic(client, mike) == "mikes-topic"
    assert user_topic(client, ana) == "anas-topic"


@pytest.mark.parametrize("named", [True, False])
def test_a_topic_is_saved_with_the_right_user_or_with_none_named(client, named):
    user_id = add_user(client)
    sign_in(client)

    response = client.patch(
        NTFY_TOPIC,
        json={"ntfy_topic": "mine", "user_id": user_id if named else None},
    )

    assert response.status_code == 200
    assert user_topic(client, user_id) == "mine"
