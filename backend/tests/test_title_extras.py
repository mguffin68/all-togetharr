"""Unit tests for the title extras parser and the TMDB extras request."""

import httpx
import pytest

from all_togetharr.catalog.models import TitleType
from all_togetharr.metadata.title_extras import (
    Certification,
    TitleExtras,
    parse_title_extras,
)
from all_togetharr.metadata.tmdb import TmdbClient, _parse_vote_average
from all_togetharr.metadata.ttl_cache import EXTRAS_CACHE, TtlCache


def parse(
    body,
    title_type=TitleType.MOVIE,
    *,
    language="en",
    region=None,
    score=None,
):
    return parse_title_extras(
        body,
        title_type,
        language=language,
        region=region,
        score=score,
    )


def movie_body(**overrides):
    body = {
        "id": 603,
        "title": "A Made-up Movie",
        "tagline": "Nobody leaves the tower.",
        "runtime": 116,
        "vote_average": 8.26,
        "genres": [{"id": 18, "name": "Drama"}, {"id": 878, "name": "Sci-Fi"}],
        "release_dates": {
            "results": [
                {
                    "iso_3166_1": "US",
                    "release_dates": [{"type": 3, "certification": "PG-13"}],
                },
            ],
        },
        "credits": {
            "crew": [
                {
                    "id": 9001,
                    "name": "Mira Testwood",
                    "job": "Director",
                    "profile_path": None,
                },
                {
                    "id": 9001,
                    "name": "Mira Testwood",
                    "job": "Screenplay",
                    "profile_path": None,
                },
            ],
            "cast": [
                {
                    "id": 9001,
                    "name": "Mira Testwood",
                    "character": "Captain Holt",
                    "order": 0,
                    "profile_path": None,
                },
                {
                    "id": 9002,
                    "name": "Odo Samplefield",
                    "character": "Keeper Vance",
                    "order": 1,
                    "profile_path": "/odo.jpg",
                },
            ],
        },
        "videos": {
            "results": [
                {
                    "key": "abcdefghijk",
                    "name": "Official Trailer",
                    "site": "YouTube",
                    "type": "Trailer",
                    "official": True,
                    "iso_639_1": "en",
                    "published_at": "2024-01-01T00:00:00.000Z",
                },
            ],
        },
    }
    body.update(overrides)
    return body


def series_body(**overrides):
    body = {
        "id": 1396,
        "name": "A Made-up Series",
        "tagline": None,
        "vote_average": 8.0,
        "episode_run_time": [52],
        "genres": [{"id": 18, "name": "Drama"}],
        "content_ratings": {
            "results": [{"iso_3166_1": "US", "rating": "TV-MA"}],
        },
        "created_by": [{"id": 9001, "name": "Mira Testwood", "profile_path": None}],
        "aggregate_credits": {
            "cast": [
                {
                    "id": 9002,
                    "name": "Odo Samplefield",
                    "order": 0,
                    "profile_path": "/odo.jpg",
                    "roles": [
                        {"character": "Young Vance", "episode_count": 2},
                        {"character": "Keeper Vance", "episode_count": 20},
                    ],
                },
            ],
        },
        "videos": {
            "results": [
                {
                    "key": "abcdefghijk",
                    "name": "Official Trailer",
                    "site": "YouTube",
                    "type": "Trailer",
                    "official": True,
                    "iso_639_1": "en",
                    "published_at": "2024-01-01T00:00:00.000Z",
                },
            ],
        },
    }
    body.update(overrides)
    return body


def video(
    key="abcdefghijk",
    *,
    name="Trailer",
    site="YouTube",
    video_type="Trailer",
    official=True,
    language="en",
    published="2024-01-01T00:00:00.000Z",
):
    return {
        "key": key,
        "name": name,
        "site": site,
        "type": video_type,
        "official": official,
        "iso_639_1": language,
        "published_at": published,
    }


def cast_member(person_id, name, character="Someone", order=0, photo=None):
    return {
        "id": person_id,
        "name": name,
        "character": character,
        "order": order,
        "profile_path": photo,
    }


# --- Empty and malformed bodies ---


def test_empty_body_gives_empty_values():
    extras = parse({})
    assert extras == TitleExtras(
        tagline=None,
        certification=None,
        runtime_minutes=None,
        genres=[],
        score=None,
        people=[],
        trailers=[],
    )


