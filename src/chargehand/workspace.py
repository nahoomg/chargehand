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
    # The worker can rewrite the clone's config; `secure` puts this copy back (SPEC §6.5).
    shutil.copyfile(ws / ".git" / "config", run_dir / paths.CLONE_CONFIG)
    return ws


# Files in a git directory that make git read its config from somewhere else.
_REDIRECTS = ("commondir", "config.worktree")


def git_config(repo: Repo, run_id: str) -> bytes | None:
    """The clone's .git/config as it is now, or None when it isn't a plain file."""
    config = _checked(repo, run_id) / paths.WS / ".git" / "config"
    if config.is_symlink() or not config.is_file():
        return None
    return config.read_bytes()


def secure(repo: Repo, run_id: str, expected: bytes | None = None) -> list[str]:
    """Put back the clone's git setup as dispatch made it, before git runs there again.

    Git reads the clone's .git/config, which the worker can write, and settings such as
    core.fsmonitor, a filter or log.showSignature make git run a command. So the config
    goes back to the copy `create` saved, and the files that point git at other config
    are removed (SPEC §6.5). A clone whose ws or .git isn't a plain directory any more,
    or whose .git has lost its HEAD, can't be trusted at all: that raises, and git stays
    out of it.

    Returns what changed since the config was `expected` (by default the saved copy): the
    supervisor passes the config as the setup commands left it, so only the worker's own
    changes are reported.
    """
    run_dir = _checked(repo, run_id)
    git_dir = run_dir / paths.WS / ".git"
    for path in (git_dir.parent, git_dir):
        if path.is_symlink() or not path.is_dir():
            where = path.relative_to(run_dir)
            raise ChargehandError(f"{run_id}: {where} was replaced, so git won't run in it")
    # A git directory needs all three; without one, git would look for a repository elsewhere.
    for name, plain in (("HEAD", Path.is_file), ("objects", Path.is_dir), ("refs", Path.is_dir)):
        part = git_dir / name
        if part.is_symlink() or not plain(part):
            raise ChargehandError(
                f"{run_id}: ws/.git has no {name} any more, so git won't run in it"
            )
    try:
        saved = (run_dir / paths.CLONE_CONFIG).read_bytes()
    except FileNotFoundError:
        raise ChargehandError(f"{run_id}: there's no saved copy of the clone's config") from None
    current = git_config(repo, run_id)
    changed = [".git/config"] if current != (saved if expected is None else expected) else []
    if current != saved:
        config = git_dir / "config"
        if config.is_dir() and not config.is_symlink():
            shutil.rmtree(config)
        staged = git_dir / ".chargehand-config"
        staged.unlink(missing_ok=True)
        staged.write_bytes(saved)
        staged.replace(config)  # replaces a link itself, never the file it points to
    for name in _REDIRECTS:
        extra = git_dir / name
        if extra.is_dir() and not extra.is_symlink():
            shutil.rmtree(extra)
        elif extra.is_symlink() or extra.exists():
            extra.unlink()
        else:
            continue
        changed.append(f".git/{name}")
    return changed


def fetch_back(repo: Repo, run_id: str, branch: str, base_sha: str) -> bool:
    """Copy the clone's branch into the run ref if it has commits beyond the base (AC3.5).

    The clone's git setup is secured first, and git is pinned to its .git. A branch the
    worker deleted has nothing to fetch.
    """
    clone = gitx.Clone(_checked(repo, run_id) / paths.WS)
    secure(repo, run_id)
    ref = f"refs/heads/{branch}"
    if gitx.rev_parse(clone, ref) is None or gitx.count_commits(clone, base_sha, ref) == 0:
        return False
    gitx.fetch_branch(repo.root, clone.ws / ".git", branch, run_ref(run_id))
    return True


def create_merged(repo: Repo, run_id: str, commit: str) -> Path:
    """Clone the repository into `<run>/merged`, detached at `commit` (SPEC §6.7 step 5).

    `commit` must be reachable from a ref of the repository. A `merged/` that an interrupted
    accept left is removed first. The clone gets push URL DISABLED, like a run clone.
    """
    merged = _checked(repo, run_id) / paths.MERGED
    _remove(merged)
    gitx.clone_local(repo.common_dir, merged)
    gitx.checkout_detached(merged, commit)
    gitx.set_push_url(merged, "origin", PUSH_DISABLED)
    return merged


def remove_merged(repo: Repo, run_id: str) -> None:
    _remove(_checked(repo, run_id) / paths.MERGED)


def remove_clones(repo: Repo, run_id: str) -> list[Path]:
    """Delete the run's `ws/` and `merged/`, keeping its metadata (AC8.3). Returns what went."""
    run_dir = _checked(repo, run_id)
    return [run_dir / name for name in (paths.WS, paths.MERGED) if _remove(run_dir / name)]


def _remove(target: Path) -> bool:
    """Delete `target`, a directory or a symlink to anything. False when it didn't exist."""
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        shutil.rmtree(target)
    else:
        return False
    return True


# What a purge keeps: ticket states and attempt counts come from run.json, and the
# ticket's next brief from the newest feedback.md (AC8.3, SPEC §6.7). guard.json is there
# only while a lost supervisor's config check waits to run (SPEC §6.5).
KEPT_BY_PURGE = (paths.MARKER, paths.RUN_JSON, paths.FEEDBACK, paths.GUARD)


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
