"""Shared artwork image type used by fanart.tv and TMDB sources."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ArtworkImage:
    """One artwork image from a source (fanart.tv or TMDB).

    *source* is "fanart" or "tmdb". *thumb_url* is a smaller URL for
    lists/grids; it may equal *url* when the source has no smaller variant.
    """

    source: str
    url: str
    thumb_url: str
    lang: str | None
    likes: int
    width: int | None = None
    height: int | None = None
