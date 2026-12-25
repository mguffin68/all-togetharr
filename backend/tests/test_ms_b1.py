"""Stage 3 part B1: Silo item ids decode to content ids."""

import pytest

from all_togetharr.media_server.silo_ids import content_id, to_dashed, to_plain

MOVIE_UUID = "02c00106-e0f5-0d00-0000-000000000000"
MOVIE_CONTENT_ID = "movie-tmdb-228064"
EPISODE_UUID = "02c30207-b3d6-3901-0200-000000000000"
EPISODE_CONTENT_ID = "episode-imdb-tt0944947-1-2"
SERIES_UUID = "02c10306-ba8e-1200-0000-000000000000"
SERIES_CONTENT_ID = "series-tvdb-296762"
SEASON_UUID = "02c20306-ba8e-1201-0000-000000000000"
SEASON_CONTENT_ID = "season-tvdb-296762-1"
LOCAL_UUID = "02c40123-4567-89ab-cdef-0123456789ab"
LOCAL_CONTENT_ID = "local-0123456789abcdef0123456789ab"


def test_given_movie_vector():
    assert content_id(MOVIE_UUID) == MOVIE_CONTENT_ID


def test_given_episode_vector():
    assert content_id(EPISODE_UUID) == EPISODE_CONTENT_ID


def test_series_tvdb_and_season():
    assert content_id(SERIES_UUID) == SERIES_CONTENT_ID
    assert content_id(SEASON_UUID) == SEASON_CONTENT_ID


def test_local_id():
    assert content_id(LOCAL_UUID) == LOCAL_CONTENT_ID
    # The local form is 28 hex characters after the "local-" prefix.
    assert len(LOCAL_CONTENT_ID.removeprefix("local-")) == 28


def test_leading_zeros_survive_via_digit_count():
    # movie-tmdb-000123: digitCount 6, value 123 (single uvarint byte 0x7b).
    assert content_id("02c00106-7b00-0000-0000-000000000000") == "movie-tmdb-000123"


def test_plain_and_dashed_inputs():
    plain = MOVIE_UUID.replace("-", "")
    assert content_id(plain) == MOVIE_CONTENT_ID
    assert content_id(MOVIE_UUID.upper()) == MOVIE_CONTENT_ID
    assert content_id(plain.upper()) == MOVIE_CONTENT_ID
    assert content_id(LOCAL_UUID.upper()) == LOCAL_CONTENT_ID


def test_to_plain_and_to_dashed_round_trip():
    for dashed, expected in (
        (MOVIE_UUID, MOVIE_CONTENT_ID),
        (EPISODE_UUID, EPISODE_CONTENT_ID),
        (SERIES_UUID, SERIES_CONTENT_ID),
        (SEASON_UUID, SEASON_CONTENT_ID),
        (LOCAL_UUID, LOCAL_CONTENT_ID),
    ):
        plain = dashed.replace("-", "")
        assert to_plain(dashed) == plain
        assert to_plain(plain) == plain
        assert to_plain(dashed.upper()) == plain
        assert to_plain(plain.upper()) == plain
        assert to_dashed(plain) == dashed
        assert to_dashed(dashed) == dashed
        assert to_dashed(plain.upper()) == dashed
        assert to_dashed(dashed.upper()) == dashed
        assert to_dashed(to_plain(dashed)) == dashed
        assert to_plain(to_dashed(plain)) == plain
        assert content_id(to_dashed(plain)) == expected
        assert content_id(to_plain(dashed)) == expected


def test_to_plain_and_to_dashed_reject_bad_input():
    bad = [
        "",
        "{02c00106-e0f5-0d00-0000-000000000000}",
        "urn:uuid:02c00106-e0f5-0d00-0000-000000000000",
        "02c0010-6e0f5-0d00-0000-000000000000",
        "02c00106-e0f5-0d00-0000-00000000000",
        "02c00106-e0f5-0d00-0000-0000000000000",
        "02c00106-e0f5-0d00-0000-00000000000g",
        "02c00106e0f50d000000000000000000000",
        None,
    ]
    for value in bad:
        with pytest.raises(ValueError):
            to_plain(value)
        with pytest.raises(ValueError):
            to_dashed(value)


def test_content_id_rejects_wrong_kind_byte():
    assert content_id("01c00106-e0f5-0d00-0000-000000000000") is None
    assert content_id("03c00106-e0f5-0d00-0000-000000000000") is None


def test_content_id_rejects_zero_second_byte():
    assert content_id("02000106-e0f5-0d00-0000-000000000000") is None


def test_content_id_rejects_unknown_tag():
    assert content_id("02c50106-e0f5-0d00-0000-000000000000") is None
    assert content_id("02c00106-e0f5-0d00-0000-000000000000".replace("c0", "ff")) is None


def test_content_id_rejects_unknown_provider():
    assert content_id("02c00406-e0f5-0d00-0000-000000000000") is None


def test_content_id_rejects_cut_short_uvarint():
    # Payload is tag, provider, then 13 continuation bytes with no terminator.
    assert content_id("02c00180-8080-8080-8080-808080808080") is None


def test_content_id_rejects_oversized_uvarint():
    # Nine 0xff continuation bytes then 0x02 as the tenth byte (> 1): over 64 bits.
    assert content_id("02c001ff-ffff-ffff-ffff-ffff0200000000") is None


def test_content_id_rejects_nonzero_bytes_after_complete_id():
    assert content_id("02c00106-e0f5-0d00-0000-000000000001") is None


def test_content_id_rejects_random_uuid():
    assert content_id("550e8400-e29b-41d4-a716-446655440000") is None
    # A random-looking UUID with byte 0 = 2 still decodes to nothing.
    assert content_id("02a1b2c3-d4e5-6789-abcd-ef0123456789") is None


def test_content_id_never_raises_on_bad_input():
    for value in (
        "",
        "{02c00106-e0f5-0d00-0000-000000000000}",
        "urn:uuid:02c00106-e0f5-0d00-0000-000000000000",
        "02c0010-6e0f5-0d00-0000-000000000000",
        None,
        123,
    ):
        assert content_id(value) is None
