"""Isolation for workers and repository code (SPEC §6.5): scoped, bwrap and auto.

`scoped` runs commands as they are. `bwrap` runs each one in a bubblewrap sandbox: the
filesystem read-only, an empty home with only the configured paths bound back, an empty
/run apart from the DNS settings, and only the run's clone writable. Where the kernel
has Landlock scopes, the `confine` launcher also cuts off abstract unix sockets, which no
mount can hide. The worker also gets agy's directories and state, schema.json, and a
session bus that reaches only the Secret Service, which agy signs in through. `auto`
picks bwrap when its probe passes.

This module builds commands and chooses the mode. Its probe and the D-Bus proxy run
through proc; it starts no process itself.
"""

import collections
import contextlib
import fcntl
import os
import secrets
import shlex
import stat
import sys
import tempfile
import urllib.parse
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from chargehand import confine, proc
from chargehand.config import Sandbox
from chargehand.errors import ChargehandError

PROBE_TIMEOUT = 30  # seconds for each probe command
SECRET_SERVICE = "org.freedesktop.secrets"  # noqa: S105 (the one bus name the worker may use)
RUN = Path("/run")
RESOLV_CONF = Path("/etc/resolv.conf")
DEFAULT_PATH = "/usr/local/bin:/usr/bin:/bin"
# Under /tmp, not the state root: a socket's path must fit in 108 bytes.
PROXY_DIR = "/tmp"  # noqa: S108 (mkdtemp makes a private directory there)


@dataclass(frozen=True)
class Choice:
    """The mode commands run in, never "auto", and why it was chosen."""

    mode: str  # scoped or bwrap
    detail: str


@dataclass(frozen=True)
class Guard:
    """What the worker's sandbox keeps from it in the directories it binds writable (SPEC
    §6.5): config its CLI would load on the host, and other agents' state directories."""

    read_only: tuple[Path, ...] = ()  # config that exists: bound read-only
    hidden: tuple[Path, ...] = ()  # other agents' state directories: an empty tmpfs on each
    watched: tuple[Path, ...] = ()  # absent at the start: moved aside if the worker makes one
    pinned: tuple[tuple[Path, str], ...] = ()  # symlinks on the way, and what each names
    writable: tuple[Path, ...] = ()  # the directories it was worked out for


@dataclass(frozen=True)
class Worker:
    """What only the worker's sandbox gets (SPEC §6.5): its agent's state directories, the
    directories holding its binary, the schema, a command agent's brief and result
    directory, and the filtered session bus.
    """

    binary_dirs: tuple[Path, ...] = ()
    schema: Path | None = None
    bus: Path | None = None  # the proxy's socket, bound where agy looks for the bus
    state_dirs: tuple[Path, ...] | None = None  # None: agy's, from the config
    brief: Path | None = None  # a command agent's {prompt_file}
    out: Path | None = None  # where a command agent writes {result_file}
    guard: Guard = Guard()  # what it mustn't reach in state_dirs (see guard)


def wrap(
    mode: str, cfg: Sandbox, argv: Sequence[str], workdir: Path, worker: Worker | None = None
) -> list[str]:
    """`argv` as it runs in `mode`, with `workdir` writable and its working directory.

    In scoped mode that's `argv` itself. In bwrap mode the confine launcher comes first
    when the kernel has Landlock scopes.
    """
    if mode == "scoped":
        return list(argv)
    launcher = [sys.executable, "-I", "-m", "chargehand.confine"] if confine.available() else []
    return [*launcher, *bwrap_args(cfg, workdir, worker), "--", *argv]


