"""Task 123i: app-wide shared CardigannFactory on app.state."""

from types import SimpleNamespace

from all_togetharr.indexers.factory import CardigannFactory, get_cardigann_factory


def test_app_state_has_cardigann_factory(client):
    assert isinstance(client.app.state.cardigann_factory, CardigannFactory)


def test_get_cardigann_factory_returns_app_factory():
    factory = object()
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(cardigann_factory=factory))
    )
    assert get_cardigann_factory(request) is factory


def test_get_cardigann_factory_returns_none_when_missing():
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    assert get_cardigann_factory(request) is None


def test_auto_search_title_handler_passes_cardigann_factory(client, session, monkeypatch):
    called = {}

    def recorder(*args, **kwargs):
        called.update(kwargs)
        return "grabbed"

    import all_togetharr.main as main_module
    monkeypatch.setattr(main_module, "auto_search_title", recorder)

    handler = client.app.state.job_runner._handlers.get("auto_search_title")
    assert handler is not None
    handler(session, {"title_id": 1})

    assert called.get("cardigann_factory") is client.app.state.cardigann_factory


def test_auto_search_episodes_handler_passes_cardigann_factory(client, session, monkeypatch):
    called = {}

    def recorder(*args, **kwargs):
        called.update(kwargs)
        return "grabbed"

    monkeypatch.setattr(
        "all_togetharr.decisions.auto_series.auto_search_scope", recorder
    )

    handler = client.app.state.job_runner._handlers.get("auto_search_episodes")
    assert handler is not None
    handler(session, {"title_id": 1, "season": 1, "episode": 2})

    assert called.get("cardigann_factory") is client.app.state.cardigann_factory


def test_rss_sync_handler_passes_cardigann_factory(client, session, monkeypatch):
    called = {}

    def recorder(*args, **kwargs):
        called.update(kwargs)
        return {}

    monkeypatch.setattr("all_togetharr.decisions.rss.rss_due", lambda *a, **k: True)
    monkeypatch.setattr("all_togetharr.decisions.rss.rss_sync", recorder)

    handler = client.app.state.job_runner._handlers.get("rss_sync")
    assert handler is not None
    handler(session, {})

    assert called.get("cardigann_factory") is client.app.state.cardigann_factory
