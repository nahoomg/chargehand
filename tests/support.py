"""Temporary repositories for tests (SPEC §9.1).

Everything here works under `tmp_path`, with the git config that the autouse
`isolated_env` fixture sets up. Tests never touch the developer's own repos.
"""

import hashlib
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from chargehand import cli, state

SPEC = Path(__file__).resolve().parent.parent / "docs" / "SPEC.md"
TOYREPO = Path(__file__).resolve().parent / "fixtures" / "toyrepo"


def spec_block(heading: str, lang: str) -> str:
    """The first fenced `lang` block after `heading` in docs/SPEC.md."""
    text = SPEC.read_text(encoding="utf-8")
    match = re.compile(rf"^```{lang}\n(.*?)^```$", re.S | re.M).search(text, text.index(heading))
    assert match, f"no {lang} block after {heading}"
    return match[1]


def spec_section(heading: str) -> str:
    """The text of the SPEC section that starts at `heading`, up to the next heading."""
    text = SPEC.read_text(encoding="utf-8")
    start = text.index(heading)
    end = re.compile(r"^#{2,3} ", re.M).search(text, start + len(heading))
    return text[start : end.start() if end else len(text)]


def git(repo: Path, *args: str) -> str:
    """Run git in `repo` to set up or inspect a test, and return its stdout."""
    result = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, timeout=60, check=False
    )
    assert result.returncode == 0, f"git {' '.join(args)} failed: {result.stderr}"
    return result.stdout


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def commit(repo: Path, files: dict[str, str], message: str = "change") -> str:
    """Write `files`, commit everything, and return the new commit id."""
    write(repo, files)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def make_repo(path: Path, files: dict[str, str] | None = None) -> Path:
    """A repository at `path` on branch main, with one commit of `files`."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    commit(path, files or {"README.md": "# demo\n"}, "initial")
    return path


def run_cli(capsys, *args: object) -> tuple[int, str, str]:
    """Run `chargehand <args>` in this process. Returns the exit code, stdout and stderr."""
    try:
        code = cli.run([str(arg) for arg in args])
    except SystemExit as e:  # argparse's own usage errors
        code = e.code
    out, err = capsys.readouterr()
    return code, out, err


def copy_toyrepo(dest: Path) -> Path:
    """A repository at `dest` holding SPEC §12.1's toy repo, committed on main."""
    shutil.copytree(TOYREPO, dest)
    git(dest, "init", "-q", "-b", "main")
    git(dest, "add", "-A")
    git(dest, "commit", "-q", "-m", "initial")
    return dest


@dataclass(frozen=True)
class CheckoutSnapshot:
    """What AC2.3 says no Chargehand command may change in the user's checkout."""

    head: str
    index: str
    status: str
    stash: str
    hooks: tuple[tuple[str, str], ...]
    config: str
    refs: tuple[str, ...]  # every ref outside refs/chargehand/ and the integration branches
    git_dir_entries: tuple[str, ...]  # top level of .git, except objects, refs and logs


def snapshot(repo: Path, integration: str = "refs/heads/crew/integration/") -> CheckoutSnapshot:
    git_dir = Path(git(repo, "rev-parse", "--absolute-git-dir").strip())
    index = git_dir / "index"
    hooks = git_dir / "hooks"
    refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname)").splitlines()
    return CheckoutSnapshot(
        head=git(repo, "rev-parse", "--symbolic-full-name", "HEAD", "HEAD"),
        index=hashlib.sha256(index.read_bytes()).hexdigest() if index.exists() else "",
        status=git(
            repo,
            "--no-optional-locks",
            "status",
            "--porcelain=v2",
            "--branch",
            "--untracked-files=all",
            "--ignored",
        ),
        stash=git(repo, "stash", "list"),
        hooks=tuple(
            sorted((p.name, hashlib.sha256(p.read_bytes()).hexdigest()) for p in hooks.iterdir())
        )
        if hooks.is_dir()
        else (),
        config=(git_dir / "config").read_text(),
        refs=tuple(r for r in refs if not r.startswith(("refs/chargehand/", integration))),
        git_dir_entries=tuple(
            sorted(p.name for p in git_dir.iterdir() if p.name not in {"objects", "refs", "logs"})
        ),
    )


def new_run(run_id: str = "calc-01-a1", **overrides) -> state.Run:
    feature, number, attempt = re.fullmatch(r"(.+)-(\d+)-a(\d+)", run_id).groups()
    values = {
        "run_id": run_id,
        "feature": feature,
        "ticket": f"{feature}/{number}",
        "ticket_path": f".scratch/{feature}/issues/{number}-x.md",
        "attempt": int(attempt),
        "base_sha": "0" * 40,
        "branch": f"crew/{run_id}",
        "integration_branch": f"crew/integration/{feature}",
        "run_ref": f"refs/chargehand/runs/{run_id}",
        "auth": "account",
        "model": "",
        "created_at": "2027-01-20T09:12:03Z",
    }
    return state.Run(**{**values, **overrides})


def install_hook(hooks_dir: Path, name: str, marker: Path) -> None:
    """An executable hook that creates `marker` when it runs."""
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook = hooks_dir / name
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    hook.chmod(0o755)
