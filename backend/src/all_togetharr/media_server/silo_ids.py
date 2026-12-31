"""Decode Silo Jellyfin-compatible item ids into content ids.

Silo packs a content id (``movie-tmdb-228064`` and friends) into the 15
payload bytes of a client-facing UUID: byte 0 is the kind (``2`` for an
item), and the payload is the binary content-id form from Silo's
``internal/contentid`` (a format tag, a provider code, uvarints, and
zero padding). ``content_id`` reverses that packing, re-packing the
decoded id and requiring all 16 bytes to match, so a UUID Silo could
not have produced is rejected.
"""

import re

_DASHED_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_PLAIN_RE = re.compile(r"[0-9a-fA-F]{32}")
_NUMERIC_RE = re.compile(r"[0-9]+")
_IMDB_RE = re.compile(r"tt[0-9]+")
_HEX_RE = re.compile(r"[0-9a-fA-F]+")

_TAG_MOVIE = 0xC0
_TAG_SERIES = 0xC1
_TAG_SEASON = 0xC2
_TAG_EPISODE = 0xC3
_TAG_LOCAL = 0xC4
_LOCAL_HASH_LEN = 14
_MAX_UINT64 = (1 << 64) - 1
_MAX_CONTENT_ID_LEN = 128

_PROVIDER_TO_CODE = {"tmdb": 1, "imdb": 2, "tvdb": 3}
_CODE_TO_PROVIDER = {1: "tmdb", 2: "imdb", 3: "tvdb"}


def to_plain(item_id: str) -> str:
    """Return ``item_id`` as 32 lowercase hex characters.

    Accepts a dashed UUID or 32 hex characters in either case. Anything
    else raises ``ValueError``.
    """
    if not isinstance(item_id, str):
        raise ValueError(f"item id must be a string, got {type(item_id).__name__}")
    if _DASHED_RE.fullmatch(item_id) is not None:
        return item_id.replace("-", "").lower()
    if _PLAIN_RE.fullmatch(item_id) is not None:
        return item_id.lower()
    raise ValueError(f"not a dashed UUID or 32 hex characters: {item_id!r}")


def to_dashed(item_id: str) -> str:
    """Return ``item_id`` as a lowercase dashed UUID.

    Accepts a dashed UUID or 32 hex characters in either case. Anything
    else raises ``ValueError``.
    """
    plain = to_plain(item_id)
    return f"{plain[:8]}-{plain[8:12]}-{plain[12:16]}-{plain[16:20]}-{plain[20:]}"


def content_id(item_id: str) -> str | None:
    """Return the content id packed in a Silo item UUID, or ``None``.

    Never raises: badly formed input, a wrong kind byte, a zero second
    byte, and anything Silo could not have packed all return ``None``.
    """
    try:
        plain = to_plain(item_id)
    except ValueError:
        return None
    raw = bytes.fromhex(plain)
    if raw[0] != 2 or raw[1] == 0:
        return None
    decoded = _unpack(raw[1:])
    if decoded is None:
        return None
    packed = _pack(decoded)
    if packed is None or len(packed) > 15:
        return None
    rebuilt = bytes([2]) + packed.ljust(15, b"\x00")
    if rebuilt != raw:
        return None
    return decoded


def poster_item_id(content: object) -> str | None:
    """Return the item id (32 lowercase hex) whose poster represents ``content``.

    The reverse of ``content_id``. An episode's content id embeds its series
    (``episode-tvdb-296762-1-5``), so it gives the series' item id; anything
    else gives its own. ``None`` for an id Silo could not have packed.
    """
    if not isinstance(content, str) or len(content) > _MAX_CONTENT_ID_LEN:
        return None
    parts = content.strip().split("-")
    if parts[0] == "episode" and len(parts) == 5:
        content = f"series-{parts[1]}-{parts[2]}"
    packed = _pack(content)
    if packed is None:
        return None
    plain = (bytes([2]) + packed.ljust(15, b"\x00")).hex()
    return plain if content_id(plain) is not None else None


def _normalize_provider_id(provider: str, raw: str) -> str | None:
    value = raw.strip()
    if not value:
        return None
    if provider == "imdb":
        value = value.lower()
        if _IMDB_RE.fullmatch(value) is None:
            return None
        return value
    if provider in ("tmdb", "tvdb"):
        if _NUMERIC_RE.fullmatch(value) is None:
            return None
        return value
    return None


