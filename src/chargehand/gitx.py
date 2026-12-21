"""Every git process Chargehand starts, with the safe environment of SPEC §6.2.

No other module runs git. Refs are written only under `refs/chargehand/` and integration
branches, and only with compare-and-swap `update-ref` (ADR 0002). No command recurses into
submodules, which would contact their remotes and write refs in `.git/modules/`.
"""

import os
import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from chargehand import proc
from chargehand.errors import ChargehandError, GitError

# `git rev-parse --local-env-vars`, plus GIT_NAMESPACE. Inherited from the caller, they
# would point git at another repository, index or ref namespace, or inject config.
_DROPPED_ENV = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CONFIG",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_COUNT",
        "GIT_OBJECT_DIRECTORY",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_GRAFT_FILE",
        "GIT_INDEX_FILE",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_REPLACE_REF_BASE",
        "GIT_PREFIX",
        "GIT_SHALLOW_FILE",
        "GIT_COMMON_DIR",
        "GIT_NAMESPACE",
    }
)

SAFE_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_LFS_SKIP_SMUDGE": "1",
    "LC_ALL": "C",
    "GIT_CONFIG_NOSYSTEM": "1",
}

# On every command, so no hook runs (including the reference-transaction hook of update-ref
# and fetch) and git never starts gc or maintenance in the main repo.
SAFE_CONFIG = ("-c", "core.hooksPath=/dev/null", "-c", "gc.auto=0", "-c", "maintenance.auto=false")

TIMEOUT = 120  # seconds, for plumbing
SLOW_TIMEOUT = 900  # seconds, for clone, checkout and fetch on a large repository

_WRITABLE_REF = re.compile(r"refs/chargehand/\S+|refs/heads/\S+/integration/[a-z0-9][a-z0-9-]*")


def env() -> dict[str, str]:
    """The caller's environment without the variables above, plus SAFE_ENV.

    PATH keeps only its absolute entries: git runs in a run clone, and a relative entry would
    find programs the worker put there (SPEC §6.5).
    """
    safe = {name: value for name, value in os.environ.items() if name not in _DROPPED_ENV}
    safe.update(SAFE_ENV)
    safe["PATH"] = proc.absolute_path(safe.get("PATH", os.defpath))
    return safe


def tool_env() -> dict[str, str]:
    """env(), plus SAFE_CONFIG as GIT_CONFIG_* variables: for a tool that runs git itself
    (gitleaks), so that its git gets the same settings as Chargehand's own.
    """
    safe = env()
    settings = [setting.split("=", 1) for setting in SAFE_CONFIG[1::2]]
    safe["GIT_CONFIG_COUNT"] = str(len(settings))
    for n, (key, value) in enumerate(settings):
        safe[f"GIT_CONFIG_KEY_{n}"] = key
        safe[f"GIT_CONFIG_VALUE_{n}"] = value
    return safe


@dataclass(frozen=True)
class Clone:
    """A run clone, which the worker could write to (SPEC §6.5).

    Git run on it is pinned to `ws/.git` and `ws`, so it never goes looking for a
    repository: a `.git` the worker broke, or a `ws` dressed up as a bare repository,
    can't lead git to config the worker wrote.
    """

    ws: Path


# The empty tree's id in each object format; every repository has it.
EMPTY_TREES = {
    "sha1": "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    "sha256": "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321",
}


@dataclass(frozen=True)
class ObjectView:
    """A bare repository with nothing of its own but a run clone's objects, which it
    borrows through `objects/info/alternates` (SPEC §6.6). The gates diff there.

    Git reads attributes from the work tree, the index, `info/attributes` and, in a bare
    repository, HEAD's tree. The worker can write all of those in the clone, and a
    `* -diff` there makes every file count as a binary file of 0 lines. A view has none.
    """

    git_dir: Path
    empty_tree: str  # in the clone's object format


def run(
    cwd: Path | Clone | ObjectView,
    *args: str,
    ok: tuple[int, ...] = (0,),
    timeout: float = TIMEOUT,
) -> subprocess.CompletedProcess[str]:
    """Run `git <args>` in `cwd`. An exit code outside `ok` raises GitError."""
    if isinstance(cwd, Clone):
        args = ("--git-dir", str(cwd.ws / ".git"), "--work-tree", str(cwd.ws), *args)
        cwd = cwd.ws
    elif isinstance(cwd, ObjectView):
        # attr.tree (git 2.42 and later) also rules out any attributes in the view's HEAD.
        args = ("--git-dir", str(cwd.git_dir), "-c", f"attr.tree={cwd.empty_tree}", *args)
        cwd = cwd.git_dir
    git = proc.which("git")  # never a relative PATH entry: cwd may be a run clone
    if git is None:
        raise GitError(list(args), None, "git isn't on PATH")
    argv = [git, *SAFE_CONFIG, *args]
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            env=env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        stderr = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else ""
        raise GitError(list(args), None, stderr) from None
    except OSError as e:
        raise GitError(list(args), None, str(e)) from None
    if result.returncode not in ok:
        raise GitError(list(args), result.returncode, result.stderr)
    return result


