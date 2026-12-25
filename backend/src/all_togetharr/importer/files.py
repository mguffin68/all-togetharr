"""File helpers for the import pipeline.

Standard-library only — no project imports.
"""

from __future__ import annotations

import datetime
import os
import re
import shutil
from pathlib import Path
from typing import Literal


class ImportFailure(Exception):
    """A failure that originated during import processing."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        super().__init__(kind)


VIDEO_EXTENSIONS = {"mkv", "mp4", "avi", "m4v", "mov", "wmv", "ts", "m2ts", "webm"}

_SAMPLE_RE = re.compile(r"(?i)\bsample\b")


def _walk_videos(content_path: Path):
    """Yield all video files under *content_path*, pruning sample dirs/files."""
    for dirpath, dirnames, filenames in os.walk(content_path):
        dirnames[:] = [
            d for d in dirnames
            if d.lower() not in ("sample", "samples")
        ]
        for fname in filenames:
            stem = Path(fname).stem
            if _SAMPLE_RE.search(stem):
                continue
            ext = Path(fname).suffix.lower().lstrip(".")
            if ext not in VIDEO_EXTENSIONS:
                continue
            yield Path(dirpath) / fname


def pick_main_video(content_path: Path) -> Path:
    """Return the largest video file under *content_path*, skipping samples.

    Raises ``ImportFailure("source_missing")`` when the path does not exist,
    or ``ImportFailure("no_video")`` when no suitable video is found.
    """
    if not content_path.exists():
        raise ImportFailure("source_missing")

    if content_path.is_file():
        if content_path.suffix.lower().lstrip(".") in VIDEO_EXTENSIONS:
            return content_path
        raise ImportFailure("no_video")

    videos = list(_walk_videos(content_path))
    if not videos:
        raise ImportFailure("no_video")

    best = min(videos, key=lambda p: (-p.stat().st_size, p))
    return best


def list_videos(content_path: Path) -> list[Path]:
    """Return every video under *content_path*, sorted by path.

    Raises ``ImportFailure("source_missing")`` when the path does not exist,
    or ``ImportFailure("no_video")`` when no suitable video is found.
    """
    if not content_path.exists():
        raise ImportFailure("source_missing")

    if content_path.is_file():
        if content_path.suffix.lower().lstrip(".") in VIDEO_EXTENSIONS:
            return [content_path]
        raise ImportFailure("no_video")

    videos = sorted(_walk_videos(content_path))
    if not videos:
        raise ImportFailure("no_video")
    return videos


def place_file(src: Path, dest: Path) -> Literal["hardlink", "copy", "existing"]:
    """Place *src* at *dest* via hardlink or copy.

    Returns ``"hardlink"``, ``"copy"``, or ``"existing"``.

    Raises ``ImportFailure("destination_exists")`` when *dest* already
    points to a different file.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)

    if dest.exists():
        if os.path.samefile(src, dest):
            return "existing"
        raise ImportFailure("destination_exists")

    # Try hardlink first
    try:
        os.link(src, dest)
        return "hardlink"
    except OSError:
        pass

    # Copy fallback
    partial = dest.with_name(dest.name + ".partial")
    try:
        shutil.copy2(src, partial)
        os.replace(partial, dest)
    except BaseException:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return "copy"


def recycle(path: Path, recycle_dir: Path, *, now: datetime.datetime) -> Path:
    """Move *path* into *recycle_dir* with a timestamp prefix.

    On name collision, appends ``(1)``, ``(2)`` etc. before the suffix.

    Returns the new path.
    """
    stamp = now.strftime("%Y%m%d-%H%M%S")
    target = recycle_dir / stamp / path.name

    # Handle collisions
    if target.exists():
        stem = path.stem
        suffix = path.suffix
        counter = 1
        while True:
            collision_name = f"{stem} ({counter}){suffix}"
            target = recycle_dir / stamp / collision_name
            if not target.exists():
                break
            counter += 1

    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(target))
    return target
