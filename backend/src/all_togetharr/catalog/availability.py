"""Pure availability helpers for titles."""

from datetime import UTC, date, datetime, timedelta


def released_on(title) -> date | None:
    """Earliest release date (digital or physical).

    Falls back to in_cinemas_at + 90 days when both digital and physical
    are missing.  Returns None when no dates are known at all.
    """
    digital = getattr(title, "digital_release_at", None)
    physical = getattr(title, "physical_release_at", None)
    if digital is not None and physical is not None:
        return digital if digital <= physical else physical
    if digital is not None:
        return digital
    if physical is not None:
        return physical
    cinema = getattr(title, "in_cinemas_at", None)
    if cinema is not None:
        return cinema + timedelta(days=90)
    return None


def available_on(title) -> date | None:
    """The date a title becomes available based on minimum_availability."""
    ma = getattr(title, "minimum_availability", "released")
    if ma == "announced":
        return None
    if ma == "in_cinemas":
        cinema = getattr(title, "in_cinemas_at", None)
        if cinema is not None:
            return cinema
        return released_on(title)
    # released
    return released_on(title)


def is_available(title, today: date | None = None) -> bool:
    """Whether a title is currently available."""
    ma = getattr(title, "minimum_availability", "released")
    if ma == "announced":
        return True
    avail = available_on(title)
    if today is None:
        today = datetime.now(UTC).date()
    if avail is not None:
        return today >= avail
    # No dates known at all
    year = getattr(title, "year", None)
    if year is not None and year < today.year:
        return True
    return False
