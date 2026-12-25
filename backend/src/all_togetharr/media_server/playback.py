"""Decide whether Jellyfin's PlaybackInfo can be played directly by a browser."""

from dataclasses import dataclass
from typing import Any

_CONTAINERS_ORDERED = ("mp4", "m4v", "webm", "mov")
_VIDEO_CODECS_ORDERED = ("h264", "vp8", "vp9", "av1")
_AUDIO_CODECS_ORDERED = ("aac", "mp3", "opus", "vorbis", "flac")

CONTAINERS = frozenset(_CONTAINERS_ORDERED)
VIDEO_CODECS = frozenset(_VIDEO_CODECS_ORDERED)
AUDIO_CODECS = frozenset(_AUDIO_CODECS_ORDERED)

_TICKS_PER_SECOND = 10_000_000
_FINISH_THRESHOLD = 0.95


@dataclass(frozen=True)
class PlaybackPlan:
    playable: bool
    reason: str | None
    media_source_id: str | None
    play_session_id: str | None
    position_seconds: int
    runtime_seconds: int | None
    container: str | None
    video_codec: str | None
    audio_codec: str | None


def _is_int(value: Any) -> bool:
    """True for real ints only; bool is not an int here."""
    return isinstance(value, int) and not isinstance(value, bool)


def _ticks_to_seconds(value: Any) -> int | None:
    """Convert a ticks value (int or numeric string) to whole seconds."""
    if _is_int(value):
        ticks = value
    elif isinstance(value, str):
        try:
            ticks = int(value.strip())
        except ValueError:
            return None
    else:
        return None
    if ticks < 0:
        return None
    return ticks // _TICKS_PER_SECOND


def _unplayable(
    reason: str,
    *,
    media_source_id: str | None = None,
    play_session_id: str | None = None,
    position_seconds: int = 0,
    runtime_seconds: int | None = None,
) -> PlaybackPlan:
    return PlaybackPlan(
        playable=False,
        reason=reason,
        media_source_id=media_source_id,
        play_session_id=play_session_id,
        position_seconds=position_seconds,
        runtime_seconds=runtime_seconds,
        container=None,
        video_codec=None,
        audio_codec=None,
    )


def _first_stream_by_type(source: dict[str, Any], stream_type: str) -> dict[str, Any] | None:
    streams = source.get("MediaStreams")
    if not isinstance(streams, list):
        return None
    for stream in streams:
        if isinstance(stream, dict) and stream.get("Type") == stream_type:
            return stream
    return None


def _pick_audio_stream(
    source: dict[str, Any],
) -> dict[str, Any] | None:
    streams = source.get("MediaStreams")
    if not isinstance(streams, list):
        return None
    audio_streams = [
        s
        for s in streams
        if isinstance(s, dict) and s.get("Type") == "Audio"
    ]
    if not audio_streams:
        return None

    default_index = source.get("DefaultAudioStreamIndex")
    if _is_int(default_index):
        for stream in audio_streams:
            if stream.get("Index") == default_index:
                return stream

    for stream in audio_streams:
        if stream.get("IsDefault") is True:
            return stream

    return audio_streams[0]


def _container_aliases(source: dict[str, Any]) -> list[str]:
    """Jellyfin reports Container as a comma-separated alias list
    (e.g. "mov,mp4,m4a,3gp,3g2,mj2"); split it into normalized aliases."""
    container = source.get("Container")
    if not isinstance(container, str):
        return []
    aliases = []
    for part in container.split(","):
        alias = part.strip().lstrip(".").lower()
        if alias:
            aliases.append(alias)
    return aliases


def _codec_of(stream: dict[str, Any] | None) -> str | None:
    if stream is None:
        return None
    codec = stream.get("Codec")
    if not isinstance(codec, str):
        return None
    codec = codec.strip().lower()
    return codec or None


def _with_file_name(
    source: dict[str, Any], message: str, *, lowercase_first: bool = True
) -> str:
    """Lead with the file's name (#119) when Jellyfin reports one."""
    name = source.get("Name")
    if isinstance(name, str) and name.strip():
        if lowercase_first:
            return f"{name}: {message[0].lower()}{message[1:]}"
        return f"{name}: {message}"
    return message


def _non_empty_string(value: Any) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def plan_playback(
    info: dict[str, Any], server_name: str = "Jellyfin"
) -> PlaybackPlan:
    """Turn a Jellyfin PlaybackInfo payload into a direct-play decision."""
    if not isinstance(info, dict):
        return _unplayable(f"{server_name} did not return a playable source.")

    sources = info.get("MediaSources")
    if not isinstance(sources, list) or not sources:
        return _unplayable(f"{server_name} did not return a playable source.")
    source = sources[0]
    if not isinstance(source, dict):
        return _unplayable(f"{server_name} did not return a playable source.")

    if source.get("SupportsDirectPlay") is not True:
        return _unplayable(
            _with_file_name(
                source,
                f"{server_name} can't direct-play this file.",
                lowercase_first=False,
            )
        )

    aliases = _container_aliases(source)
    container = next((alias for alias in aliases if alias in CONTAINERS), None)
    if container is None:
        shown = aliases[0] if aliases else "unknown"
        supported = ", ".join(_CONTAINERS_ORDERED)
        return _unplayable(
            _with_file_name(
                source,
                f"The {shown} container isn't supported in the browser. "
                f"Supported containers: {supported}.",
            )
        )

    video_codec = _codec_of(_first_stream_by_type(source, "Video"))
    if video_codec is None or video_codec not in VIDEO_CODECS:
        shown = video_codec if video_codec else "unknown"
        supported = ", ".join(_VIDEO_CODECS_ORDERED)
        return _unplayable(
            _with_file_name(
                source,
                f"The {shown} video codec can't direct-play in this browser. "
                f"Supported video codecs: {supported}.",
            )
        )

    audio_stream = _pick_audio_stream(source)
    audio_codec = _codec_of(audio_stream)
    if audio_stream is not None and (audio_codec is None or audio_codec not in AUDIO_CODECS):
        shown = audio_codec if audio_codec else "unknown"
        supported = ", ".join(_AUDIO_CODECS_ORDERED)
        return _unplayable(
            _with_file_name(
                source,
                f"The {shown} audio track can't direct-play in this browser. "
                f"Supported audio codecs: {supported}.",
            )
        )

    runtime_seconds = _ticks_to_seconds(source.get("RunTimeTicks"))

    user_data = info.get("UserData")
    if not isinstance(user_data, dict):
        user_data = {}
    source_user_data = source.get("UserData")
    if not isinstance(source_user_data, dict):
        source_user_data = {}

    position_seconds = _ticks_to_seconds(user_data.get("PlaybackPositionTicks"))
    if position_seconds is None:
        position_seconds = _ticks_to_seconds(source_user_data.get("PlaybackPositionTicks"))
    if position_seconds is None:
        position_seconds = 0

    if (
        runtime_seconds is not None
        and position_seconds >= runtime_seconds * _FINISH_THRESHOLD
    ):
        position_seconds = 0

    media_source_id = _non_empty_string(source.get("Id"))
    play_session_id = _non_empty_string(info.get("PlaySessionId"))
    if play_session_id is None:
        play_session_id = _non_empty_string(source.get("PlaySessionId"))

    return PlaybackPlan(
        playable=True,
        reason=None,
        media_source_id=media_source_id,
        play_session_id=play_session_id,
        position_seconds=position_seconds,
        runtime_seconds=runtime_seconds,
        container=container,
        video_codec=video_codec,
        audio_codec=audio_codec,
    )