def version(cwd: Path) -> str:
    """What `git --version` prints, like "git version 2.43.0"."""
    return run(cwd, "--version").stdout.strip()


def locate(path: Path) -> tuple[Path, Path]:
    """The top level of the checkout holding `path`, and the absolute git common directory."""
    out = run(
        path, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"
    ).stdout
    toplevel, common_dir = out.splitlines()[:2]
    return Path(toplevel), Path(common_dir)


def object_view(clone: Clone, git_dir: Path) -> ObjectView:
    """A new ObjectView of `clone` at `git_dir`, replacing any there, in the clone's object
    format. No template is copied, so it has no `info/attributes` or hooks either.
    """
    object_format = run(clone, "rev-parse", "--show-object-format").stdout.strip()
    if object_format not in EMPTY_TREES:
        raise ChargehandError(f"{clone.ws} uses object format {object_format!r}, unknown here")
    if git_dir.is_symlink() or git_dir.is_file():
        git_dir.unlink()
    elif git_dir.exists():
        shutil.rmtree(git_dir)
    git_dir.parent.mkdir(parents=True, exist_ok=True)
    init = ("init", "--bare", "--quiet", "--template=", f"--object-format={object_format}")
    run(git_dir.parent, *init, str(git_dir))
    alternates = git_dir / "objects" / "info" / "alternates"
    alternates.parent.mkdir(parents=True, exist_ok=True)
    alternates.write_text(f"{(clone.ws / '.git' / 'objects').absolute()}\n", encoding="utf-8")
    return ObjectView(git_dir, EMPTY_TREES[object_format])


