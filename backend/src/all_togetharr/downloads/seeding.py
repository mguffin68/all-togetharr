"""Seeding rules: load, save, evaluate, and apply against completed downloads."""

import logging
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from all_togetharr.catalog.history import HistoryEventType, record_event
from all_togetharr.downloads.client import DownloadClientError
from all_togetharr.downloads.models import Download
from all_togetharr.platform.settings_store import SettingsStore

logger = logging.getLogger("all_togetharr.downloads.seeding")

RATIO_LIMIT = Annotated[float, Field(gt=0, le=100)]
TIME_LIMIT_MINUTES = Annotated[int, Field(ge=1, le=525600)]
SEEDING_ACTION = Literal["pause", "remove", "remove_with_files"]
SEEDING_MATCH = Literal["any", "all"]


class SeedingRules(BaseModel):
    """Seeding rules configuration.

    Strict: booleans, numeric strings and floats-as-minutes are rejected by the
    annotated constraints, so a bad value raises ValidationError rather than
    TypeError.
    """

    model_config = ConfigDict(strict=True, extra="forbid")

    ratio_limit: RATIO_LIMIT | None = None
    time_limit_minutes: TIME_LIMIT_MINUTES | None = None
    inactive_time_limit_minutes: TIME_LIMIT_MINUTES | None = None
    match: SEEDING_MATCH = "any"
    action: SEEDING_ACTION = "pause"

    def has_limits(self) -> bool:
        """True when at least one seeding limit is configured.

        Used everywhere to decide whether seeding rules can act, so a
        rule set with only one of the three limits is never missed.
        """
        return (
            self.ratio_limit is not None
            or self.time_limit_minutes is not None
            or self.inactive_time_limit_minutes is not None
        )


def _raw_setting(store: SettingsStore, key: str):
    """Read a setting, returning None (and warning) when it cannot be read."""
    try:
        return store.get(key)
    except Exception as exc:  # corrupt JSON, decrypt failure, ...
        logger.warning(
            "Corrupt stored setting %s (%s), ignoring it", key, type(exc).__name__
        )
        return None


def load_rules(store: SettingsStore) -> SeedingRules:
    """Load seeding rules from the settings store.

    A corrupt stored value makes that field fall back to None/"any"/"pause"
    and logs a warning. This never raises, so it is safe inside the monitor.
    """
    ratio_limit: float | None = None
    ratio_raw = _raw_setting(store, "seeding.ratio_limit")
    if ratio_raw is not None:
        try:
            if isinstance(ratio_raw, bool):
                raise ValueError
            ratio_limit = float(ratio_raw)
        except (TypeError, ValueError):
            logger.warning(
                "Corrupt seeding.ratio_limit value %r, treating as None", ratio_raw
            )
            ratio_limit = None
        else:
            if not (0 < ratio_limit <= 100):
                logger.warning(
                    "Seeding setting seeding.ratio_limit value %r is out of range, "
                    "treating as None",
                    ratio_raw,
                )
                ratio_limit = None

    time_limit_minutes: int | None = None
    time_raw = _raw_setting(store, "seeding.time_limit_minutes")
    if time_raw is not None:
        try:
            if isinstance(time_raw, bool) or not isinstance(time_raw, int):
                raise TypeError
            time_limit_minutes = time_raw
        except (TypeError, ValueError):
            logger.warning(
                "Corrupt seeding.time_limit_minutes value %r, treating as None",
                time_raw,
            )
            time_limit_minutes = None
        else:
            if not (1 <= time_limit_minutes <= 525600):
                logger.warning(
                    "Seeding setting seeding.time_limit_minutes value %r is out of range, "
                    "treating as None",
                    time_raw,
                )
                time_limit_minutes = None

    inactive_time_limit_minutes: int | None = None
    inactive_raw = _raw_setting(store, "seeding.inactive_time_limit_minutes")
    if inactive_raw is not None:
        try:
            if isinstance(inactive_raw, bool) or not isinstance(inactive_raw, int):
                raise TypeError
            inactive_time_limit_minutes = inactive_raw
        except (TypeError, ValueError):
            logger.warning(
                "Corrupt seeding.inactive_time_limit_minutes value %r, treating as None",
                inactive_raw,
            )
            inactive_time_limit_minutes = None
        else:
            if not (1 <= inactive_time_limit_minutes <= 525600):
                logger.warning(
                    "Seeding setting seeding.inactive_time_limit_minutes value %r is out of range, "
                    "treating as None",
                    inactive_raw,
                )
                inactive_time_limit_minutes = None

    match: SEEDING_MATCH = "any"
    match_raw = _raw_setting(store, "seeding.match")
    if isinstance(match_raw, str) and match_raw in ("any", "all"):
        match = match_raw
    elif match_raw is not None:
        logger.warning(
            "Corrupt seeding.match value %r, treating as 'any'", match_raw
        )

    action: SEEDING_ACTION = "pause"
    action_v2_raw = _raw_setting(store, "seeding.action_v2")
    if action_v2_raw is not None:
        if isinstance(action_v2_raw, str) and action_v2_raw in (
            "pause",
            "remove",
            "remove_with_files",
        ):
            action = action_v2_raw
        else:
            logger.warning(
                "Corrupt seeding.action_v2 value %r, treating as 'pause'",
                action_v2_raw,
            )
            action = "pause"
    else:
        # Legacy key: "remove" used to delete the torrent's files, so it maps
        # to "remove_with_files"; "pause" stays "pause".
        legacy_raw = _raw_setting(store, "seeding.action")
        if isinstance(legacy_raw, str) and legacy_raw in ("pause", "remove"):
            action = "remove_with_files" if legacy_raw == "remove" else "pause"
        elif legacy_raw is not None:
            logger.warning(
                "Corrupt seeding.action value %r, treating as 'pause'", legacy_raw
            )

    return SeedingRules(
        ratio_limit=ratio_limit,
        time_limit_minutes=time_limit_minutes,
        inactive_time_limit_minutes=inactive_time_limit_minutes,
        match=match,
        action=action,
    )


