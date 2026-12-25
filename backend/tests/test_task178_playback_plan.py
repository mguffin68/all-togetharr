"""Tests for Task 178: the direct-play planner for Jellyfin PlaybackInfo."""

from typing import Any

import pytest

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


def test_mp4_h264_aac_is_playable() -> None:
    plan = plan_playback(make_info())
    assert plan.playable is True
    assert plan.reason is None
    assert plan.position_seconds == 1800
    assert plan.runtime_seconds == 7200
    assert plan.media_source_id == "src-id"
    assert plan.play_session_id == "abc123"
    assert plan.container == "mp4"
    assert plan.video_codec == "h264"
    assert plan.audio_codec == "aac"


def test_missing_media_sources_is_unplayable() -> None:
    plan = plan_playback({"PlaySessionId": "abc123"})
    assert plan.playable is False
    assert "playable source" in plan.reason
    assert plan.media_source_id is None
    assert plan.position_seconds == 0
    assert plan.runtime_seconds is None


def test_empty_media_sources_is_unplayable() -> None:
    plan = plan_playback(make_info(MediaSources=[]))
    assert plan.playable is False
    assert "playable source" in plan.reason


def test_media_sources_first_item_not_dict_is_unplayable() -> None:
    plan = plan_playback(make_info(MediaSources=["nope"]))
    assert plan.playable is False
    assert "playable source" in plan.reason


def test_supports_direct_play_false_is_unplayable() -> None:
    info = make_info()
    set_source(info, SupportsDirectPlay=False)
    plan = plan_playback(info)
    assert plan.playable is False
    assert "direct-play" in plan.reason


def test_supports_direct_play_one_is_unplayable() -> None:
    info = make_info()
    set_source(info, SupportsDirectPlay=1)
    plan = plan_playback(info)
    assert plan.playable is False
    assert "direct-play" in plan.reason


def test_supports_direct_play_false_with_name_prefixes_reason() -> None:
    info = make_info()
    set_source(info, SupportsDirectPlay=False, Name="movie.mkv")
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == "movie.mkv: Jellyfin can't direct-play this file."


def test_supports_direct_play_false_without_name_keeps_bare_reason() -> None:
    info = make_info()
    set_source(info, SupportsDirectPlay=False)
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == "Jellyfin can't direct-play this file."


@pytest.mark.parametrize("name", ["   ", "\t\n", "", 42, None])
def test_supports_direct_play_false_with_blank_name_keeps_bare_reason(
    name: Any,
) -> None:
    info = make_info()
    set_source(info, SupportsDirectPlay=False, Name=name)
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == "Jellyfin can't direct-play this file."


@pytest.mark.parametrize("container", ["mp4", "m4v", "webm", "mov"])
def test_allowed_containers_are_playable(container: str) -> None:
    info = make_info()
    set_source(info, Container=container)
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.reason is None


@pytest.mark.parametrize("codec", ["h264", "vp8", "vp9", "av1"])
def test_allowed_video_codecs_are_playable(codec: str) -> None:
    info = make_info()
    set_source(info, Container="mp4")
    set_source(
        info,
        MediaStreams=[
            {"Type": "Video", "Codec": codec, "Index": 0, "IsDefault": True},
            {"Type": "Audio", "Codec": "aac", "Index": 1, "IsDefault": True},
        ],
    )
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.reason is None


@pytest.mark.parametrize("codec", ["aac", "mp3", "opus", "vorbis", "flac"])
def test_allowed_audio_codecs_are_playable(codec: str) -> None:
    info = make_info()
    set_source(info, Container="mp4")
    set_source(
        info,
        MediaStreams=[
            {"Type": "Video", "Codec": "h264", "Index": 0, "IsDefault": True},
            {"Type": "Audio", "Codec": codec, "Index": 1, "IsDefault": True},
        ],
    )
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.reason is None


@pytest.mark.parametrize(
    ("container", "playable"),
    [("MKV", False), ("MP4", True), (".mp4", True)],
)
def test_container_normalization_cases(container: str, playable: bool) -> None:
    info = make_info()
    set_source(info, Container=container)
    plan = plan_playback(info)
    assert plan.playable is playable
    if playable:
        assert plan.reason is None


def test_first_supported_alias_wins() -> None:
    # "3gp" is unsupported, so the plan must fall through to "mp4".
    info = make_info()
    set_source(info, Container="3gp,mp4")
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.reason is None
    assert plan.container == "mp4"


def test_multi_alias_container_reaches_the_codec_check() -> None:
    # Issue #119: the real Jellyfin Container alias list must not hide
    # an unplayable codec behind a supported alias.
    info = make_info()
    set_source(info, Container="mov,mp4,m4a,3gp,3g2,mj2")
    set_source(
        info,
        MediaStreams=[
            {"Type": "Video", "Codec": "hevc", "Index": 0, "IsDefault": True},
            {"Type": "Audio", "Codec": "aac", "Index": 1, "IsDefault": True},
        ],
    )
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The hevc video codec can't direct-play in this browser. "
        "Supported video codecs: h264, vp8, vp9, av1."
    )


