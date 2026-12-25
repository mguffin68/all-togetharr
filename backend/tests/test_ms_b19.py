"""Tests for B19: plan_playback names the server in its messages."""

from typing import Any

from all_togetharr.media_server.playback import plan_playback


def make_info(**overrides: Any) -> dict[str, Any]:
    """A valid PlaybackInfo payload; overrides replace top-level keys."""
    info: dict[str, Any] = {
        "PlaySessionId": "abc123",
        "UserData": {"PlaybackPositionTicks": 18_000_000_000},
        "MediaSources": [
            {
                "Id": "src-id",
                "Container": "mp4",
                "RunTimeTicks": 72_000_000_000,
                "DefaultAudioStreamIndex": 1,
                "SupportsDirectPlay": True,
                "MediaStreams": [
                    {"Type": "Video", "Codec": "h264", "Index": 0, "IsDefault": True},
                    {"Type": "Audio", "Codec": "aac", "Index": 1, "IsDefault": True},
                    {"Type": "Subtitle", "Codec": "srt", "Index": 2},
                ],
            }
        ],
    }
    info.update(overrides)
    return info


def set_source(info: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    """Override keys on the first media source."""
    info["MediaSources"][0].update(overrides)
    return info


def test_non_dict_info_uses_server_name() -> None:
    plan = plan_playback("nope", server_name="Silo")  # type: ignore[arg-type]
    assert plan.playable is False
    assert plan.reason == "Silo did not return a playable source."
    assert plan_playback("nope").reason == (  # type: ignore[arg-type]
        "Jellyfin did not return a playable source."
    )


def test_missing_media_sources_uses_server_name() -> None:
    plan = plan_playback({"PlaySessionId": "abc123"}, server_name="Silo")
    assert plan.playable is False
    assert plan.reason == "Silo did not return a playable source."
    assert plan_playback({"PlaySessionId": "abc123"}).reason == (
        "Jellyfin did not return a playable source."
    )


def test_empty_media_sources_uses_server_name() -> None:
    plan = plan_playback(make_info(MediaSources=[]), server_name="Silo")
    assert plan.playable is False
    assert plan.reason == "Silo did not return a playable source."
    assert plan_playback(make_info(MediaSources=[])).reason == (
        "Jellyfin did not return a playable source."
    )


def test_first_source_not_dict_uses_server_name() -> None:
    plan = plan_playback(make_info(MediaSources=["nope"]), server_name="Silo")
    assert plan.playable is False
    assert plan.reason == "Silo did not return a playable source."
    assert plan_playback(make_info(MediaSources=["nope"])).reason == (
        "Jellyfin did not return a playable source."
    )


def test_supports_direct_play_false_uses_server_name() -> None:
    info = set_source(make_info(), SupportsDirectPlay=False)
    plan = plan_playback(info, server_name="Silo")
    assert plan.playable is False
    assert plan.reason == "Silo can't direct-play this file."
    info = set_source(make_info(), SupportsDirectPlay=False)
    assert plan_playback(info).reason == "Jellyfin can't direct-play this file."


def test_playable_file_gives_same_plan_with_either_server_name() -> None:
    silo_plan = plan_playback(make_info(), server_name="Silo")
    default_plan = plan_playback(make_info())
    assert silo_plan.playable is True
    assert default_plan.playable is True
    assert silo_plan == default_plan
