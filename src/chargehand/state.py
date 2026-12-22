"""Run records (`run.json`, SPEC §4.5), state transitions (§4.4), done marks and the lock.

Every change to a run's state goes through `transition`.
"""

import contextlib
import fcntl
import json
import os
import shutil
import tempfile
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime
from pathlib import Path

from chargehand import paths
from chargehand.errors import StateError
from chargehand.paths import Repo

SCHEMA_VERSION = 1

TRANSITIONS = {
    "preparing": frozenset({"running", "failed", "canceled"}),
    "running": frozenset({"gating", "failed", "canceled"}),
    "gating": frozenset({"review", "failed", "canceled"}),
    "review": frozenset({"integrated", "changes_requested", "conflict"}),
}
ACTIVE_STATES = frozenset({"preparing", "running", "gating"})
FINAL_STATES = frozenset({"integrated", "changes_requested", "conflict", "failed", "canceled"})
STATES = frozenset(TRANSITIONS) | FINAL_STATES
FAILED_REASONS = frozenset(
    {
        "stall",
        "timeout",
        "auth",
        "quota",
        "worker_error",
        "permission_denied",
        "blocked",
        "gate_failed",
        "setup_failed",
        "supervisor_lost",
    }
)

LOCK_TIMEOUT = 30.0  # seconds to wait for another chargehand command to release the lock


def now() -> str:
    """The current UTC time, as run.json writes it."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _zero_usage() -> dict[str, int]:
    keys = ("input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens")
    return dict.fromkeys((*keys, "total_tokens"), 0)


@dataclass(kw_only=True)
class Run:
    """One `run.json`. The fields are in SPEC §4.5's order, which is the order on disk."""

    schema: int = SCHEMA_VERSION
    run_id: str
    feature: str
    ticket: str
    ticket_path: str
    attempt: int
    state: str = "preparing"
    reason: str | None = None
    detail: str | None = None
    base_sha: str
    branch: str
    integration_branch: str
    run_ref: str
    agent: str | None = None  # the run's agent (AC10.2); None in a run from before it
    sandbox: str | None = None  # the mode dispatch chose (scoped or bwrap); never "auto"
    auth: str
    model: str
    effort: str | None = None  # the effort it ran with; None in a run from before picks
    supervisor_pid: int | None = None
    worker_pgid: int | None = None
    created_at: str
    started_at: str | None = None
    ended_at: str | None = None
    usage: dict[str, int] = field(default_factory=_zero_usage)
    worker_summary: str | None = None
    gates: str | None = None
    review: dict[str, str] | None = None
    integrated_sha: str | None = None
    pair: str | None = None  # the other run of a best-of-two dispatch (AC11.7)
    advice: dict[str, str | None] | None = None  # the review agent's verdict (AC11.6)

    def to_json(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: object, source: Path) -> "Run":
        names = {f.name for f in fields(cls)}
        if not isinstance(data, dict):
            raise StateError(f"{source}: not a JSON object")
        if unknown := sorted(set(data) - names):
            raise StateError(f"{source}: unknown keys {', '.join(unknown)}")
        try:
            run = cls(**data)
        except TypeError as e:
            raise StateError(f"{source}: {e}") from None
        if run.schema != SCHEMA_VERSION:
            raise StateError(f"{source}: schema {run.schema!r} isn't {SCHEMA_VERSION}")
        if run.state not in STATES:
            raise StateError(f"{source}: unknown state {run.state!r}")
        if not isinstance(run.attempt, int) or not isinstance(run.ticket, str):
            raise StateError(f"{source}: attempt or ticket has the wrong type")
        return run