def bwrap_args(cfg: Sandbox, workdir: Path, worker: Worker | None = None) -> list[str]:
    """The bubblewrap prefix of SPEC §6.5, in its order: later mounts cover earlier ones.

    bwrap goes by its absolute path: it starts on the host, in the working directory, which
    may be a run clone with a `bwrap` of the worker's in it (proc.which).
    """
    bwrap = proc.which("bwrap")
    if bwrap is None:
        raise ChargehandError("bubblewrap (bwrap) isn't installed")
    args = [bwrap, "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--new-session"]
    args += ["--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    args += ["--tmpfs", "/tmp"]  # noqa: S108 (a fresh, empty /tmp inside the sandbox)
    if RUN.is_dir():  # sockets: the Docker daemon's, the system bus, the user's agents
        args += ["--tmpfs", str(RUN)]
        for path in _run_files():
            args += ["--ro-bind", str(path), str(path)]
    args += ["--tmpfs", str(Path.home())]
    for path in _existing([*cfg.ro_paths, *(worker.binary_dirs if worker else ())]):
        args += ["--ro-bind", str(path), str(path)]
    for path in _existing(cfg.rw_paths):
        args += ["--bind", str(path), str(path)]
    if worker is not None:
        state_dirs = (cfg.agy_state_dir,) if worker.state_dirs is None else worker.state_dirs
        for path in _existing(state_dirs):
            args += ["--bind", str(path), str(path)]
        for path in _existing(worker.guard.hidden):  # another agent's sign-in, inside this one's
            args += ["--tmpfs", str(path)]
        for path in _existing(worker.guard.read_only):  # config the host's CLI would run
            args += ["--ro-bind", str(path), str(path)]
        if worker.schema is not None:
            args += ["--ro-bind", str(worker.schema), str(worker.schema)]
        if worker.brief is not None:
            args += ["--ro-bind", str(worker.brief), str(worker.brief)]
        if worker.out is not None:
            args += ["--bind", str(worker.out), str(worker.out)]
        if worker.bus is not None:
            args += ["--bind", str(worker.bus), str(bus_path())]
    args += ["--bind", str(workdir), str(workdir), "--chdir", str(workdir)]
    return args


def _run_files() -> list[Path]:
    """What the sandbox keeps of /run: the file /etc/resolv.conf points into it, if any."""
    target = RESOLV_CONF.resolve()
    return [target] if target.is_relative_to(RUN) and target.is_file() else []


def _existing(paths: Sequence[Path]) -> list[Path]:
    """The paths that exist, each once, in their order."""
    return [path for path in dict.fromkeys(paths) if path.exists()]


SYMLINK_HOPS = 40  # the symlinks one lookup follows at most, as in Linux


def guard(guarded: Sequence[Path], hidden: Sequence[Path], writable: Sequence[Path]) -> Guard:
    """How the worker's sandbox keeps `guarded`, the config its CLI loads, read-only, and
    `hidden`, other agents' state directories, out of its sight, where they lie in
    `writable`, the directories it binds writable (SPEC §6.5).

    Each path is followed the way the sandbox would, and each symlink on the way inside a
    writable directory is pinned: the worker could replace it, and bwrap can't bind a path
    through it. What the path leads to is bound, or covered, under the writable directory
    that holds it. Config elsewhere is read-only in the sandbox already, or out of its
    sight. A path that doesn't exist is watched instead, since a mount there would create
    it in the human's directory.
    """
    read_only: list[Path] = []
    covered: list[Path] = []
    watched: list[Path] = []
    pinned: dict[Path, str] = {}
    for path, hide in [*((p, True) for p in hidden), *((p, False) for p in guarded)]:
        real = _walk(path, pinned, writable)
        if real is None:  # a symlink loop: nothing can be written through it
            continue
        named = _in_sight(real, writable)
        if named is None:
            if hide and real.exists():  # in sight through the read-only root
                covered.append(real)
        elif not os.path.lexists(named):
            watched.append(named)
        else:
            (covered if hide else read_only).append(named)
    unique = dict.fromkeys
    return Guard(
        tuple(unique(read_only)), tuple(unique(covered)), tuple(unique(watched)),
        tuple(pinned.items()), tuple(writable),
    )  # fmt: skip


def _walk(path: Path, pinned: dict[Path, str], writable: Sequence[Path]) -> Path | None:
    """What `path` names, found one component at a time as the kernel does, or None for a
    loop. Each symlink on the way that the worker could replace, one in `writable`, is
    added to `pinned`."""
    current, rest, hops = Path("/"), list(path.absolute().parts[1:]), 0
    while rest:
        name = rest.pop(0)
        if name == "..":
            current = current.parent
            continue
        step = current / name
        if not step.is_symlink():
            current = step
            continue
        hops += 1
        if hops > SYMLINK_HOPS:
            return None
        text = str(step.readlink())
        if (named := _in_sight(step, writable)) is not None:
            pinned.setdefault(named, text)
        link = Path(text)
        rest = [*link.parts[1:], *rest] if link.is_absolute() else [*link.parts, *rest]
        current = Path("/") if link.is_absolute() else current
    return current


def _in_sight(real: Path, writable: Sequence[Path]) -> Path | None:
    """`real`, a path with no symlink in it, as the sandbox names it under the writable
    directory that holds it, or None. That name has no symlink below the directory."""
    for directory in writable:
        with contextlib.suppress(ValueError):
            return directory / real.relative_to(directory.resolve())
    return None


def tampered(guard: Guard, run_id: str) -> tuple[list[Path], list[Path], list[str]]:
    """What the worker left in place of `guard`, after it ends (SPEC §6.5): the paths
    moved aside, the pinned symlinks put back, and what couldn't be done, and why.

    A watched path that exists now is moved aside to `<name>.chargehand-<run_id>`, or that
    name with a random suffix if it's taken, where the host's CLI never loads it, and
    nothing is lost if someone else made it meanwhile. So is whatever stands where a pinned
    symlink was, and the symlink is put back. The worker can take away the owner's
    permissions on a directory it can write, which would hide what it left there, so
    they're given back first. One failure stops nothing else.
    """
    moved: list[Path] = []
    restored: list[Path] = []
    failed: list[str] = []
    for path in [*guard.watched, *(link for link, _ in guard.pinned)]:
        try:
            _reopen(path, guard.writable)
        except OSError as e:  # what it hides stays unseen: the run fails all the same
            failed.append(f"{path}: can't be checked: {e.strerror or e}")
    for path in guard.watched:
        if os.path.lexists(path):
            _move_aside(path, run_id, moved, failed)
    for link, text in guard.pinned:
        if link.is_symlink() and str(link.readlink()) == text:
            continue
        if os.path.lexists(link) and not _move_aside(link, run_id, moved, failed):
            continue
        try:
            _owner_writable(link.parent)
            link.symlink_to(text)
        except OSError as e:
            failed.append(f"{link}: {e.strerror or e}")
        else:
            restored.append(link)
    return moved, restored, failed


def check(guard: Guard, run_id: str) -> str | None:
    """Why a run fails if its worker left config its CLI would load on the host, or replaced
    a symlink on the way to it, else None. What it left is moved aside, and the symlink put
    back (tampered)."""
    try:
        moved, restored, failed = tampered(guard, run_id)
    except OSError as e:
        return f"the worker created config outside its sandbox, which can't be checked: {e}"
    if not (moved or restored or failed):
        return None
    asides = ", ".join(str(path) for path in moved)
    if restored:
        links = ", ".join(str(path) for path in restored)
        why = f"the worker replaced a symlink to config its CLI would load: put back {links}"
        why += f"; moved aside to {asides}" if moved else ""
    elif moved:
        why = f"the worker created config its CLI would load: moved aside to {asides}"
    else:
        why = "the worker created config its CLI would load"
    if failed:  # still where its CLI loads it
        why += "; remove by hand what can't be moved: " + "; ".join(failed)
    return why


def guard_record(guard: Guard) -> dict[str, list]:
    """What `check` needs of `guard`, as JSON: the supervisor keeps it in the run directory
    until its check has run, so the check still runs if the supervisor is lost (§6.5)."""
    return {
        "watched": [str(path) for path in guard.watched],
        "pinned": [[str(link), text] for link, text in guard.pinned],
        "writable": [str(path) for path in guard.writable],
    }


def guard_from(record: object) -> Guard:
    """The guard that `guard_record` wrote. ValueError if `record` isn't one."""
    if not isinstance(record, dict):
        raise ValueError("not a guard record")

    def items(key: str) -> list:
        found = record.get(key)
        if not isinstance(found, list):
            raise ValueError(f"the guard record's {key} isn't a list")
        return found

    def path(item: object) -> Path:
        if not isinstance(item, str) or not item.startswith("/"):
            raise ValueError(f"the guard record's {item!r} isn't an absolute path")
        return Path(item)

    pinned = []
    for item in items("pinned"):
        if not (isinstance(item, list) and len(item) == 2 and isinstance(item[1], str)):
            raise ValueError(f"the guard record's {item!r} isn't a symlink and its text")
        pinned.append((path(item[0]), item[1]))
    return Guard(
        watched=tuple(map(path, items("watched"))),
        pinned=tuple(pinned),
        writable=tuple(map(path, items("writable"))),
    )


def _move_aside(path: Path, run_id: str, moved: list[Path], failed: list[str]) -> bool:
    """Rename `path` to a name no CLI loads, which the worker can't have made first."""
    aside = path.with_name(f"{path.name}.chargehand-{run_id}")
    try:
        _owner_writable(path.parent)
        while os.path.lexists(aside):  # the worker knows its run's id
            aside = path.with_name(f"{path.name}.chargehand-{run_id}-{secrets.token_hex(4)}")
        path.rename(aside)
    except OSError as e:
        failed.append(f"{path}: {e.strerror or e}")
        return False
    moved.append(aside)
    return True


def _reopen(path: Path, writable: Sequence[Path]) -> None:
    """Give the owner back its permissions on each directory from the writable one that
    holds `path` down to its parent, so what the worker left at `path` can be seen."""
    top = next((directory for directory in writable if path.is_relative_to(directory)), None)
    if top is None:
        top = path.parent
    below = path.parent.relative_to(top).parts
    for depth in range(len(below) + 1):
        _owner_writable(top.joinpath(*below[:depth]))


def _owner_writable(directory: Path) -> None:
    """Give the owner back read, write and search permission on `directory`, if it is one.
    A symlink the worker left in its place is never followed."""
    mode = directory.lstat().st_mode
    if stat.S_ISDIR(mode) and mode & stat.S_IRWXU != stat.S_IRWXU:
        directory.chmod(stat.S_IMODE(mode) | stat.S_IRWXU)


def lock_modes(guard: Guard, state_dirs: Sequence[Path]) -> dict[Path, int]:
    """The directories that a run locks from before its guard is worked out until its
    check after the worker (SPEC §6.5), each with fcntl.LOCK_EX or LOCK_SH.

    Runs share the state directories, so a run must check only what its own worker left.
    Each directory the sandbox binds writable is locked, exclusively when the guard
    watches or pins a path in it, so no other run starts with what the worker leaves there
    or checks it. The directories above those, and above each state directory, are locked
    shared, as agy's ~/.gemini/antigravity-cli lies in gemini's ~/.gemini.
    """
    checked = [*guard.watched, *(link for link, _ in guard.pinned)]
    modes: dict[Path, int] = {}
    for directory in [*state_dirs, *guard.writable]:
        for above in directory.parents[:-1]:  # not /
            modes.setdefault(above, fcntl.LOCK_SH)
    for directory in guard.writable:
        if any(path.is_relative_to(directory) for path in checked):
            modes[directory] = fcntl.LOCK_EX
        else:
            modes.setdefault(directory, fcntl.LOCK_SH)
    return modes


def lock(modes: Mapping[Path, int]) -> list[int] | None:
    """The locks of `modes` taken without waiting, as the open directories that hold them,
    or None if another run holds one. A directory that isn't there, or that this user can't
    open, is passed over. Each directory is locked once, exclusively if any of its names
    asks for it."""
    held: dict[tuple[int, int], tuple[int, int, Path]] = {}  # (device, inode): what's held
    try:
        for path, mode in modes.items():
            try:
                fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            except (FileNotFoundError, NotADirectoryError, PermissionError):
                continue
            info = os.fstat(fd)
            key = (info.st_dev, info.st_ino)
            if key in held:
                os.close(fd)
                fd, before, _ = held[key]
                mode = fcntl.LOCK_EX if fcntl.LOCK_EX in (mode, before) else fcntl.LOCK_SH
            held[key] = (fd, mode, path)
        for fd, mode, path in held.values():
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
            except BlockingIOError:
                raise
            except OSError as e:  # NFS, say, locks a directory only shared
                raise ChargehandError(f"can't lock {path}: {e.strerror or e}") from e
    except BlockingIOError:
        unlock([fd for fd, _, _ in held.values()])
        return None
    except BaseException:
        unlock([fd for fd, _, _ in held.values()])
        raise
    return [fd for fd, _, _ in held.values()]


def hold(
    work_out: Callable[[], Guard],
    state_dirs: Sequence[Path],
    fds: list[int],
    wait: Callable[[], bool],
    on_lock: Callable[[Mapping[Path, int]], None] = lambda held: None,
) -> Guard | None:
    """`work_out()`, a worker's guard, worked out under the locks of lock_modes, which
    `fds` then holds for the caller to unlock once the check after the worker is done
    (SPEC §6.5). While another run holds one of them, `wait()` waits a while and returns
    True to try again, or returns False to give up, and then this returns None. Each time
    it takes them, `on_lock` gets the locks it holds, before the guard is worked out again
    under them: the supervisor checks there what lost runs' workers left (owns).
    """
    held: Mapping[Path, int] | None = None
    while True:
        guard = work_out()
        wanted = lock_modes(guard, state_dirs)
        if held is not None and covers(held, wanted):
            return guard
        unlock(fds)
        fds.clear()
        taken = lock(wanted)
        if taken is None:
            if not wait():
                return None
            continue
        fds.extend(taken)
        held = wanted  # the guard is worked out again, now under the locks
        on_lock(held)


def owns(held: Mapping[Path, int], guard: Guard) -> bool:
    """Whether the locks `held` include every lock that the run of `guard` took
    (lock_modes), its exclusive ones as exclusive, and it took one exclusive at least.

    A run holds its locks from before it records its guard until after the check that the
    guard is for (SPEC §6.5). So while another run holds locks that own a recorded guard,
    the run that recorded it has lost its supervisor before its check, and no worker can
    write where that check looks.
    """
    wanted = lock_modes(guard, guard.writable)
    return fcntl.LOCK_EX in wanted.values() and covers(held, wanted)


def covers(held: Mapping[Path, int], wanted: Mapping[Path, int]) -> bool:
    """Whether the locks `held` are all those that `wanted` asks for, or stronger."""
    return all(held.get(path) in (mode, fcntl.LOCK_EX) for path, mode in wanted.items())


def unlock(fds: Sequence[int]) -> None:
    """Release the locks that `lock` took."""
    for fd in fds:
        os.close(fd)


def missing(cfg: Sandbox, state_dirs: Sequence[Path] | None = None) -> list[Path]:
    """The configured paths that don't exist, which bwrap mode skips (SPEC §6.5).

    `state_dirs` are the agents' state directories; None means agy's.
    """
    state = (cfg.agy_state_dir,) if state_dirs is None else tuple(state_dirs)
    paths = (*cfg.ro_paths, *cfg.rw_paths, *state)
    return [path for path in dict.fromkeys(paths) if not path.exists()]


def bus_path() -> Path:
    """Where agy looks for the session bus when no variable names it (docs/SPIKE.md P5b)."""
    return RUN / "user" / str(os.getuid()) / "bus"


def session_bus() -> str | None:
    """The session bus's address, or None when there's no session bus.

    DBUS_SESSION_BUS_ADDRESS, or else the socket `bus` in XDG_RUNTIME_DIR or
    /run/user/<uid>, where agy finds it too.
    """
    if address := os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return address
    runtime = os.environ.get("XDG_RUNTIME_DIR") or str(RUN / "user" / str(os.getuid()))
    socket = Path(runtime) / "bus"
    if not socket.is_socket():
        return None
    return "unix:path=" + urllib.parse.quote(str(socket), safe="/._-")


@contextlib.contextmanager
def worker_bus(address: str | None, log_path: Path | None = None) -> Iterator[Path | None]:
    """The worker's session bus, for the length of the block (SPEC §6.5).

    Yields the socket of an xdg-dbus-proxy that lets its clients talk to the Secret Service
    and nothing else on the bus at `address`, or None when `address` is None. The worker's
    sandbox binds the socket where agy looks for the bus, so systemd --user, Flatpak and
    every other service on the bus stay out of reach. The proxy's own messages go to
    `log_path`.
    """
    if address is None:
        yield None
        return
    proxy = proc.which("xdg-dbus-proxy")
    if proxy is None:
        raise ChargehandError(
            "xdg-dbus-proxy isn't installed, and the worker reaches the session bus through it"
        )
    with tempfile.TemporaryDirectory(prefix="chargehand-bus-", dir=PROXY_DIR) as tmp:
        socket = Path(tmp) / "bus"

        def argv(fd: int) -> list[str]:
            return [
                proxy,
                f"--fd={fd}",
                address,
                str(socket),
                "--filter",
                f"--talk={SECRET_SERVICE}",
            ]

        env = {"PATH": os.environ.get("PATH", DEFAULT_PATH)}
        # It works in the temporary directory, like the probe; its socket sits in PROXY_DIR.
        cwd = Path(tempfile.gettempdir())
        with proc.helper(argv, cwd=cwd, env=env, log_path=log_path):
            yield socket


def probe(cfg: Sandbox, canceled: Callable[[], bool] | None = None) -> str | None:
    """Why bwrap mode can't run here, or None when its probe passes (SPEC §6.5).

    bwrap must be installed, and so must xdg-dbus-proxy when there's a session bus. Then
    `true`, and a check that the home is hidden and the working directory writable, run in
    a sandbox shaped like the worker's, with its bus. Once `canceled` says so, the probe
    command running then is killed, and the probe fails.
    """
    if proc.which("bwrap") is None:
        return "bubblewrap (bwrap) isn't installed"
    address = session_bus()
    if address is not None and proc.which("xdg-dbus-proxy") is None:
        return "xdg-dbus-proxy isn't installed, and agy signs in over the session bus"
    env = {"HOME": str(Path.home()), "PATH": os.environ.get("PATH", DEFAULT_PATH)}
    with tempfile.TemporaryDirectory(prefix="chargehand-probe-") as tmp:
        workdir = Path(tmp)
        mark = workdir / "probe"
        check = f'test ! -e "$HOME/.ssh" && touch {shlex.quote(str(mark))}'
        if address is not None:
            check += f" && test -S {shlex.quote(str(bus_path()))}"
        try:
            with worker_bus(address) as bus:
                for argv in (["true"], ["sh", "-c", check]):
                    command = wrap("bwrap", cfg, argv, workdir, Worker(bus=bus))
                    if failure := _failure(command, workdir, env, argv, canceled):
                        return failure
        except ChargehandError as e:  # the proxy didn't start
            return str(e)
        if not mark.exists():
            return "the probe's file didn't reach the directory bound for it"
    return None


def _failure(
    command: Sequence[str],
    cwd: Path,
    env: Mapping[str, str],
    shown: Sequence[str],
    canceled: Callable[[], bool] | None,
) -> str | None:
    """Run one probe command. Why it failed, or None when it exited 0."""
    lines: collections.deque[str] = collections.deque(maxlen=3)
    finished = proc.run_streaming(
        command,
        cwd=cwd,
        env=env,
        on_stdout=lines.append,
        on_stderr=lines.append,
        hard_timeout=PROBE_TIMEOUT,
        canceled=canceled,
    )
    name = shlex.join(shown)
    if finished.killed == "cancel":
        return f"`{name}` was stopped"
    if finished.killed:
        return f"`{name}` didn't finish in the sandbox within {PROBE_TIMEOUT}s"
    if finished.returncode != 0:
        said = f": {' / '.join(lines)}" if lines else ""
        return f"`{name}` exited {finished.returncode} in the sandbox{said}"
    return None


def choose(cfg: Sandbox, canceled: Callable[[], bool] | None = None) -> Choice:
    """The mode commands run in (AC7.3).

    `scoped` is used as configured. `auto` is bwrap when bwrap's probe passes and scoped
    otherwise. `bwrap` whose probe fails is an error, so nothing runs without the sandbox
    the config asks for. `canceled` can stop the probe.
    """
    if cfg.mode == "scoped":
        return Choice("scoped", '[sandbox] mode = "scoped"')
    failure = probe(cfg, canceled)
    if failure is None:
        return Choice("bwrap", "bubblewrap's probe passed")
    if cfg.mode == "bwrap":
        raise ChargehandError(f'[sandbox] mode = "bwrap", but its probe failed: {failure}')
    return Choice("scoped", f"bubblewrap's probe failed: {failure}")
