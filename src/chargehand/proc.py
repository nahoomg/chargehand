"""Every child process Chargehand starts, except git: own process group, timeouts, cleanup.

A worker, setup or verify command runs in a new session, so its process group holds only
it and what it starts. However it ends (exit, stall, hard timeout, cancel, or an error in
Chargehand), nothing of the group outlives it: SIGTERM, then SIGKILL after KILL_GRACE
seconds (AC3.3). The `/proc` readers tell a live supervisor from a dead or reused PID
(AC3.7). Linux only, like the rest of v0.1.
"""

import codecs
import contextlib
import math
import os
import pty
import select
import selectors
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from chargehand.errors import ProcError, StoppedError

KILL_GRACE = 5.0  # seconds from SIGTERM to SIGKILL (AC3.3)
CANCEL_POLL = 1.0  # seconds between cancel checks (SPEC §6.3)
DRAIN_TIMEOUT = 2.0  # seconds to read what a process outside the group still writes
STOP_TIMEOUT = 10.0  # seconds a SIGKILLed group gets to go away
READY_TIMEOUT = 10.0  # seconds a helper gets to say it's ready
MAX_LINE = 1 << 23  # characters; a longer line is passed on in pieces
_TICK = 0.1  # seconds; the leader's exit wakes nothing while another process holds the pipes
_CHUNK = 1 << 16


def absolute_path(path: str | None = None) -> str:
    """PATH (the given one, or this process's) without its empty and relative entries.

    Those resolve against the working directory, and a program Chargehand starts on the
    host, such as git or bwrap, may start in a run clone that the worker wrote (SPEC §6.5).
    """
    given = os.environ.get("PATH", os.defpath) if path is None else path
    return os.pathsep.join(entry for entry in given.split(os.pathsep) if Path(entry).is_absolute())


def which(name: str) -> str | None:
    """`name`'s path in PATH's absolute directories, or None."""
    return shutil.which(name, path=absolute_path())


@dataclass(frozen=True)
class Finished:
    """How a process ended."""

    returncode: int  # negative: the signal that ended it
    killed: str | None  # "stall", "timeout" or "cancel" when the watchdog stopped it
    pgid: int
    seconds: float


