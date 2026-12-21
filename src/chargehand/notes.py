"""Notes the human leaves for the lead on the live view (docs/UI-PLAN.md §5.6).

The page's "your office" posts a note; it lands as one JSON file in `<state root>/notes/`.
`chargehand notes --take` hands the waiting notes to the lead and marks them read, and the
plugin's notes hook runs it so Claude Code sees them. A note is the human's own words for
the lead, so it never goes into a worker's brief. Nothing here takes the state-root lock:
each note is its own file, written atomically, and only `take` rewrites it.
"""

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path

from chargehand import state
from chargehand.errors import UsageError
from chargehand.paths import Repo

DIR = "notes"
MAX_CHARS = 4000
MAX_WAITING = 50  # a page that floods the lead gets refused
KEEP = 20  # how many notes the views list
_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _dir(repo: Repo) -> Path:
    return repo.state_root / DIR


def add(repo: Repo, text: str, *, now: datetime | None = None) -> dict:
    """Store one waiting note and return it. Refuses empty, long or too many notes."""
    body = text.replace("\r\n", "\n").strip()
    if not body:
        raise UsageError("the note is empty")
    if len(body) > MAX_CHARS:
        raise UsageError(f"the note is longer than {MAX_CHARS} characters")
    if sum(1 for n in read_all(repo) if n["status"] == "waiting") >= MAX_WAITING:
        raise UsageError(f"{MAX_WAITING} notes are already waiting")
    at = now or datetime.now(UTC)
    note = {
        "id": f"{at.strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(3)}",
        "at": at.strftime(_FORMAT),
        "text": body,
        "status": "waiting",
        "read_at": None,
    }
    folder = _dir(repo)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    state.write_json(folder / f"{note['id']}.json", note)
    return note


def read_all(repo: Repo) -> list[dict]:
    """Every readable note, oldest first. A file that doesn't parse is skipped."""
    try:
        files = sorted(p for p in _dir(repo).iterdir() if p.suffix == ".json")
    except OSError:
        return []
    found = []
    for path in files:
        try:
            note = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(note, dict) and isinstance(note.get("text"), str) and note.get("id"):
            note.setdefault("status", "waiting")
            found.append(note)
    return found


def take(repo: Repo, *, now: datetime | None = None) -> list[dict]:
    """Mark the waiting notes read and return them, oldest first."""
    at = (now or datetime.now(UTC)).strftime(_FORMAT)
    taken = []
    for note in read_all(repo):
        if note["status"] != "waiting":
            continue
        note["status"] = "read"
        note["read_at"] = at
        path = _dir(repo) / f"{note['id']}.json"
        if not path.is_file():  # removed meanwhile
            continue
        state.write_json(path, note)
        taken.append(note)
    return taken


def recent(repo: Repo) -> list[dict]:
    """The newest notes, newest first, for the views."""
    return list(reversed(read_all(repo)))[:KEEP]


def fingerprint(repo: Repo) -> tuple:
    try:
        return tuple(
            (p.name, p.stat().st_mtime_ns) for p in sorted(_dir(repo).iterdir()) if p.is_file()
        )
    except OSError:
        return ()


def as_text(taken: list[dict]) -> str:
    """The notes as the lead reads them."""
    parts = [f"Note from the human, left at {n['at']}:\n{n['text']}" for n in taken]
    return "\n\n".join(parts)
