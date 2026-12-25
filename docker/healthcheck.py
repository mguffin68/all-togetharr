#!/usr/bin/env python3
"""Container health check that asks the port matching the process in PID 1.

The image runs either the app (port 8080) or the built-in torrent engine
(port 8081, or ENGINE_PORT). Docker's HEALTHCHECK runs the same script for
both, so it reads /proc/1/cmdline to tell which one this container is.
"""

from __future__ import annotations

import os
import sys
import urllib.request
from collections.abc import Mapping

APP_URL = "http://127.0.0.1:8080/api/health"
ENGINE_URL = "http://127.0.0.1:{port}/engine/v1/health"
DEFAULT_ENGINE_PORT = "8081"


def read_cmdline(path: str = "/proc/1/cmdline") -> list[str]:
    """Split the PID 1 command line on null bytes into exact arguments."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError:
        return []
    text = raw.decode("utf-8", errors="replace")
    return [part for part in text.split("\x00") if part]


def is_engine(args: list[str]) -> bool:
    """True only when PID 1 is the engine, by exact argument match."""
    if "all_togetharr.engine" in args:
        return True
    for index, arg in enumerate(args):
        if (
            arg.endswith("entrypoint.sh")
            and index + 1 < len(args)
            and args[index + 1] == "engine"
        ):
            return True
    return False


def health_url(args: list[str], environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    if is_engine(args):
        port = env.get("ENGINE_PORT") or DEFAULT_ENGINE_PORT
        return ENGINE_URL.format(port=port)
    return APP_URL


def check(
    cmdline_path: str = "/proc/1/cmdline",
    environ: Mapping[str, str] | None = None,
    timeout: float = 2.0,
) -> int:
    url = health_url(read_cmdline(cmdline_path), environ)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 0 if response.status == 200 else 1
    except Exception:
        return 1


def main() -> int:
    return check()


if __name__ == "__main__":
    sys.exit(main())