def test_malformed_parts_become_empty_and_keep_the_rest():
    body = movie_body()
    body["credits"] = "x"
    body["videos"] = []
    body["release_dates"] = None
    body["genres"] = "nope"
    extras = parse(body)
    assert extras.people == []
    assert extras.trailers == []
    assert extras.certification is None
    assert extras.genres == []
    assert extras.runtime_minutes == 116
    assert extras.tagline == "Nobody leaves the tower."


def test_one_bad_entry_does_not_empty_the_list():
    body = movie_body()
    body["credits"]["cast"] = [
        "not a dict",
        {"id": 0, "name": "Bad Id", "character": "X", "order": 0},
        {"id": 9002, "name": "", "character": "X", "order": 1},
        cast_member(9003, "Kept Person", "Kept Role", 2),
    ]
    body["videos"]["results"] = [
        "nope",
        {"key": "bad", "name": "Bad", "site": "YouTube", "type": "Trailer"},
        video("abc_EFG-123", name="Kept Trailer"),
    ]
    body["genres"] = [None, {"name": ""}, {"name": "Kept"}]
    body["release_dates"]["results"] = [
        "bad",
        {"iso_3166_1": "US", "release_dates": ["bad", {"type": 3, "certification": "R"}]},
    ]
    extras = parse(body)
    assert [p.id for p in extras.people] == [9001, 9003]
    assert [t.youtube_id for t in extras.trailers] == ["abc_EFG-123"]
    assert extras.genres == ["Kept"]
    assert extras.certification == Certification(rating="R", country="US")


# --- People ---


def test_crew_director_and_screenplay_merged_with_cast_role():
    extras = parse(movie_body())
    assert len(extras.people) == 2
    mira = extras.people[0]
    assert mira.id == 9001
    assert mira.name == "Mira Testwood"
    assert mira.roles == ("Director", "Writer", "Captain Holt")
    assert mira.photo_path is None
    odo = extras.people[1]
    assert odo.id == 9002
    assert odo.roles == ("Keeper Vance",)
    assert odo.photo_path == "/odo.jpg"


def test_crew_and_cast_roles_joined_for_same_person():
    body = movie_body()
    body["credits"]["cast"] = [
        cast_member(9001, "Mira Testwood", "Captain Holt", 0),
    ]
    extras = parse(body)
    assert len(extras.people) == 1
    assert extras.people[0].roles == ("Director", "Writer", "Captain Holt")


def test_roles_no_repeats_and_capped_at_three():
    body = movie_body()
    body["credits"]["crew"] = [
        {"id": 9001, "name": "Mira Testwood", "job": "Director"},
        {"id": 9001, "name": "Mira Testwood", "job": "Director"},
        {"id": 9001, "name": "Mira Testwood", "job": "Screenplay"},
        {"id": 9001, "name": "Mira Testwood", "job": "Story"},
        {"id": 9001, "name": "Mira Testwood", "job": "Writer"},
    ]
    body["credits"]["cast"] = [
        cast_member(9001, "Mira Testwood", "Captain Holt", 0),
    ]
    extras = parse(body)
    assert len(extras.people) == 1
    assert extras.people[0].roles == ("Director", "Writer", "Story")


def test_writer_and_story_labels():
    body = movie_body()
    body["credits"]["crew"] = [
        {"id": 10, "name": "One", "job": "Screenplay"},
        {"id": 11, "name": "Two", "job": "Writer"},
        {"id": 12, "name": "Three", "job": "Story"},
    ]
    body["credits"]["cast"] = []
    extras = parse(body)
    assert [(p.name, p.roles) for p in extras.people] == [
        ("One", ("Writer",)),
        ("Two", ("Writer",)),
        ("Three", ("Story",)),
    ]


def test_people_limits_directors_writers_and_cast():
    crew = []
    for i in range(5):
        crew.append({"id": 100 + i, "name": f"Director {i}", "job": "Director"})
    for i in range(6):
        crew.append({"id": 200 + i, "name": f"Writer {i}", "job": "Screenplay"})
    cast = [cast_member(300 + i, f"Actor {i}", "Role", i) for i in range(25)]
    body = movie_body(credits={"crew": crew, "cast": cast})
    extras = parse(body)
    ids = [p.id for p in extras.people]
    assert ids[:3] == [100, 101, 102]
    assert ids[3:7] == [200, 201, 202, 203]
    assert len(ids) == 3 + 4 + 20
    assert ids[7:] == [300 + i for i in range(20)]


