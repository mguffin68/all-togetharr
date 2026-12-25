"""Task 39a: Custom format model, matcher and migration."""

import pytest
from sqlalchemy import create_engine

from all_togetharr.decisions.formats import (
    KINDS,
    Format,
    Specification,
    matches,
    matching_formats,
    spec_from_dict,
)
from all_togetharr.decisions.parser import parse_release
from all_togetharr.platform.migrations import run_migrations

GB = 1024**3

MATRIX = "The.Matrix.2024.1080p.WEB-DL.x265-GROUP"
NO_GROUP = "The.Matrix.2024.1080p.WEB-DL.x265"
INCEPTION = "Inception.2010.720p.BluRay.x264-GRP"

CASES = [
    # (release_name, size_bytes, flags, spec_dicts, expected)
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "title", "kind": "release_title", "value": "matrix"}],
        True, id="release_title_pass",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "title", "kind": "release_title", "value": "inception"}],
        False, id="release_title_fail",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "title", "kind": "release_title", "value": "the.matrix"}],
        True, id="release_title_case_insensitive",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "title", "kind": "release_title", "value": "("}],
        False, id="release_title_bad_regex_fails",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "group", "kind": "release_group", "value": "group"}],
        True, id="release_group_pass",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "group", "kind": "release_group", "value": "other"}],
        False, id="release_group_fail",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "group", "kind": "release_group", "value": "GROUP"}],
        True, id="release_group_case_insensitive",
    ),
    pytest.param(
        NO_GROUP, 2 * GB, [],
        [{"name": "group", "kind": "release_group", "value": "group"}],
        False, id="release_group_absent_fails",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "source", "kind": "source", "value": "WEB-DL"}],
        True, id="source_pass",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "source", "kind": "source", "value": "web-dl"}],
        True, id="source_case_insensitive",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "source", "kind": "source", "value": "BluRay"}],
        False, id="source_fail",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "res", "kind": "resolution", "value": "1080"}],
        True, id="resolution_pass",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "res", "kind": "resolution", "value": "720"}],
        False, id="resolution_fail",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "res", "kind": "resolution", "value": 1080}],
        True, id="resolution_int_value",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "codec", "kind": "codec", "value": "x265"}],
        True, id="codec_pass",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "codec", "kind": "codec", "value": "X265"}],
        True, id="codec_case_insensitive",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "codec", "kind": "codec", "value": "x264"}],
        False, id="codec_fail",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "size", "kind": "size", "value": {"min_gb": 1}}],
        True, id="size_min_only_pass",
    ),
    pytest.param(
        MATRIX, GB // 2, [],
        [{"name": "size", "kind": "size", "value": {"min_gb": 1}}],
        False, id="size_min_only_fail",
    ),
    pytest.param(
        MATRIX, GB // 2, [],
        [{"name": "size", "kind": "size", "value": {"max_gb": 1}}],
        True, id="size_max_only_pass",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "size", "kind": "size", "value": {"max_gb": 1}}],
        False, id="size_max_only_fail",
    ),
    pytest.param(
        MATRIX, int(1.5 * GB), [],
        [{"name": "size", "kind": "size", "value": {"min_gb": 1, "max_gb": 2}}],
        True, id="size_both_in_range",
    ),
    pytest.param(
        MATRIX, 3 * GB, [],
        [{"name": "size", "kind": "size", "value": {"min_gb": 1, "max_gb": 2}}],
        False, id="size_both_out_of_range",
    ),
    pytest.param(
        MATRIX, GB, [],
        [{"name": "size", "kind": "size", "value": {"min_gb": 1, "max_gb": 2}}],
        True, id="size_boundary_inclusive",
    ),
    pytest.param(
        MATRIX, 2 * GB, ["HDR", "20FPS"],
        [{"name": "flag", "kind": "indexer_flag", "value": "hdr"}],
        True, id="indexer_flag_pass_case_insensitive",
    ),
    pytest.param(
        MATRIX, 2 * GB, ["HDR", "20FPS"],
        [{"name": "flag", "kind": "indexer_flag", "value": "lossy"}],
        False, id="indexer_flag_fail",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "title", "kind": "release_title", "value": "matrix", "negate": True}],
        False, id="negate_inverts_pass",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [{"name": "title", "kind": "release_title", "value": "inception", "negate": True}],
        True, id="negate_inverts_fail",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [
            {"name": "title", "kind": "release_title", "value": "inception", "required": True},
            {"name": "source", "kind": "source", "value": "WEB-DL"},
        ],
        False, id="required_fail_blocks",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [
            {"name": "title", "kind": "release_title", "value": "matrix", "required": True},
            {"name": "source", "kind": "source", "value": "BluRay"},
        ],
        False, id="required_pass_non_required_fail",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [
            {"name": "title", "kind": "release_title", "value": "matrix", "required": True},
            {"name": "source", "kind": "source", "value": "WEB-DL"},
        ],
        True, id="required_pass_non_required_pass",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [
            {"name": "t1", "kind": "release_title", "value": "inception"},
            {"name": "t2", "kind": "release_title", "value": "matrix"},
        ],
        True, id="two_same_kind_or_pass",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [
            {"name": "t1", "kind": "release_title", "value": "inception"},
            {"name": "t2", "kind": "release_title", "value": "interstellar"},
        ],
        False, id="two_same_kind_or_fail",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [
            {"name": "title", "kind": "release_title", "value": "matrix"},
            {"name": "source", "kind": "source", "value": "WEB-DL"},
        ],
        True, id="two_kinds_and_pass",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [
            {"name": "title", "kind": "release_title", "value": "matrix"},
            {"name": "source", "kind": "source", "value": "BluRay"},
        ],
        False, id="two_kinds_and_fail",
    ),
    pytest.param(
        MATRIX, 2 * GB, [],
        [],
        False, id="empty_format_never_matches",
    ),
    pytest.param(
        INCEPTION, GB, [],
        [{"name": "source", "kind": "source", "value": "bluray"}],
        True, id="inception_source_pass",
    ),
    pytest.param(
        INCEPTION, GB, [],
        [{"name": "res", "kind": "resolution", "value": "720"}],
        True, id="inception_resolution_pass",
    ),
]


