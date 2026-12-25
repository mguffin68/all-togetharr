"""Tests for task 165h: the import_lists_sync job (Gitea #79)."""

from datetime import timedelta

from fastapi.testclient import TestClient

from all_togetharr.import_lists.models import ImportList
from all_togetharr.main import create_app
from all_togetharr.media_server.jellyfin import JellyfinClient


def _run_handler(app, fn):
    with TestClient(app):
        # Stop the real runner first: its own tick could run import_lists_sync
        # and add extra calls to the recorder.
        app.state.job_runner.stop()
        session = app.state.session_factory()
        try:
            handler = app.state.job_runner._handlers["import_lists_sync"]
            fn(handler, session)
        finally:
            session.close()


def test_job_is_registered_and_scheduled(settings):
    app = create_app(settings)
    with TestClient(app):
        app.state.job_runner.stop()
        runner = app.state.job_runner
        assert "import_lists_sync" in runner._handlers
        schedule = runner._schedules["import_lists_sync"]
        assert schedule.interval == timedelta(minutes=15)
        assert schedule.max_attempts == 1


def test_handler_calls_sync_with_factories(settings, monkeypatch):
    calls = []

    def fake_sync(db, **kwargs):
        calls.append(kwargs)
        return {"due": 0, "synced": 0, "added": 0}

    import all_togetharr.import_lists.sync as sync_module

    monkeypatch.setattr(sync_module, "sync_due_lists", fake_sync)

    app = create_app(settings)

    def check(handler, session):
        handler(session, {})

    _run_handler(app, check)

    assert len(calls) == 1
    call = calls[0]
    assert call["secret_box"] is app.state.secret_box
    assert call["jellyfin_factory"] is JellyfinClient
    # tmdb_factory must be a zero-arg callable, built fresh per run so it
    # closes over the handler's own session (not one built outside).
    assert callable(call["tmdb_factory"])


def test_real_run_without_tmdb_key_records_not_configured(settings):
    app = create_app(settings)

    with TestClient(app):
        app.state.job_runner.stop()

        session = app.state.session_factory()
        try:
            lst = ImportList(name="L", kind="tmdb_list", source="8227")
            session.add(lst)
            session.commit()

            handler = app.state.job_runner._handlers["import_lists_sync"]
            # No TMDB api_key is configured, so tmdb_factory raises
            # TmdbError(not_configured) inside sync_due_lists, which records
            # the error kind on the list instead of raising.
            handler(session, {})

            session.refresh(lst)
            assert lst.last_error == "not_configured"
        finally:
            session.close()