def test_cast_limit_applied_after_merging_crew():
    cast = [cast_member(9001, "Mira Testwood", "Captain Holt", 0)]
    cast.extend(cast_member(300 + i, f"Actor {i}", "Role", i + 1) for i in range(24))
    body = movie_body(credits={
        "crew": [{"id": 9001, "name": "Mira Testwood", "job": "Director"}],
        "cast": cast,
    })
    extras = parse(body)
    assert len(extras.people) == 21
    assert extras.people[0].id == 9001
    assert extras.people[0].roles == ("Director", "Captain Holt")
    assert [p.id for p in extras.people[1:]] == [300 + i for i in range(20)]


def test_cast_sorted_by_order_with_missing_order_last():
    body = movie_body()
    body["credits"]["crew"] = []
    body["credits"]["cast"] = [
        cast_member(10, "Second", "A", 2),
        cast_member(11, "No Order", "B", None),
        {**cast_member(12, "Bad Order", "C", 1), "order": "bad"},
        cast_member(13, "Third", "D", 3),
        cast_member(14, "Order One", "E", 1),
    ]
    extras = parse(body)
    assert [p.id for p in extras.people] == [14, 10, 13, 11, 12]


def test_invalid_person_ids_skipped_and_empty_character_kept():
    body = movie_body()
    body["credits"]["crew"] = []
    body["credits"]["cast"] = [
        cast_member(0, "Zero", "X", 0),
        cast_member(-1, "Negative", "X", 1),
        cast_member(True, "Bool", "X", 2),
        cast_member("5", "String", "X", 3),
        {**cast_member(20, "No Name", "X", 4), "name": ""},
        cast_member(21, "No Character", "", 5),
    ]
    extras = parse(body)
    assert len(extras.people) == 1
    card = extras.people[0]
    assert card.id == 21
    assert card.roles == ()


@pytest.mark.parametrize(
    ("raw_path", "expected"),
    [
        ("/odo.jpg", "/odo.jpg"),
        ("odo.jpg", None),
        ("/a/b.jpg", None),
        ("/odo.jpg\n", None),
        (None, None),
    ],
)
def test_photo_path_validation_and_leading_slash(raw_path, expected):
    body = movie_body()
    body["credits"]["crew"] = []
    body["credits"]["cast"] = [
        {**cast_member(9002, "Odo Samplefield", "Keeper", 0), "profile_path": raw_path},
    ]
    extras = parse(body)
    assert extras.people[0].photo_path == expected


def test_first_valid_photo_found_is_used():
    body = movie_body()
    body["credits"]["crew"] = [
        {"id": 9001, "name": "Mira Testwood", "job": "Director", "profile_path": None},
    ]
    body["credits"]["cast"] = [
        {**cast_member(9001, "Mira Testwood", "Captain Holt", 0), "profile_path": "/cast.jpg"},
        {**cast_member(9001, "Mira Testwood", "Other Role", 1), "profile_path": "/later.jpg"},
    ]
    extras = parse(body)
    assert extras.people[0].photo_path == "/cast.jpg"


def test_series_uses_aggregate_credits_not_credits():
    body = series_body()
    body["credits"] = {
        "cast": [
            {**cast_member(8000, "Latest Season Only", "Young Vance", 0)},
        ],
    }
    extras = parse(body, TitleType.SERIES)
    ids = [p.id for p in extras.people]
    assert 8000 not in ids
    assert 9002 in ids


def test_series_main_actor_missing_from_latest_season_is_listed():
    body = series_body()
    body["credits"] = {"cast": [cast_member(8000, "Latest Season Only", "Someone", 0)]}
    body["aggregate_credits"]["cast"] = [
        {
            "id": 9002,
            "name": "Odo Samplefield",
            "order": 1,
            "profile_path": None,
            "roles": [{"character": "Keeper Vance", "episode_count": 40}],
        },
    ]
    extras = parse(body, TitleType.SERIES)
    assert any(p.id == 9002 for p in extras.people)


def test_series_roles_sorted_by_episode_count():
    body = series_body()
    extras = parse(body, TitleType.SERIES)
    odo = next(p for p in extras.people if p.id == 9002)
    assert odo.roles == ("Keeper Vance", "Young Vance")


