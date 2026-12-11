"""proc: process groups, line streaming, the watchdog and the /proc readers (SPEC §6.3)."""

import os
import signal
import subprocess
import sys
import time

import pytest

from chargehand import proc
from chargehand.errors import ProcError, StoppedError


def run(tmp_path, argv, **options):
    """Run `argv` in tmp_path. Returns how it finished and the lines of stdout and stderr."""
    out, err = [], []
    options.setdefault("hard_timeout", 30)
    finished = proc.run_streaming(
        argv,
        cwd=tmp_path,
        env={"PATH": os.environ["PATH"]},
        on_stdout=out.append,
        on_stderr=err.append,
        **options,
    )
    return finished, out, err


def sh(script):
    return ["sh", "-c", script]


def wait_gone(pid, timeout=5.0):
    """True once `pid` has exited, even if nobody has reaped it yet."""
    deadline = time.monotonic() + timeout
    while proc.alive(pid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def test_lines_of_both_streams_and_the_exit_code(tmp_path):
    finished, out, err = run(tmp_path, sh("printf 'one\\ntwo\\nlast'; echo oops >&2; exit 3"))
    assert (finished.returncode, finished.killed) == (3, None)
    assert out == ["one", "two", "last"]
    assert err == ["oops"]


def test_invalid_utf8_is_replaced(tmp_path):
    _, out, _ = run(tmp_path, sh("printf 'caf\\351\\n'"))
    assert out == ["caf�"]


def test_runs_in_its_own_session(tmp_path):
    code = "import os; print(os.getpid(), os.getpgid(0), os.getsid(0))"
    started = []
    finished, out, _ = run(tmp_path, [sys.executable, "-c", code], on_start=started.append)
    pid, pgid, sid = map(int, out[0].split())
    assert pid == pgid == sid == finished.pgid == started[0]
    assert sid != os.getsid(0)


def test_ac3_3_stall_kills_the_whole_group(tmp_path):
    # The shell starts a grandchild that holds the pipes, then goes quiet.
    finished, out, _ = run(tmp_path, sh("sleep 300 & echo $!; sleep 300"), stall_timeout=0.5)
    assert finished.killed == "stall"
    assert finished.returncode == -signal.SIGTERM
    assert wait_gone(int(out[0]))
    assert proc.group_members(finished.pgid) == []
    assert finished.seconds < 5


def test_ac3_3_hard_timeout(tmp_path):
    script = "while true; do echo tick; sleep 0.1; done"
    finished, out, _ = run(tmp_path, sh(script), hard_timeout=0.6, stall_timeout=5)
    assert finished.killed == "timeout"
    assert len(out) >= 2
    assert finished.seconds < 5


def test_each_line_resets_the_stall_timer(tmp_path):
    script = "for i in 1 2 3 4 5 6; do echo $i; sleep 0.2; done"
    finished, out, _ = run(tmp_path, sh(script), stall_timeout=0.8)
    assert (finished.returncode, finished.killed) == (0, None)
    assert out == ["1", "2", "3", "4", "5", "6"]


def test_ac3_3_sigkill_when_sigterm_is_ignored(tmp_path):
    # An ignored signal stays ignored across exec, so the sleep ignores SIGTERM too.
    script = "trap '' TERM; echo ready; sleep 300 & echo $!; sleep 300"
    finished, out, _ = run(tmp_path, sh(script), stall_timeout=0.3, kill_grace=0.5)
    assert (finished.killed, finished.returncode) == ("stall", -signal.SIGKILL)
    assert wait_gone(int(out[1]))
    assert 0.8 <= finished.seconds < 5


def test_cancel_stops_the_group(tmp_path):
    asked = []

    def canceled():
        asked.append(time.monotonic())
        return True

    finished, _, _ = run(tmp_path, sh("echo start; sleep 300"), canceled=canceled)
    assert finished.killed == "cancel"
    assert len(asked) == 1
    assert proc.CANCEL_POLL <= finished.seconds < proc.CANCEL_POLL + 4
    assert proc.group_members(finished.pgid) == []


def test_what_the_leader_leaves_behind_is_killed(tmp_path):
    # The leader exits at once; its background child holds the pipes open.
    finished, out, _ = run(tmp_path, sh("sleep 300 & echo $!"))
    assert (finished.returncode, finished.killed) == (0, None)
    assert wait_gone(int(out[0]))
    assert finished.seconds < 5


def test_an_error_in_a_callback_kills_the_group(tmp_path):
    seen = []

    def on_stdout(line):
        seen.append(int(line))
        raise RuntimeError("disk full")

    with pytest.raises(RuntimeError, match="disk full"):
        proc.run_streaming(
            sh("sleep 300 & echo $!; sleep 300"),
            cwd=tmp_path,
            env={"PATH": os.environ["PATH"]},
            on_stdout=on_stdout,
            on_stderr=print,
            hard_timeout=30,
        )
    assert wait_gone(seen[0])


def test_an_error_in_on_start_kills_the_process(tmp_path):
    started = []

    def on_start(pgid):
        started.append(pgid)
        raise RuntimeError("can't record the group")

    with pytest.raises(RuntimeError, match="can't record"):
        run(tmp_path, sh("sleep 300"), on_start=on_start)
    assert wait_gone(started[0])


def test_stdin_is_dev_null_by_default(tmp_path):
    code = "import os, sys; print(os.isatty(0)); print(repr(sys.stdin.read()))"
    finished, out, _ = run(tmp_path, [sys.executable, "-c", code])
    assert (finished.returncode, out) == (0, ["False", "''"])


def test_pty_stdin_is_a_terminal(tmp_path):
    finished, out, _ = run(
        tmp_path, [sys.executable, "-c", "import os; print(os.isatty(0))"], stdin="pty"
    )
    assert (finished.returncode, out) == (0, ["True"])


def test_input_text_then_end_of_file(tmp_path):
    finished, out, _ = run(tmp_path, ["cat"], input_text="one\ntwo\n")
    assert (finished.returncode, out) == (0, ["one", "two"])


def test_input_larger_than_a_pipe_buffer(tmp_path):
    code = "import sys; print(len(sys.stdin.read()))"
    finished, out, _ = run(tmp_path, [sys.executable, "-c", code], input_text="x" * 300_000)
    assert (finished.returncode, out) == (0, ["300000"])


def test_a_missing_program_is_an_error(tmp_path):
    with pytest.raises(ProcError, match="can't start /nonexistent/agy: No such file"):
        run(tmp_path, ["/nonexistent/agy"])


def test_spawn_detached_starts_a_session_and_appends_to_the_log(tmp_path):
    log = tmp_path / "out.log"
    log.write_text("earlier\n")
    code = "import os; print(os.getsid(0), os.isatty(0)); print('done')"
    pid = proc.spawn_detached([sys.executable, "-c", code], cwd=tmp_path, log_path=log)
    assert wait_gone(pid)
    assert log.read_text() == f"earlier\n{pid} False\ndone\n"


def test_kill_detached(tmp_path):
    pid = proc.spawn_detached(["sleep", "300"], cwd=tmp_path, log_path=tmp_path / "log")
    proc.kill_detached(pid)
    assert proc.info(pid) is None  # killed and reaped


def started(pid, timeout=5.0):
    """Wait until exec has set up `pid`'s environment. Popen can return a moment before."""
    deadline = time.monotonic() + timeout
    while not proc.has_env(pid, "PATH", os.environ["PATH"]) and time.monotonic() < deadline:
        time.sleep(0.01)


def test_kill_marked_group_checks_the_environment(tmp_path):
    env = {"PATH": os.environ["PATH"], "CHARGEHAND_RUN_ID": "calc-01-a1"}
    child = subprocess.Popen(["sleep", "300"], cwd=tmp_path, env=env, start_new_session=True)
    started(child.pid)
    try:
        assert proc.has_env(child.pid, "CHARGEHAND_RUN_ID", "calc-01-a1")
        assert not proc.kill_marked_group(child.pid, "CHARGEHAND_RUN_ID", "calc-01-a2")
        assert child.poll() is None
        assert proc.kill_marked_group(child.pid, "CHARGEHAND_RUN_ID", "calc-01-a1", grace=2)
        assert child.wait(timeout=5) == -signal.SIGTERM
    finally:
        child.kill()
        child.wait()


def test_process_readers(tmp_path):
    child = subprocess.Popen(["sleep", "300"], cwd=tmp_path, start_new_session=True)
    started(child.pid)
    try:
        found = proc.info(child.pid)
        assert (found.pid, found.ppid, found.pgid, found.sid) == (
            child.pid,
            os.getpid(),
            child.pid,
            child.pid,
        )
        assert proc.alive(child.pid)
        assert proc.command_line(child.pid) == ["sleep", "300"]
        assert proc.group_members(child.pid) == [child.pid]
    finally:
        child.kill()
    # Exited but not reaped: a zombie isn't alive, and its group has no live member.
    deadline = time.monotonic() + 5
    while proc.info(child.pid).state != "Z" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not proc.alive(child.pid)
    assert proc.group_members(child.pid) == []
    child.wait()
    assert proc.info(child.pid) is None
    assert proc.command_line(child.pid) is None


def helper_argv(code):
    """A Python helper that runs `code`, with the readiness descriptor's number in `fd`."""
    prelude = "import os, subprocess, sys, time\nfd = int(sys.argv[1])\n"
    return lambda fd: [sys.executable, "-c", prelude + code, str(fd)]


def test_helper_runs_for_the_block_and_its_whole_group_ends(tmp_path):
    # The helper starts a grandchild, then says it's ready.
    code = (
        "child = subprocess.Popen(['sleep', '300'])\n"
        "open('child.pid', 'w').write(str(child.pid))\n"
        "os.write(fd, b'x')\n"
        "time.sleep(300)\n"
    )
    with proc.helper(helper_argv(code), cwd=tmp_path, env={"PATH": os.environ["PATH"]}) as pid:
        assert proc.alive(pid)
        child = int((tmp_path / "child.pid").read_text())
        assert proc.info(child).pgid == pid
        assert os.getsid(pid) == pid
    assert not proc.alive(pid)
    assert wait_gone(child)


def test_helper_that_never_gets_ready(tmp_path):
    started = []

    def argv(fd):
        started.append(fd)
        return ["sh", "-c", "echo $$ > helper.pid; exec sleep 300"]

    with (
        pytest.raises(ProcError, match=r"wasn.t ready after 0\.5s"),
        proc.helper(argv, cwd=tmp_path, env={"PATH": os.environ["PATH"]}, ready_timeout=0.5),
    ):
        pass
    assert wait_gone(int((tmp_path / "helper.pid").read_text()))


def test_helper_that_exits_before_it_is_ready(tmp_path):
    with (
        pytest.raises(ProcError, match="exited before it was ready"),
        proc.helper(helper_argv("sys.exit(3)"), cwd=tmp_path, env={}),
    ):
        pass


def test_helper_that_cant_start(tmp_path):
    with (
        pytest.raises(ProcError, match="can't start"),
        proc.helper(lambda fd: [str(tmp_path / "missing")], cwd=tmp_path, env={}),
    ):
        pass


def test_helper_output_goes_to_its_log(tmp_path):
    log = tmp_path / "helper.log"
    code = "print('started', file=sys.stderr, flush=True)\nos.write(fd, b'x')\ntime.sleep(300)\n"
    with proc.helper(helper_argv(code), cwd=tmp_path, env={}, log_path=log):
        pass
    assert log.read_text() == "started\n"


def test_stop_on_signals_notes_the_signal_then_puts_the_handlers_back():
    before = signal.getsignal(signal.SIGTERM)
    with proc.stop_on_signals() as stop:
        assert not stop()
        os.kill(os.getpid(), signal.SIGTERM)
        deadline = time.monotonic() + 5
        while not stop() and time.monotonic() < deadline:
            time.sleep(0.01)
        with pytest.raises(StoppedError) as caught:
            stop.check()
    assert (str(caught.value), caught.value.exit_code) == ("stopped by SIGTERM", 143)
    assert signal.getsignal(signal.SIGTERM) == before


def test_stop_on_signals_leaves_an_inherited_ignored_signal_ignored():
    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with proc.stop_on_signals() as stop:
            os.kill(os.getpid(), signal.SIGHUP)
            time.sleep(0.2)
            assert not stop()
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    finally:
        signal.signal(signal.SIGHUP, before)
