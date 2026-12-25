"""Task seeding sub-task 7: the pure ``rule_progress`` helper.

``rule_progress(rules, ratio, seeding_seconds, inactive_seconds)`` returns a
per-limit ``{reached, remaining}` block for each configured limit plus an
overall ``reached`` flag. Every per-limit entry is ``None`` when that limit is
not configured; a snapshot value that is unknown (``None``) contributes
``reached=False, remaining=None``; ``remaining`` is in the limit's own unit and
is never negative. The overall ``reached`` flag must match ``rule_reached``
exactly for every case, including ``match`` any/all and missing values.

The tests are table-driven and independent of any client or database.
"""

from types import SimpleNamespace

import pytest

from all_togetharr.downloads.seeding import SeedingRules, rule_progress, rule_reached


def _rules(
    ratio_limit=None,
    time_limit_minutes=None,
    inactive_time_limit_minutes=None,
    match="any",
    action="pause",
):
    return SeedingRules(
        ratio_limit=ratio_limit,
        time_limit_minutes=time_limit_minutes,
        inactive_time_limit_minutes=inactive_time_limit_minutes,
        match=match,
        action=action,
    )


# ---------------------------------------------------------------------------
# No limits configured
# ---------------------------------------------------------------------------


def test_no_limits_every_entry_is_none_and_overall_not_reached():
    rules = _rules()
    result = rule_progress(rules, 1.5, 100, 50)
    assert result == {
        "ratio": None,
        "seeding_time": None,
        "inactive_time": None,
        "reached": False,
    }


def test_no_limits_with_zero_snapshots_still_not_reached():
    rules = _rules()
    result = rule_progress(rules, 0.0, 0, 0)
    assert result["reached"] is False
    assert result["ratio"] is None


# ---------------------------------------------------------------------------
# Ratio limit only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ratio, expected_reached, expected_remaining",
    [
        (1.25, False, 0.75),  # under the limit
        (2.0, True, 0.0),  # exactly at the limit
        (2.5, True, 0.0),  # over the limit clamps remaining to 0
        (0.0, False, 2.0),  # zero snapshot
        (None, False, None),  # missing snapshot
    ],
)
def test_ratio_limit_only(ratio, expected_reached, expected_remaining):
    rules = _rules(ratio_limit=2.0)
    result = rule_progress(rules, ratio, None, None)
    assert result["ratio"] == {
        "reached": expected_reached,
        "remaining": expected_remaining,
    }
    assert result["seeding_time"] is None
    assert result["inactive_time"] is None
    assert result["reached"] is expected_reached


def test_ratio_remaining_is_never_negative_over_limit():
    rules = _rules(ratio_limit=2.0)
    result = rule_progress(rules, 10.0, None, None)
    assert result["ratio"]["remaining"] == 0
    assert result["ratio"]["remaining"] >= 0


# ---------------------------------------------------------------------------
# Seeding time limit only (minutes -> seconds conversion)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "seeding_seconds, expected_reached, expected_remaining",
    [
        (1800, False, 1800),  # 30 min under a 60 min limit
        (3600, True, 0.0),  # exactly at the limit
        (7200, True, 0.0),  # over the limit
        (0, False, 3600.0),  # zero snapshot
        (None, False, None),  # missing snapshot
    ],
)
def test_seeding_time_limit_only(seeding_seconds, expected_reached, expected_remaining):
    rules = _rules(time_limit_minutes=60)
    result = rule_progress(rules, None, seeding_seconds, None)
    assert result["seeding_time"] == {
        "reached": expected_reached,
        "remaining": expected_remaining,
    }
    assert result["ratio"] is None
    assert result["inactive_time"] is None
    assert result["reached"] is expected_reached


def test_seeding_time_limit_converts_minutes_to_seconds():
    # 1 minute limit = 60 seconds; 30 seconds in -> 30 seconds remaining.
    rules = _rules(time_limit_minutes=1)
    result = rule_progress(rules, None, 30, None)
    assert result["seeding_time"] == {"reached": False, "remaining": 30}


# ---------------------------------------------------------------------------
# Inactive time limit only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "inactive_seconds, expected_reached, expected_remaining",
    [
        (1800, False, 1800),  # 30 min under a 60 min limit
        (3600, True, 0.0),  # exactly at the limit
        (None, False, None),  # missing snapshot
    ],
)
def test_inactive_time_limit_only(inactive_seconds, expected_reached, expected_remaining):
    rules = _rules(inactive_time_limit_minutes=60)
    result = rule_progress(rules, None, None, inactive_seconds)
    assert result["inactive_time"] == {
        "reached": expected_reached,
        "remaining": expected_remaining,
    }
    assert result["ratio"] is None
    assert result["seeding_time"] is None
    assert result["reached"] is expected_reached


# ---------------------------------------------------------------------------
# Multiple limits, match any/all
# ---------------------------------------------------------------------------


