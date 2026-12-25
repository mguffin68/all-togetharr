"""Setup state: guide, checklist or done, stored in one internal setting."""

from all_togetharr.platform.settings_store import SettingsStore

SETUP_STATE_KEY = "setup.state"
SETUP_GUIDE = "guide"
SETUP_CHECKLIST = "checklist"
SETUP_DONE = "done"

_RANKS = {
    SETUP_GUIDE: 0,
    SETUP_CHECKLIST: 1,
    SETUP_DONE: 2,
}


def read_setup_state(store: SettingsStore) -> str:
    """Return the saved setup state; a missing or unknown value is done."""
    value = store.get(SETUP_STATE_KEY)
    if isinstance(value, str) and value in _RANKS:
        return value
    return SETUP_DONE


def start_setup(store: SettingsStore) -> str:
    """Write guide for a new install created through /auth/setup."""
    store.set(SETUP_STATE_KEY, SETUP_GUIDE)
    return SETUP_GUIDE


def advance_setup_state(store: SettingsStore, target: str) -> str:
    """Move the state forward only. A move that does not advance writes nothing."""
    if target not in _RANKS:
        raise ValueError(f"unknown setup state: {target}")
    current = read_setup_state(store)
    if _RANKS[current] >= _RANKS[target]:
        return current
    store.set(SETUP_STATE_KEY, target)
    return target
