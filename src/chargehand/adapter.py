"""The agy command line for one worker: argv, stdin and environment (SPEC §6.4).

The environment is built from scratch, so nothing from the lead's shell reaches the
worker except what §6.4 names (AC3.1). The sandbox prefix arrives in Phase 4.
"""

import json
import os
import pwd
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path

from chargehand import paths
from chargehand.config import Config, format_duration
from chargehand.errors import ChargehandError

PRINT_TIMEOUT_MARGIN = 120  # seconds that agy's own timeout stays under the hard timeout
PRINT_TIMEOUT_MIN = 60


@dataclass(frozen=True)
class WorkerCommand:
    argv: tuple[str, ...]
    env: dict[str, str]
    stdin: str  # "devnull" or "pty"
    input_text: str | None  # the stream-json event for stdin, when prompt_via = "stream"
    binary_dirs: tuple[Path, ...]  # where the binary lives, for the sandbox to ro-bind


def sandbox_mode(config: Config) -> str:
    """The isolation mode a worker runs in, as run.json records it (never "auto").

    Until Phase 4 brings bwrap, `auto` means `scoped`, and `bwrap` is refused rather than
    quietly running the worker without a sandbox.
    """
    if config.sandbox.mode == "bwrap":
        raise ChargehandError(
            '[sandbox] mode = "bwrap" arrives in Phase 4; use "auto" or "scoped" until then'
        )
    return "scoped"


def build(config: Config, run_id: str, run_dir: Path, sandbox: str) -> WorkerCommand:
    """The worker's command for one run, with the brief from `run_dir` (SPEC §6.4)."""
    worker = config.worker
    prefix, binary_dirs = resolve_binary(worker.binary)
    brief_text = (run_dir / paths.BRIEF).read_text(encoding="utf-8")
    argv = list(prefix)
    input_text = None
    if worker.prompt_via == "argv":
        argv += ["-p", brief_text]
    argv += ["--output-format", "stream-json"]
    if worker.prompt_via == "stream":
        argv += ["--input-format", "stream-json"]
        event = {"event": "user", "message": {"content": brief_text}}
        input_text = json.dumps(event) + "\n"
    argv += ["--json-schema", str(run_dir / paths.SCHEMA)]
    argv += ["--print-timeout", print_timeout(worker.hard_timeout)]
    if worker.model:
        argv += ["--model", worker.model]
    if worker.effort:
        argv += ["--effort", worker.effort]
    if sandbox == "bwrap":  # never in scoped mode, where agy's own permission rules apply
        argv.append("--dangerously-skip-permissions")
    argv += worker.extra_args
    env = worker_env(config, run_id)
    return WorkerCommand(tuple(argv), env, worker.stdin_mode, input_text, binary_dirs)


def print_timeout(hard_timeout: int) -> str:
    """agy's --print-timeout: the hard timeout minus 2 minutes, but at least 1 minute."""
    return format_duration(max(hard_timeout - PRINT_TIMEOUT_MARGIN, PRINT_TIMEOUT_MIN))


def resolve_binary(binary: str) -> tuple[list[str], tuple[Path, ...]]:
    """`[worker] binary` split with shlex, its first word found on PATH (SPEC §6.4).

    Returns the argv prefix and the directories that hold the binary: the one it was
    found in and, when it's a link, the one its target is in.
    """
    try:
        words = shlex.split(binary)
    except ValueError as e:
        raise ChargehandError(f"[worker] binary {binary!r} doesn't split into words: {e}") from None
    found = shutil.which(words[0]) if words else None
    if found is None:
        name = words[0] if words else binary
        raise ChargehandError(f"[worker] binary {name!r} isn't an executable on PATH")
    path = Path(found).absolute()
    dirs = tuple(dict.fromkeys((path.parent, path.resolve().parent)))
    return [str(path), *words[1:]], dirs


def base_env(config: Config, run_id: str) -> dict[str, str]:
    """The environment of repository code in a clone, built from scratch (SPEC §6.4).

    Setup and verify commands get it as it is, and the worker gets `worker_env`. The
    fixed values win over a variable of the same name in `[sandbox] env_allow`.
    """
    allowed = config.sandbox.env_allow
    env = {name: os.environ[name] for name in allowed if name in os.environ}
    user = _user_name()
    env.update(
        HOME=str(Path.home()),
        USER=user,
        LOGNAME=user,
        TERM="dumb",
        NO_COLOR="1",
        GIT_TERMINAL_PROMPT="0",
        CHARGEHAND_RUN_ID=run_id,
    )
    return env


def worker_env(config: Config, run_id: str) -> dict[str, str]:
    """base_env, plus the updater switch and, in api_key mode, the key's variable."""
    env = base_env(config, run_id)
    # Otherwise agy starts a self-updater that leaves the group and outlives the run.
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    name = config.worker.api_key_env
    if config.worker.auth == "api_key" and name in os.environ:
        env[name] = os.environ[name]
    return env


def _user_name() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:  # no passwd entry, as in some containers
        return os.environ.get("USER") or str(os.getuid())
