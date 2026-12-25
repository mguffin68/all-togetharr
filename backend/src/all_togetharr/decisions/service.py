"""Quality definitions, quality profile and custom format business logic."""

import regex
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from all_togetharr.decisions.formats import spec_from_dict
from all_togetharr.decisions.models import (
    CustomFormat,
    DelayProfile,
    QualityDefinition,
    QualityProfile,
    ReleaseProfile,
)
from all_togetharr.decisions.trash import from_trash


class QualityProfileExistsError(Exception):
    pass


class QualityProfileNotFoundError(Exception):
    pass


class QualityProfileValidationError(Exception):
    pass


class CustomFormatExistsError(Exception):
    pass


class CustomFormatNotFoundError(Exception):
    pass


class CustomFormatValidationError(Exception):
    pass


class ReleaseProfileExistsError(Exception):
    pass


class ReleaseProfileNotFoundError(Exception):
    pass


class ReleaseProfileValidationError(Exception):
    pass


def list_quality_definitions(session: Session) -> list[QualityDefinition]:
    return list(session.execute(
        select(QualityDefinition).order_by(QualityDefinition.rank)
    ).scalars().all())


def get_profile_by_id(session: Session, profile_id: int) -> QualityProfile | None:
    return session.get(QualityProfile, profile_id)


def list_profiles(session: Session) -> list[QualityProfile]:
    return list(session.execute(
        select(QualityProfile).order_by(QualityProfile.id)
    ).scalars().all())


def get_default_profile_id(session: Session) -> int | None:
    result = session.execute(
        select(QualityProfile.id).where(QualityProfile.is_default.is_(True))
    ).scalar_one_or_none()
    return result


def _known_qualities(session: Session) -> set[str]:
    return set(session.scalars(select(QualityDefinition.name)).all())


def _validate(session: Session, qualities: list[str], cutoff: str) -> None:
    if not qualities:
        raise QualityProfileValidationError("Qualities list must not be empty")
    if len(qualities) != len(set(qualities)):
        raise QualityProfileValidationError("Qualities must not contain duplicates")
    all_names = _known_qualities(session)
    for q in qualities:
        if q not in all_names:
            raise QualityProfileValidationError("Unknown quality name")
    if cutoff not in qualities:
        raise QualityProfileValidationError("Cutoff must be in qualities")


def _validate_format_scores(session: Session, format_scores: dict[int, int]) -> None:
    known = set(session.scalars(select(CustomFormat.id)).all())
    for fmt_id in format_scores:
        if fmt_id not in known:
            raise QualityProfileValidationError("Unknown custom format in format_scores")


def create_profile(
    session: Session,
    *,
    name: str,
    qualities: list[str],
    cutoff: str,
    format_scores: dict[int, int] | None = None,
    min_format_score: int = 0,
    cutoff_format_score: int = 0,
) -> QualityProfile:
    _validate(session, qualities, cutoff)
    _validate_format_scores(session, format_scores or {})
    profile = QualityProfile(
        name=name,
        qualities=qualities,
        cutoff=cutoff,
        format_scores=dict(format_scores or {}),
        min_format_score=min_format_score,
        cutoff_format_score=cutoff_format_score,
    )
    session.add(profile)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise QualityProfileExistsError() from None
    return profile


def update_profile(
    session: Session,
    profile_id: int,
    *,
    name: str,
    qualities: list[str],
    cutoff: str,
    format_scores: dict[int, int] | None = None,
    min_format_score: int = 0,
    cutoff_format_score: int = 0,
) -> QualityProfile:
    profile = session.get(QualityProfile, profile_id)
    if profile is None:
        raise QualityProfileNotFoundError()
    _validate(session, qualities, cutoff)
    _validate_format_scores(session, format_scores or {})
    profile.name = name
    profile.qualities = qualities
    profile.cutoff = cutoff
    profile.format_scores = dict(format_scores or {})
    profile.min_format_score = min_format_score
    profile.cutoff_format_score = cutoff_format_score
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise QualityProfileExistsError() from None
    return profile


