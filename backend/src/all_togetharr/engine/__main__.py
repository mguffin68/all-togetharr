"""Entry point: ``python -m all_togetharr.engine``."""

import logging
import sys

from all_togetharr.engine.api import create_engine_app
from all_togetharr.engine.config import EngineConfig


def _configure_logging(level: str) -> None:
    """Minimal JSON-ish logging on the all_togetharr.engine logger."""
    root = logging.getLogger()
    root.handlers = []
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    root.addHandler(handler)

    engine_logger = logging.getLogger("all_togetharr.engine")
    engine_logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    engine_logger.propagate = False


def main() -> None:
    config = EngineConfig()

    # ENGINE_TOKEN is required
    if not config.token:
        print("ERROR: ENGINE_TOKEN environment variable is required", file=sys.stderr)
        sys.exit(1)

    _configure_logging(config.log_level)
    logger = logging.getLogger("all_togetharr.engine")
    logger.info("Starting engine on %s:%d", "0.0.0.0", config.engine_port)

    app = create_engine_app(config)
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=config.engine_port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
