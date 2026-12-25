"""Application settings loaded from environment variables."""

import re
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

GIT_SHA_PATTERN = re.compile(r"[0-9a-f]{7,40}")


class Settings(BaseSettings):
    """Application configuration derived from environment variables."""

    model_config = SettingsConfigDict(env_prefix="")

    config_dir: Path = Path("/config")
    data_dir: Path = Path("/data")
    database_url: str = ""
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    tz: str = "UTC"
    cookie_secure: bool = False
    static_dir: Path | None = None
    geoip_path: Path | None = None
    tmdb_base_url: str = "https://api.themoviedb.org/3"
    definitions_base_url: str = "https://indexers.prowlarr.com"
    git_sha: str | None = None
    engine_token: SecretStr | None = None

    @field_validator("engine_token", mode="before")
    @classmethod
    def _blank_engine_token_is_none(cls, value: object) -> object:
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("git_sha", mode="before")
    @classmethod
    def _normalize_git_sha(cls, value: object) -> str | None:
        if not isinstance(value, str):
            return None
        candidate = value.strip().lower()
        if GIT_SHA_PATTERN.fullmatch(candidate) is None:
            return None
        return candidate

    @model_validator(mode="after")
    def _build_database_url(self) -> "Settings":
        if not self.database_url:
            self.database_url = f"sqlite:///{self.config_dir / 'all-togetharr.db'}"
        return self

    @model_validator(mode="after")
    def _normalize_tmdb_base_url(self) -> "Settings":
        self.tmdb_base_url = self.tmdb_base_url.rstrip("/")
        return self
