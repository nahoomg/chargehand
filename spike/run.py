#!/usr/bin/env python3
"""Phase 0 spike harness: run one probe under a watchdog and record what happened.

    uv run python spike/run.py <probe> [options] -- <command> [args...]

Each probe runs in a fresh throwaway git repository in the system temp directory,
never in this checkout. Options choose stdin (/dev/null, a pseudo-terminal, or a
file), the environment (the scrubbed worker environment of SPEC §6.4, optionally
with named variables passed through, or the full one), and whether to wrap the
command in the SPEC §6.5 bubblewrap prefix.

The command runs in its own process group. When the watchdog fires, the group gets
SIGTERM, then SIGKILL after 5 seconds. Processes left behind with a working
directory inside the probe's directory are killed and reported too. If the harness
itself is interrupted (Ctrl-C, SIGTERM or SIGHUP), it stops the probe's group and
those leftovers before it exits.

The command may use {ws} (the repository), {run} (its parent directory) and
{schema} (the --schema file, copied to {run}/schema.json). Results go to
spike/out/<probe>/, or to <--out>/<probe>/. Values from this environment are never
recorded, only their names; values given with --set are recorded.
"""

import argparse
import contextlib
import getpass
import json
import os
import pty
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import threading
import time
from pathlib import Path
from typing import IO

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "spike" / "out"

# Defaults from SPEC §4.2.
ENV_ALLOW = ("PATH", "LANG", "LC_ALL", "CARGO_HOME", "RUSTUP_HOME", "UV_CACHE_DIR")
RO_PATHS = ("~/.cargo/bin", "~/.rustup", "~/.local/bin", "~/.local/share/uv")
RW_PATHS = ("~/.cargo/registry", "~/.cargo/git", "~/.cache/uv")
AGY_STATE_DIR = "~/.gemini/antigravity-cli"

KILL_GRACE = 5.0
EXIT_GRACE = 5.0
GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class Interrupted(Exception):
    """Raised by the signal handlers, so every exit path runs the cleanup."""


def raise_interrupted(signum: int, _frame: object) -> None:
    raise Interrupted(signum)


