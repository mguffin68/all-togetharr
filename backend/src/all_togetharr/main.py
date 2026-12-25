"""Application entry point."""

import logging
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from all_togetharr import __version__
from all_togetharr.catalog.calendar_routes import router as calendar_router
from all_togetharr.catalog.discover_routes import router as discover_router
from all_togetharr.catalog.image_routes import router as image_router
from all_togetharr.catalog.routes import router as catalog_router
from all_togetharr.catalog.routes import tmdb_error_handler
from all_togetharr.decisions.auto import auto_search_title, queue_missing_searches
from all_togetharr.decisions.routes import router as decisions_router
from all_togetharr.decisions.wanted_routes import (
    router as wanted_router,
)
from all_togetharr.downloads.monitor import monitor_downloads
from all_togetharr.downloads.peer_country import PeerCountryLookup
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.downloads.routes import (
    blocklist_router,
    downloads_router,
    get_download_client_factory,
    get_release_fetcher,
)
from all_togetharr.downloads.routes import (
    client_router as download_client_router,
)
from all_togetharr.downloads.routes import (
    grab_router as download_grab_router,
)
from all_togetharr.downloads.routes import mapping_router as remote_path_mapping_router
from all_togetharr.downloads.seeding_routes import (
    router as seeding_router,
)
from all_togetharr.import_lists.routes import router as import_lists_router
from all_togetharr.importer.library_routes import router as library_import_router
from all_togetharr.importer.routes import router as manual_import_router
from all_togetharr.importer.service import import_download
from all_togetharr.indexers.definition_routes import (
    router as definition_router,
)
from all_togetharr.indexers.definitions import DefinitionStore
from all_togetharr.indexers.factory import CardigannFactory
from all_togetharr.indexers.import_routes import router as indexer_import_router
from all_togetharr.indexers.routes import (
    get_torznab_factory,
    stats_router,
)
from all_togetharr.indexers.routes import (
    router as indexers_router,
)
from all_togetharr.media_server.jellyfin import JellyfinClient
from all_togetharr.media_server.jobs import refresh_media_server
from all_togetharr.media_server.playback_routes import router as playback_router
from all_togetharr.media_server.routes import (
    media_router as media_server_router,
)
from all_togetharr.media_server.sessions_routes import router as sessions_router
from all_togetharr.media_server.sync import sync_media_server
from all_togetharr.media_server.watching_routes import router as watching_router
from all_togetharr.metadata.tmdb import TmdbError
from all_togetharr.notifications.routes import (
    router as notifications_router,
)
from all_togetharr.notifications.service import (
    PERSONAL_JOB,
    SEND_JOB,
    deliver,
    deliver_personal,
)
from all_togetharr.platform.auth.routes import router as auth_router
from all_togetharr.platform.auth.user_routes import router as user_router
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.health import clear_cache
from all_togetharr.platform.health import router as health_router
from all_togetharr.platform.jobs.runner import JobRunner
from all_togetharr.platform.log_routes import router as logs_router
from all_togetharr.platform.logging import RequestLoggingMiddleware, configure_logging
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings import Settings
from all_togetharr.platform.settings_routes import router as settings_router
from all_togetharr.platform.setup_routes import router as setup_router
from all_togetharr.platform.spa import mount_spa
from all_togetharr.requests.routes import router as requests_router

