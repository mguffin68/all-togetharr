"""Engine configuration loaded from environment variables."""

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class EngineConfig(BaseSettings):
    """Configuration for the embedded torrent engine."""

    model_config = SettingsConfigDict(env_prefix="ENGINE_")

    token: str = ""
    port: int = 8081
    listen_interfaces: str = "0.0.0.0:6881"
    download_dir: Path = Path("/data/torrents")
    state_dir: Path = Path("/config/engine")
    log_level: str = Field(
        default="INFO",
        validation_alias=AliasChoices("LOG_LEVEL", "ENGINE_LOG_LEVEL"),
    )

    @property
    def engine_port(self) -> int:
        """Alias for ``port`` used by ``__main__``."""
        return self.port