def git(ws: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        cwd=ws,
        env={**os.environ, **GIT_ENV},
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return result.stdout


def make_repo(ws: Path, seed: Path | None) -> str:
    """Create the probe's repository with one commit, and return that commit's id."""
    ws.mkdir()
    git(ws, "init", "-q", "-b", "main")
    git(ws, "config", "user.name", "Chargehand Spike")
    git(ws, "config", "user.email", "spike@localhost")
    if seed is not None:
        shutil.copytree(seed, ws, dirs_exist_ok=True)
    (ws / "README.md").write_text("# Spike repository\n\nA throwaway repository for one probe.\n")
    git(ws, "add", "-A")
    git(ws, "commit", "-q", "-m", "chore: seed the spike repository")
    return git(ws, "rev-parse", "HEAD").strip()


def worker_env(probe: str, passed: list[str]) -> dict[str, str]:
    """The environment a Chargehand worker gets (SPEC §6.4), built from scratch."""
    user = getpass.getuser()
    env = {
        "HOME": str(Path.home()),
        "USER": user,
        "LOGNAME": user,
        "TERM": "dumb",
        "NO_COLOR": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "CHARGEHAND_RUN_ID": f"spike-{probe}",
    }
    for name in (*ENV_ALLOW, *passed):
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def existing(paths: list[str]) -> list[str]:
    found: list[str] = []
    for raw in paths:
        path = str(Path(raw).expanduser())
        if Path(path).exists() and path not in found:
            found.append(path)
    return found


def bwrap_prefix(
    ws: Path, program_dirs: list[str], schema: Path | None, hidden: list[str]
) -> list[str]:
    """The SPEC §6.5 bubblewrap prefix for a worker, with the schema bind.

    `hidden` paths get an empty tmpfs as well, after $HOME.
    """
    home = str(Path.home())
    prefix = ["bwrap", "--die-with-parent", "--unshare-pid", "--new-session"]
    prefix += ["--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    prefix += ["--tmpfs", "/tmp"]  # noqa: S108 - a fresh mount point inside the sandbox
    prefix += ["--tmpfs", home]
    for path in hidden:
        prefix += ["--tmpfs", path]
    for path in existing([*RO_PATHS, *program_dirs]):
        prefix += ["--ro-bind", path, path]
    for path in existing(list(RW_PATHS)):
        prefix += ["--bind", path, path]
    state_dir = str(Path(AGY_STATE_DIR).expanduser())
    prefix += ["--bind", state_dir, state_dir]
    if schema is not None:
        prefix += ["--ro-bind", str(schema), str(schema)]
    prefix += ["--bind", str(ws), str(ws), "--chdir", str(ws)]
    return prefix


def resolve_program(argv: list[str]) -> tuple[list[str], list[str]]:
    """Resolve the program to an absolute path, and return the directories holding it."""
    program = shutil.which(argv[0])
    if program is None:
        sys.exit(f"run.py: {argv[0]} is not on PATH")
    link = Path(program)
    dirs = [str(link.parent), str(link.resolve().parent)]
    return [str(link), *argv[1:]], dirs


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    return True


def kill_group(proc: subprocess.Popen, pgid: int) -> None:
    """SIGTERM the process group, then SIGKILL it if anything is left after KILL_GRACE."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGTERM)
    deadline = time.monotonic() + KILL_GRACE
    while time.monotonic() < deadline:
        proc.poll()  # reap the leader, so its zombie doesn't count as alive
        if not group_alive(pgid):
            return
        time.sleep(0.1)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGKILL)


def leftover_processes(run: Path) -> list[dict]:
    """Kill and report processes still running with a working directory inside `run`."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cwd = (entry / "cwd").readlink()
            cmdline = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if cwd == run or run in cwd.parents:
            pid = int(entry.name)
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
            command = cmdline.replace(b"\0", b" ").decode(errors="replace").strip()
            found.append({"pid": pid, "command": command[:200]})
    return found


def run_probe(
    argv: list[str], ws: Path, env: dict[str, str], stdin_spec: str, timeout: float, out: Path
) -> dict:
    """Run argv with a watchdog, stream its output to `out`, and return the facts.

    Whatever ends the watch early (an interruption or an error), the probe's process
    group is stopped before the exception goes on.
    """
    master = None
    feed = None
    if stdin_spec == "devnull":
        stdin = subprocess.DEVNULL
    elif stdin_spec == "pty":
        master, stdin = pty.openpty()
        termios.tcsetwinsize(stdin, (24, 80))
    else:
        feed = Path(stdin_spec.removeprefix("file:")).read_bytes()
        stdin = subprocess.PIPE

    start = time.monotonic()
    proc = subprocess.Popen(
        argv,
        cwd=ws,
        env=env,
        stdin=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    if master is not None:
        os.close(stdin)  # the child keeps its own copy of the pseudo-terminal's slave end
    try:
        if feed is not None:
            threading.Thread(target=write_feed, args=(proc.stdin, feed), daemon=True).start()
        return watch(proc, master, start, timeout, out)
    except BaseException:
        for signum in STOP_SIGNALS:  # a second Ctrl-C mustn't cut the cleanup short
            signal.signal(signum, signal.SIG_IGN)
        kill_group(proc, proc.pid)
        raise


def write_feed(pipe: IO[bytes], data: bytes) -> None:
    """Write `data` to the probe's stdin and close it.

    This runs in a thread, so a probe that never reads its stdin can't hold up the watchdog.
    """
    with contextlib.suppress(OSError):  # the probe exited or was killed first
        pipe.write(data)
    with contextlib.suppress(OSError):
        pipe.close()


def watch(
    proc: subprocess.Popen, master: int | None, start: float, timeout: float, out: Path
) -> dict:
    """Stream the probe's output to `out` until it ends or the watchdog fires, then reap it."""
    pgid = proc.pid
    sinks = {
        proc.stdout.fileno(): (out / "stdout.log").open("wb"),
        proc.stderr.fileno(): (out / "stderr.log").open("wb"),
    }
    pipes = set(sinks)
    if master is not None:
        sinks[master] = (out / "pty.log").open("wb")
    selector = selectors.DefaultSelector()
    for fd in sinks:
        selector.register(fd, selectors.EVENT_READ)

    def pump(wait: float) -> None:
        nonlocal first_output
        for key, _ in selector.select(timeout=wait):
            try:
                data = os.read(key.fd, 65536)
            except OSError:  # EIO once the pseudo-terminal's slave end has closed
                data = b""
            if not data:
                selector.unregister(key.fd)
                pipes.discard(key.fd)
                continue
            if first_output is None:
                first_output = time.monotonic() - start
            sinks[key.fd].write(data)

    first_output = None
    timed_out = False
    exited_at = None
    while pipes:
        now = time.monotonic()
        if now - start >= timeout:
            timed_out = True
            break
        if proc.poll() is not None:
            exited_at = exited_at if exited_at is not None else now
            if now - exited_at >= EXIT_GRACE:
                break  # the command exited but something still holds its output open
        pump(0.5)
    held_open = bool(pipes) and not timed_out

    if timed_out or held_open or proc.poll() is None:
        kill_group(proc, pgid)
    returncode = proc.wait(timeout=KILL_GRACE + 5)
    duration = time.monotonic() - start
    drain_until = time.monotonic() + 2
    while pipes and time.monotonic() < drain_until:
        pump(0.2)
    group_left = group_alive(pgid)
    if group_left:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pgid, signal.SIGKILL)
    for sink in sinks.values():
        sink.close()
    selector.close()
    if master is not None:
        os.close(master)
    return {
        "exit_code": returncode,
        "duration_s": round(duration, 1),
        "timed_out": timed_out,
        "first_output_s": None if first_output is None else round(first_output, 1),
        "output_held_open_after_exit": held_open,
        "group_left_after_exit": group_left,
    }


def describe_json(text: str) -> dict:
    """Summarise JSON on stdout: one document's keys, or each line's event name and keys."""
    with contextlib.suppress(ValueError):
        document = json.loads(text)
        if isinstance(document, dict):
            return {"document_keys": sorted(document)}
    events: dict[str, int] = {}
    keys: set[str] = set()
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            name = str(event.get("event", event.get("type", "?")))
            events[name] = events.get(name, 0) + 1
            keys.update(event)
    return {"events": events, "event_keys": sorted(keys)} if events else {}


def record_repo(ws: Path, base: str, out: Path) -> dict:
    """Write the repository's state after the run to git.txt, and return a summary."""
    try:
        commits = git(ws, "log", "--format=%h %s", f"{base}..HEAD").splitlines()
        changed = git(ws, "diff", "--name-status", f"{base}..HEAD").splitlines()
        status = git(ws, "status", "--porcelain", "--untracked-files=all").splitlines()
    except subprocess.CalledProcessError as error:
        return {"git_error": error.stderr.strip()}
    sections = {"commits after the seed": commits, "changed": changed, "status": status}
    text = "".join(
        f"## {name}\n" + "".join(f"{line}\n" for line in lines) for name, lines in sections.items()
    )
    (out / "git.txt").write_text(text)
    return {"commits": commits, "changed": changed, "status": status}


def env_pair(text: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", text):
        raise argparse.ArgumentTypeError("expected NAME=VALUE")
    return text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="spike/run.py", usage=__doc__.split("\n\n")[1])
    parser.add_argument("probe", help="name for spike/out/<probe>/, such as p2")
    parser.add_argument("--stdin", default="devnull", help="devnull, pty or file:PATH")
    parser.add_argument("--env", choices=["worker", "full"], default="worker")
    parser.add_argument(
        "--pass",
        dest="passed",
        action="append",
        default=[],
        metavar="NAME",
        help="also pass this variable to the worker env",
    )
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        type=env_pair,
        help="set this variable in the command's environment",
    )
    parser.add_argument("--bwrap", action="store_true", help="wrap in the SPEC §6.5 prefix")
    parser.add_argument(
        "--tmpfs",
        action="append",
        default=[],
        metavar="PATH",
        help="with --bwrap, also hide this path behind an empty tmpfs",
    )
    parser.add_argument("--schema", type=Path, help="copied to {run}/schema.json")
    parser.add_argument("--seed", type=Path, help="files copied into the repo before its commit")
    parser.add_argument("--timeout", type=float, default=180.0, help="watchdog, in seconds")
    parser.add_argument("--keep", action="store_true", help="keep the temporary directory")
    parser.add_argument("--out", type=Path, default=OUT, help="results go to OUT/<probe>/")
    return parser


def main(argv: list[str]) -> int:
    if "--" not in argv:
        build_parser().error("separate the command with --")
    split = argv.index("--")
    args = build_parser().parse_args(argv[:split])
    command = argv[split + 1 :]
    if not command or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.probe):
        build_parser().error("needs a probe name in [a-z0-9-] and a command after --")
    if args.stdin not in ("devnull", "pty") and not args.stdin.startswith("file:"):
        build_parser().error("--stdin is devnull, pty or file:PATH")

    for signum in STOP_SIGNALS:
        signal.signal(signum, raise_interrupted)

    out = args.out / args.probe
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    run = Path(tempfile.mkdtemp(prefix=f"chargehand-spike-{args.probe}-"))
    ws = run / "ws"
    try:
        base = make_repo(ws, args.seed)
        schema = None
        if args.schema is not None:
            schema = run / "schema.json"
            shutil.copyfile(args.schema, schema)
        places = {"{ws}": str(ws), "{run}": str(run), "{schema}": str(schema)}
        for placeholder, value in places.items():
            command = [part.replace(placeholder, value) for part in command]
        command, program_dirs = resolve_program(command)
        env = dict(os.environ) if args.env == "full" else worker_env(args.probe, args.passed)
        env |= dict(pair.split("=", 1) for pair in args.set)
        argv_final = command
        if args.bwrap:
            argv_final = bwrap_prefix(ws, program_dirs, schema, args.tmpfs) + command

        facts = {
            "probe": args.probe,
            "argv": argv_final,
            "stdin": args.stdin,
            "env": args.env,
            "env_names": sorted(env),
            "env_set": args.set,
            "timeout_s": args.timeout,
        }
        facts |= run_probe(argv_final, ws, env, args.stdin, args.timeout, out)
        facts["leftover_processes"] = leftover_processes(run)
        facts |= record_repo(ws, base, out)
        stdout = (out / "stdout.log").read_text(errors="replace")
        facts["stdout_lines"] = len(stdout.splitlines())
        facts["stderr_lines"] = len((out / "stderr.log").read_text(errors="replace").splitlines())
        facts["json"] = describe_json(stdout)
        (out / "summary.json").write_text(json.dumps(facts, indent=2) + "\n")
        print(json.dumps(facts, indent=2))
    finally:
        leftover_processes(run)  # on every exit path, so nothing outlives the harness
        if not args.keep:
            shutil.rmtree(run, ignore_errors=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Interrupted as stop:
        name = signal.Signals(stop.args[0]).name
        print(f"run.py: stopped by {name}; the probe was stopped too", file=sys.stderr)
        sys.exit(128 + stop.args[0])