def test_series_creators_then_cast_and_limit_four_creators():
    body = series_body()
    body["created_by"] = [
        {"id": 100 + i, "name": f"Creator {i}", "profile_path": None}
        for i in range(6)
    ]
    body["aggregate_credits"]["cast"] = [
        {
            "id": 9002,
            "name": "Odo Samplefield",
            "order": 0,
            "profile_path": None,
            "roles": [{"character": "Keeper Vance", "episode_count": 20}],
        },
    ]
    extras = parse(body, TitleType.SERIES)
    assert [p.id for p in extras.people] == [100, 101, 102, 103, 9002]
    assert extras.people[0].roles == ("Creator",)


def test_series_without_creators_has_cast_only():
    body = series_body(created_by=[])
    extras = parse(body, TitleType.SERIES)
    assert [p.id for p in extras.people] == [9002]
    assert extras.people[0].roles == ("Keeper Vance", "Young Vance")


def test_names_and_roles_limited_to_200_characters():
    long_name = "N" * 250
    long_role = "R" * 250
    body = movie_body()
    body["credits"]["crew"] = []
    body["credits"]["cast"] = [cast_member(5, long_name, long_role, 0)]
    extras = parse(body)
    card = extras.people[0]
    assert len(card.name) == 200
    assert card.roles == ("R" * 200,)


# --- Certification ---


def test_movie_certification_uses_region_then_us():
    body = movie_body(release_dates={
        "results": [
            {"iso_3166_1": "DE", "release_dates": [{"type": 3, "certification": "12"}]},
            {"iso_3166_1": "US", "release_dates": [{"type": 3, "certification": "PG-13"}]},
        ],
    })
    assert parse(body, region="DE").certification == Certification("12", "DE")
    assert parse(body, region=None).certification == Certification("PG-13", "US")


def test_movie_certification_ignores_unexpected_country():
    body = movie_body(release_dates={
        "results": [
            {"iso_3166_1": "FR", "release_dates": [{"type": 3, "certification": "12"}]},
        ],
    })
    assert parse(body, region=None).certification is None


def test_movie_certification_falls_back_to_us_when_region_missing():
    body = movie_body(release_dates={
        "results": [
            {"iso_3166_1": "US", "release_dates": [{"type": 3, "certification": "PG"}]},
        ],
    })
    assert parse(body, region="DE").certification == Certification("PG", "US")


def test_movie_certification_by_release_type_order_and_nr_missing():
    body = movie_body(release_dates={
        "results": [
            {
                "iso_3166_1": "US",
                "release_dates": [
                    {"type": 6, "certification": "TV"},
                    {"type": 5, "certification": "Physical"},
                    {"type": 4, "certification": "Digital"},
                    {"type": 1, "certification": "Premiere"},
                    {"type": 2, "certification": "Limited"},
                    {"type": 3, "certification": "Theatrical"},
                ],
            },
        ],
    })
    assert parse(body).certification == Certification("Theatrical", "US")

    body["release_dates"]["results"][0]["release_dates"] = [
        {"type": 3, "certification": "NR"},
        {"type": 2, "certification": "R"},
    ]
    assert parse(body).certification == Certification("R", "US")

    body["release_dates"]["results"][0]["release_dates"] = [
        {"type": 3, "certification": "NR"},
    ]
    assert parse(body).certification is None


def test_series_certification_uses_content_ratings():
    body = series_body(content_ratings={
        "results": [
            {"iso_3166_1": "DE", "rating": "16"},
            {"iso_3166_1": "US", "rating": "TV-MA"},
        ],
    })
    assert parse(body, TitleType.SERIES, region="DE").certification == Certification(
        "16", "DE"
    )
    assert parse(body, TitleType.SERIES).certification == Certification("TV-MA", "US")


def test_series_rating_nr_counts_as_missing():
    body = series_body(content_ratings={
        "results": [{"iso_3166_1": "US", "rating": "NR"}],
    })
    assert parse(body, TitleType.SERIES).certification is None


# --- Runtime, genres, tagline, score ---


def test_movie_runtime():
    assert parse(movie_body(runtime=116)).runtime_minutes == 116
    assert parse(movie_body(runtime=0)).runtime_minutes is None
    assert parse(movie_body(runtime="116")).runtime_minutes is None
    assert parse(movie_body(runtime=True)).runtime_minutes is None


