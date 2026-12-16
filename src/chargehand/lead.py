"""The lead's activity log, `lead.ndjson` in the state root (docs/UI-PLAN.md §2.3, ADR 0005).

`cli` appends one line per lead command, with the command, the run, the ticket and the
`show` view, never the text of a note or feedback. The live views read the newest lines to
tell what the lead is doing. Nothing here takes the state-root lock: each line is one
append, and the log is only a hint.
"""

import json
import os
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from chargehand.paths import RUN_ID, Repo

LOG = "lead.ndjson"
MAX_BYTES = 1 << 20  # past this, the next writer moves the log to lead.ndjson.1
TAIL_BYTES = 16384  # what the views read of it
COMMANDS = frozenset(
    {
        "tickets",
        "frontier",
        "dispatch",
        "wait",
        "wait-end",
        "show",
        "review",
        "accept",
        "reject",
        "cancel",
        "mark-done",
        "notes",
    }
)
_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
_TICKET = re.compile(r"[a-z0-9][a-z0-9-]*/\d{1,3}|\d{1,3}")
_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# How long a command keeps the lead in its state, in seconds.
DISPATCH_FOR = 10
DECIDE_FOR = 10
READ_FOR = 30
REVIEW_FOR = 180
PLAN_FOR = 60
WAIT_STALE = 20 * 60  # a wait older than this without its end is taken as gone
REVIEW_VIEWS = frozenset({"diff", "review", "gates", "result"})


def name() -> str:
    """Who leads: `CHARGEHAND_LEAD`, else `claude` inside Claude Code, else `human`."""
    given = os.environ.get("CHARGEHAND_LEAD", "")
    if given:
        return given if _NAME.fullmatch(given) else "other"
    return "claude" if os.environ.get("CLAUDECODE") == "1" else "human"


def log(
    repo: Repo,
    cmd: str,
    *,
    run: str | None = None,
    ticket: str | None = None,
    view: str | None = None,
    ok: bool = True,
    when: datetime | None = None,
) -> None:
    """Append one line for `cmd`. Does nothing before the state root exists, so a command
    on a repo Chargehand has never run in writes nothing. Errors are ignored: the log is
    a hint for the views, never a reason for a command to fail.
    """
    if cmd not in COMMANDS or not repo.state_root.is_dir():
        return
    entry: dict[str, object] = {
        "at": (when or datetime.now(UTC)).strftime(_FORMAT),
        "lead": name(),
        "cmd": cmd,
    }
    if run and RUN_ID.fullmatch(run):
        entry["run"] = run
    if ticket and _TICKET.fullmatch(ticket):
        entry["ticket"] = ticket
    if view:
        entry["view"] = view
    if not ok:
        entry["ok"] = False
    path = repo.state_root / LOG
    try:
        if path.stat().st_size > MAX_BYTES:
            path.replace(path.with_name(LOG + ".1"))
    except OSError:
        pass
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    except OSError:
        return
    try:
        os.write(fd, (json.dumps(entry) + "\n").encode())
    except OSError:
        pass
    finally:
        os.close(fd)


def read_tail(state_root: Path, max_bytes: int = TAIL_BYTES) -> list[dict]:
    """The newest entries, oldest first. Lines that don't parse are skipped."""
    try:
        with (state_root / LOG).open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            raw = f.read()
    except OSError:
        return []
    lines = raw.decode("utf-8", "replace").splitlines()
    if len(raw) == max_bytes:
        lines = lines[1:]  # the first line may be cut
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
            datetime.strptime(entry["at"], _FORMAT)
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(entry, dict) and entry.get("cmd") in COMMANDS:
            entries.append(entry)
    return entries


def _age(entry: dict, now: datetime) -> float:
    at = datetime.strptime(entry["at"], _FORMAT).replace(tzinfo=UTC)
    return (now - at).total_seconds()


def derive(
    entries: Sequence[dict],
    run_states: dict[str, str],
    ready: int,
    now: datetime,
) -> dict[str, object]:
    """What the lead is doing (docs/UI-PLAN.md §2.3).

    `run_states` maps run ids to their states, and `ready` counts the ready tickets.
    Returns name, state, run, ticket, since and whether the state is inferred.
    """
    result: dict[str, object] = {
        "name": name_from(entries),
        "state": "idle",
        "run": None,
        "ticket": None,
        "since": None,
        "inferred": False,
    }

    def state(value: str, entry: dict | None, inferred: bool = False) -> dict[str, object]:
        result["state"] = value
        result["inferred"] = inferred
        if entry is not None:
            result["run"] = entry.get("run")
            result["ticket"] = entry.get("ticket")
            result["since"] = entry["at"]
        return result

    open_wait = _open_wait(entries, now)
    last = entries[-1] if entries else None
    if last is not None:
        age = _age(last, now)
        cmd = last["cmd"]
        if cmd in ("accept", "reject") and age < DECIDE_FOR:
            return state("accepting" if cmd == "accept" else "rejecting", last)
        if cmd == "review" and age < DECIDE_FOR:
            return state("reviewing", last)
        if cmd == "dispatch" and age < DISPATCH_FOR:
            return state("dispatching", last)
        if cmd == "notes" and last.get("view") == "take" and age < READ_FOR:
            return state("reading", last)
    if open_wait is not None:
        return state("waiting", open_wait)
    if last is not None:
        age = _age(last, now)
        cmd = last["cmd"]
        if (
            cmd == "show"
            and last.get("view") in REVIEW_VIEWS
            and run_states.get(str(last.get("run"))) == "review"
            and age < REVIEW_FOR
        ):
            return state("reviewing", last)
        if cmd in ("tickets", "frontier") and age < PLAN_FOR:
            return state("planning", last)
    reviews = sorted(run for run, value in run_states.items() if value == "review")
    if reviews:
        result["run"] = reviews[0]
        return state("reviewing", None, inferred=True)
    if any(value in ("preparing", "running", "gating") for value in run_states.values()):
        return state("waiting", None, inferred=True)
    if ready:
        return state("planning", None, inferred=True)
    return result


def name_from(entries: Iterable[dict]) -> str:
    return next((str(e["lead"]) for e in reversed(list(entries)) if e.get("lead")), "lead")


def _open_wait(entries: Sequence[dict], now: datetime) -> dict | None:
    """The newest `wait` with no `wait-end` after it, unless it's too old to trust."""
    for entry in reversed(entries):
        if entry["cmd"] == "wait-end":
            return None
        if entry["cmd"] == "wait":
            return entry if _age(entry, now) < WAIT_STALE else None
    return None
