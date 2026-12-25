"""Probe media files with ffprobe and parse the output."""

import json
import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("all_togetharr.importer.probe")


@dataclass(frozen=True)
class MediaInfo:
    video_codec: str | None
    resolution: str | None
    hdr: str | None
    audio: list[dict]
    subtitle_languages: list[str]


def _resolution(height: int | None) -> str | None:
    if height is None:
        return None
    if not isinstance(height, int):
        return None
    if height >= 2000:
        return "2160p"
    if height >= 1000:
        return "1080p"
    if height >= 700:
        return "720p"
    if height >= 540:
        return "576p"
    if height >= 470:
        return "480p"
    return f"{height}p"


def _language(stream: dict) -> str | None:
    """Extract a valid language string from a stream's tags, or None."""
    tags = stream.get("tags")
    if not isinstance(tags, dict):
        return None
    for key in tags:
        if isinstance(key, str) and key.lower() == "language":
            val = tags[key]
            if isinstance(val, str) and val and val.lower() != "und":
                return val
    return None


def _detect_hdr(streams: list | None) -> str | None:
    if not isinstance(streams, list):
        return None
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        if stream.get("codec_type") != "video":
            continue
        side_data_list = stream.get("side_data_list")
        if isinstance(side_data_list, list):
            for side in side_data_list:
                if not isinstance(side, dict):
                    continue
                stype = str(side.get("side_data_type", ""))
                if "DOVI" in stype:
                    return "DV"
        codec_tag = stream.get("codec_tag_string", "")
        if isinstance(codec_tag, str) and codec_tag in ("dvh1", "dvhe"):
            return "DV"
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        if stream.get("codec_type") != "video":
            continue
        ct = stream.get("color_transfer", "")
        if ct == "smpte2084":
            return "HDR10"
        if ct == "arib-std-b67":
            return "HLG"
    return None


def parse_ffprobe(data: dict) -> MediaInfo:
    streams = data.get("streams")
    if not isinstance(streams, list):
        streams = []

    # Video: first video stream that is not an attached picture
    video_codec = None
    height = None
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        if stream.get("codec_type") != "video":
            continue
        disp = stream.get("disposition")
        if isinstance(disp, dict) and disp.get("attached_pic") == 1:
            continue
        video_codec = stream.get("codec_name")
        height = stream.get("height")
        break

    hdr = _detect_hdr(streams)

    # Audio: every audio stream in order
    audio = []
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        if stream.get("codec_type") != "audio":
            continue
        lang = _language(stream)
        audio.append({
            "codec": stream.get("codec_name"),
            "channels": stream.get("channels"),
            "language": lang,
        })

    # Subtitle languages
    subtitle_languages: list[str] = []
    seen: set[str] = set()
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        if stream.get("codec_type") != "subtitle":
            continue
        lang = _language(stream)
        if lang and lang not in seen:
            subtitle_languages.append(lang)
            seen.add(lang)

    return MediaInfo(
        video_codec=video_codec,
        resolution=_resolution(height),
        hdr=hdr,
        audio=audio,
        subtitle_languages=subtitle_languages,
    )


def probe_file(
    path: Path,
    *,
    runner: Callable | None = None,
    timeout: int = 30,
) -> MediaInfo | None:
    if runner is None:
        runner = subprocess.run

    cmd = [
        "ffprobe",
        "-v", "error",
        "-print_format", "json",
        "-show_streams",
        "-show_format",
        str(path),
    ]

    try:
        result = runner(cmd, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        logger.warning("ffprobe not installed")
        return None
    except subprocess.TimeoutExpired:
        logger.warning("ffprobe timed out for %s", path)
        return None

    if result.returncode != 0:
        logger.warning("ffprobe failed for %s: %s", path, result.stderr.decode(errors="replace"))
        return None

    try:
        data = json.loads(result.stdout)
    except (ValueError, AttributeError):
        logger.warning("ffprobe returned invalid JSON for %s", path)
        return None

    return parse_ffprobe(data)