def write_json(path: Path, data: object) -> None:
    """Replace `path` atomically: a temp file in the same directory, fsync, then rename."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    _fsync_dir(path.parent)


def _fsync_dir(path: Path) -> None:
    dir_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def read_run(run_dir: Path) -> Run:
    path = run_dir / paths.RUN_JSON
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise StateError(f"can't read {path}: {e}") from None
    return Run.from_json(data, path)


def load_runs(repo: Repo) -> tuple[list[Run], list[str]]:
    """Every run under the state root, newest first, and a warning for each broken record.

    Directories without a matching marker aren't runs. `create_run` makes a run directory
    complete or not at all, so a marked one without `run.json` gets a warning.
    """
    if not repo.runs_dir.is_dir():
        return [], []
    runs, warnings = [], []
    for run_dir in sorted(repo.runs_dir.iterdir()):
        if not repo.is_run_dir(run_dir, run_dir.name):
            continue
        if not (run_dir / paths.RUN_JSON).exists():
            warnings.append(f"skipped run {run_dir.name}: run.json is missing")
            continue
        try:
            run = read_run(run_dir)
        except StateError as e:
            warnings.append(f"skipped run {run_dir.name}: {e}")
            continue
        if run.run_id != run_dir.name:
            warnings.append(f"skipped run {run_dir.name}: run.json names {run.run_id}")
            continue
        runs.append(run)
    runs.sort(key=lambda r: (r.created_at, r.run_id), reverse=True)
    return runs, warnings


def create_run(repo: Repo, run: Run) -> Path:
    """Make the run's directory with its marker and `run.json`. The caller holds the lock.

    Both files are written in a staging directory that is then renamed into place, so
    `runs/<run-id>` either exists complete or not at all, even if the write fails.
    """
    if run.state != "preparing":
        raise StateError(f"{run.run_id}: a new run starts in preparing, not {run.state}")
    run_dir = repo.run_dir(run.run_id)
    repo.runs_dir.mkdir(parents=True, exist_ok=True)
    if run_dir.exists() or run_dir.is_symlink():
        raise StateError(f"{run_dir} already exists")
    staging = Path(tempfile.mkdtemp(prefix=f".{run.run_id}.", dir=repo.runs_dir))
    try:
        paths.write_marker(staging, run.run_id)
        write_json(staging / paths.RUN_JSON, run.to_json())
        staging.rename(run_dir)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    _fsync_dir(repo.runs_dir)
    return run_dir


_FIXED = frozenset({"schema", "run_id", "state", "reason", "detail"})


def transition(
    repo: Repo,
    run_id: str,
    to: str,
    *,
    reason: str | None = None,
    detail: str | None = None,
    lock_timeout: float = LOCK_TIMEOUT,
    **changes: object,
) -> Run:
    """Move a run to state `to` when SPEC §4.4 allows it, and save it.

    A failed run needs a reason from §4.4; no other state takes one. `changes` sets other
    fields in the same write. Leaving the active states sets `ended_at` if it's unset.
    """
    if fixed := _FIXED & changes.keys():
        raise ValueError(f"transition can't set {', '.join(sorted(fixed))} through changes")
    if (to == "failed") != (reason is not None) or (reason and reason not in FAILED_REASONS):
        raise StateError(f"{run_id}: state {to} can't have reason {reason!r}")
    with locked(repo, lock_timeout):
        run_dir = repo.run_dir(run_id)
        run = read_run(run_dir)
        if to not in TRANSITIONS.get(run.state, frozenset()):
            raise StateError(f"{run_id}: can't go from {run.state} to {to}")
        updated = replace(run, state=to, reason=reason, detail=detail, **changes)
        if to not in ACTIVE_STATES and updated.ended_at is None:
            updated = replace(updated, ended_at=now())
        write_json(run_dir / paths.RUN_JSON, updated.to_json())
        return updated


def record(
    repo: Repo,
    run_id: str,
    *,
    expect: frozenset[str],
    lock_timeout: float = LOCK_TIMEOUT,
    **changes: object,
) -> Run:
    """Save other fields of a run, such as a PID, without changing its state.

    The run must still be in one of the `expect` states, so a writer that fell behind
    never overwrites what a transition recorded since.
    """
    if fixed := _FIXED & changes.keys():
        raise ValueError(f"record can't set {', '.join(sorted(fixed))}")
    with locked(repo, lock_timeout):
        run_dir = repo.run_dir(run_id)
        run = read_run(run_dir)
        if run.state not in expect:
            raise StateError(f"{run_id} is {run.state}, not {' or '.join(sorted(expect))}")
        updated = replace(run, **changes)
        write_json(run_dir / paths.RUN_JSON, updated.to_json())
        return updated


def load_done(repo: Repo) -> dict[str, dict[str, str]]:
    """The mark-done records: `{"<ticket>": {"at": "<iso8601>"}}` (SPEC §4.3)."""
    try:
        data = json.loads(repo.done_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise StateError(f"can't read {repo.done_file}: {e}") from None
    if not isinstance(data, dict):
        raise StateError(f"{repo.done_file}: not a JSON object")
    return data


def mark_done(repo: Repo, ticket_id: str) -> bool:
    """Record `ticket_id` as done outside Chargehand. False when it was already recorded."""
    with locked(repo):
        done = load_done(repo)
        if ticket_id in done:
            return False
        done[ticket_id] = {"at": now()}
        write_json(repo.done_file, done)
        return True


_held: dict[Path, int] = {}  # lock files this process holds, with their nesting depth


@contextlib.contextmanager
def locked(repo: Repo, timeout: float = LOCK_TIMEOUT) -> Iterator[None]:
    """Hold the flock on `<state root>/lock`. Nested use within one process doesn't block."""
    path = repo.lock_file
    if path in _held:
        _held[path] += 1
        try:
            yield
        finally:
            _held[path] -= 1
        return
    repo.state_root.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise StateError(
                        f"another chargehand command holds {path}; try again"
                    ) from None
                time.sleep(0.05)
        _held[path] = 1
        try:
            yield
        finally:
            del _held[path]
    finally:
        os.close(fd)  # closing the descriptor releases the lock
