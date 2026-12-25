"""Task 39c: TRaSH-Guides JSON import and export for custom formats."""

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from all_togetharr.decisions.formats import Format, matches, spec_from_dict
from all_togetharr.decisions.models import CustomFormat
from all_togetharr.decisions.parser import parse_release
from all_togetharr.decisions.trash import from_trash, to_trash
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
FORMATS_URL = "/api/v1/custom-formats"
IMPORT_URL = f"{FORMATS_URL}/import"
FIXTURES = Path(__file__).parent / "fixtures" / "trash"


def load_fixture(filename: str) -> dict:
    return json.loads((FIXTURES / filename).read_text())


def login_as(client, role, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN, "Admin")
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


# ---------------------------------------------------------------------------
# Pure: from_trash on the real TRaSH-Guides fixtures
# ---------------------------------------------------------------------------


def test_x265_imports_release_title_and_skips_quality_modifier():
    fmt, skipped = from_trash(load_fixture("x265.json"))

    assert fmt["name"] == "x265"
    assert fmt["include_when_renaming"] is False
    assert fmt["specifications"] == [
        {
            "name": "x|h265",
            "kind": "release_title",
            "negate": False,
            "required": True,
            "value": "[xh][ ._-]?265|\\bHEVC(\\b|\\d)",
        }
    ]
    assert skipped == [
        {"name": "Not Remux", "implementation": "QualityModifierSpecification"}
    ]


def test_hd_bluray_tier_imports_source_resolution_and_groups():
    fixture = load_fixture("hd-bluray-tier-01.json")
    fmt, skipped = from_trash(fixture)

    assert fmt["name"] == "HD Bluray Tier 01"
    assert fmt["include_when_renaming"] is False

    by_name = {spec["name"]: spec for spec in fmt["specifications"]}
    assert by_name["BLURAY"] == {
        "name": "BLURAY",
        "kind": "source",
        "negate": False,
        "required": True,
        "value": "BluRay",
    }
    assert by_name["Not 2160p"] == {
        "name": "Not 2160p",
        "kind": "resolution",
        "negate": True,
        "required": True,
        "value": 2160,
    }

    groups = [spec for spec in fmt["specifications"] if spec["kind"] == "release_group"]
    fixture_groups = [
        spec
        for spec in fixture["specifications"]
        if spec["implementation"] == "ReleaseGroupSpecification"
    ]
    assert len(groups) == len(fixture_groups)
    for group, fixture_group in zip(groups, fixture_groups, strict=True):
        assert group["name"] == fixture_group["name"]
        assert group["value"] == fixture_group["fields"]["value"]
        assert group["negate"] is False
        assert group["required"] is False

    assert skipped == [
        {"name": "Not REMUX", "implementation": "QualityModifierSpecification"}
    ]


def test_br_disk_imports_fully():
    fixture = load_fixture("br-disk.json")
    fmt, skipped = from_trash(fixture)

    assert fmt["name"] == "BR-DISK"
    assert skipped == []
    assert fmt["specifications"] == [
        {
            "name": "BR-DISK",
            "kind": "release_title",
            "negate": False,
            "required": True,
            "value": fixture["specifications"][0]["fields"]["value"],
        }
    ]


def test_br_disk_regex_matches_bluray_and_rejects_x264():
    fmt, _ = from_trash(load_fixture("br-disk.json"))
    fmt_obj = Format(
        name=fmt["name"],
        specifications=[spec_from_dict(spec) for spec in fmt["specifications"]],
    )

    good = "Movie 2020 1080p Blu-ray AVC DTS-HD MA 5.1-GRP"
    bad = "Movie.2020.1080p.BluRay.x264-GRP"

    assert matches(fmt_obj, parse_release(good), release_name=good, size_bytes=0, flags=[])
    assert not matches(fmt_obj, parse_release(bad), release_name=bad, size_bytes=0, flags=[])


def test_from_trash_rejects_malformed_objects():
    with pytest.raises(ValueError):
        from_trash({"specifications": []})
    with pytest.raises(ValueError):
        from_trash({"name": "", "specifications": []})
    with pytest.raises(ValueError):
        from_trash({"name": 5, "specifications": []})
    with pytest.raises(ValueError):
        from_trash({"name": "x", "specifications": "nope"})
    with pytest.raises(ValueError):
        from_trash({"name": "x"})


def test_unknown_source_and_flag_values_are_skipped():
    fmt, skipped = from_trash(
        {
            "name": "odd",
            "specifications": [
                {
                    "name": "BRDISK",
                    "implementation": "SourceSpecification",
                    "negate": False,
                    "required": False,
                    "fields": {"value": 10},
                },
                {
                    "name": "weird",
                    "implementation": "IndexerFlagSpecification",
                    "negate": False,
                    "required": False,
                    "fields": {"value": 8},
                },
                {
                    "name": "lang",
                    "implementation": "LanguageSpecification",
                    "negate": False,
                    "required": False,
                    "fields": {"value": 1},
                },
            ],
        }
    )

    assert fmt["specifications"] == []
    assert skipped == [
        {"name": "BRDISK", "implementation": "SourceSpecification"},
        {"name": "weird", "implementation": "IndexerFlagSpecification"},
        {"name": "lang", "implementation": "LanguageSpecification"},
    ]