def test_series_runtime_first_positive_episode_length_then_last_episode():
    body = series_body(episode_run_time=[0, 52, 60])
    assert parse(body, TitleType.SERIES).runtime_minutes == 52

    body["episode_run_time"] = []
    body["last_episode_to_air"] = {"runtime": 45}
    assert parse(body, TitleType.SERIES).runtime_minutes == 45

    body["last_episode_to_air"] = {"runtime": 0}
    assert parse(body, TitleType.SERIES).runtime_minutes is None


def test_genres_limited_to_five():
    body = movie_body()
    body["genres"] = [{"id": i, "name": f"G{i}"} for i in range(8)]
    assert parse(body).genres == ["G0", "G1", "G2", "G3", "G4"]


def test_tagline_empty_and_limited_to_300():
    body = movie_body(tagline="   ")
    assert parse(body).tagline is None
    body = movie_body(tagline="T" * 400)
    assert parse(body).tagline == "T" * 300


def test_score_is_passed_through():
    assert parse(movie_body(), score=8.26).score == 8.26
    assert parse(movie_body(), score=None).score is None


# --- Trailers ---


@pytest.mark.parametrize(
    "key",
    [
        "abcdefghij",
        "abcdefghijkl",
        "abcdefghij\n",
        "abcdefghijk\n",
        "abc/../defg",
        "javascript:",
        11,
        None,
    ],
)
def test_invalid_video_keys_dropped(key):
    body = movie_body()
    body["videos"]["results"] = [
        {**video(), "key": key},
    ]
    assert parse(body).trailers == []


def test_valid_11_character_key_kept():
    body = movie_body()
    body["videos"]["results"] = [video("abc_EFG-123")]
    extras = parse(body)
    assert [t.youtube_id for t in extras.trailers] == ["abc_EFG-123"]
    assert extras.trailers[0].kind == "trailer"


@pytest.mark.parametrize(
    "overrides",
    [
        {"site": "Vimeo"},
        {"site": "youtube"},
        {"type": "Clip"},
        {"type": "trailer"},
        {"type": "Featurette"},
    ],
)
def test_only_youtube_trailers_and_teasers(overrides):
    body = movie_body()
    item = video()
    item.update(overrides)
    body["videos"]["results"] = [item]
    assert parse(body).trailers == []


def test_teaser_kind_is_lowercase():
    body = movie_body()
    body["videos"]["results"] = [video("abcdefghijk", video_type="Teaser")]
    extras = parse(body)
    assert extras.trailers[0].kind == "teaser"
    assert extras.trailers[0].name == "Trailer"


def test_trailer_order_trailers_then_teasers_language_official_newest():
    body = movie_body()
    body["videos"]["results"] = [
        video("ttttttttttt", video_type="Teaser", language="de", official=True,
              published="2025-01-01T00:00:00.000Z"),
        video("fffffffffff", language="fr", official=True,
              published="2025-01-01T00:00:00.000Z"),
        video("eeeeeeeeeee", language="en", official=False,
              published="2025-01-01T00:00:00.000Z"),
        video("ddddddddddd", language="de", official=False,
              published="2025-01-01T00:00:00.000Z"),
        video("ccccccccccc", language="en", official=True,
              published="2024-01-01T00:00:00.000Z"),
        video("bbbbbbbbbbb", language="en", official=True,
              published="2025-01-01T00:00:00.000Z"),
        video("aaaaaaaaaaa", language="de", official=True,
              published="2025-01-01T00:00:00.000Z"),
    ]
    extras = parse(body, language="de")
    assert [t.youtube_id for t in extras.trailers] == [
        "aaaaaaaaaaa",
        "ddddddddddd",
        "bbbbbbbbbbb",
        "ccccccccccc",
        "eeeeeeeeeee",
        "fffffffffff",
        "ttttttttttt",
    ]


def test_trailer_dedupe_and_limit_eight():
    body = movie_body()
    results = [
        video(f"video{i:06d}", name=f"Trailer {i}", published=f"2024-01-{i + 1:02d}T00:00:00.000Z")
        for i in range(10)
    ]
    results.append(video("video000000", name="Duplicate"))
    body["videos"]["results"] = results
    extras = parse(body)
    assert len(extras.trailers) == 8
    ids = [t.youtube_id for t in extras.trailers]
    assert len(set(ids)) == 8
    assert ids == [f"video{i:06d}" for i in range(9, 1, -1)]


