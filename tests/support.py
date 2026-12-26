"""Temporary repositories for tests (SPEC §9.1).

Everything here works under `tmp_path`, with the git config that the autouse
`isolated_env` fixture sets up. Tests never touch the developer's own repos.
"""

import contextlib
import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from chargehand import cli, config, proc, state
from chargehand.paths import Repo

SPEC = Path(__file__).resolve().parent.parent / "docs" / "SPEC.md"
TOYREPO = Path(__file__).resolve().parent / "fixtures" / "toyrepo"
FAKE_AGY = Path(__file__).resolve().parent / "fake_agy.py"
FAKE_AGENT = Path(__file__).resolve().parent / "fake_agent.py"
# The only way these reach the fake through the scrubbed worker environment (SPEC §9.2).
FAKE_ENV = (
    "FAKE_AGY_SCENARIO",
    "FAKE_AGY_SCRIPT",
    "FAKE_AGY_PLAN",
    "FAKE_AGY_SECONDS",
    "FAKE_AGY_LOG_DIR",
    "FAKE_AGY_VERDICT",
)


@functools.cache
def bwrap_works() -> bool:
    """True when bubblewrap is installed and can make a sandbox here (marker `bwrap`)."""
    if shutil.which("bwrap") is None:
        return False
    argv = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-pid"]
    result = subprocess.run([*argv, "true"], capture_output=True, timeout=30, check=False)
    return result.returncode == 0


NO_BWRAP = "bubblewrap isn't installed, or can't make a sandbox here"


def fake_worker() -> dict[str, dict[str, object]]:
    """chargehand.toml settings that point the workers at the fake (SPEC §6.4, §9.2)."""
    env_allow = [*config.parse("").sandbox.env_allow, *FAKE_ENV]
    return {
        "worker": {"binary": shlex.join([sys.executable, str(FAKE_AGY)])},
        "sandbox": {"env_allow": env_allow},
    }


def fake_binary(kind: str) -> str:
    """An agent's `binary` that runs the fake of `kind` (SPEC §9.2)."""
    return shlex.join([sys.executable, str(FAKE_AGENT), kind])


def fake_agent(kind: str, **settings: object) -> dict[str, object]:
    """An [agents] table whose default agent, named `kind`, is that kind's fake."""
    table: dict[str, object] = {"kind": kind, "binary": fake_binary(kind)}
    if kind == "command":
        table["args"] = ["--prompt-file", "{prompt_file}", "--result-file", "{result_file}"]
    return {"default": kind, kind: {**table, **settings}}


def merged(base: dict, overrides: dict) -> dict:
    """`base` with each table of `overrides` merged into the table of the same name."""
    result = {name: dict(values) for name, values in base.items()}
    for name, values in overrides.items():
        result.setdefault(name, {}).update(values)
    return result


def toml_text(sections: dict[str, dict[str, object]]) -> str:
    """TOML for tables of strings, numbers, booleans and lists of them."""

    def value(item: object) -> str:
        if isinstance(item, bool):
            return "true" if item else "false"
        if isinstance(item, list | tuple):
            return "[" + ", ".join(value(i) for i in item) + "]"
        if isinstance(item, str):
            return json.dumps(item)  # a JSON string is a valid TOML basic string
        return repr(item)

    lines: list[str] = []

    def table(name: str, values: dict[str, object]) -> None:
        scalars = {key: item for key, item in values.items() if not isinstance(item, dict)}
        lines.extend([f"[{name}]", *(f"{key} = {value(item)}" for key, item in scalars.items())])
        lines.append("")
        for key, item in values.items():
            if isinstance(item, dict):  # a nested table, such as [agents.codex]
                table(f"{name}.{key}", item)

    for name, values in sections.items():
        table(name, values)
    return "\n".join(lines)


def set_config(repo: Path, **sections: dict[str, object]) -> None:
    """Merge `sections` into the repo's chargehand.toml. The change isn't committed."""
    path = repo / config.FILENAME
    current = tomllib.loads(path.read_text()) if path.exists() else {}
    path.write_text(toml_text(merged(current, sections)))


@contextlib.contextmanager
def fake_env(scenario: str = "ok", **values: object):
    """Set FAKE_AGY_SCENARIO, and FAKE_AGY_<NAME> for each of `values`, inside the block.

    A supervisor takes its environment when dispatch starts it, so setting them around a
    dispatch is enough for that run.
    """
    names = {"FAKE_AGY_SCENARIO": scenario}
    names |= {f"FAKE_AGY_{name.upper()}": str(value) for name, value in values.items()}
    saved = {name: os.environ.get(name) for name in names}
    os.environ.update(names)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def start_run(capsys, repo: Path, *args: object, scenario: str = "ok", **values: object) -> str:
    """`chargehand dispatch <args>` with the fake set to `scenario`. Returns the run id."""
    with fake_env(scenario, **values):
        code, out, err = run_cli(capsys, "--repo", repo, "dispatch", *args)
    assert code == 0, err
    return out.strip()


WAIT = 60.0  # seconds a test waits for a run to get somewhere


def wait_for(repo: Path, run_id: str, *states: str, timeout: float = WAIT, **fields) -> state.Run:
    """Poll run.json until the run is in one of `states` and has the given field values.

    A field given as ... only has to be set. On timeout it fails with supervisor.log.
    """
    run_dir = Repo.discover(repo).run_dir(run_id)
    deadline = time.monotonic() + timeout
    while True:
        run = state.read_run(run_dir)
        values = {name: getattr(run, name) for name in fields}
        wanted = all(
            value is not None if fields[name] is ... else value == fields[name]
            for name, value in values.items()
        )
        if run.state in states and wanted:
            return run
        # A final state never changes, so waiting longer can't help.
        if time.monotonic() >= deadline or run.state in state.FINAL_STATES:
            log = run_dir / "supervisor.log"
            raise AssertionError(
                f"{run_id} is {run.state} {values}, not {states} {fields}; "
                f"supervisor.log:\n{log.read_text() if log.exists() else '(none)'}"
            )
        time.sleep(0.05)


def wait_until(condition: Callable[[], bool], timeout: float = WAIT) -> None:
    """Poll until `condition()` holds, and fail the test when it doesn't in time."""
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def tree_hash(root: Path) -> str:
    """A digest of every path under `root` and each file's content."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        digest.update(str(path.relative_to(root)).encode())
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def wait_gone(pid: int, timeout: float = 10.0) -> bool:
    """True once `pid` has exited, even if it isn't reaped yet."""
    deadline = time.monotonic() + timeout
    while proc.alive(pid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def cancel_active(repo: Path) -> None:
    """Ask each active run's supervisor to stop, and wait until every one has."""
    runs, _ = state.load_runs(Repo.discover(repo))
    active = [run for run in runs if run.state in state.ACTIVE_STATES]
    for run in active:
        (Repo.discover(repo).run_dir(run.run_id) / "cancel.request").write_text("test\n")
    for run in active:
        wait_for(repo, run.run_id, *state.FINAL_STATES, "review")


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


def copy_toyrepo(dest: Path, object_format: str = "sha1", **sections: dict[str, object]) -> Path:
    """A repository at `dest` holding SPEC §12.1's toy repo, committed on main.

    Its chargehand.toml also points the workers at the fake and lets the FAKE_AGY_*
    variables through to it (§12.1), with any `sections` merged on top.
    """
    shutil.copytree(TOYREPO, dest)
    set_config(dest, **merged(fake_worker(), sections))
    git(dest, "init", "-q", "-b", "main", f"--object-format={object_format}")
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
