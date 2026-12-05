"""Temporary repositories for tests (SPEC §9.1).

Everything here works under `tmp_path`, with the git config that the autouse
`isolated_env` fixture sets up. Tests never touch the developer's own repos.
"""

import re
import subprocess
from pathlib import Path

SPEC = Path(__file__).resolve().parent.parent / "docs" / "SPEC.md"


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


def install_hook(hooks_dir: Path, name: str, marker: Path) -> None:
    """An executable hook that creates `marker` when it runs."""
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook = hooks_dir / name
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    hook.chmod(0o755)