@pytest.mark.parametrize(
    "release_name, size_bytes, flags, spec_dicts, expected",
    CASES,
)
def test_matches(release_name, size_bytes, flags, spec_dicts, expected):
    parsed = parse_release(release_name)
    fmt = Format(name="test", specifications=[spec_from_dict(d) for d in spec_dicts])
    result = matches(
        fmt, parsed,
        release_name=release_name, size_bytes=size_bytes, flags=flags,
    )
    assert result is expected


def test_matching_formats_keeps_input_order():
    parsed = parse_release(MATRIX)
    f1 = Format(name="one", specifications=[
        spec_from_dict({"name": "t", "kind": "release_title", "value": "matrix"}),
    ])
    f2 = Format(name="two", specifications=[
        spec_from_dict({"name": "t", "kind": "release_title", "value": "inception"}),
    ])
    f3 = Format(name="three", specifications=[
        spec_from_dict({"name": "s", "kind": "source", "value": "web-dl"}),
    ])
    result = matching_formats(
        [f1, f2, f3], parsed, release_name=MATRIX, size_bytes=2 * GB, flags=[]
    )
    assert result == [f1, f3]


def test_spec_from_dict_rejects_unknown_kind():
    with pytest.raises(ValueError):
        spec_from_dict({"name": "x", "kind": "bogus", "value": "y"})


@pytest.mark.parametrize("kind", KINDS)
def test_spec_from_dict_accepts_all_kinds(kind):
    spec = spec_from_dict({"name": "x", "kind": kind, "value": "v"})
    assert spec.kind == kind


def test_spec_from_dict_defaults():
    spec = spec_from_dict({"name": "label", "kind": "source", "value": "WEB-DL"})
    expected = Specification(
        name="label", kind="source", negate=False, required=False, value="WEB-DL"
    )
    assert spec == expected


def test_migration_0021_custom_formats_upgrade_downgrade(settings, tmp_path, monkeypatch):
    """Migration 0021 adds and removes the custom_formats table cleanly."""
    from alembic import command
    from sqlalchemy import inspect as sa_inspect

    from all_togetharr.platform.migrations import alembic_config

    def table_names():
        return set(sa_inspect(engine).get_table_names())

    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    assert "custom_formats" in table_names()

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0020_download_speed_eta")
    assert "custom_formats" not in table_names()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    assert "custom_formats" in table_names()

    engine.dispose()