logger = logging.getLogger("all_togetharr.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(app.state.settings)
    run_migrations(app.state.engine)
    app.state.secret_box = SecretBox(
        load_or_create_key(app.state.settings.config_dir)
    )
    app.state.definition_store = DefinitionStore(
        app.state.settings.config_dir,
        base_url=app.state.settings.definitions_base_url,
    )
    app.state.cardigann_factory = CardigannFactory(
        secret_box=app.state.secret_box,
        loader=app.state.definition_store.load,
    )
    runner = app.state.job_runner
    runner.recover()
    runner.start()
    yield
    runner.stop()
    engine = app.state.engine
    engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application."""
    if settings is None:
        settings = Settings()

    engine = create_db_engine(settings)
    session_factory = sessionmaker(bind=engine)

    app = FastAPI(
        title="All-Togetharr",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
        lifespan=lifespan,
    )

    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.job_runner = JobRunner(session_factory)
    app.state.peer_countries = PeerCountryLookup(settings.geoip_path)

    app.add_middleware(RequestLoggingMiddleware)

    app.include_router(auth_router)
    app.include_router(user_router)
    app.include_router(health_router)
    app.include_router(settings_router)
    app.include_router(setup_router)
    app.include_router(logs_router)
    app.include_router(calendar_router)
    app.include_router(catalog_router)
    app.include_router(image_router)
    app.include_router(discover_router)
    app.include_router(decisions_router)
    app.include_router(wanted_router)
    app.include_router(stats_router)
    app.include_router(indexers_router)
    app.include_router(indexer_import_router)
    app.include_router(definition_router)
    app.include_router(download_client_router)
    app.include_router(remote_path_mapping_router)
    app.include_router(download_grab_router)
    app.include_router(downloads_router)
    app.include_router(blocklist_router)
    app.include_router(seeding_router)
    app.include_router(media_server_router)
    app.include_router(manual_import_router)
    app.include_router(library_import_router)
    app.include_router(requests_router)
    app.include_router(notifications_router)
    app.include_router(import_lists_router)
    app.include_router(sessions_router)
    app.include_router(watching_router)
    app.include_router(playback_router)

    def _monitor_handler(session, payload):
        sb = app.state.secret_box

        def factory(u, k, p):
            return QBittorrentClient(u, k, p)

        monitor_downloads(session, secret_box=sb, client_factory=factory)

    app.state.job_runner.register("monitor_downloads", _monitor_handler)
    app.state.job_runner.every("monitor_downloads", timedelta(seconds=60), max_attempts=1)

    def _import_handler(session, payload):
        sb = app.state.secret_box
        import_download(
            session,
            payload["download_id"],
            secret_box=sb,
            recycle_dir=settings.config_dir / "recycle",
        )

    app.state.job_runner.register("import_download", _import_handler)

    def _jellyfin_refresh_handler(session, payload):
        sb = app.state.secret_box
        refresh_media_server(session, payload, secret_box=sb)

    app.state.job_runner.register("jellyfin_refresh", _jellyfin_refresh_handler)

    def _jellyfin_sync_handler(session, payload):
        sb = app.state.secret_box
        sync_media_server(session, secret_box=sb)

    app.state.job_runner.register("jellyfin_sync", _jellyfin_sync_handler)
    app.state.job_runner.every("jellyfin_sync", timedelta(minutes=30), max_attempts=1)

    def _auto_search_handler(session, payload):
        sb = app.state.secret_box
        auto_search_title(
            session,
            payload["title_id"],
            secret_box=sb,
            torznab_factory=get_torznab_factory(None),
            cardigann_factory=getattr(app.state, "cardigann_factory", None),
            client_factory=get_download_client_factory(),
            fetcher=get_release_fetcher(),
            recheck=payload.get("recheck", False),
            upgrade=payload.get("upgrade", False),
        )

    app.state.job_runner.register("auto_search_title", _auto_search_handler)

    def _auto_search_episodes_handler(session, payload):
        from all_togetharr.decisions.auto_series import auto_search_scope

        sb = app.state.secret_box
        auto_search_scope(
            session,
            payload["title_id"],
            payload["season"],
            payload.get("episode"),
            secret_box=sb,
            torznab_factory=get_torznab_factory(None),
            cardigann_factory=getattr(app.state, "cardigann_factory", None),
            client_factory=get_download_client_factory(),
            fetcher=get_release_fetcher(),
            recheck=payload.get("recheck", False),
            upgrade=payload.get("upgrade", False),
        )

    app.state.job_runner.register("auto_search_episodes", _auto_search_episodes_handler)

    def _auto_search_series_handler(session, payload):
        from all_togetharr.catalog.models import Title
        from all_togetharr.decisions.auto_series import queue_series_searches

        title = session.get(Title, payload["title_id"])
        if title is not None:
            queue_series_searches(session, title)

    app.state.job_runner.register("auto_search_series", _auto_search_series_handler)

    def _auto_search_missing_handler(session, payload):
        queue_missing_searches(session)

    app.state.job_runner.register("auto_search_missing", _auto_search_missing_handler)
    app.state.job_runner.every("auto_search_missing", timedelta(hours=6), max_attempts=1)

    def _rss_sync_handler(session, payload):
        from all_togetharr.decisions.rss import rss_due, rss_sync
        from all_togetharr.platform.settings_store import SettingsStore
        settings_store = SettingsStore(session, app.state.secret_box)
        sb = app.state.secret_box
        if not rss_due(session, settings_store):
            return
        rss_sync(
            session,
            secret_box=sb,
            torznab_factory=get_torznab_factory(None),
            cardigann_factory=getattr(app.state, "cardigann_factory", None),
        )

    app.state.job_runner.register("rss_sync", _rss_sync_handler)
    app.state.job_runner.every("rss_sync", timedelta(minutes=1), max_attempts=1)

    def _definition_update_handler(session, payload):
        from all_togetharr.indexers.definition_routes import invalidate_catalogue_cache
        from all_togetharr.platform.settings_store import SettingsStore

        store = app.state.definition_store
        settings_store = SettingsStore(session, app.state.secret_box)
        store.configure(
            branch=settings_store.get("indexers.definitions_branch"),
            version=settings_store.get("indexers.definitions_version"),
            proxy=settings_store.get("indexers.proxy_url"),
        )
        if not store.is_due(settings_store.get("indexers.definitions_update_hours")):
            return
        result = store.refresh()
        invalidate_catalogue_cache()
        clear_cache()
        logger.info(
            "Definition update: ok=%s updated=%s unchanged=%s refused=%s error=%s",
            result.ok,
            result.updated,
            result.unchanged,
            len(result.refused),
            result.error,
        )

    app.state.job_runner.register("definition_update", _definition_update_handler)
    app.state.job_runner.every(
        "definition_update", timedelta(minutes=15), max_attempts=1
    )

    def _refresh_release_dates_handler(session, payload):
        from all_togetharr.catalog.refresh import refresh_release_dates
        from all_togetharr.catalog.series_refresh import refresh_series
        from all_togetharr.metadata.tmdb import TmdbError, TmdbErrorKind, client_from_settings
        from all_togetharr.platform.settings_store import SettingsStore
        settings_store = SettingsStore(session, app.state.secret_box)
        try:
            tmdb = client_from_settings(settings_store)
        except TmdbError as exc:
            if exc.kind is TmdbErrorKind.NOT_CONFIGURED:
                return
            raise
        with tmdb:
            refresh_release_dates(session, tmdb)
            refresh_series(session, tmdb)

    app.state.job_runner.register("refresh_release_dates", _refresh_release_dates_handler)
    app.state.job_runner.every("refresh_release_dates", timedelta(hours=24), max_attempts=1)

    def _prune_indexer_events_handler(session, payload):
        from all_togetharr.indexers.service import prune_events
        prune_events(session)

    app.state.job_runner.register("prune_indexer_events", _prune_indexer_events_handler)
    app.state.job_runner.every("prune_indexer_events", timedelta(hours=24), max_attempts=1)

    def _send_notification_handler(session, payload):
        sb = app.state.secret_box
        deliver(session, payload, secret_box=sb)

    app.state.job_runner.register(SEND_JOB, _send_notification_handler)

    def _send_personal_notification_handler(session, payload):
        sb = app.state.secret_box
        deliver_personal(session, payload, secret_box=sb)

    app.state.job_runner.register(
        PERSONAL_JOB, _send_personal_notification_handler
    )

    def _health_watch_handler(session, payload):
        from all_togetharr.notifications.health_watch import watch_health
        from all_togetharr.platform.health import flaresolverr_ping

        store = app.state.definition_store
        watch_health(
            session,
            secret_box=app.state.secret_box,
            definition_exists=store.exists,
            flaresolverr_reachable=flaresolverr_ping,
            definitions_updated_at=(
                store.last_success_at
                if app.state.settings.definitions_base_url
                else None
            ),
        )
        session.commit()

    app.state.job_runner.register("health_watch", _health_watch_handler)
    app.state.job_runner.every("health_watch", timedelta(minutes=5), max_attempts=1)

    def _import_lists_sync_handler(session, payload):
        from all_togetharr.import_lists.sync import sync_due_lists
        from all_togetharr.metadata.tmdb import client_from_settings
        from all_togetharr.platform.settings_store import SettingsStore

        sb = app.state.secret_box
        sync_due_lists(
            session,
            secret_box=sb,
            tmdb_factory=lambda: client_from_settings(
                SettingsStore(session, sb),
                base_url=app.state.settings.tmdb_base_url,
            ),
            jellyfin_factory=JellyfinClient,
        )

    app.state.job_runner.register("import_lists_sync", _import_lists_sync_handler)
    app.state.job_runner.every(
        "import_lists_sync", timedelta(minutes=15), max_attempts=1
    )

    app.add_exception_handler(TmdbError, tmdb_error_handler)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ):
        errors = []
        for err in exc.errors():
            loc = [
                item.encode("utf-8", "replace").decode("utf-8")
                if isinstance(item, str)
                else item
                for item in err["loc"]
            ]
            msg = err["msg"].encode("utf-8", "replace").decode("utf-8")
            errors.append({"type": err["type"], "loc": loc, "msg": msg})
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.get("/api/health")
    def health(request: Request):
        commit = request.app.state.settings.git_sha
        try:
            engine = request.app.state.engine
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return {"status": "ok", "version": __version__, "commit": commit}
        except SQLAlchemyError:
            return JSONResponse(
                status_code=503,
                content={"status": "error", "version": __version__, "commit": commit},
            )

    if settings.static_dir is not None:
        mount_spa(app, settings.static_dir)

    return app
