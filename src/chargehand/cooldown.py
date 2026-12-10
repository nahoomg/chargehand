"""Quota backoff: after a quota outcome, dispatch waits (SPEC §6.8, AC6.1).

cooldown.json holds {"until": "<iso8601>", "step": <int>}. It stays after `until` has
passed, so the next quota outcome waits longer, and goes only when a run reaches review.
"""

import json
import re
from datetime import UTC, datetime, timedelta

from chargehand import state
from chargehand.errors import StateError
from chargehand.paths import Repo

FIRST_MINUTES = 5
MAX_MINUTES = 60
_FORMAT = "%Y-%m-%dT%H:%M:%SZ"  # as run.json writes times
_RESET = re.compile(r"(?i)resets in\s+((?:\d+h)?(?:\d+m)?(?:\d+(?:\.\d+)?s)?)")
_PART = re.compile(r"(\d+(?:\.\d+)?)([hms])")
_UNIT = {"h": 3600, "m": 60, "s": 1}


def reset_after(text: str) -> timedelta | None:
    """How long agy says its quota takes to reset (`Resets in 166h54m51s`), or None."""
    match = _RESET.search(text)
    if not match or not match[1]:
        return None
    return timedelta(seconds=sum(float(n) * _UNIT[unit] for n, unit in _PART.findall(match[1])))


def start(
    repo: Repo,
    text: str,
    now: datetime | None = None,
    lock_timeout: float = state.LOCK_TIMEOUT,
) -> str:
    """Start the cooldown after a quota outcome, or make it longer, and return its end.

    The wait is 5, 10, 20, 40, then 60 minutes on each further quota outcome, or until
    the reset time that `text` (the result's error and stderr) reports.
    """
    now = now or datetime.now(UTC)
    with state.locked(repo, lock_timeout):
        try:
            previous = _read(repo)
        except StateError:
            previous = None  # a broken record starts the backoff over
        step = 0 if previous is None else previous["step"] + 1
        wait = reset_after(text)
        if wait is None:
            wait = timedelta(minutes=min(FIRST_MINUTES * 2 ** min(step, 8), MAX_MINUTES))
        until = (now + wait).strftime(_FORMAT)
        state.write_json(repo.cooldown_file, {"until": until, "step": step})
    return until


def until(repo: Repo, now: datetime | None = None) -> str | None:
    """When the cooldown ends, while one is running. None when there's none."""
    record = _read(repo)
    if record is None:
        return None
    ends = datetime.strptime(record["until"], _FORMAT).replace(tzinfo=UTC)
    return record["until"] if ends > (now or datetime.now(UTC)) else None


def clear(repo: Repo, lock_timeout: float = state.LOCK_TIMEOUT) -> None:
    """Forget the cooldown and its step, because a run has reached review (AC6.1)."""
    with state.locked(repo, lock_timeout):
        repo.cooldown_file.unlink(missing_ok=True)


def _read(repo: Repo) -> dict | None:
    path = repo.cooldown_file
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise StateError(f"can't read {path}: {e}") from None
    try:
        if not isinstance(record["step"], int) or record["step"] < 0:
            raise ValueError("step")
        datetime.strptime(record["until"], _FORMAT)
    except (KeyError, TypeError, ValueError):
        raise StateError(f"{path} isn't a cooldown record: {record!r}") from None
    return record