def run_streaming(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    on_stdout: Callable[[str], None],
    on_stderr: Callable[[str], None],
    hard_timeout: float,
    stall_timeout: float | None = None,
    stdin: str = "devnull",
    input_text: str | None = None,
    on_start: Callable[[int], None] | None = None,
    canceled: Callable[[], bool] | None = None,
    kill_grace: float = KILL_GRACE,
) -> Finished:
    """Run `argv` in its own session and pass on each line it prints (SPEC §6.3).

    `stdin` is "devnull" or "pty" (a pseudo-terminal on stdin only). With `input_text`,
    stdin is instead a pipe that gets the text and is then closed. Lines arrive without
    their newline, decoded as UTF-8 with replacement characters, and any line on either
    stream resets the stall timer. `on_start` gets the process group id as soon as the
    process exists, and `canceled` is asked every CANCEL_POLL seconds. When the leader
    exits, whatever is left of its group is killed too. If anything here raises, the
    whole group is killed before the error propagates.
    """
    master = slave = None
    if input_text is not None:
        stdin_arg = subprocess.PIPE
    elif stdin == "pty":
        master, slave = pty.openpty()
        stdin_arg = slave
    elif stdin == "devnull":
        stdin_arg = subprocess.DEVNULL
    else:
        raise ValueError(f"unknown stdin mode {stdin!r}")
    try:
        child = subprocess.Popen(
            list(argv),
            cwd=cwd,
            env=dict(env),
            stdin=stdin_arg,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as e:
        if master is not None:
            os.close(master)
        raise ProcError(f"can't start {argv[0]}: {e.strerror or e}") from None
    finally:
        if slave is not None:
            os.close(slave)
    watch = _Watch(child, on_stdout, on_stderr, input_text)
    try:
        if on_start is not None:
            on_start(watch.pgid)
        killed = watch.until_done(hard_timeout, stall_timeout, canceled)
        watch.stop(kill_grace)
        return Finished(child.returncode, killed, watch.pgid, time.monotonic() - watch.started)
    finally:
        watch.close()
        if master is not None:
            os.close(master)


class _Lines:
    """Splits one output stream into lines. A partial line waits for the rest of it."""

    def __init__(self, emit: Callable[[str], None]) -> None:
        self.emit = emit
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.partial = ""

    def feed(self, data: bytes) -> bool:
        """Pass on each complete line in `data`. True when there was one."""
        *lines, self.partial = (self.partial + self.decoder.decode(data)).split("\n")
        if len(self.partial) > MAX_LINE:
            lines.append(self.partial)
            self.partial = ""
        for line in lines:
            self.emit(line)
        return bool(lines)

    def finish(self) -> bool:
        """Pass on the last line, which had no newline. True when there was one."""
        rest = self.partial + self.decoder.decode(b"", final=True)
        self.partial = ""
        if rest:
            self.emit(rest)
        return bool(rest)


class _Watch:
    """One running child: its pipes, its watchdog and the end of its process group."""

    def __init__(
        self,
        child: subprocess.Popen[bytes],
        on_stdout: Callable[[str], None],
        on_stderr: Callable[[str], None],
        input_text: str | None,
    ) -> None:
        self.child = child
        self.pgid = child.pid  # start_new_session: the child leads its own session and group
        self.started = self.last_line = time.monotonic()
        self.stopped = False
        self.selector = selectors.DefaultSelector()
        self.readers: dict[int, _Lines] = {}
        # Popen was given PIPE for stdout and stderr, and for stdin when there's input.
        for pipe, emit in ((child.stdout, on_stdout), (child.stderr, on_stderr)):
            self.readers[pipe.fileno()] = _Lines(emit)
            self.selector.register(pipe.fileno(), selectors.EVENT_READ)
        self.pending = b""
        if input_text is not None:
            self.pending = input_text.encode()
            os.set_blocking(child.stdin.fileno(), False)
            self.selector.register(child.stdin.fileno(), selectors.EVENT_WRITE)

    def until_done(
        self,
        hard_timeout: float,
        stall_timeout: float | None,
        canceled: Callable[[], bool] | None,
    ) -> str | None:
        """Pump output until the leader exits, or return why the watchdog must stop it."""
        next_cancel = self.started + CANCEL_POLL if canceled is not None else math.inf
        hard_deadline = self.started + hard_timeout
        while not self._leader_exited():
            now = time.monotonic()
            stall_deadline = math.inf if stall_timeout is None else self.last_line + stall_timeout
            if now >= hard_deadline:
                return "timeout"
            if now >= stall_deadline:
                return "stall"
            if canceled is not None and now >= next_cancel:
                next_cancel = now + CANCEL_POLL
                if canceled():
                    return "cancel"
            wake = min(hard_deadline, stall_deadline, next_cancel)
            self._pump(min(_TICK, max(0.0, wake - now)))
        return None

    def stop(self, kill_grace: float) -> None:
        """Kill what's left of the group, reap the leader, then read the rest of the output.

        The leader stays a zombie until it's reaped here, which keeps its group id from
        being reused while the group is signalled.
        """
        _signal_group(self.pgid, signal.SIGTERM)
        deadline = time.monotonic() + kill_grace
        while not self._group_gone():
            if time.monotonic() >= deadline:
                _signal_group(self.pgid, signal.SIGKILL)
                break
            self._pump(0.05)
        deadline = time.monotonic() + STOP_TIMEOUT
        while not self._group_gone():
            if time.monotonic() >= deadline:
                raise ProcError(f"process group {self.pgid} is still there after SIGKILL")
            self._pump(0.05)
        self.stopped = True
        deadline = time.monotonic() + DRAIN_TIMEOUT
        while self.readers and time.monotonic() < deadline:
            self._pump(0.05)
        for reader in self.readers.values():  # a process outside the group holds the pipe
            reader.finish()

    def close(self) -> None:
        """Release the pipes. After an error, first kill the whole group and reap the leader."""
        if not self.stopped:
            _signal_group(self.pgid, signal.SIGKILL)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.child.wait(timeout=STOP_TIMEOUT)
        self.selector.close()
        for pipe in (self.child.stdin, self.child.stdout, self.child.stderr):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()

    def _leader_exited(self) -> bool:
        options = os.WEXITED | os.WNOHANG | os.WNOWAIT  # look, but leave it to reap later
        return os.waitid(os.P_PID, self.child.pid, options) is not None

    def _group_gone(self) -> bool:
        """True once the leader is reaped and nothing alive is left in its group.

        A zombie whose new parent hasn't reaped it yet counts as gone.
        """
        return self.child.poll() is not None and not group_members(self.pgid)

    def _pump(self, timeout: float) -> None:
        """Wait up to `timeout` seconds for output or room for input, and handle it."""
        if not self.selector.get_map():
            time.sleep(timeout)
            return
        for key, _ in self.selector.select(timeout):
            fd = key.fd
            if fd in self.readers:
                data = os.read(fd, _CHUNK)
                reader = self.readers[fd]
                if data:
                    got_line = reader.feed(data)
                else:
                    got_line = reader.finish()
                    del self.readers[fd]
                    self.selector.unregister(fd)
                if got_line:
                    self.last_line = time.monotonic()
            else:
                self._write_input(fd)

    def _write_input(self, fd: int) -> None:
        try:
            written = os.write(fd, self.pending[:_CHUNK]) if self.pending else 0
        except BlockingIOError:
            return
        except OSError:  # the child closed its end, often because it exited
            written, self.pending = 0, b""
        self.pending = self.pending[written:]
        if not self.pending:
            self.selector.unregister(fd)
            with contextlib.suppress(OSError):
                self.child.stdin.close()


def _signal_group(pgid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


# Detached children of this process, kept so they're reaped once they end rather than
# dropped while they run.
_detached: list[subprocess.Popen[bytes]] = []


STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)


class Stop:
    """The first stop signal that came inside `stop_on_signals`, if any. Calling it says
    whether one came, so it can be run_streaming's `canceled`.
    """

    def __init__(self) -> None:
        self.signum: int | None = None

    def __call__(self) -> bool:
        return self.signum is not None

    def check(self) -> None:
        """Raise StoppedError if a stop signal came."""
        if self.signum is not None:
            raise StoppedError(signal.Signals(self.signum).name, self.signum)


@contextlib.contextmanager
def stop_on_signals() -> Iterator[Stop]:
    """Inside the block, SIGTERM, SIGHUP and SIGINT only note themselves in the Stop it
    yields, and the code stops where nothing is half done: no exception lands in a cleanup
    or between a git command and its effect. A signal the process inherited as ignored,
    like nohup's SIGHUP, stays ignored. Only the main thread may use it.
    """
    stop = Stop()

    def note(signum: int, _frame: object) -> None:
        if stop.signum is None:
            stop.signum = signum

    saved = {}
    for signum in STOP_SIGNALS:
        if signal.getsignal(signum) != signal.SIG_IGN:
            saved[signum] = signal.signal(signum, note)
    try:
        yield stop
    finally:
        for signum, handler in saved.items():
            signal.signal(signum, handler)


def spawn_detached(argv: Sequence[str], *, cwd: Path, log_path: Path) -> int:
    """Start `argv` in a new session, to outlive this process, and return its PID.

    stdin is /dev/null and its output goes to the end of `log_path`. No pipe ties it to
    this process, so a tool that waits for this process's output doesn't wait for it.
    """
    _detached[:] = [child for child in _detached if child.poll() is None]
    with log_path.open("ab") as log:
        try:
            child = subprocess.Popen(
                list(argv),
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as e:
            raise ProcError(f"can't start {argv[0]}: {e.strerror or e}") from None
    _detached.append(child)
    return child.pid


def kill_detached(pid: int) -> None:
    """SIGKILL a process that spawn_detached started, with its group, and reap it."""
    for child in _detached:
        if child.pid == pid and child.poll() is None:
            _signal_group(pid, signal.SIGKILL)
            with contextlib.suppress(subprocess.TimeoutExpired):
                child.wait(timeout=STOP_TIMEOUT)


@contextlib.contextmanager
def helper(
    make_argv: Callable[[int], Sequence[str]],
    *,
    cwd: Path,
    env: Mapping[str, str],
    log_path: Path | None = None,
    ready_timeout: float = READY_TIMEOUT,
    kill_grace: float = KILL_GRACE,
) -> Iterator[int]:
    """Run a helper process, such as the D-Bus proxy, for the length of the block.

    `make_argv` gets the number of a file descriptor, the write end of a pipe, that the
    helper inherits. The helper writes one byte there once it's ready, and should exit when
    the pipe's other end closes. The block starts only then. The helper runs in a new
    session, with stdin from /dev/null and its output going to the end of `log_path` (or
    nowhere). However the block ends, the pipe is closed and the helper's whole group gets
    SIGTERM, then SIGKILL after `kill_grace` seconds, and is reaped. Yields its PID.
    """
    ready, write_end = os.pipe()
    try:
        with (log_path or Path(os.devnull)).open("ab") as log:
            child = subprocess.Popen(
                list(make_argv(write_end)),
                cwd=cwd,
                env=dict(env),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                pass_fds=(write_end,),
                start_new_session=True,
            )
    except OSError as e:
        os.close(ready)
        raise ProcError(f"can't start {e.filename or 'the helper'}: {e.strerror or e}") from None
    finally:
        os.close(write_end)
    try:
        readable, _, _ = select.select([ready], [], [], ready_timeout)
        if not readable:
            raise ProcError(f"{child.args[0]} wasn't ready after {ready_timeout:g}s")
        if not os.read(ready, 1):
            raise ProcError(f"{child.args[0]} exited before it was ready")
        yield child.pid
    finally:
        os.close(ready)
        _end_group(child, kill_grace)


def _end_group(child: subprocess.Popen[bytes], kill_grace: float) -> None:
    """SIGTERM `child`'s group, SIGKILL it after `kill_grace` seconds, then reap `child`.

    `child` leads the group and is reaped last, so its group id can't be reused while the
    group is signalled.
    """
    _signal_group(child.pid, signal.SIGTERM)
    deadline = time.monotonic() + kill_grace
    killed = False
    while group_members(child.pid):
        if not killed and time.monotonic() >= deadline:
            _signal_group(child.pid, signal.SIGKILL)
            killed, deadline = True, time.monotonic() + STOP_TIMEOUT
        elif killed and time.monotonic() >= deadline:
            raise ProcError(f"process group {child.pid} is still there after SIGKILL")
        time.sleep(0.02)
    child.wait()


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    state: str  # the state letter of /proc/<pid>/stat: R, S, D, T, Z, ...
    ppid: int
    pgid: int
    sid: int


def info(pid: int) -> ProcessInfo | None:
    """What /proc says about `pid`, or None when there's no such process."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # The command name sits in parentheses and may contain anything: split after the last ")".
    fields = stat[stat.rindex(")") + 2 :].split()
    return ProcessInfo(pid, fields[0], int(fields[1]), int(fields[2]), int(fields[3]))


def alive(pid: int) -> bool:
    """True while `pid` exists and isn't a zombie."""
    found = info(pid)
    return found is not None and found.state not in ("Z", "X")


def command_line(pid: int) -> list[str] | None:
    """The arguments `pid` was started with. None when it's gone; empty for a zombie."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None
    return [os.fsdecode(arg) for arg in raw.split(b"\0")[:-1]]


def has_env(pid: int, name: str, value: str) -> bool:
    """True when `pid` was started with `name=value` in its environment."""
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return False
    return os.fsencode(f"{name}={value}") in raw.split(b"\0")


def group_members(pgid: int) -> list[int]:
    """The live processes in process group `pgid`."""
    members = []
    for entry in Path("/proc").iterdir():
        found = info(int(entry.name)) if entry.name.isdigit() else None
        if found is not None and found.pgid == pgid and found.state not in ("Z", "X"):
            members.append(found.pid)
    return members


def kill_marked_group(pgid: int, name: str, value: str, grace: float = KILL_GRACE) -> bool:
    """Kill group `pgid` when one of its live processes has `name=value` in its environment.

    The check keeps a reused group id from being signalled. SIGTERM, then SIGKILL after
    `grace` seconds. Returns True when the group was signalled.
    """
    if not any(has_env(pid, name, value) for pid in group_members(pgid)):
        return False
    _signal_group(pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while group_members(pgid):
        if time.monotonic() >= deadline:
            _signal_group(pgid, signal.SIGKILL)
            break
        time.sleep(0.05)
    return True
