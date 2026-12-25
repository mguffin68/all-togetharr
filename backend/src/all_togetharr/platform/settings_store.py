"""Encrypted settings store backed by the database."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, Session, mapped_column

from all_togetharr.platform.db import Base, UtcDateTime
from all_togetharr.platform.secrets import SecretBox


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False,
        default=lambda: datetime.now(UTC),
    )


class UnknownSettingError(KeyError):
    """Raised for a key not in DEFINITIONS."""


@dataclass(frozen=True)
class SettingDefinition:
    key: str
    value_type: type
    secret: bool = False
    default: Any = None
    internal: bool = False


DEFINITIONS: dict[str, SettingDefinition] = {
    "tmdb.api_key": SettingDefinition("tmdb.api_key", str, secret=True, default=None),
    "tmdb.language": SettingDefinition("tmdb.language", str, secret=False, default="en-US"),
    "tmdb.discover_region": SettingDefinition(
        "tmdb.discover_region", str, secret=False, default=None,
    ),
    "tmdb.discover_languages": SettingDefinition(
        "tmdb.discover_languages", list, secret=False, default=[],
    ),
    "indexers.rss_interval_minutes": SettingDefinition(
        "indexers.rss_interval_minutes", int, secret=False, default=15,
    ),
    "indexers.flaresolverr_url": SettingDefinition(
        "indexers.flaresolverr_url", str, secret=False, default=None,
    ),
    "indexers.definitions_branch": SettingDefinition(
        "indexers.definitions_branch", str, secret=False, default="master",
    ),
    "indexers.definitions_version": SettingDefinition(
        "indexers.definitions_version", str, secret=False, default="11",
    ),
    "indexers.definitions_update_hours": SettingDefinition(
        "indexers.definitions_update_hours", int, secret=False, default=24,
    ),
    "indexers.proxy_url": SettingDefinition(
        "indexers.proxy_url", str, secret=True, default=None,
    ),
    "calendar.feed_token": SettingDefinition("calendar.feed_token", str, secret=True, default=None),
    "setup.state": SettingDefinition("setup.state", str, secret=False, default=None, internal=True),
    "requests.movie_quality_profile_id": SettingDefinition(
        "requests.movie_quality_profile_id", int, secret=False, default=None, internal=True,
    ),
    "requests.movie_root_folder_id": SettingDefinition(
        "requests.movie_root_folder_id", int, secret=False, default=None, internal=True,
    ),
    "requests.series_quality_profile_id": SettingDefinition(
        "requests.series_quality_profile_id", int, secret=False, default=None, internal=True,
    ),
    "requests.series_root_folder_id": SettingDefinition(
        "requests.series_root_folder_id", int, secret=False, default=None, internal=True,
    ),
    "requests.series_monitor": SettingDefinition(
        "requests.series_monitor", str, secret=False, default="all", internal=True,
    ),
    "notifications.ntfy_base_url": SettingDefinition(
        "notifications.ntfy_base_url", str, secret=False, default="https://ntfy.sh",
        internal=True,
    ),
    "notifications.app_url": SettingDefinition(
        "notifications.app_url", str, secret=False, default="", internal=True,
    ),
    "notifications.health_failing": SettingDefinition(
        "notifications.health_failing", str, secret=False, default=None, internal=True,
    ),
    "seeding.ratio_limit": SettingDefinition(
        "seeding.ratio_limit", str, secret=False, default=None, internal=True,
    ),
    "seeding.time_limit_minutes": SettingDefinition(
        "seeding.time_limit_minutes", int, secret=False, default=None, internal=True,
    ),
    "seeding.action": SettingDefinition(
        "seeding.action", str, secret=False, default="pause", internal=True,
    ),
    "seeding.inactive_time_limit_minutes": SettingDefinition(
        "seeding.inactive_time_limit_minutes", int, secret=False, default=None, internal=True,
    ),
    "seeding.match": SettingDefinition(
        "seeding.match", str, secret=False, default=None, internal=True,
    ),
    "seeding.action_v2": SettingDefinition(
        "seeding.action_v2", str, secret=False, default=None, internal=True,
    ),
    "fanart.enabled": SettingDefinition("fanart.enabled", bool, secret=False, default=False),
    "fanart.api_key": SettingDefinition("fanart.api_key", str, secret=True, default=None),
    "fanart.client_key": SettingDefinition("fanart.client_key", str, secret=True, default=None),
}


class SettingsStore:
    def __init__(self, session: Session, box: SecretBox):
        self._session = session
        self._box = box

    def _def(self, key: str) -> SettingDefinition:
        try:
            return DEFINITIONS[key]
        except KeyError:
            raise UnknownSettingError(key) from None

    def get(self, key: str) -> Any:
        definition = self._def(key)

        row = self._session.get(Setting, key)

        if row is None:
            default = definition.default
            # Mutable defaults (the discover language list) are one shared
            # object: hand every caller its own copy so none can corrupt it.
            return list(default) if isinstance(default, list) else default

        value = row.value

        if definition.secret:
            value = self._box.decrypt(value)

        return json.loads(value)

    def set(self, key: str, value: Any) -> None:
        definition = self._def(key)

        if not isinstance(value, definition.value_type):
            raise ValueError(
                f"value must be {definition.value_type.__name__}, "
                f"got {type(value).__name__}"
            )

        encoded = json.dumps(value)

        if definition.secret:
            encoded = self._box.encrypt(encoded)

        now = datetime.now(UTC)

        row = self._session.get(Setting, key)

        if row is None:
            row = Setting(key=key, value=encoded, updated_at=now)
            self._session.add(row)
        else:
            row.value = encoded
            row.updated_at = now

        self._session.flush()

    def delete(self, key: str) -> None:
        self._def(key)

        row = self._session.get(Setting, key)

        if row is not None:
            self._session.delete(row)

        self._session.flush()

    def is_set(self, key: str) -> bool:
        self._def(key)

        row = self._session.get(Setting, key)

        return row is not None
