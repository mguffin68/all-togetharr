"""Task 126 part 2: PeerCountryLookup against a fake reader."""

import logging
from pathlib import Path

import pytest

from all_togetharr.downloads.peer_country import PeerCountryLookup

LOGGER_NAME = "all_togetharr.downloads.peer_country"
US_RECORD = {"country": {"iso_code": "US"}}


class FakeReader:
    def __init__(self, record=US_RECORD, *, error=None):
        self.record = record
        self.error = error
        self.calls = []

    def get(self, ip):
        self.calls.append(ip)
        if self.error is not None:
            raise self.error
        return self.record


def make_lookup(reader):
    return PeerCountryLookup(Path("country.mmdb"), opener=lambda _path: reader)


def test_ipv4_with_port_looks_up_the_host():
    reader = FakeReader()

    assert make_lookup(reader).country("8.8.8.8:51413") == "US"
    assert reader.calls == ["8.8.8.8"]


def test_bracketed_ipv6_with_port_looks_up_the_host():
    reader = FakeReader()

    assert make_lookup(reader).country("[2001:4860:4860::8888]:51413") == "US"
    assert reader.calls == ["2001:4860:4860::8888"]


def test_unbracketed_ipv6_with_port_looks_up_the_host_without_the_port():
    # Built-in engine form: the last group is the port, not part of the host.
    reader = FakeReader()

    assert make_lookup(reader).country("2001:4860:4860::1:6881") == "US"
    assert reader.calls == ["2001:4860:4860::1"]


def test_ipv4_without_a_port_looks_up_the_whole_text():
    reader = FakeReader()

    assert make_lookup(reader).country("8.8.8.8") == "US"
    assert reader.calls == ["8.8.8.8"]


def test_bracketed_ipv6_without_a_port_looks_up_the_host():
    reader = FakeReader()

    assert make_lookup(reader).country("[2001:4860:4860::8888]") == "US"
    assert reader.calls == ["2001:4860:4860::8888"]


def test_unbracketed_ipv6_without_a_port_looks_up_the_whole_text():
    reader = FakeReader()

    assert make_lookup(reader).country("2001:4860:4860::8888") == "US"
    assert reader.calls == ["2001:4860:4860::8888"]


def test_ipv4_mapped_ipv6_looks_up_the_ipv4_address():
    reader = FakeReader()

    assert make_lookup(reader).country("[::ffff:8.8.8.8]:1") == "US"
    assert reader.calls == ["8.8.8.8"]


def test_unbracketed_ipv4_mapped_ipv6_with_port_looks_up_the_ipv4_address():
    reader = FakeReader()

    assert make_lookup(reader).country("::ffff:8.8.8.8:51413") == "US"
    assert reader.calls == ["8.8.8.8"]


def test_portless_unbracketed_ipv4_mapped_ipv6_looks_up_the_ipv4_address():
    reader = FakeReader()

    assert make_lookup(reader).country("::ffff:8.8.8.8") == "US"
    assert reader.calls == ["8.8.8.8"]


def test_portless_private_ipv4_mapped_ipv6_gives_none():
    reader = FakeReader()

    assert make_lookup(reader).country("::ffff:192.168.1.5") is None
    assert reader.calls == []


def test_portless_ipv6_ending_in_hex_is_looked_up_whole():
    reader = FakeReader()

    assert make_lookup(reader).country("2001:4860:4860::1:abcd") == "US"
    assert reader.calls == ["2001:4860:4860::1:abcd"]


@pytest.mark.parametrize(
    "address",
    [
        "8.8.8.8:notaport",
        "8.8.8.8:99999",
        "[2001:4860:4860::8888]:notaport",
        "[2001:4860:4860::8888]garbage",
    ],
)
def test_malformed_port_or_suffix_gives_none_without_reaching_the_reader(address):
    reader = FakeReader()

    assert make_lookup(reader).country(address) is None
    assert reader.calls == []


