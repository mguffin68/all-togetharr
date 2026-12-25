"""Tests for task 120a: proxy transport + timeouts in CardigannClient."""

import httpx
import pytest

from all_togetharr.indexers.cardigann import client as client_mod
from all_togetharr.indexers.cardigann.client import CardigannClient

SITE = "https://tracker.test/"

_recorded: list[dict] = []


class Fake(httpx.MockTransport):
    def __init__(self, **kwargs):
        _recorded.append(kwargs)
        super().__init__(lambda req: httpx.Response(200, text="via proxy"))


@pytest.fixture(autouse=True)
def _reset_recorded():
    _recorded.clear()
    yield
    _recorded.clear()


def test_proxy_transport_socks(monkeypatch):
    monkeypatch.setattr(client_mod.httpx, "HTTPTransport", Fake)
    c = CardigannClient(SITE, proxy="socks5://127.0.0.1:1080")
    assert _recorded == [{"proxy": "socks5://127.0.0.1:1080"}]
    assert c.request("GET", "browse.php").text == "via proxy"


def test_proxy_transport_http(monkeypatch):
    monkeypatch.setattr(client_mod.httpx, "HTTPTransport", Fake)
    CardigannClient(SITE, proxy="http://proxy.test:3128")
    assert _recorded == [{"proxy": "http://proxy.test:3128"}]


def test_no_proxy_no_fake_construction(monkeypatch):
    monkeypatch.setattr(client_mod.httpx, "HTTPTransport", Fake)
    CardigannClient(SITE)
    assert _recorded == []


def test_injected_transport_wins(monkeypatch):
    monkeypatch.setattr(client_mod.httpx, "HTTPTransport", Fake)
    CardigannClient(
        SITE,
        transport=httpx.MockTransport(lambda req: httpx.Response(200)),
        proxy="http://p.test:3128",
    )
    assert _recorded == []


def test_unsupported_proxy_scheme_raises(monkeypatch):
    monkeypatch.setattr(client_mod.httpx, "HTTPTransport", Fake)
    with pytest.raises(ValueError, match="unsupported proxy scheme"):
        CardigannClient(SITE, proxy="ftp://p.test")
    with pytest.raises(ValueError, match="unsupported proxy scheme"):
        CardigannClient(SITE, proxy="p.test:3128")
    assert _recorded == []


def test_real_socks_support_constructs():
    CardigannClient(SITE, proxy="socks5://127.0.0.1:1080")


def test_timeouts_defaults():
    c = CardigannClient(SITE, transport=httpx.MockTransport(lambda req: httpx.Response(200)))
    assert c._client.timeout.connect == 10.0
    assert c._client.timeout.read == 30.0


def test_timeouts_small_timeout():
    c = CardigannClient(
        SITE,
        transport=httpx.MockTransport(lambda req: httpx.Response(200)),
        timeout=5.0,
    )
    assert c._client.timeout.connect == 5.0
    assert c._client.timeout.read == 5.0


def test_proxy_credentials_are_secrets():
    c = CardigannClient(
        SITE,
        transport=httpx.MockTransport(lambda req: httpx.Response(200)),
        proxy="http://user:pw123@p.test:3128",
    )
    assert "pw123" not in c.redact("http://user:pw123@p.test:3128")
    assert "pw123" not in c.redact("connect failed password pw123")


def test_encoded_proxy_password_is_secret():
    c = CardigannClient(
        SITE,
        transport=httpx.MockTransport(lambda req: httpx.Response(200)),
        proxy="http://user:p%40ss@p.test:3128",
    )
    assert "p@ss" not in c.redact("auth p@ss")
    assert "p%40ss" not in c.redact("auth p%40ss")


def test_encoding_attribute():
    assert CardigannClient(SITE, encoding="windows-1251").encoding == "windows-1251"
    assert CardigannClient(SITE).encoding is None