def save_rules(store: SettingsStore, rules: SeedingRules) -> None:
    """Save seeding rules to the settings store.

    A None field DELETES the corresponding setting. The action is stored under
    the new ``seeding.action_v2`` key; the legacy ``seeding.action`` key is
    deleted so the new value is the only one read.
    """
    if rules.ratio_limit is None:
        store.delete("seeding.ratio_limit")
    else:
        store.set("seeding.ratio_limit", str(rules.ratio_limit))

    if rules.time_limit_minutes is None:
        store.delete("seeding.time_limit_minutes")
    else:
        store.set("seeding.time_limit_minutes", rules.time_limit_minutes)

    if rules.inactive_time_limit_minutes is None:
        store.delete("seeding.inactive_time_limit_minutes")
    else:
        store.set("seeding.inactive_time_limit_minutes", rules.inactive_time_limit_minutes)

    store.set("seeding.match", rules.match)
    store.set("seeding.action_v2", rules.action)
    store.delete("seeding.action")


def rule_reached(rules: SeedingRules, status) -> bool:
    """Return True when the download has exceeded the configured limits.

    "any" acts when ANY configured limit is reached (the default, today's
    behaviour); "all" acts only when EVERY configured (non-null) limit is
    reached. Both limits being None → False.
    """
    reached: list[bool] = []

    if rules.ratio_limit is not None:
        reached.append(
            status.ratio is not None and status.ratio >= rules.ratio_limit
        )

    if rules.time_limit_minutes is not None:
        reached.append(
            status.seeding_seconds is not None
            and status.seeding_seconds >= rules.time_limit_minutes * 60
        )

    if rules.inactive_time_limit_minutes is not None:
        reached.append(
            status.inactive_seconds is not None
            and status.inactive_seconds >= rules.inactive_time_limit_minutes * 60
        )

    if not reached:
        return False

    if rules.match == "all":
        return all(reached)
    return any(reached)