@pytest.mark.parametrize("container", ["", ",", ".", "  ,  "])
def test_alias_lists_with_no_usable_alias_report_unknown_container(container: str) -> None:
    info = make_info()
    set_source(info, Container=container)
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The unknown container isn't supported in the browser. "
        "Supported containers: mp4, m4v, webm, mov."
    )


def test_aliases_are_stripped_individually() -> None:
    info = make_info()
    set_source(info, Container=" mkv ")
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The mkv container isn't supported in the browser. "
        "Supported containers: mp4, m4v, webm, mov."
    )


def test_padded_dotted_alias_still_plays() -> None:
    info = make_info()
    set_source(info, Container=" .MP4 ")
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.reason is None
    assert plan.container == "mp4"


def test_named_file_leads_the_container_reason() -> None:
    info = make_info()
    set_source(info, Name="movie.mkv", Container="mkv")
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "movie.mkv: the mkv container isn't supported in the browser. "
        "Supported containers: mp4, m4v, webm, mov."
    )


def test_named_file_leads_the_video_codec_reason() -> None:
    info = make_info()
    set_source(info, Name="Wind.River.2017.1080p.BluRay.x265-LAMA.mp4")
    set_source(info, MediaStreams=[{"Type": "Video", "Codec": "hevc", "Index": 0}])
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "Wind.River.2017.1080p.BluRay.x265-LAMA.mp4: the hevc video codec "
        "can't direct-play in this browser. "
        "Supported video codecs: h264, vp8, vp9, av1."
    )


def test_named_file_leads_the_audio_reason() -> None:
    info = make_info()
    set_source(info, Name="movie.mp4")
    set_source(
        info,
        DefaultAudioStreamIndex=1,
        MediaStreams=[
            {"Type": "Video", "Codec": "h264", "Index": 0},
            {"Type": "Audio", "Codec": "dts", "Index": 1},
        ],
    )
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "movie.mp4: the dts audio track can't direct-play in this browser. "
        "Supported audio codecs: aac, mp3, opus, vorbis, flac."
    )


def test_empty_file_name_keeps_the_plain_reason() -> None:
    info = make_info()
    set_source(info, Name="", Container="mkv")
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The mkv container isn't supported in the browser. "
        "Supported containers: mp4, m4v, webm, mov."
    )


def test_mkv_container_is_unplayable() -> None:
    info = make_info()
    set_source(info, Container="mkv")
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The mkv container isn't supported in the browser. "
        "Supported containers: mp4, m4v, webm, mov."
    )


def test_multi_alias_container_is_playable_when_any_alias_supported() -> None:
    # The real Jellyfin Container value for a .mp4 file (issue #119).
    info = make_info()
    set_source(info, Container="mov,mp4,m4a,3gp,3g2,mj2")
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.reason is None
    assert plan.container == "mov"  # first alias the browser supports


def test_multi_alias_container_normalizes_each_alias() -> None:
    info = make_info()
    set_source(info, Container="mov, .MP4 , m4a")
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.container == "mov"


def test_multi_alias_container_with_no_supported_alias_is_unplayable() -> None:
    info = make_info()
    set_source(info, Container="avi,mkv")
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The avi container isn't supported in the browser. "
        "Supported containers: mp4, m4v, webm, mov."
    )


def test_missing_container_lists_supported_containers() -> None:
    info = make_info()
    set_source(info, Container=None)
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The unknown container isn't supported in the browser. "
        "Supported containers: mp4, m4v, webm, mov."
    )


def test_container_normalization() -> None:
    info = make_info()
    set_source(info, Container=".MP4")
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.container == "mp4"


def test_hevc_video_is_unplayable() -> None:
    info = make_info()
    set_source(info, MediaStreams=[{"Type": "Video", "Codec": "hevc", "Index": 0}])
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The hevc video codec can't direct-play in this browser. "
        "Supported video codecs: h264, vp8, vp9, av1."
    )


def test_missing_video_codec_is_unplayable() -> None:
    info = make_info()
    set_source(info, MediaStreams=[])
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The unknown video codec can't direct-play in this browser. "
        "Supported video codecs: h264, vp8, vp9, av1."
    )


def test_dts_audio_via_default_index_is_unplayable() -> None:
    info = make_info()
    set_source(
        info,
        DefaultAudioStreamIndex=1,
        MediaStreams=[
            {"Type": "Video", "Codec": "h264", "Index": 0},
            {"Type": "Audio", "Codec": "dts", "Index": 1},
        ],
    )
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The dts audio track can't direct-play in this browser. "
        "Supported audio codecs: aac, mp3, opus, vorbis, flac."
    )


