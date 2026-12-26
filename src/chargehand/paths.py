"""Where Chargehand keeps its state: the repo key, the state root and each run's directory.

Nothing here writes to the user's checkout.
"""

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

from chargehand import gitx
from chargehand.errors import ChargehandError, GitError

MARKER = ".chargehand-run"
RUN_JSON = "run.json"
BRIEF = "brief.md"
SCHEMA = "schema.json"
STRICT_SCHEMA = "schema-strict.json"  # codex's --output-schema (SPEC §6.4.1)
NOTE = "note.md"
FEEDBACK = "feedback.md"
CLONE_CONFIG = "clone-config"
EVENTS = "events.ndjson"
STDERR = "stderr.log"
RESULT = "result.json"
SUPERVISOR_LOG = "supervisor.log"
CANCEL = "cancel.request"
GATES = "gates.json"
GATES_DIR = "gates"
VIEW = "view.git"  # in GATES_DIR: the bare view the diff gates use (SPEC §6.6)
REVIEW = "review.json"
REVIEW_NOTES = "review-notes.md"
WS = "ws"
OUT = "out"  # a command agent writes its result here (SPEC §6.4.1)
OUT_RESULT = "result.json"  # in OUT: its {result_file}
MERGED = "merged"
# What the check after the worker looks at, kept until it has run, or what another run's
# supervisor found when it ran it for a lost supervisor (SPEC §6.5).
GUARD = "guard.json"

# `<feature>-<NN>-a<k>` (SPEC §3.1). Checked before a run id from the command line becomes a path.
RUN_ID = re.compile(r"[a-z0-9][a-z0-9-]*-\d{2,3}-a[1-9]\d*(?:-b)?")  # -b: AC11.7


def state_home() -> Path:
    """`$XDG_STATE_HOME`, or `~/.local/state` when it's unset or not absolute (XDG spec)."""
    xdg = os.environ.get("XDG_STATE_HOME", "")
    if xdg and Path(xdg).is_absolute():
        return Path(xdg)
    return Path.home() / ".local" / "state"


def repo_key(common_dir: Path) -> str:
    """The state root's directory name for a repository (SPEC §3.1).

    The basename is the main repo directory's, so every worktree of one repository shares
    one state root. The hash is of the git common directory's absolute path.
    """
    main_dir = common_dir.parent if common_dir.name == ".git" else common_dir
    name = re.sub(r"[^a-z0-9._-]", "-", main_dir.name.lower())
    digest = hashlib.sha256(os.fsencode(common_dir)).hexdigest()[:10]
    return f"{name}-{digest}"


@dataclass(frozen=True)
class Repo:
    """The repository Chargehand works on, and where its state lives."""

    root: Path  # top level of the checkout; chargehand.toml and the tickets are read here
    common_dir: Path  # absolute git common directory, shared by every worktree
    state_root: Path

    @classmethod
    def at(cls, root: Path, common_dir: Path) -> "Repo":
        return cls(root, common_dir, state_home() / "chargehand" / repo_key(common_dir))

    @classmethod
    def discover(cls, path: Path) -> "Repo":
        """The repository whose checkout holds `path` (SPEC §4.1 `--repo`)."""
        if not path.is_dir():
            raise ChargehandError(f"not a directory: {path}")
        try:
            toplevel, common_dir = gitx.locate(path)
        except GitError as e:
            raise ChargehandError(f"not inside a git checkout: {path} ({e})") from None
        return cls.at(toplevel, common_dir.resolve())

    @property
    def runs_dir(self) -> Path:
        return self.state_root / "runs"

    @property
    def lock_file(self) -> Path:
        return self.state_root / "lock"

    @property
    def done_file(self) -> Path:
        return self.state_root / "done.json"

    @property
    def cooldown_file(self) -> Path:
        return self.state_root / "cooldown.json"

    def run_dir(self, run_id: str) -> Path:
        if not RUN_ID.fullmatch(run_id):
            raise ValueError(f"not a run id: {run_id!r}")
        return self.runs_dir / run_id

    def is_run_dir(self, path: Path, run_id: str) -> bool:
        """True when `path` is this repo's `runs/<run_id>` and its marker names `run_id`.

        Links are resolved first, so a run directory that is a link to somewhere else fails.
        """
        if not RUN_ID.fullmatch(run_id):
            return False
        try:
            resolved = path.resolve(strict=True)
            expected = self.runs_dir.resolve(strict=True) / run_id
        except OSError:
            return False
        if resolved != expected or not resolved.is_dir():
            return False
        marker = resolved / MARKER
        if marker.is_symlink() or not marker.is_file():
            return False
        try:
            return marker.read_text(encoding="utf-8").strip() == run_id
        except (OSError, UnicodeDecodeError):
            return False


def write_marker(run_dir: Path, run_id: str) -> None:
    (run_dir / MARKER).write_text(f"{run_id}\n", encoding="utf-8")