def test_trailer_language_two_letter_and_display_language_is_null():
    body = movie_body()
    body["videos"]["results"] = [
        video("de---------", language="de"),
        video("en---------", language="en"),
        video("fr---------", language="fr"),
    ]
    extras = parse(body, language="de")
    by_id = {t.youtube_id: t.language for t in extras.trailers}
    # 11-character ids
    assert by_id["de---------"] is None
    assert by_id["en---------"] == "en"
    assert by_id["fr---------"] == "fr"


def test_trailer_language_unknown_is_null():
    body = movie_body()
    body["videos"]["results"] = [
        {**video("abcdefghijk"), "iso_639_1": None},
        {**video("bcdefghijkl"), "iso_639_1": "de-DE"},
    ]
    extras = parse(body, language="de")
    assert all(t.language is None for t in extras.trailers)


def test_trailer_name_limited_to_200():
    body = movie_body()
    body["videos"]["results"] = [video(name="N" * 250)]
    extras = parse(body)
    assert len(extras.trailers[0].name) == 200


# --- TMDB client extras ---


class RecordingTransport:
    def __init__(self, body):
        self.requests = []
        self.body = body

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(200, json=self.body)


def test_client_extras_series_de_params_and_language():
    fake = RecordingTransport(series_body(videos={"results": [
        video("de---------", language="de"),
        video("en---------", language="en"),
    ]}))
    with TmdbClient("key", "de-DE", transport=httpx.MockTransport(fake)) as client:
        extras = client.extras(1396, TitleType.SERIES)

    assert len(fake.requests) == 1
    request = fake.requests[0]
    assert request.url.path == "/3/tv/1396"
    assert request.url.params["append_to_response"] == (
        "aggregate_credits,videos,content_ratings"
    )
    assert request.url.params["include_video_language"] == "de,en"
    by_id = {t.youtube_id: t.language for t in extras.trailers}
    assert by_id["de---------"] is None
    assert by_id["en---------"] == "en"


def test_client_extras_movie_params_region_and_score():
    body = movie_body(vote_average=8.26, release_dates={
        "results": [
            {"iso_3166_1": "DE", "release_dates": [{"type": 3, "certification": "12"}]},
            {"iso_3166_1": "US", "release_dates": [{"type": 3, "certification": "PG-13"}]},
        ],
    })
    fake = RecordingTransport(body)
    with TmdbClient(
        "key",
        "en-US",
        transport=httpx.MockTransport(fake),
        region="DE",
    ) as client:
        extras = client.extras(603, TitleType.MOVIE)

    request = fake.requests[0]
    assert request.url.path == "/3/movie/603"
    assert request.url.params["append_to_response"] == "credits,videos,release_dates"
    assert request.url.params["include_video_language"] == "en"
    assert extras.certification == Certification("12", "DE")
    assert extras.score == 8.26


def test_client_extras_english_display_language_sends_en_only():
    fake = RecordingTransport(movie_body())
    with TmdbClient("key", "en-GB", transport=httpx.MockTransport(fake)) as client:
        client.extras(603, TitleType.MOVIE)
    assert fake.requests[0].url.params["include_video_language"] == "en"


# --- TtlCache size limit ---


def test_ttl_cache_evicts_least_recently_used():
    cache = TtlCache(60, max_entries=2)
    cache.set("a", 1)
    cache.set("b", 2)
    assert cache.get("a") == 1
    cache.set("c", 3)
    assert cache.get("b") is None
    assert cache.get("a") == 1
    assert cache.get("c") == 3


def test_ttl_cache_without_limit_keeps_everything():
    cache = TtlCache(60)
    for i in range(600):
        cache.set(i, i)
    assert len(cache._store) == 600


def test_extras_cache_settings():
    assert EXTRAS_CACHE._ttl == 21600
    assert EXTRAS_CACHE._max_entries == 300


def test_extras_cache_never_exceeds_300():
    cache = TtlCache(21600, max_entries=300)
    for i in range(350):
        cache.set(i, i)
    assert len(cache._store) == 300
    assert 0 not in cache._store
    assert 349 in cache._store


# --- Odd numbers and dates from TMDB never fail the answer ---

