"""The Phase 0 spike harness stops its probe on every exit path.

PLAN Phase 4 reruns spike probes against the real agy, so an aborted probe must
not keep running, or spending quota, after the harness exits.
"""

import contextlib
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parent.parent / "spike" / "run.py"


def sleeps_with(marker: str) -> list[int]:
    """The pids of `sleep <marker>` processes (not the harness, whose arguments name it too)."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            arguments = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if Path(arguments[0].decode(errors="replace")).name == "sleep" and arguments[1:2] == [
            marker.encode()
        ]:
            found.append(int(entry.name))
    return found


@pytest.fixture
def new_sleeper():
    """Makes `sleep` durations no other process uses, and leaves no such sleep behind."""
    made: list[str] = []

    def make() -> str:
        made.append(str(900_000_000 + secrets.randbelow(99_999_999)))
        return made[-1]

    yield make
    for marker in made:
        for pid in sleeps_with(marker):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


def start_harness(tmp_path: Path, *args: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(HARNESS), "probe", "--out", str(tmp_path / "out"), *args],
        env={**os.environ, "TMPDIR": str(tmp_path)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )


def wait_until(condition, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for the probe to start")
        time.sleep(0.05)


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM], ids=["SIGINT", "SIGTERM"])
def test_interrupting_the_harness_stops_the_probe(tmp_path, new_sleeper, signum):
    # Two group members: one works in the probe's directory, the other in /, where only
    # killing the whole process group reaches it.
    inside, outside = new_sleeper(), new_sleeper()
    script = f"(cd / && exec sleep {outside}) & exec sleep {inside}"
    harness = start_harness(tmp_path, "--timeout", "600", "--", "sh", "-c", script)
    try:
        wait_until(lambda: sleeps_with(inside) and sleeps_with(outside))
        harness.send_signal(signum)
        _, stderr = harness.communicate(timeout=30)
    finally:
        if harness.poll() is None:
            harness.kill()
            harness.wait()
    assert harness.returncode == 128 + signum
    assert "the probe was stopped" in stderr
    assert sleeps_with(inside) == []
    assert sleeps_with(outside) == []
    assert list(tmp_path.glob("chargehand-spike-*")) == []


def test_a_large_stdin_feed_keeps_the_watchdog(tmp_path, new_sleeper):
    sleeper = new_sleeper()
    feed = tmp_path / "feed"
    feed.write_bytes(b"x" * (1 << 20))  # far more than a pipe holds; sleep never reads it
    started = time.monotonic()
    harness = start_harness(
        tmp_path, f"--stdin=file:{feed}", "--timeout", "2", "--", "sleep", sleeper
    )
    try:
        harness.communicate(timeout=30)
    finally:
        if harness.poll() is None:
            harness.kill()
            harness.wait()
    elapsed = time.monotonic() - started
    summary = json.loads((tmp_path / "out" / "probe" / "summary.json").read_text())
    assert harness.returncode == 0
    assert summary["timed_out"] is True
    assert summary["duration_s"] < 5
    assert elapsed < 15
    assert sleeps_with(sleeper) == []