def test_two_limits_one_reached_match_any_is_true():
    rules = _rules(ratio_limit=2.0, time_limit_minutes=60, match="any")
    result = rule_progress(rules, 2.5, 1800, None)
    # ratio reached (2.5 >= 2.0), time not reached (1800 < 3600).
    assert result["ratio"]["reached"] is True
    assert result["seeding_time"]["reached"] is False
    assert result["reached"] is True  # any -> one reached


def test_two_limits_one_reached_match_all_is_false():
    rules = _rules(ratio_limit=2.0, time_limit_minutes=60, match="all")
    result = rule_progress(rules, 2.5, 1800, None)
    assert result["reached"] is False  # all -> time not reached


def test_two_limits_both_reached_match_all_is_true():
    rules = _rules(ratio_limit=2.0, time_limit_minutes=60, match="all")
    result = rule_progress(rules, 2.5, 3600, None)
    assert result["ratio"]["reached"] is True
    assert result["seeding_time"]["reached"] is True
    assert result["reached"] is True


def test_three_limits_match_any_one_reached():
    rules = _rules(ratio_limit=2.0, time_limit_minutes=60, match="any")
    result = rule_progress(rules, None, 3600, None)
    # ratio missing -> not reached; time reached; inactive not configured.
    assert result["ratio"]["reached"] is False
    assert result["seeding_time"]["reached"] is True
    assert result["inactive_time"] is None
    assert result["reached"] is True


def test_three_limits_match_all_missing_value_not_reached():
    rules = _rules(ratio_limit=2.0, time_limit_minutes=60, match="all")
    result = rule_progress(rules, None, 3600, None)
    # ratio snapshot missing -> reached False, so "all" cannot hold.
    assert result["ratio"] == {"reached": False, "remaining": None}
    assert result["seeding_time"]["reached"] is True
    assert result["reached"] is False


# ---------------------------------------------------------------------------
# Consistency with rule_reached across a grid of cases
# ---------------------------------------------------------------------------


def _status(ratio, seeding_seconds, inactive_seconds):
    return SimpleNamespace(
        ratio=ratio,
        seeding_seconds=seeding_seconds,
        inactive_seconds=inactive_seconds,
    )


_CONSISTENCY_CASES = [
    # (ratio_limit, time_limit_minutes, inactive_limit, ratio, seeding, inactive)
    (None, None, None, 1.0, 100, 50),  # no limits
    (2.0, None, None, 1.25, None, None),  # ratio under
    (2.0, None, None, 2.0, None, None),  # ratio at
    (2.0, None, None, 2.5, None, None),  # ratio over
    (2.0, None, None, None, None, None),  # ratio missing
    (None, 60, None, None, 1800, None),  # time under
    (None, 60, None, None, 3600, None),  # time at
    (None, 60, None, None, 7200, None),  # time over
    (None, 60, None, None, None, None),  # time missing
    (None, None, 60, None, None, 3600),  # inactive at
    (None, None, 60, None, None, None),  # inactive missing
    (2.0, 60, None, 2.5, 3600, None),  # both reached
    (2.0, 60, None, 2.5, 1800, None),  # ratio only
    (2.0, 60, None, 1.0, 3600, None),  # time only
    (2.0, 60, 30, 2.5, 3600, 1800),  # three limits, mixed
    (0.5, 1, 1, 0.0, 0, 0),  # all snapshots zero
]


@pytest.mark.parametrize("match", ["any", "all"])
@pytest.mark.parametrize(
    "ratio_limit, time_limit, inactive_limit, ratio, seeding, inactive",
    _CONSISTENCY_CASES,
)
def test_overall_reached_matches_rule_reached(
    match, ratio_limit, time_limit, inactive_limit, ratio, seeding, inactive
):
    rules = _rules(
        ratio_limit=ratio_limit,
        time_limit_minutes=time_limit,
        inactive_time_limit_minutes=inactive_limit,
        match=match,
    )
    progress = rule_progress(rules, ratio, seeding, inactive)
    expected = rule_reached(rules, _status(ratio, seeding, inactive))
    assert progress["reached"] is expected


@pytest.mark.parametrize("match", ["any", "all"])
def test_overall_reached_is_a_bool(match):
    rules = _rules(ratio_limit=2.0, match=match)
    result = rule_progress(rules, 2.5, None, None)
    assert result["reached"] is True
    result = rule_progress(rules, 1.0, None, None)
    assert result["reached"] is False


def test_result_has_exactly_the_four_expected_keys():
    rules = _rules(ratio_limit=2.0)
    result = rule_progress(rules, 1.0, None, None)
    assert set(result.keys()) == {"ratio", "seeding_time", "inactive_time", "reached"}


def test_per_limit_entry_has_exactly_reached_and_remaining():
    rules = _rules(ratio_limit=2.0)
    result = rule_progress(rules, 1.0, None, None)
    assert set(result["ratio"].keys()) == {"reached", "remaining"}