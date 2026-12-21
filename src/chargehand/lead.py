"""The lead's activity log, `lead.ndjson` in the state root (docs/UI-PLAN.md §2.3, ADR 0005).

`cli` appends one line per lead command, with the command, the run, the ticket and the
`show` view, never the text of a note or feedback. The plugin's hooks add `activity`
lines through `chargehand activity`: a short phrase for what the lead's Claude Code
session is doing, such as "Running make check" (§2.4). The live views read the newest
lines to tell what the lead is doing. Nothing here takes the state-root lock: each line is one
append, and the log is only a hint.
"""

import json
import os
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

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
        "activity",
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
ACTIVITY_FOR = 120  # how long an activity phrase stays fresh, in seconds
MAX_TEXT = 60  # characters of an activity phrase

# Words that may hide a secret: a key's usual prefixes, a long run of letters and digits
# as keys are written, a long hex string, or a name like TOKEN=... with its value.
_SECRET = re.compile(
    r"(?i)\b(sk|pk|rk|ghp|gho|ghs|ghu|github_pat|glpat|xox[abpr]|AKIA|AIza|ya29)[-_.A-Za-z0-9]{6,}"
    r"|\b(?=[A-Za-z0-9+/=-]*\d)(?=[A-Za-z0-9+/=-]*[A-Za-z])[A-Za-z0-9+/=-]{24,}"
    r"|\b[0-9a-fA-F]{32,}\b"
    r"|\b[A-Za-z0-9_-]*(token|secret|passw(or)?d|api[-_]?key)[A-Za-z0-9_-]*\s*[=:]\S*"
)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# Programs whose first argument says what they do: `make check`, `git status`.
_TWO_WORDS = frozenset(
    {"make", "git", "uv", "npm", "pnpm", "yarn", "npx", "cargo", "go", "flutter", "dart",
     "chargehand", "pip", "docker", "kubectl", "gh", "bundle", "rake", "gradle", "mvn"}
)  # fmt: skip
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,30}")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_TOOL_VERBS = {
    "Read": "Reading",
    "Edit": "Editing",
    "MultiEdit": "Editing",
    "Write": "Writing",
    "NotebookEdit": "Editing",
    "NotebookRead": "Reading",
}
_TOOL_PHRASES = {
    "Grep": "Searching the code",
    "Glob": "Looking for files",
    "WebSearch": "Searching the web",
    "WebFetch": "Reading a web page",
    "Task": "Handing work to a subagent",
    "Agent": "Handing work to a subagent",
    "TodoWrite": None,  # PostToolUse reads its task in progress
}
# The Claude desktop app's task list: its step in progress is the text beside the spinner.
PLAN_TOOL = "mcp__ccd_turn__update_plan"
_QUIET_TOOLS = frozenset({PLAN_TOOL, "TaskCreate", "TaskUpdate", "TaskList", "TaskGet"})
PLAN_FILE = "lead-plan.json"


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
    text: str | None = None,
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
    if text:
        entry["text"] = clean(text)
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


def clean(text: str) -> str:
    """`text` as one short line, with anything that looks like a key or token masked."""
    text = " ".join(_CONTROL.sub(" ", text).split())
    text = _SECRET.sub("•••", text)
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1].rstrip() + "…"


