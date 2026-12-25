import pytest

from all_togetharr.downloads.fetch import ReleaseFetchError, ReleaseFetchErrorKind


def test_unauthorized_kind():
    exc = ReleaseFetchError(ReleaseFetchErrorKind.UNAUTHORIZED)
    assert exc.kind == "unauthorized"
    assert str(exc) == "Release fetch: indexer login failed"


def test_rate_limited_kind():
    exc = ReleaseFetchError(ReleaseFetchErrorKind.RATE_LIMITED)
    assert exc.kind == "rate_limited"
    assert str(exc) == "Release fetch: indexer is rate limiting requests"


def test_old_kinds_keep_messages():
    unreachable = ReleaseFetchError(ReleaseFetchErrorKind.UNREACHABLE)
    bad_response = ReleaseFetchError(ReleaseFetchErrorKind.BAD_RESPONSE)
    too_large = ReleaseFetchError(ReleaseFetchErrorKind.TOO_LARGE)
    assert str(unreachable) == "Release fetch: source is unreachable"
    assert str(bad_response) == "Release fetch: unexpected response"
    assert str(too_large) == "Release fetch: torrent file is too large"


def test_unknown_kind_raises_keyerror():
    with pytest.raises(KeyError):
        ReleaseFetchError("nope")