def test_ac3_audio_via_default_index_is_unplayable() -> None:
    info = make_info()
    set_source(
        info,
        DefaultAudioStreamIndex=2,
        MediaStreams=[
            {"Type": "Video", "Codec": "h264", "Index": 0},
            {"Type": "Audio", "Codec": "aac", "Index": 1},
            {"Type": "Audio", "Codec": "ac3", "Index": 2},
        ],
    )
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The ac3 audio track can't direct-play in this browser. "
        "Supported audio codecs: aac, mp3, opus, vorbis, flac."
    )


def test_unsupported_default_audio_fails_even_with_supported_second_track() -> None:
    info = make_info()
    set_source(
        info,
        DefaultAudioStreamIndex=1,
        MediaStreams=[
            {"Type": "Video", "Codec": "h264", "Index": 0},
            {"Type": "Audio", "Codec": "dts", "Index": 1},
            {"Type": "Audio", "Codec": "aac", "Index": 2},
        ],
    )
    plan = plan_playback(info)
    assert plan.playable is False
    assert plan.reason == (
        "The dts audio track can't direct-play in this browser. "
        "Supported audio codecs: aac, mp3, opus, vorbis, flac."
    )


def test_no_audio_stream_is_playable() -> None:
    info = make_info()
    set_source(
        info,
        MediaStreams=[{"Type": "Video", "Codec": "h264", "Index": 0}],
    )
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.audio_codec is None


def test_default_audio_index_pointing_at_non_audio_falls_back() -> None:
    info = make_info()
    set_source(
        info,
        DefaultAudioStreamIndex=0,  # the video stream
        MediaStreams=[
            {"Type": "Video", "Codec": "h264", "Index": 0},
            {"Type": "Audio", "Codec": "opus", "Index": 1, "IsDefault": True},
            {"Type": "Audio", "Codec": "mp3", "Index": 2},
        ],
    )
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.audio_codec == "opus"


def test_default_audio_index_pointing_at_non_audio_falls_back_to_first() -> None:
    info = make_info()
    set_source(
        info,
        DefaultAudioStreamIndex=99,  # no such stream
        MediaStreams=[
            {"Type": "Video", "Codec": "h264", "Index": 0},
            {"Type": "Audio", "Codec": "mp3", "Index": 1},
        ],
    )
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.audio_codec == "mp3"


def test_top_level_userdata_wins_over_source() -> None:
    info = make_info(UserData={"PlaybackPositionTicks": 18_000_000_000})
    set_source(info, UserData={"PlaybackPositionTicks": 999_999_999_999})
    plan = plan_playback(info)
    assert plan.position_seconds == 1800


def test_source_userdata_used_when_no_top_level() -> None:
    info = make_info()
    del info["UserData"]
    set_source(info, UserData={"PlaybackPositionTicks": 5_000_000_000})
    plan = plan_playback(info)
    assert plan.position_seconds == 500


def test_numeric_string_ticks_are_accepted() -> None:
    info = make_info(UserData={"PlaybackPositionTicks": "18000000000"})
    set_source(info, RunTimeTicks="72000000000")
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.position_seconds == 1800
    assert plan.runtime_seconds == 7200


def test_position_at_95_percent_of_runtime_becomes_zero() -> None:
    info = make_info(UserData={"PlaybackPositionTicks": 68_400_000_000})
    plan = plan_playback(info)
    assert plan.runtime_seconds == 7200
    assert plan.position_seconds == 0


def test_position_past_runtime_becomes_zero() -> None:
    info = make_info(UserData={"PlaybackPositionTicks": 80_000_000_000})
    plan = plan_playback(info)
    assert plan.position_seconds == 0


def test_unknown_runtime_keeps_position() -> None:
    info = make_info(UserData={"PlaybackPositionTicks": 70_000_000_000})
    set_source(info, RunTimeTicks=None)
    plan = plan_playback(info)
    assert plan.runtime_seconds is None
    assert plan.position_seconds == 7000


def test_bool_ticks_are_ignored() -> None:
    info = make_info(UserData={"PlaybackPositionTicks": True})
    set_source(info, RunTimeTicks=True)
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.position_seconds == 0
    assert plan.runtime_seconds is None


def test_negative_ticks_are_ignored() -> None:
    info = make_info(UserData={"PlaybackPositionTicks": -5_000_000_000})
    set_source(info, RunTimeTicks=-1)
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.position_seconds == 0
    assert plan.runtime_seconds is None


def test_missing_ids_are_none() -> None:
    info = make_info()
    del info["PlaySessionId"]
    set_source(info, Id="")
    plan = plan_playback(info)
    assert plan.playable is True
    assert plan.media_source_id is None
    assert plan.play_session_id is None


def test_play_session_id_falls_back_to_source() -> None:
    info = make_info()
    del info["PlaySessionId"]
    set_source(info, PlaySessionId="sess-from-source")
    plan = plan_playback(info)
    assert plan.play_session_id == "sess-from-source"


def test_non_dict_info_is_unplayable() -> None:
    plan = plan_playback(None)  # type: ignore[arg-type]
    assert plan.playable is False
    assert "playable source" in plan.reason