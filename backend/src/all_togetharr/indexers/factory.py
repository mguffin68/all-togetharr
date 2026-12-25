"""Build a Cardigann adapter from an indexer row (Task 123)."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Request
from sqlalchemy.orm import object_session

from all_togetharr.indexers.cardigann import DefinitionError, load_definition
from all_togetharr.indexers.cardigann.client import CardigannClient, SessionBlob
from all_togetharr.indexers.cardigann.definition import CardigannDefinition
from all_togetharr.indexers.cardigann.flaresolverr import FlareSolverrClient
from all_togetharr.indexers.cardigann.indexer import CardigannIndexer, to_torznab_error
from all_togetharr.indexers.cardigann.pacing import PacerRegistry
from all_togetharr.indexers.torznab import TorznabError, TorznabErrorKind
from all_togetharr.platform.secrets import SecretDecryptError
from all_togetharr.platform.settings_store import SettingsStore

DefinitionLoader = Callable[[str], CardigannDefinition]


def definition_loader(config_dir: Path) -> DefinitionLoader:
    # The same rule as indexers/routes.get_definition_loader (Task 127 replaces it):
    root = config_dir / "definitions"

    def load(file: str) -> CardigannDefinition:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", file):
            raise LookupError(file)
        for folder in ("custom", "11"):
            path = root / folder / f"{file}.yml"
            if path.is_file():
                return load_definition(path)
        raise LookupError(file)

    return load


class _Managed:
    """Context manager: yields the adapter, saves its session, closes everything."""

    def __init__(self, adapter, sessions: dict, indexer, secret_box, flaresolverr,
                 started_with=None) -> None:
        self.adapter = adapter
        self.sessions = sessions
        self.indexer = indexer
        self.indexer_id = indexer.id
        self.secret_box = secret_box
        self.flaresolverr = flaresolverr
        self.started_with = started_with

    def __enter__(self):
        return self.adapter

    def __exit__(self, *args) -> None:
        try:
            if self.adapter._logged_in:
                blob = self.adapter.export_session()
                self.sessions[self.indexer_id] = blob
                if blob != self.started_with or self.indexer.session_encrypted is None:
                    self.indexer.session_encrypted = self.secret_box.encrypt(blob.to_json())
        finally:
            self.adapter.close()
            if self.flaresolverr is not None:
                self.flaresolverr.close()


class CardigannFactory:
    def __init__(self, *, secret_box, loader: DefinitionLoader, pacers: PacerRegistry | None = None,
                 transport=None, flaresolverr_transport=None) -> None:
        self.secret_box = secret_box
        self.loader = loader
        self.pacers = pacers or PacerRegistry()
        self.transport = transport
        self.flaresolverr_transport = flaresolverr_transport
        self.sessions: dict[int, SessionBlob] = {}

    def __call__(self, indexer) -> _Managed:
        if not indexer.url:
            raise TorznabError(TorznabErrorKind.DEFINITION, detail="indexer has no url")
        try:
            definition = self.loader(indexer.definition_file or "")
        except (LookupError, DefinitionError) as exc:
            raise to_torznab_error(exc) from None
        try:
            values = json.loads(self.secret_box.decrypt(indexer.settings_encrypted or ""))["values"]
        except (SecretDecryptError, ValueError, KeyError, TypeError):
            raise TorznabError(
                TorznabErrorKind.UNAUTHORIZED,
                detail="indexer settings cannot be decrypted",
            ) from None
        db = object_session(indexer)
        store = SettingsStore(db, self.secret_box) if db is not None else None
        proxy = store.get("indexers.proxy_url") if store else None
        fs_url = store.get("indexers.flaresolverr_url") if store else None
        try:
            client = CardigannClient(
                indexer.url, transport=self.transport, proxy=proxy or None,
                encoding=definition.encoding,
            )
        except ValueError:
            raise TorznabError(
                TorznabErrorKind.BAD_RESPONSE, detail="proxy: unsupported scheme"
            ) from None
        wants_fs = any((f.type or "") == "info_flaresolverr" for f in definition.settings or [])
        flaresolverr = (
            FlareSolverrClient(fs_url, transport=self.flaresolverr_transport)
            if (fs_url and wants_fs) else None
        )
        interval = max(
            float(indexer.request_delay_seconds or 0), float(definition.request_delay or 0)
        )
        session = self.sessions.get(indexer.id)
        if session is None and indexer.session_encrypted is not None:
            try:
                session = SessionBlob.from_json(self.secret_box.decrypt(indexer.session_encrypted))
                if session.expires_at is not None and session.expires_at.tzinfo is None:
                    raise ValueError("naive expires_at")
            except (SecretDecryptError, ValueError, KeyError, TypeError):
                session = None
                indexer.session_encrypted = None
        if (
            session is not None
            and session.expires_at is not None
            and session.expires_at <= datetime.now(UTC)
        ):
            self.sessions.pop(indexer.id, None)
            indexer.session_encrypted = None
            session = None
        adapter = CardigannIndexer(
            definition, values, client,
            pacer=self.pacers.get(indexer.id, interval),
            flaresolverr=flaresolverr, session=session,
        )
        for secret in adapter.secrets:
            client.add_secret(secret)
        return _Managed(adapter, self.sessions, indexer, self.secret_box, flaresolverr,
                        started_with=session)


def get_cardigann_factory(request: Request) -> CardigannFactory | None:
    """FastAPI dependency: the app's shared factory (None before startup)."""
    return getattr(request.app.state, "cardigann_factory", None)
