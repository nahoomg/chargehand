"""Run clones: create, fetch back and remove (SPEC §6.2, ADR 0002).

A run clone lives in its run directory under the state root, never in the user's checkout.
Removal happens only in a directory that carries the run's marker.
"""

import shutil
from pathlib import Path

from chargehand import gitx, paths
from chargehand.errors import ChargehandError, GitError
from chargehand.paths import Repo

PUSH_DISABLED = "DISABLED"
DEFAULT_NAME = "Chargehand Worker"
DEFAULT_EMAIL = "chargehand@localhost"


def run_ref(run_id: str) -> str:
    return f"refs/chargehand/runs/{run_id}"


def ensure_integration_branch(repo: Repo, ref: str, base: str) -> str:
    """The integration branch's head. A missing branch is first created at `base` (§6.2 step 3).

    The create is a compare-and-swap with an empty old value, so it never moves a branch
    that something else created in the meantime.
    """
    head = gitx.commit_of(repo.root, ref)
    if head:
        return head
    base_sha = gitx.commit_of(repo.root, base)
    if base_sha is None:
        raise ChargehandError(f"[integration] base {base!r} names no commit in {repo.root}")
    try:
        gitx.update_ref(repo.root, ref, base_sha, "")
    except GitError:
        head = gitx.commit_of(repo.root, ref)
        if head is None:
            raise
        return head
    return base_sha


def create(repo: Repo, run_dir: Path, branch: str, start: str) -> Path:
    """Clone the repository into `<run>/ws`, on a new `branch` at `start` (§6.2 step 4).

    The clone gets push URL DISABLED and the repo's effective commit identity.
    """
    ws = run_dir / paths.WS
    gitx.clone_local(repo.common_dir, ws)
    gitx.checkout_new_branch(ws, branch, start)
    gitx.set_push_url(ws, "origin", PUSH_DISABLED)
    name = gitx.config_get(repo.root, "user.name") or DEFAULT_NAME
    email = gitx.config_get(repo.root, "user.email") or DEFAULT_EMAIL
    gitx.config_set_local(ws, "user.name", name)
    gitx.config_set_local(ws, "user.email", email)
    return ws


def fetch_back(repo: Repo, run_id: str, branch: str, base_sha: str) -> bool:
    """Copy the clone's branch into the run ref if it has commits beyond the base (AC3.5).

    A branch the worker deleted has nothing to fetch.
    """
    ws = _checked(repo, run_id) / paths.WS
    ref = f"refs/heads/{branch}"
    if gitx.rev_parse(ws, ref) is None or gitx.count_commits(ws, base_sha, ref) == 0:
        return False
    gitx.fetch_branch(repo.root, ws, branch, run_ref(run_id))
    return True


def remove_clones(repo: Repo, run_id: str) -> list[Path]:
    """Delete the run's `ws/` and `merged/`, keeping its metadata (AC8.3). Returns what went."""
    run_dir = _checked(repo, run_id)
    removed = []
    for name in (paths.WS, paths.MERGED):
        target = run_dir / name
        if target.is_symlink():
            target.unlink()
        elif target.exists():
            shutil.rmtree(target)
        else:
            continue
        removed.append(target)
    return removed


# What a purge keeps: ticket states and attempt counts come from run.json, and the
# ticket's next brief from the newest feedback.md (AC8.3, SPEC §6.7).
KEPT_BY_PURGE = (paths.MARKER, paths.RUN_JSON, paths.FEEDBACK)


def purge_run(repo: Repo, run_id: str) -> list[str]:
    """Delete the run ref and everything in the run directory except KEPT_BY_PURGE.

    The ref goes first, with a compare-and-swap, so a ref that moved stops the purge.
    Returns what was removed.
    """
    run_dir = _checked(repo, run_id)
    removed = []
    ref = run_ref(run_id)
    old = gitx.rev_parse(repo.root, ref)
    if old:
        gitx.delete_ref(repo.root, ref, old)
        removed.append(ref)
    for entry in sorted(run_dir.iterdir()):
        if entry.name in KEPT_BY_PURGE:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
        removed.append(entry.name)
    return removed


def discard_run(repo: Repo, run_id: str) -> None:
    """Delete a run that never started, ref and directory, when its dispatch fails."""
    run_dir = _checked(repo, run_id)
    ref = run_ref(run_id)
    old = gitx.rev_parse(repo.root, ref)
    if old:
        gitx.delete_ref(repo.root, ref, old)
    shutil.rmtree(run_dir)


def _checked(repo: Repo, run_id: str) -> Path:
    run_dir = repo.run_dir(run_id)
    if not repo.is_run_dir(run_dir, run_id):
        raise ChargehandError(f"refusing to touch {run_dir}: it has no marker for {run_id}")
    return run_dir