# ---------------------------------------------------------------------------
# Custom formats
# ---------------------------------------------------------------------------


def _validate_specifications(specifications: list[dict]) -> None:
    for spec in specifications:
        if not isinstance(spec, dict):
            raise CustomFormatValidationError("Specifications must be objects")
        try:
            parsed = spec_from_dict(spec)
        except ValueError as exc:
            raise CustomFormatValidationError(str(exc)) from None
        except KeyError:
            raise CustomFormatValidationError("Specification is missing a kind") from None
        if parsed.kind in ("release_title", "release_group"):
            try:
                regex.compile(str(parsed.value))
            except regex.error as exc:
                raise CustomFormatValidationError(
                    f"Invalid regex in {parsed.name}: {exc}"
                ) from None


def get_custom_format(session: Session, format_id: int) -> CustomFormat | None:
    return session.get(CustomFormat, format_id)


def list_custom_formats(session: Session) -> list[CustomFormat]:
    return list(
        session.execute(
            select(CustomFormat).order_by(CustomFormat.name)
        ).scalars().all()
    )


def create_custom_format(
    session: Session,
    *,
    name: str,
    include_when_renaming: bool,
    specifications: list[dict],
) -> CustomFormat:
    _validate_specifications(specifications)
    fmt = CustomFormat(
        name=name,
        include_when_renaming=include_when_renaming,
        specifications=specifications,
    )
    session.add(fmt)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise CustomFormatExistsError() from None
    return fmt


def update_custom_format(
    session: Session,
    format_id: int,
    *,
    name: str,
    include_when_renaming: bool,
    specifications: list[dict],
) -> CustomFormat:
    fmt = session.get(CustomFormat, format_id)
    if fmt is None:
        raise CustomFormatNotFoundError()
    _validate_specifications(specifications)
    fmt.name = name
    fmt.include_when_renaming = include_when_renaming
    fmt.specifications = specifications
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise CustomFormatExistsError() from None
    return fmt


def delete_custom_format(session: Session, format_id: int) -> None:
    """Delete a format and strip it from every profile's format_scores."""
    fmt = session.get(CustomFormat, format_id)
    if fmt is None:
        raise CustomFormatNotFoundError()
    for profile in session.scalars(select(QualityProfile)).all():
        scores = profile.format_scores or {}
        if fmt.id in scores or str(fmt.id) in scores:
            profile.format_scores = {
                key: value
                for key, value in scores.items()
                if key not in (fmt.id, str(fmt.id))
            }
    session.delete(fmt)
    session.flush()


def import_trash(session: Session, objects: list[dict]) -> tuple[list[dict], list[dict]]:
    """Import TRaSH/Radarr custom format objects, creating or updating by name.

    Every object is converted and validated before anything is written, so a
    single invalid object leaves the database untouched. Returns
    ``(items, skipped)`` where items is ``[{"id", "name", "created"}]`` and
    skipped is ``[{"format", "name", "implementation"}]``.
    """
    prepared = []
    for obj in objects:
        fmt_dict, skipped = from_trash(obj)
        _validate_specifications(fmt_dict["specifications"])
        prepared.append((fmt_dict, skipped))

    items: list[dict] = []
    all_skipped: list[dict] = []
    for fmt_dict, skipped in prepared:
        existing = session.scalars(
            select(CustomFormat).where(CustomFormat.name == fmt_dict["name"])
        ).first()
        if existing is None:
            fmt = CustomFormat(
                name=fmt_dict["name"],
                include_when_renaming=fmt_dict["include_when_renaming"],
                specifications=fmt_dict["specifications"],
            )
            session.add(fmt)
            session.flush()
            created = True
        else:
            existing.include_when_renaming = fmt_dict["include_when_renaming"]
            existing.specifications = fmt_dict["specifications"]
            fmt = existing
            session.flush()
            created = False
        items.append({"id": fmt.id, "name": fmt.name, "created": created})
        all_skipped.extend(
            {"format": fmt_dict["name"], **entry} for entry in skipped
        )
    return items, all_skipped


