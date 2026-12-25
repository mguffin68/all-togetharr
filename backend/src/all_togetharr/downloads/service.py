"""Download client service functions."""

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from all_togetharr.downloads.client import (
    DownloadClient,
    DownloadClientError,
    DownloadClientErrorKind,
)
from all_togetharr.downloads.embedded import EmbeddedEngineClient
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.models import RemotePathMapping
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError


def get_client_config(db: Session) -> DownloadClientModel | None:
    """Return the stored download client config, or None."""
    return db.query(DownloadClientModel).first()


def build_client(
    db: Session,
    secret_box: SecretBox,
    factory: Callable | None = None,
    embedded_factory: Callable | None = None,
) -> DownloadClient | None:
    """Build a DownloadClient from the stored config.

    Returns None when no client is configured or it is disabled.
    Raises DownloadClientError(unauthorized) when decrypt fails.
    """
    config = get_client_config(db)
    if config is None or not config.enabled:
        return None

    try:
        password = secret_box.decrypt(config.password_encrypted)
    except SecretDecryptError:
        raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED) from None

    if config.kind == "embedded":
        if embedded_factory is None:
            embedded_factory = EmbeddedEngineClient
        return embedded_factory(
            config.base_url, config.username, password,
        )

    if factory is None:
        factory = QBittorrentClient
    return factory(config.base_url, config.username, password)


def map_remote_path(path: str, mappings: list[RemotePathMapping]) -> str:
    """Map a remote path to a local path using the longest matching prefix.

    Matches on whole path segments only. With no match returns path unchanged.
    Trailing slashes on input are ignored. A path equal to a mapping returns
    its local_path.
    """
    stripped = path.rstrip("/") if path != "/" else path

    best_match: RemotePathMapping | None = None
    best_len = 0

    for mapping in mappings:
        if mapping.remote_path == "/":
            remote = "/"
        else:
            remote = mapping.remote_path.rstrip("/")
        # Root "/" matches everything
        if remote == "/":
            if 1 > best_len:
                best_len = 1
                best_match = mapping
            continue
        # Must match on whole segments: path starts with remote/ or path == remote
        if stripped == remote or stripped.startswith(remote + "/"):
            if len(remote) > best_len:
                best_len = len(remote)
                best_match = mapping

    if best_match is None:
        return path

    # Compute suffix starting with '/'
    if best_match.remote_path == "/":
        remote = "/"
        suffix = stripped
    else:
        remote = best_match.remote_path.rstrip("/")
        suffix = stripped[len(remote):]
    local = best_match.local_path

    if stripped == remote:
        return local

    if local == "/":
        return suffix
    return local + suffix


def to_local_path(db: Session, path: str) -> str:
    """Load mappings from the database and call map_remote_path.

    Mappings only apply to a saved qBittorrent client. The built-in engine
    shares the app's /data mount, so a leftover mapping must not rewrite its
    paths during import.
    """
    config = get_client_config(db)
    if config is None or config.kind != "qbittorrent":
        return path
    mappings = db.query(RemotePathMapping).order_by(RemotePathMapping.remote_path.desc()).all()
    return map_remote_path(path, mappings)


def record_client_success(db: Session, config: DownloadClientModel) -> None:
    """Mark the client config as healthy and flush."""
    config.last_success_at = datetime.now(UTC)
    config.last_error_kind = None
    config.consecutive_failures = 0
    db.flush()


def record_client_failure(db: Session, config: DownloadClientModel, kind: str) -> None:
    """Mark the client config as unhealthy and flush."""
    config.last_error_kind = kind
    config.consecutive_failures += 1
    db.flush()