HUGE_400 = 10**400
HUGE_5000 = 10**5000


def _param_id(value):
    if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > 100:
        return f"huge-{value.bit_length()}bit"
    if isinstance(value, tuple):
        return "-".join(_param_id(item) for item in value)
    return repr(value)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (10, 10.0),
        (10.0, 10.0),
        (9.99, 9.99),
        (10.0001, None),
        (11, None),
        (1e308, None),
        (HUGE_400, None),
        (HUGE_5000, None),
        (-1, None),
        (float("nan"), None),
        (float("inf"), None),
        (float("-inf"), None),
        (True, None),
        ("9", None),
        (None, None),
    ],
    ids=_param_id,
)
def test_parse_vote_average_caps_at_ten_and_guards_huge(raw, expected):
    assert _parse_vote_average(raw) == expected


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (8.26, 8.26),
        (10, 10.0),
        (10.0, 10.0),
        (10.0001, None),
        (11, None),
        (1e308, None),
        (-1, None),
        (float("nan"), None),
        (float("inf"), None),
        (float("-inf"), None),
        (True, None),
        (HUGE_400, None),
        (HUGE_5000, None),
        (None, None),
    ],
    ids=_param_id,
)
def test_parser_score_is_clean(score, expected):
    assert parse(movie_body(), score=score).score == expected


@pytest.mark.parametrize(
    ("runtime", "expected"),
    [
        (100_000, 100_000),
        (100_001, None),
        (HUGE_400, None),
        (HUGE_5000, None),
        (-5, None),
        (0, None),
        (float("nan"), None),
        (float("inf"), None),
        (True, None),
        ("116", None),
    ],
    ids=_param_id,
)
def test_movie_runtime_bounds_and_huge(runtime, expected):
    assert parse(movie_body(runtime=runtime)).runtime_minutes == expected


def test_series_runtime_extremes():
    body = series_body(episode_run_time=[HUGE_400, HUGE_5000, -1, 0, 100_001, 52])
    assert parse(body, TitleType.SERIES).runtime_minutes == 52

    body = series_body(episode_run_time=[HUGE_400, HUGE_5000])
    assert parse(body, TitleType.SERIES).runtime_minutes is None

    body = series_body(episode_run_time=[], last_episode_to_air={"runtime": HUGE_400})
    assert parse(body, TitleType.SERIES).runtime_minutes is None

    body = series_body(episode_run_time=[], last_episode_to_air={"runtime": 100_001})
    assert parse(body, TitleType.SERIES).runtime_minutes is None

    body = series_body(episode_run_time=[], last_episode_to_air={"runtime": 45})
    assert parse(body, TitleType.SERIES).runtime_minutes == 45


@pytest.mark.parametrize(
    "person_id",
    [
        0,
        -1,
        True,
        "5",
        3.0,
        HUGE_400,
        HUGE_5000,
        2_147_483_648,
        float("nan"),
    ],
    ids=_param_id,
)
def test_invalid_or_huge_person_ids_skipped(person_id):
    body = movie_body()
    body["credits"]["crew"] = []
    body["credits"]["cast"] = [cast_member(person_id, "Bad", "X", 0)]
    assert parse(body).people == []


def test_largest_valid_person_id_kept():
    body = movie_body()
    body["credits"]["crew"] = []
    body["credits"]["cast"] = [cast_member(2_147_483_647, "Valid", "X", 0)]
    assert [p.id for p in parse(body).people] == [2_147_483_647]


@pytest.mark.parametrize(
    "bad_order",
    [HUGE_400, HUGE_5000, -3, True, 3.0, "1", 1_000_001, float("nan")],
    ids=_param_id,
)
def test_invalid_or_huge_order_goes_last(bad_order):
    body = movie_body()
    body["credits"]["crew"] = []
    body["credits"]["cast"] = [
        cast_member(10, "Bad Order", "A", bad_order),
        cast_member(11, "Good Order", "B", 5),
    ]
    extras = parse(body)
    assert [p.id for p in extras.people] == [11, 10]