def rev_parse(repo: Path | Clone, rev: str) -> str | None:
    """The object id `rev` names, or None when it names nothing. `rev` may be any revision."""
    result = run(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", rev, ok=(0, 1))
    return result.stdout.strip() or None


def commit_of(repo: Path, rev: str) -> str | None:
    """The commit `rev` names (tags peeled), or None when it names no commit."""
    return rev_parse(repo, f"{rev}^{{commit}}")


def _check_writable(ref: str) -> None:
    if not _WRITABLE_REF.fullmatch(ref):
        raise ChargehandError(
            f"refusing to write {ref}: Chargehand writes only refs/chargehand/ "
            "and integration branches"
        )


def update_ref(repo: Path, ref: str, new: str, old: str) -> None:
    """Point `ref` at `new` only while it still holds `old`. With `old` "", it must not exist."""
    _check_writable(ref)
    run(repo, "update-ref", "--no-deref", "-m", "chargehand", ref, new, old)


def delete_ref(repo: Path, ref: str, old: str) -> None:
    """Delete `ref` only while it still holds `old`."""
    _check_writable(ref)
    if not old:
        raise ChargehandError(f"refusing to delete {ref} without its old value")
    run(repo, "update-ref", "--no-deref", "-d", ref, old)


def config_get(repo: Path, key: str) -> str | None:
    """The effective value of `key` (local, then global config), or None when it's unset."""
    result = run(repo, "config", "--get", key, ok=(0, 1))
    return result.stdout.rstrip("\n") if result.returncode == 0 else None


def config_set_local(repo: Path, key: str, value: str) -> None:
    run(repo, "config", "--local", key, value)


def checked_out_branches(repo: Path) -> dict[str, Path]:
    """Each branch ref checked out in a worktree of the repository, with that worktree's path."""
    branches = {}
    for record in run(repo, "worktree", "list", "--porcelain", "-z").stdout.split("\0\0"):
        fields = dict(field.split(" ", 1) for field in record.split("\0") if " " in field)
        if "branch" in fields and "worktree" in fields:
            branches[fields["branch"]] = Path(fields["worktree"])
    return branches


def clone_local(source: Path, dest: Path) -> None:
    """`git clone --local --no-hardlinks --no-checkout`: independent of the source later.

    The object files are copies. A hardlinked one would share its inode with the main
    repo's, so code that writes the clone, even in the sandbox, could rewrite the main
    repo's objects (ADR 0003).
    """
    run(
        dest.parent,
        "clone",
        "--local",
        "--no-hardlinks",
        "--no-checkout",
        "--no-recurse-submodules",
        "--quiet",
        "--",
        str(source),
        str(dest),
        timeout=SLOW_TIMEOUT,
    )


def checkout_new_branch(ws: Path, branch: str, start: str) -> None:
    run(ws, "checkout", "-q", "--no-recurse-submodules", "-b", branch, start, timeout=SLOW_TIMEOUT)


def checkout_detached(ws: Path, commit: str) -> None:
    run(ws, "checkout", "-q", "--no-recurse-submodules", "--detach", commit, timeout=SLOW_TIMEOUT)


def set_push_url(ws: Path, remote: str, url: str) -> None:
    run(ws, "remote", "set-url", "--push", remote, url)


def count_commits(repo: Path | Clone, base: str, head: str) -> int:
    """How many commits `head` has beyond `base`."""
    return int(run(repo, "rev-list", "--count", f"{base}..{head}").stdout.strip())


def log_oneline(repo: Path | Clone, base: str, head: str, limit: int) -> list[str]:
    """`git log --oneline base..head`, newest first, at most `limit` commits."""
    out = run(
        repo,
        "log",
        "--oneline",
        "--no-decorate",
        "--no-color",
        f"-n{limit}",
        f"{base}..{head}",
        "--",
    ).stdout
    return out.splitlines()


def head_branch(repo: Path | Clone) -> str | None:
    """The branch ref that HEAD points at, or None when HEAD is detached."""
    return run(repo, "symbolic-ref", "--quiet", "HEAD", ok=(0, 1)).stdout.strip() or None


def diff_patch(repo: Path, base: str, head: str, leave_out: Sequence[str] = ()) -> str:
    """`git diff --stat --patch base head`, with no color, external diff or textconv. The
    stat lists every path; the patch leaves out the paths in `leave_out`."""
    flags = ("--no-color", "--no-ext-diff", "--no-textconv")
    stat = run(repo, "diff", "--stat", *flags, base, head, "--").stdout
    excluded = [f":(exclude,literal){path}" for path in leave_out]
    patch = run(repo, "diff", "--patch", *flags, base, head, "--", ".", *excluded).stdout
    return stat + patch


def status_porcelain(repo: Path | Clone) -> list[str]:
    """`git status --porcelain`: one line per changed or untracked path, ignored ones left out.

    It never looks inside nested repositories: git would run there with their own config.
    """
    return run(repo, "status", "--porcelain", "--ignore-submodules=all").stdout.splitlines()


def fetch_branch(repo: Path, git_dir: Path, branch: str, dest_ref: str) -> None:
    """Copy `branch` of the git directory `git_dir` into `dest_ref` of `repo`.

    upload-pack runs with --strict, so it reads exactly `git_dir`: without it, git would
    first try `<git_dir>/.git`, which a worker could point at another repository.
    """
    _check_writable(dest_ref)
    refspec = f"+refs/heads/{branch}:{dest_ref}"
    run(
        repo,
        "fetch",
        "--no-tags",
        "--no-write-fetch-head",
        "--no-recurse-submodules",
        "--quiet",
        "--upload-pack=git upload-pack --strict",
        "--",
        str(git_dir),
        refspec,
        timeout=SLOW_TIMEOUT,
    )


# For diffs between two commits: no command that the repository's config or attributes
# name (an external diff, a textconv filter), no look inside a nested repository even when
# the user's config says diff.submodule=log, and every gitlink shown, even one that a
# .gitmodules marks `ignore = all` (SPEC §6.6).
_TREE_DIFF = ("--no-ext-diff", "--no-textconv", "--ignore-submodules=none", "--submodule=short")


@dataclass(frozen=True)
class NumStat:
    path: str
    added: int | None  # None for a binary file
    removed: int | None
    old_path: str | None = None  # set for a rename or copy


def diff_numstat(repo: Path | Clone | ObjectView, base: str, head: str) -> list[NumStat]:
    """`git diff --numstat -M base head`, one entry per changed path."""
    fields = run(repo, "diff", "--numstat", "-z", "-M", *_TREE_DIFF, base, head, "--").stdout.split(
        "\0"
    )
    stats, i = [], 0
    while i < len(fields) and fields[i]:
        added, removed, path = fields[i].split("\t", 2)
        old_path = None
        if not path:  # a rename: the old and new paths follow as their own fields
            old_path, path = fields[i + 1], fields[i + 2]
            i += 2
        stats.append(
            NumStat(
                path,
                None if added == "-" else int(added),
                None if removed == "-" else int(removed),
                old_path,
            )
        )
        i += 1
    return stats


@dataclass(frozen=True)
class Change:
    status: str  # one letter: A, C, D, M, R, T, U or X
    path: str
    old_path: str | None = None  # set for R and C


def diff_name_status(repo: Path | Clone | ObjectView, base: str, head: str) -> list[Change]:
    """`git diff --name-status -M base head`, one entry per changed path."""
    fields = run(
        repo, "diff", "--name-status", "-z", "-M", *_TREE_DIFF, base, head, "--"
    ).stdout.split("\0")
    changes, i = [], 0
    while i < len(fields) and fields[i]:
        status = fields[i][0]
        if status in "RC":
            changes.append(Change(status, fields[i + 2], fields[i + 1]))
            i += 3
        else:
            changes.append(Change(status, fields[i + 1]))
            i += 2
    return changes


@dataclass(frozen=True)
class Removed:
    path: str  # the file the line was removed from; git's quoting kept for unusual names
    line: str  # without the leading "-"


def removed_lines(repo: Path | Clone | ObjectView, base: str, head: str) -> list[Removed]:
    """Every line that `head` removes from `base`, from `git diff -U0 -M`.

    The prefixes and the hunk spacing are given here, so a `diff.noprefix` or
    `diff.interHunkContext` in the user's config doesn't change what gets parsed.
    """
    patch = run(
        repo,
        "-c",
        "core.quotePath=false",
        "diff",
        "-U0",
        "--inter-hunk-context=0",
        "-M",
        "--no-color",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        *_TREE_DIFF,
        base,
        head,
        "--",
    ).stdout
    return parse_removed(patch)


_HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def parse_removed(patch: str) -> list[Removed]:
    """The removed lines of a unified diff, read hunk by hunk with the hunks' line counts.

    Counting keeps a removed line that itself starts with "-- " from passing for a file
    header.
    """
    removed, path = [], ""
    old = new = 0  # lines of the current hunk still to come, on each side
    for line in patch.split("\n"):
        if old > 0 or new > 0:
            kind = line[:1]
            if kind in ("-", "+", " ", "\\"):  # "\ No newline at end of file" is the hunk's
                if kind == "-":
                    removed.append(Removed(path, line[1:]))
                    old -= 1
                elif kind == "+":
                    new -= 1
                elif kind == " ":  # context, which -U0 shouldn't produce
                    old, new = old - 1, new - 1
                continue
            old = new = 0  # the hunk ended before its header said: read this line as a header
        if line.startswith("diff --git "):
            path = ""
        elif line.startswith("--- "):
            path = line[6:] if line.startswith("--- a/") else line[4:]
        elif line.startswith("+++ ") and path in ("", "/dev/null"):
            path = line[6:] if line.startswith("+++ b/") else line[4:]
        elif match := _HUNK.match(line):
            old = 1 if match[1] is None else int(match[1])
            new = 1 if match[2] is None else int(match[2])
    return removed


@dataclass(frozen=True)
class MergeResult:
    tree: str
    conflicts: tuple[str, ...]  # conflicted paths; empty when the merge is clean
    messages: tuple[str, ...]  # git's informational messages


def merge_tree(repo: Path, ours: str, theirs: str) -> MergeResult:
    """`git merge-tree --write-tree --name-only --messages`. Exit 1 means conflicts (SPEC §6.7)."""
    result = run(
        repo,
        "merge-tree",
        "--write-tree",
        "--name-only",
        "--messages",
        "-z",
        ours,
        theirs,
        ok=(0, 1),
    )
    fields = result.stdout.split("\0")
    end = fields.index("", 1)
    conflicts = tuple(fields[1:end])
    messages, i = [], end + 1
    # Each message is: a path count, that many paths, a conflict type, then the text.
    while i < len(fields) and fields[i].isdigit():
        i += 1 + int(fields[i])
        messages.append(fields[i + 1].rstrip("\n"))
        i += 2
    if result.returncode == 1 and not conflicts:
        raise GitError(["merge-tree", ours, theirs], 1, "conflict reported without paths")
    return MergeResult(fields[0], conflicts, tuple(messages))


def commit_tree(
    repo: Path, tree: str, parents: Sequence[str], message: str, name: str, email: str
) -> str:
    """`git commit-tree`: a commit of `tree` with `parents`, by `name` <`email`>. Returns its id.

    It's never signed: a signing key could ask for a passphrase, and nobody is there to type it.
    """
    args = ["-c", f"user.name={name}", "-c", f"user.email={email}", "commit-tree"]
    args += ["--no-gpg-sign", "-m", message]
    for parent in parents:
        args += ["-p", parent]
    return run(repo, *args, tree).stdout.strip()