@pytest.mark.parametrize(
    "address",
    [
        "192.168.1.5:1",
        "127.0.0.1:1",
        "100.64.0.1:1",
        "[fe80::1]:1",
        "2001:db8::1:1234",
        "[::ffff:192.168.1.5]:1",
        "hidden-peer.i2p:1234",
        "hidden-peer.i2p",
        "",
        "not-an-address",
        "[unclosed",
        "[]:1",
        "8.8.8.8:1:2",
    ],
)
def test_non_global_and_malformed_addresses_give_none_without_reaching_the_reader(
    address,
):
    reader = FakeReader()

    assert make_lookup(reader).country(address) is None
    assert reader.calls == []


def test_no_path_gives_none_without_opening_or_warning(caplog):
    opened = []

    def opener(path):
        opened.append(path)
        return FakeReader()

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        lookup = PeerCountryLookup(None, opener=opener)

    assert opened == []
    assert caplog.records == []
    assert lookup.country("8.8.8.8:51413") is None


def test_missing_file_gives_none_and_one_warning(caplog, tmp_path):
    missing = tmp_path / "missing.mmdb"
    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        lookup = PeerCountryLookup(missing)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    message = caplog.records[0].getMessage()
    assert "FileNotFoundError" in message
    assert str(missing) not in message
    assert lookup.country("8.8.8.8:51413") is None


@pytest.mark.parametrize("content", [b"", b"not a maxminddb file"])
def test_corrupt_or_empty_database_file_gives_none_and_one_warning(
    caplog, tmp_path, content
):
    corrupt = tmp_path / "corrupt.mmdb"
    corrupt.write_bytes(content)

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        lookup = PeerCountryLookup(corrupt)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    message = caplog.records[0].getMessage()
    assert "InvalidDatabaseError" in message
    assert str(corrupt) not in message
    assert lookup.country("8.8.8.8:51413") is None


def test_opener_that_raises_gives_none_and_one_warning(caplog):
    def opener(_path):
        raise OSError("boom")

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        lookup = PeerCountryLookup(Path("country.mmdb"), opener=opener)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    message = caplog.records[0].getMessage()
    assert "OSError" in message
    assert "boom" not in message
    assert lookup.country("8.8.8.8:51413") is None


def test_warning_names_the_exception_class_only(caplog):
    def opener(_path):
        raise PermissionError(
            13, "Permission denied", "/secret/geoip/country.mmdb", "8.8.8.8"
        )

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        lookup = PeerCountryLookup(Path("/secret/geoip/country.mmdb"), opener=opener)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    message = caplog.records[0].getMessage()
    assert "PermissionError" in message
    assert "disabled" in message
    assert "/secret" not in message
    assert "8.8.8.8" not in message
    assert lookup.country("8.8.8.8:51413") is None


def test_reader_that_raises_gives_none():
    reader = FakeReader(error=RuntimeError("boom"))

    assert make_lookup(reader).country("8.8.8.8:51413") is None


@pytest.mark.parametrize(
    "record",
    [
        None,
        {},
        {"country": None},
        {"country": {}},
        {"country": {"iso_code": "USA"}},
        {"country": {"iso_code": "U"}},
        {"country": {"iso_code": "U1"}},
        {"country": {"iso_code": ""}},
        {"country": {"iso_code": 12}},
        {"country": {"iso_code": None}},
    ],
)
def test_malformed_records_give_none(record):
    assert make_lookup(FakeReader(record=record)).country("8.8.8.8:51413") is None


def test_deprecated_country_code_key_is_ignored():
    reader = FakeReader(record={"country_code": "US"})

    assert make_lookup(reader).country("8.8.8.8:51413") is None
    assert reader.calls == ["8.8.8.8"]


def test_lowercase_iso_code_is_returned_upper_case():
    reader = FakeReader(record={"country": {"iso_code": "de"}})

    assert make_lookup(reader).country("8.8.8.8:51413") == "DE"


def test_country_never_logs(caplog):
    reader = FakeReader()

    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        assert make_lookup(reader).country("8.8.8.8:51413") == "US"
        assert make_lookup(FakeReader(error=RuntimeError("boom"))).country(
            "8.8.8.8:51413"
        ) is None

    assert caplog.records == []