@pytest.mark.parametrize(
    "bad_count",
    [HUGE_400, HUGE_5000, -1, -2.5, float("nan"), float("inf"), float("-inf"), 1_000_001],
    ids=_param_id,
)
def test_bad_episode_count_skips_only_that_role(bad_count):
    body = series_body()
    body["aggregate_credits"]["cast"] = [
        {
            "id": 9002,
            "name": "Odo Samplefield",
            "order": 0,
            "profile_path": None,
            "roles": [
                {"character": "Bad Count", "episode_count": bad_count},
                {"character": "Good Role", "episode_count": 5},
            ],
        },
    ]
    extras = parse(body, TitleType.SERIES)
    odo = next(p for p in extras.people if p.id == 9002)
    assert odo.roles == ("Good Role",)


def test_series_cast_with_only_bad_episode_count_keeps_person_with_no_roles():
    body = series_body()
    body["aggregate_credits"]["cast"] = [
        {
            "id": 9002,
            "name": "Odo Samplefield",
            "order": 0,
            "profile_path": None,
            "roles": [{"character": "Huge", "episode_count": HUGE_400}],
        },
    ]
    extras = parse(body, TitleType.SERIES)
    odo = next(p for p in extras.people if p.id == 9002)
    assert odo.roles == ()


def test_missing_episode_count_still_counts_as_zero():
    body = series_body()
    body["aggregate_credits"]["cast"] = [
        {
            "id": 9002,
            "name": "Odo Samplefield",
            "order": 0,
            "profile_path": None,
            "roles": [{"character": "A Role"}],
        },
    ]
    extras = parse(body, TitleType.SERIES)
    odo = next(p for p in extras.people if p.id == 9002)
    assert odo.roles == ("A Role",)


@pytest.mark.parametrize(
    "published",
    [
        "0001-01-01T00:00:00+23:59",
        "9999-12-31T23:59:59-23:59",
        "0001-01-01T00:00:00+00:00",
        "not a date",
        "",
        "10000-01-01T00:00:00Z",
    ],
)
def test_extreme_or_invalid_published_date_does_not_fail(published):
    body = movie_body()
    body["videos"]["results"] = [
        video("validaaaaaa", name="Valid", published="2024-06-01T00:00:00.000Z"),
        video("extremebbbb", name="Extreme", published=published),
    ]
    extras = parse(body)
    assert [t.youtube_id for t in extras.trailers] == [
        "validaaaaaa",
        "extremebbbb",
    ]


def test_release_type_must_be_real_int_not_bool_or_float():
    body = movie_body(release_dates={
        "results": [
            {
                "iso_3166_1": "US",
                "release_dates": [
                    {"type": True, "certification": "BOOL"},
                    {"type": 3.0, "certification": "FLOAT"},
                    {"type": "3", "certification": "STRING"},
                    {"type": HUGE_400, "certification": "HUGE400"},
                    {"type": HUGE_5000, "certification": "HUGE5000"},
                ],
            },
        ],
    })
    assert parse(body).certification is None

    body["release_dates"]["results"][0]["release_dates"].append(
        {"type": 3, "certification": "PG-13"}
    )
    assert parse(body).certification == Certification("PG-13", "US")


def test_region_lowercase_is_uppercased():
    body = movie_body(release_dates={
        "results": [
            {"iso_3166_1": "DE", "release_dates": [{"type": 3, "certification": "12"}]},
            {"iso_3166_1": "US", "release_dates": [{"type": 3, "certification": "PG-13"}]},
        ],
    })
    assert parse(body, region="de").certification == Certification("12", "DE")


def test_trailer_limit_applies_after_dedupe():
    body = movie_body()
    published = "2025-01-01T00:00:00.000Z"
    results = [
        video("aaaaaaaaaaa", name="Dup", published=published)
        for _ in range(4)
    ]
    results += [
        video(f"unique{i:05d}", name=f"Unique {i}", published=published)
        for i in range(8)
    ]
    body["videos"]["results"] = results
    extras = parse(body)
    assert [t.youtube_id for t in extras.trailers] == [
        "aaaaaaaaaaa",
        *[f"unique{i:05d}" for i in range(7)],
    ]


def test_client_extras_score_capped_and_huge_guarded():
    fake = RecordingTransport(movie_body(vote_average=10**400))
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as client:
        assert client.extras(603, TitleType.MOVIE).score is None

    fake = RecordingTransport(movie_body(vote_average=10.5))
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as client:
        assert client.extras(603, TitleType.MOVIE).score is None

    fake = RecordingTransport(movie_body(vote_average=10))
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as client:
        assert client.extras(603, TitleType.MOVIE).score == 10.0