def rule_progress(
    rules: SeedingRules,
    ratio: float | None,
    seeding_seconds: int | None,
    inactive_seconds: int | None,
) -> dict:
    """Return per-limit progress for the seeding UI, without touching a client.

    Each configured limit gets an entry ``{"reached": bool, "remaining": number}``
    where ``remaining`` is in the limit's own unit (ratio units for the ratio
    limit, seconds for the two time limits) and is never negative. A limit that
    is not configured has a ``None`` entry; a snapshot value that is unknown
    (None) contributes ``reached=False, remaining=None``. The overall
    ``"reached"`` flag matches :func:`rule_reached` exactly, including the
    "no limits configured → False" case.
    """

    def _entry(limit: float | int | None, current: float | int | None):
        if limit is None:
            return None
        if current is None:
            return {"reached": False, "remaining": None}
        return {"reached": current >= limit, "remaining": max(0, limit - current)}

    ratio_entry = _entry(rules.ratio_limit, ratio)
    seeding_entry = _entry(
        rules.time_limit_minutes * 60 if rules.time_limit_minutes is not None else None,
        seeding_seconds,
    )
    inactive_entry = _entry(
        rules.inactive_time_limit_minutes * 60
        if rules.inactive_time_limit_minutes is not None
        else None,
        inactive_seconds,
    )

    flags = [
        entry["reached"]
        for entry in (ratio_entry, seeding_entry, inactive_entry)
        if entry is not None
    ]
    if not flags:
        overall = False
    elif rules.match == "all":
        overall = all(flags)
    else:
        overall = any(flags)

    return {
        "ratio": ratio_entry,
        "seeding_time": seeding_entry,
        "inactive_time": inactive_entry,
        "reached": overall,
    }


def _candidate_query(db: Session, config_kind: str):
    """Query for completed, imported, not-yet-processed downloads."""
    return db.query(Download).filter(
        Download.state == "completed",
        Download.imported_at.isnot(None),
        Download.seeding_done_at.is_(None),
        Download.client_hash.isnot(None),
        Download.client_kind == config_kind,
    )


def seeding_candidates(db: Session, config_kind: str) -> list[Download]:
    """Return the downloads seeding rules may act on."""
    return _candidate_query(db, config_kind).all()


def has_seeding_candidates(db: Session, config_kind: str) -> bool:
    """True when at least one download is waiting for seeding rules."""
    return _candidate_query(db, config_kind).first() is not None


def apply_seeding_rules(
    db: Session,
    client,
    *,
    config_kind: str,
    now: datetime,
    rules: SeedingRules | None = None,
    store: SettingsStore | None = None,
) -> None:
    """Apply seeding rules to completed, imported downloads.

    Rules with all limits None → return without calling the client. A client
    error on one row only affects that row: it is logged and left retryable so
    the caller's other work in the same poll is never rolled back.
    """
    if rules is None:
        if store is None:
            store = SettingsStore(db, None)
        rules = load_rules(store)

    if not rules.has_limits():
        return

    for row in seeding_candidates(db, config_kind):
        # The whole row body is guarded: a DownloadClientError here must not
        # reach the caller (the monitor rolls back on it and would lose the
        # active-download updates and import enqueues of the same poll).
        try:
            status = client.get_by_tag(row.client_tag)

            # Torrent removed by hand: just mark done, no history
            if status is None:
                row.seeding_done_at = now
                continue

            if not rule_reached(rules, status):
                continue

            # NOTE: The importer only hardlinks or copies, so the library media
            # is never touched by remove; only the torrent's own files go.
            if rules.action == "pause":
                client.action(row.client_hash, "pause")
            elif rules.action == "remove":
                client.remove(row.client_hash, delete_files=False)
            else:  # remove_with_files
                client.remove(row.client_hash, delete_files=True)

            row.seeding_done_at = now

            payload = {
                "download_id": row.id,
                "action": rules.action,
                "match": rules.match,
                "ratio": status.ratio,
                "seeding_minutes": (
                    status.seeding_seconds / 60
                    if status.seeding_seconds is not None
                    else None
                ),
                "inactive_minutes": (
                    status.inactive_seconds / 60
                    if status.inactive_seconds is not None
                    else None
                ),
            }
            record_event(db, row.title_id, HistoryEventType.SEEDING_DONE, payload)
        except DownloadClientError as exc:
            # seeding_done_at stays NULL so the next poll retries this row.
            logger.warning(
                "Download client error while applying seeding rules to %s: %s",
                row.client_tag,
                exc.kind,
            )
            continue