def _parse_nums(strs: list[str]) -> list[int] | None:
    nums = []
    for s in strs:
        if _NUMERIC_RE.fullmatch(s) is None:
            return None
        value = int(s)
        if value > _MAX_UINT64:
            return None
        nums.append(value)
    return nums


def _encode_uvarint(value: int) -> bytes:
    out = bytearray()
    while True:
        if value < 0x80:
            out.append(value)
            return bytes(out)
        out.append((value & 0x7F) | 0x80)
        value >>= 7


def _read_uvarint(data: bytes, offset: int) -> tuple[int, int] | None:
    """Read one uvarint at ``offset``; return ``(value, next_offset)``.

    ``None`` when the bytes run out before a terminator (cut short) or
    the value would exceed 64 bits, matching Go's ``binary.Uvarint``.
    """
    result = 0
    for i in range(offset, len(data)):
        b = data[i]
        if b < 0x80:
            if i - offset == 9 and b > 1:
                return None
            return result | (b << (7 * (i - offset))), i + 1
        result |= (b & 0x7F) << (7 * (i - offset))
        if i - offset == 9:
            return None
    return None


def _pack_anchored(tag: int, provider: str, id_str: str, nums: list[int]) -> bytes | None:
    code = _PROVIDER_TO_CODE.get(provider)
    if code is None:
        return None
    normalized = _normalize_provider_id(provider, id_str)
    if normalized is None:
        return None
    digits = normalized[2:] if provider == "imdb" else normalized
    value = int(digits)
    if value > _MAX_UINT64:
        return None
    out = bytearray([tag, code])
    out += _encode_uvarint(len(digits))
    out += _encode_uvarint(value)
    for n in nums:
        out += _encode_uvarint(n)
    return bytes(out)


def _pack(content_id_str: str) -> bytes | None:
    text = content_id_str.strip()
    if text.startswith("local-"):
        rest = text[len("local-") :]
        if _HEX_RE.fullmatch(rest) is None or len(rest) % 2 != 0:
            return None
        raw = bytes.fromhex(rest)
        if len(raw) != _LOCAL_HASH_LEN:
            return None
        return bytes([_TAG_LOCAL]) + raw
    parts = text.split("-")
    if parts[0] in ("movie", "series"):
        if len(parts) != 3:
            return None
        tag = _TAG_MOVIE if parts[0] == "movie" else _TAG_SERIES
        return _pack_anchored(tag, parts[1], parts[2], [])
    if parts[0] == "season":
        if len(parts) != 4:
            return None
        nums = _parse_nums(parts[3:])
        if nums is None:
            return None
        return _pack_anchored(_TAG_SEASON, parts[1], parts[2], nums)
    if parts[0] == "episode":
        if len(parts) != 5:
            return None
        nums = _parse_nums(parts[3:])
        if nums is None:
            return None
        return _pack_anchored(_TAG_EPISODE, parts[1], parts[2], nums)
    return None


def _unpack(data: bytes) -> str | None:
    if len(data) == 0:
        return None
    tag, body = data[0], data[1:]
    if tag == _TAG_LOCAL:
        if len(body) != _LOCAL_HASH_LEN:
            return None
        return "local-" + body.hex()
    kind: str
    n_nums: int
    if tag == _TAG_MOVIE:
        kind, n_nums = "movie", 0
    elif tag == _TAG_SERIES:
        kind, n_nums = "series", 0
    elif tag == _TAG_SEASON:
        kind, n_nums = "season", 1
    elif tag == _TAG_EPISODE:
        kind, n_nums = "episode", 2
    else:
        return None
    if len(body) == 0:
        return None
    provider = _CODE_TO_PROVIDER.get(body[0])
    if provider is None:
        return None
    offset = 1
    first = _read_uvarint(body, offset)
    if first is None:
        return None
    digit_count, offset = first
    second = _read_uvarint(body, offset)
    if second is None:
        return None
    value, offset = second
    if digit_count == 0 or digit_count > 64:
        return None
    nums = []
    for _ in range(n_nums):
        read = _read_uvarint(body, offset)
        if read is None:
            return None
        num, offset = read
        nums.append(num)
    digits = str(value)
    if len(digits) < digit_count:
        digits = "0" * (digit_count - len(digits)) + digits
    id_str = "tt" + digits if provider == "imdb" else digits
    result = f"{kind}-{provider}-{id_str}"
    for num in nums:
        result += f"-{num}"
    return result