# ---------------------------------------------------------------------------
# Pure: size and indexer-flag value conversion, both ways
# ---------------------------------------------------------------------------


def test_size_and_indexer_flag_conversion_both_ways():
    obj = {
        "name": "big",
        "includeCustomFormatWhenRenaming": True,
        "specifications": [
            {
                "name": "Size",
                "implementation": "SizeSpecification",
                "negate": False,
                "required": True,
                "fields": {"min": 1.5, "max": 10},
            },
            {
                "name": "NoMax",
                "implementation": "SizeSpecification",
                "negate": False,
                "required": False,
                "fields": {"min": 2},
            },
            {
                "name": "FL",
                "implementation": "IndexerFlagSpecification",
                "negate": False,
                "required": True,
                "fields": {"value": 1},
            },
        ],
    }

    fmt, skipped = from_trash(obj)
    assert skipped == []
    assert fmt["include_when_renaming"] is True
    by_name = {spec["name"]: spec for spec in fmt["specifications"]}
    assert by_name["Size"]["kind"] == "size"
    assert by_name["Size"]["value"] == {"min_gb": 1.5, "max_gb": 10}
    assert by_name["NoMax"]["value"] == {"min_gb": 2, "max_gb": None}
    assert by_name["FL"]["kind"] == "indexer_flag"
    assert by_name["FL"]["value"] == "freeleech"

    exported = to_trash(fmt["name"], fmt["include_when_renaming"], fmt["specifications"])
    assert exported["includeCustomFormatWhenRenaming"] is True
    out = {spec["name"]: spec for spec in exported["specifications"]}
    assert out["Size"]["implementation"] == "SizeSpecification"
    assert out["Size"]["fields"] == {"min": 1.5, "max": 10}
    assert out["Size"]["required"] is True
    assert out["NoMax"]["fields"] == {"min": 2, "max": 0}
    assert out["FL"]["implementation"] == "IndexerFlagSpecification"
    assert out["FL"]["fields"] == {"value": 1}


def test_to_trash_drops_specs_without_a_radarr_equivalent():
    exported = to_trash(
        "mixed",
        True,
        [
            {
                "name": "x265",
                "kind": "codec",
                "negate": False,
                "required": True,
                "value": "x265",
            },
            {
                "name": "hdr",
                "kind": "indexer_flag",
                "negate": False,
                "required": False,
                "value": "hdr",
            },
            {
                "name": "odd",
                "kind": "source",
                "negate": False,
                "required": False,
                "value": "BRDISK",
            },
            {
                "name": "t",
                "kind": "release_title",
                "negate": False,
                "required": False,
                "value": "abc",
            },
        ],
    )

    assert exported["name"] == "mixed"
    assert exported["includeCustomFormatWhenRenaming"] is True
    assert exported["specifications"] == [
        {
            "name": "t",
            "implementation": "ReleaseTitleSpecification",
            "negate": False,
            "required": False,
            "fields": {"value": "abc"},
        }
    ]


# ---------------------------------------------------------------------------
# Pure: round trip
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename", ["x265.json", "hd-bluray-tier-01.json", "br-disk.json"]
)
def test_round_trip_matches_fixture_minus_skipped(filename):
    fixture = load_fixture(filename)
    fmt, skipped = from_trash(fixture)
    exported = to_trash(fmt["name"], fmt["include_when_renaming"], fmt["specifications"])

    assert exported["name"] == fixture["name"]
    assert exported["includeCustomFormatWhenRenaming"] == (
        fixture["includeCustomFormatWhenRenaming"]
    )

    skipped_keys = {(spec["name"], spec["implementation"]) for spec in skipped}
    expected = [
        spec
        for spec in fixture["specifications"]
        if (spec["name"], spec["implementation"]) not in skipped_keys
    ]
    assert len(exported["specifications"]) == len(expected)
    for got, want in zip(exported["specifications"], expected, strict=True):
        assert got["name"] == want["name"]
        assert got["implementation"] == want["implementation"]
        assert got["negate"] == want["negate"]
        assert got["required"] == want["required"]
        assert got["fields"]["value"] == want["fields"]["value"]


# ---------------------------------------------------------------------------
# API: TRaSH import
# ---------------------------------------------------------------------------


