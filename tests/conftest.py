"""Fixtures shared by every test."""

import contextlib
import json
import os
import signal
import sys
import tempfile
import time
from pathlib import Path

import pytest
from support import snapshot

from chargehand import paths, proc, supervise

# The toy repo's own tests belong to the toy repo, not to this suite.
collect_ignore_glob = ["fixtures/*"]

# Variables that point git at another repository or inject config (`git rev-parse
# --local-env-vars`). A test must not inherit them from the shell that runs pytest.
GIT_LOCAL_VARS = (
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
)


@pytest.fixture(scope="session", autouse=True)
def real_state_root_untouched():
    """Fail the run if any test wrote to the developer's real state root (SPEC §9.1).

    It is set up before any test's isolated_env, so it sees the real location.
    """
    root = paths.state_home() / "chargehand"
    before = sorted(p.name for p in root.iterdir()) if root.is_dir() else []
    yield
    after = sorted(p.name for p in root.iterdir()) if root.is_dir() else []
    assert after == before, f"a test wrote to the real state root {root}"


@pytest.fixture(autouse=True)
def isolated_env(tmp_path_factory, monkeypatch):
    """Give every test its own state root, home directory and git global config (SPEC §9.1).

    No test then writes to the real state root or `~/.gemini`, reads the developer's git
    config, or finds the developer's session bus. The global config holds a commit
    identity, so test repos can commit. An `agy` that only fails comes first on PATH, so a
    test that forgets to point `[worker] binary` at the fake never reaches the real one.
    """
    base = tmp_path_factory.mktemp("env")
    home = base / "home"
    home.mkdir()
    gitconfig = base / "gitconfig"
    gitconfig.write_text("[user]\n\tname = Test User\n\temail = test@example.com\n")
    bin_dir = base / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "agy"
    stub.write_text("#!/bin/sh\necho 'tests must not run the real agy' >&2\nexit 97\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(base / "state"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    # Plain output: Python 3.14's argparse colors usage text when FORCE_COLOR is set.
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("PYTHON_COLORS", "0")
    # No session bus: the sandbox never proxies the developer's real one in a test.
    runtime = base / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    # Temporary directories under the test's own: no_orphans then sees the helpers, probes
    # and doctor commands that work in one, in this process and in supervisors alike.
    tmp = base / "tmp"
    tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in GIT_LOCAL_VARS:
        monkeypatch.delenv(name, raising=False)
    return base


ORPHAN_WAIT = 10.0  # seconds a finished test's processes get to exit


@pytest.fixture(autouse=True)
def no_orphans(isolated_env, tmp_path_factory):
    """Fail a test that leaves a process behind, after killing what it left (SPEC §9.1).

    A process is the test's when it started during the test and either sits in a session
    or process group recorded in one of the test's run.json files (supervisors and workers
    each lead their own), or works in a directory under pytest's temporary directory.
    Zombies don't count: they have exited and only wait for their parent to reap them.
    """
    root = Path(os.path.realpath(tmp_path_factory.getbasetemp()))
    before = _pids()
    yield
    deadline = time.monotonic() + ORPHAN_WAIT
    while (left := _left_behind(before, root, isolated_env)) and time.monotonic() < deadline:
        time.sleep(0.05)
    for found in left:
        with contextlib.suppress(OSError):
            os.kill(found.pid, signal.SIGKILL)
    assert not left, "processes left behind: " + "; ".join(
        f"{found.pid} {' '.join(proc.command_line(found.pid) or [])!r}" for found in left
    )


def _pids() -> set[int]:
    return {int(entry.name) for entry in Path("/proc").iterdir() if entry.name.isdigit()}


def _recorded_ids(base: Path) -> set[int]:
    """The supervisor and worker group ids that the test's run records name."""
    ids = set()
    for run_json in (base / "state").glob("chargehand/*/runs/*/run.json"):
        try:
            record = json.loads(run_json.read_text())
        except (OSError, ValueError):
            continue
        ids.update(record.get(key) for key in ("supervisor_pid", "worker_pgid"))
    return {i for i in ids if isinstance(i, int)}


def _left_behind(before: set[int], root: Path, base: Path) -> list[proc.ProcessInfo]:
    ids = _recorded_ids(base)
    left = []
    for pid in _pids() - before:
        found = proc.info(pid)
        if found is None or found.state in ("Z", "X"):
            continue
        try:
            cwd = Path(f"/proc/{pid}/cwd").readlink()
        except OSError:
            cwd = None
        if found.sid in ids or found.pgid in ids or (cwd and cwd.is_relative_to(root)):
            left.append(found)
    return left


@pytest.fixture
def parked(monkeypatch):
    """Make dispatch start a stand-in supervisor that only sleeps, so runs stay preparing.

    Its command line names the run the way a real supervisor's does, so it counts as
    alive (AC3.7), and tests move the run on with state.transition. Each stand-in is
    killed when the test ends. Yields their PIDs.
    """
    pids = []

    def spawn(repo, run_id):
        run_dir = repo.run_dir(run_id)
        argv = [sys.executable, "-c", "import time; time.sleep(300)", "_supervise", run_id]
        pids.append(proc.spawn_detached(argv, cwd=run_dir, log_path=run_dir / "supervisor.log"))
        return pids[-1]

    monkeypatch.setattr(supervise, "spawn", spawn)
    yield pids
    for pid in pids:
        proc.kill_detached(pid)


@pytest.fixture
def checkout_snapshot():
    """Snapshot a checkout's AC2.3 invariants; each must hold again when the test ends.

    `take(repo)` returns the snapshot, so a test can also compare it at any point.
    """
    taken = []

    def take(repo):
        before = snapshot(repo)
        taken.append((repo, before))
        return before

    yield take
    for repo, before in taken:
        assert snapshot(repo) == before, f"the checkout at {repo} changed"