# ---------------------------------------------------------------------------
# Release profiles
# ---------------------------------------------------------------------------


def _strip_terms(terms: list[str]) -> list[str]:
    """Strip whitespace from each term and drop empty ones."""
    return [t.strip() for t in terms if t.strip()]


def get_release_profile(session: Session, profile_id: int) -> ReleaseProfile | None:
    return session.get(ReleaseProfile, profile_id)


def list_release_profiles(session: Session) -> list[ReleaseProfile]:
    return list(
        session.execute(
            select(ReleaseProfile).order_by(ReleaseProfile.name)
        ).scalars().all()
    )


def create_release_profile(
    session: Session,
    *,
    name: str,
    must_contain: list[str] | None = None,
    must_not_contain: list[str] | None = None,
    enabled: bool = True,
) -> ReleaseProfile:
    must_contain = _strip_terms(must_contain or [])
    must_not_contain = _strip_terms(must_not_contain or [])

    for term in must_contain:
        if len(term) >= 2 and term.startswith("/") and term.endswith("/"):
            try:
                regex.compile(term[1:-1])
            except regex.error as exc:
                raise ReleaseProfileValidationError(
                    f"Invalid regex in must_contain term {term!r}: {exc}"
                ) from None

    for term in must_not_contain:
        if len(term) >= 2 and term.startswith("/") and term.endswith("/"):
            try:
                regex.compile(term[1:-1])
            except regex.error as exc:
                raise ReleaseProfileValidationError(
                    f"Invalid regex in must_not_contain term {term!r}: {exc}"
                ) from None

    profile = ReleaseProfile(
        name=name,
        must_contain=must_contain,
        must_not_contain=must_not_contain,
        enabled=enabled,
    )
    session.add(profile)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise ReleaseProfileExistsError() from None
    return profile


def update_release_profile(
    session: Session,
    profile_id: int,
    *,
    name: str,
    must_contain: list[str] | None = None,
    must_not_contain: list[str] | None = None,
    enabled: bool = True,
) -> ReleaseProfile:
    profile = session.get(ReleaseProfile, profile_id)
    if profile is None:
        raise ReleaseProfileNotFoundError()
    must_contain = _strip_terms(must_contain or [])
    must_not_contain = _strip_terms(must_not_contain or [])

    for term in must_contain:
        if len(term) >= 2 and term.startswith("/") and term.endswith("/"):
            try:
                regex.compile(term[1:-1])
            except regex.error as exc:
                raise ReleaseProfileValidationError(
                    f"Invalid regex in must_contain term {term!r}: {exc}"
                ) from None

    for term in must_not_contain:
        if len(term) >= 2 and term.startswith("/") and term.endswith("/"):
            try:
                regex.compile(term[1:-1])
            except regex.error as exc:
                raise ReleaseProfileValidationError(
                    f"Invalid regex in must_not_contain term {term!r}: {exc}"
                ) from None

    profile.name = name
    profile.must_contain = must_contain
    profile.must_not_contain = must_not_contain
    profile.enabled = enabled
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise ReleaseProfileExistsError() from None
    return profile


def delete_release_profile(session: Session, profile_id: int) -> None:
    profile = session.get(ReleaseProfile, profile_id)
    if profile is None:
        raise ReleaseProfileNotFoundError()
    session.delete(profile)
    session.flush()


# ---------------------------------------------------------------------------
# Delay profile
# ---------------------------------------------------------------------------


def get_delay_profile(session: Session) -> DelayProfile:
    """Return the delay profile, creating it if it does not exist."""
    profile = session.get(DelayProfile, 1)
    if profile is None:
        profile = DelayProfile(
            id=1,
            delay_minutes=0,
            bypass_if_highest_quality=False,
        )
        session.add(profile)
        session.flush()
    return profile