def test_import_single_object_creates(admin, session):
    response = admin.post(IMPORT_URL, json=load_fixture("x265.json"))

    assert response.status_code == 200
    body = response.json()
    item = body["items"][0]
    assert item["name"] == "x265"
    assert item["created"] is True
    assert isinstance(item["id"], int)
    assert body["skipped"] == [
        {
            "format": "x265",
            "name": "Not Remux",
            "implementation": "QualityModifierSpecification",
        }
    ]

    stored = session.get(CustomFormat, item["id"])
    assert stored is not None
    assert stored.include_when_renaming is False
    assert [spec["kind"] for spec in stored.specifications] == ["release_title"]


def test_import_list_of_all_fixtures(admin):
    fixtures = [
        load_fixture("x265.json"),
        load_fixture("hd-bluray-tier-01.json"),
        load_fixture("br-disk.json"),
    ]
    response = admin.post(IMPORT_URL, json=fixtures)

    assert response.status_code == 200
    body = response.json()
    assert [item["name"] for item in body["items"]] == [
        "x265",
        "HD Bluray Tier 01",
        "BR-DISK",
    ]
    assert all(item["created"] is True for item in body["items"])
    assert body["skipped"] == [
        {
            "format": "x265",
            "name": "Not Remux",
            "implementation": "QualityModifierSpecification",
        },
        {
            "format": "HD Bluray Tier 01",
            "name": "Not REMUX",
            "implementation": "QualityModifierSpecification",
        },
    ]

    listed = [item["name"] for item in admin.get(FORMATS_URL).json()["items"]]
    assert sorted(listed) == ["BR-DISK", "HD Bluray Tier 01", "x265"]


def test_reimport_updates_instead_of_duplicating(admin, session):
    first = admin.post(IMPORT_URL, json=load_fixture("x265.json"))
    fmt_id = first.json()["items"][0]["id"]

    again = admin.post(
        IMPORT_URL,
        json={
            "name": "x265",
            "includeCustomFormatWhenRenaming": True,
            "specifications": [
                {
                    "name": "fresh",
                    "implementation": "ReleaseTitleSpecification",
                    "negate": True,
                    "required": False,
                    "fields": {"value": "abc"},
                }
            ],
        },
    )

    assert again.status_code == 200
    item = again.json()["items"][0]
    assert item["created"] is False
    assert item["id"] == fmt_id

    listed = admin.get(FORMATS_URL).json()["items"]
    assert [entry["name"] for entry in listed] == ["x265"]

    stored = session.get(CustomFormat, fmt_id)
    assert stored.include_when_renaming is True
    assert stored.specifications == [
        {
            "name": "fresh",
            "kind": "release_title",
            "negate": True,
            "required": False,
            "value": "abc",
        }
    ]


def test_import_with_invalid_regex_saves_nothing(admin, session):
    bad = {
        "name": "bad",
        "specifications": [
            {
                "name": "t",
                "implementation": "ReleaseTitleSpecification",
                "negate": False,
                "required": False,
                "fields": {"value": "(unclosed"},
            }
        ],
    }
    response = admin.post(IMPORT_URL, json=[load_fixture("br-disk.json"), bad])

    assert response.status_code == 422
    assert admin.get(FORMATS_URL).json()["items"] == []
    assert session.scalars(select(CustomFormat)).first() is None


def test_import_rejects_malformed_body(admin):
    assert admin.post(IMPORT_URL, json={"specifications": []}).status_code == 422
    assert admin.post(IMPORT_URL, json=[{"name": "x"}]).status_code == 422
    assert admin.get(FORMATS_URL).json()["items"] == []


@pytest.mark.parametrize("role", [Role.VIEWER, Role.REQUESTER, Role.MANAGER])
def test_import_requires_admin(client, role):
    login_as(client, role)

    assert client.post(IMPORT_URL, json=load_fixture("x265.json")).status_code == 403


# ---------------------------------------------------------------------------
# API: TRaSH export
# ---------------------------------------------------------------------------


def test_export_round_trip_matches_fixture(admin):
    fmt_id = admin.post(IMPORT_URL, json=load_fixture("br-disk.json")).json()["items"][0]["id"]

    response = admin.get(f"{FORMATS_URL}/{fmt_id}/export")

    assert response.status_code == 200
    exported = response.json()
    fixture = load_fixture("br-disk.json")
    assert exported["name"] == fixture["name"]
    assert exported["includeCustomFormatWhenRenaming"] == fixture["includeCustomFormatWhenRenaming"]
    assert exported["specifications"] == fixture["specifications"]


def test_export_missing_format_is_not_found(admin):
    assert admin.get(f"{FORMATS_URL}/999/export").status_code == 404


@pytest.mark.parametrize("role", [Role.VIEWER, Role.REQUESTER])
def test_export_requires_manager(client, role):
    login_as(client, role)

    assert client.get(f"{FORMATS_URL}/999/export").status_code == 403