def phrase(event: object) -> str | None:
    """A short phrase for a Claude Code hook event, or None for one that says nothing new.

    It never takes a prompt, a file's content, a tool's output or a whole command: only a
    task's own title, a tool's name, a file's base name and a command's first word or two.
    """
    if not isinstance(event, dict):
        return None
    hook = event.get("hook_event_name")
    tool = event.get("tool_name")
    given = event.get("tool_input")
    given = given if isinstance(given, dict) else {}
    if hook == "UserPromptSubmit":
        return "Thinking…"
    if hook == "Stop":
        return "Waiting for you"
    if not isinstance(tool, str):
        return None
    if tool in _QUIET_TOOLS:
        return None  # plan_phrase reads these
    if hook == "PostToolUse":
        if tool != "TodoWrite":
            return None
        todos = given.get("todos")
        for todo in todos if isinstance(todos, list) else ():
            if isinstance(todo, dict) and todo.get("status") == "in_progress":
                active = todo.get("activeForm") or todo.get("content")
                if isinstance(active, str) and active.strip():
                    return active.strip()
        return None
    if hook != "PreToolUse":
        return None
    if tool in _TOOL_VERBS:
        target = given.get("file_path") or given.get("notebook_path")
        base = PurePosixPath(target).name if isinstance(target, str) else ""
        return f"{_TOOL_VERBS[tool]} {base}" if base else _TOOL_VERBS[tool]
    if tool in _TOOL_PHRASES:
        return _TOOL_PHRASES[tool]
    if tool == "Bash":
        command = given.get("command")
        return _command_phrase(command) if isinstance(command, str) else "Running a command"
    if tool.startswith("mcp__"):
        return f"Using {tool.rsplit('__', 1)[-1].replace('_', ' ')}"
    return f"Using {tool}"


def plan_phrase(event: object, steps: list[str], status: list[str]) -> str | None:
    """The step in progress after a task-list update, keeping `steps` and `status` in step.

    It reads the Claude desktop app's `update_plan` (a whole list, or advance, done and
    start by 1-based number) and Claude Code's TaskUpdate. Only step titles are kept.
    """
    if not isinstance(event, dict) or event.get("hook_event_name") != "PostToolUse":
        return None
    tool = event.get("tool_name")
    given = event.get("tool_input")
    given = given if isinstance(given, dict) else {}
    if tool == "TaskUpdate":
        if given.get("status") != "in_progress":
            return None
        active = given.get("activeForm") or given.get("subject")
        return active.strip() if isinstance(active, str) and active.strip() else None
    if tool != PLAN_TOOL:
        return None
    items = given.get("items")
    if isinstance(items, list):
        steps[:] = [str(i.get("content", "")) if isinstance(i, dict) else "" for i in items]
        status[:] = [
            str(i.get("status", "pending")) if isinstance(i, dict) else "pending" for i in items
        ]
    for n in given.get("done") or ():
        if isinstance(n, int) and 1 <= n <= len(status):
            status[n - 1] = "completed"
    if given.get("advance") is True and status:
        if "in_progress" in status:
            status[status.index("in_progress")] = "completed"
        if "pending" in status:
            status[status.index("pending")] = "in_progress"
    start = given.get("start")
    if isinstance(start, int) and 1 <= start <= len(status):
        status[:] = ["completed" if s == "in_progress" else s for s in status]
        status[start - 1] = "in_progress"
    for step, state_ in zip(steps, status, strict=False):
        if state_ == "in_progress" and step.strip():
            return step.strip()
    return None


def _command_phrase(command: str) -> str:
    """ "Running" and a command's program, with its first argument for make, git and the like."""
    found = command.replace(";", " ").replace("&", " ").replace("|", " ").split()
    found = [word for word in found if not _ASSIGNMENT.match(word)]
    while found and found[0] in ("cd", "sudo", "env", "time", "nohup", "timeout"):
        found = found[2:] if found[0] in ("cd", "timeout") else found[1:]
    if not found:
        return "Running a command"
    program = PurePosixPath(found[0].strip("'\"")).name
    if not _WORD.fullmatch(program):
        return "Running a command"
    words = [program]
    if program in _TWO_WORDS and len(found) > 1 and _WORD.fullmatch(found[1]):
        words.append(found[1])
    return "Running " + " ".join(words)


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
    Returns name, state, run, ticket, since and whether the state is inferred, and the
    newest activity phrase with its time while it's fresh (§2.4).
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

    activity = next((e for e in reversed(entries) if e["cmd"] == "activity"), None)
    if activity is not None and activity.get("text") and _age(activity, now) < ACTIVITY_FOR:
        result["activity"] = str(activity["text"])
        result["activity_at"] = activity["at"]
    entries = [e for e in entries if e["cmd"] != "activity"]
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
