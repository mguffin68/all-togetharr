import logging

import httpx
import pytest

from all_togetharr.indexers.cardigann.client import CardigannClient, CardigannError
from all_togetharr.indexers.torznab import TorznabErrorKind
from all_togetharr.platform.logging import RingBufferHandler, redact, redact_tracker_keys


def test_passkey_in_query_is_redacted():
    assert (
        redact("https://t.test/search?q=x&passkey=SEKRET123")
        == "https://t.test/search?q=x&passkey=REDACTED"
    )


@pytest.mark.parametrize("name", ["passkey", "rsskey", "authkey", "torrent_pass", "auth", "key"])
def test_each_tracker_key_is_redacted(name):
    assert (
        redact(f"https://t.test/rss?{name}=V4LUE99&cat=1")
        == f"https://t.test/rss?{name}=REDACTED&cat=1"
    )


def test_name_match_is_case_insensitive():
    assert redact("https://t.test/s?PassKey=ABCD1234") == "https://t.test/s?PassKey=REDACTED"


def test_fragment_is_kept():
    assert (
        redact("https://t.test/s?passkey=ABCD1234#top")
        == "https://t.test/s?passkey=REDACTED#top"
    )


def test_similar_names_are_untouched():
    s = "https://t.test/s?keyword=foo&keywords=bar&author=me&monkey=1"
    assert redact(s) == s
    assert redact("monkey=1 donkey=2") == "monkey=1 donkey=2"


@pytest.mark.parametrize(
    "text",
    [
        'passkey="dq-secret"',
        "passkey='sq-secret'",
        '{"passkey": "json-secret"}',
        '{"rsskey":"json-rss-secret"}',
    ],
)
def test_quoted_tracker_values_are_redacted(text):
    cleaned = redact_tracker_keys(text)

    for secret in ("dq-secret", "sq-secret", "json-secret", "json-rss-secret"):
        assert secret not in cleaned
    assert "REDACTED" in cleaned


@pytest.mark.parametrize(
    "text",
    [
        "token bucket full",
        "cookie consent page",
        "the api key field is empty",
    ],
)
def test_ordinary_words_are_unchanged(text):
    assert redact_tracker_keys(text) == text


def test_transport_error_detail_drops_passkey():
    def handler(request):
        raise httpx.ConnectError(f"connect failed for {request.url}", request=request)

    client = CardigannClient("https://t.test/", transport=httpx.MockTransport(handler))
    with pytest.raises(CardigannError) as ei:
        client.request("GET", "/search?q=x&passkey=SEKRET123")

    assert ei.value.kind == TorznabErrorKind.UNREACHABLE
    assert "SEKRET123" not in (ei.value.detail or "")
    assert "passkey=REDACTED" in ei.value.detail


def test_in_app_log_drops_passkey():
    handler = RingBufferHandler(capacity=10)
    log = logging.getLogger("all_togetharr.indexers.test150")
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        log.warning("search failed: https://t.test/s?passkey=SEKRET123")
    finally:
        log.removeHandler(handler)

    assert "SEKRET123" not in handler.records()[-1]["message"]
    assert "passkey=REDACTED" in handler.records()[-1]["message"]
