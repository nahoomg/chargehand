"""`chargehand doctor`: check the setup before a feature runs (SPEC §4.1, AC8.4).

Each check is `ok`, `warn` or `error`. The CLI prints them, with the sandbox mode chosen,
and exits 1 when any is an error. The agent checks run for each configured agent, and
`--live` sends each one tiny real prompt, in the sandbox its workers would get.
"""

import collections
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from chargehand import adapter, brief, config, confine, gates, gitx, paths, proc, sandbox, tickets
from chargehand.config import WORKER_AGENT, Agent, Config
from chargehand.errors import ChargehandError, StoppedError
from chargehand.paths import Repo

GIT_MIN = (2, 38)
PYTHON_MIN = (3, 12)
AGY_MIN = (1, 5, 17)  # docs/SPIKE.md
TOOL_TIMEOUT = 30  # seconds for each version command
LIVE_TIMEOUT = 180  # seconds for the live prompt
LIVE_PROMPT = "Reply with the single word ok"
TDD_SKILL = Path(".agents/skills/tdd/SKILL.md")
OUTPUT_LINES = 400  # lines of a command's output kept


@dataclass(frozen=True)
class Check:
    name: str
    level: str  # ok, warn or error
    detail: str


@dataclass(frozen=True)
class Report:
    checks: tuple[Check, ...]
    sandbox: str | None  # the mode commands would run in; None when it can't be chosen

    @property
    def errors(self) -> int:
        return sum(check.level == "error" for check in self.checks)


def run(repo: Repo, live: bool = False) -> Report:
    """Every check of SPEC §4.1, and with `live`, a real prompt.

    A stop signal (SIGTERM, SIGHUP or SIGINT) kills the command running then, agy's group
    included, and raises StoppedError (proc.stop_on_signals).
    """
    with proc.stop_on_signals() as stop:
        report = _run(repo, live, stop)
        stop.check()  # a signal that came between commands, which nothing else looks at
        return report


def _run(repo: Repo, live: bool, stop: proc.Stop) -> Report:
    checks = [_git(repo), _python()]
    try:
        cfg = config.load(repo.root)
    except ChargehandError as e:
        return Report((*checks, Check("config", "error", str(e))), None)
    if cfg.verify.commands:
        checks.append(
            Check("config", "ok", f"{_count(len(cfg.verify.commands), 'verify command')}")
        )
    else:
        checks.append(
            Check("config", "warn", "[verify] commands is empty, so the verify gate skips")
        )
    checks += [_agent(cfg, agent, stop) for agent in cfg.agents.all]
    found, mode = _sandbox(cfg, stop)
    stop.check()  # a signal during the probe, which stopped it
    checks += found
    checks += [_gitleaks(cfg, stop), _tickets(repo, cfg), _integration(repo, cfg)]
    checks.append(_tdd_skill(repo, cfg))
    for agent in cfg.agents.all:
        if agent.kind in adapter.BWRAP_ONLY and mode == "scoped":
            detail = f"a {agent.kind} agent can't commit in its own sandbox, so it needs bwrap mode"
            checks.append(Check(f"{agent.name} mode", "error", detail))
        elif live and mode is not None:
            run = _live if agent.kind == "agy" else _live_agent
            checks.append(run(cfg, agent, mode, stop))
    return Report(tuple(checks), mode)


def _version(text: str) -> tuple[int, ...] | None:
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    return tuple(int(part) for part in match.groups() if part is not None) if match else None


def _shown(version: tuple[int, ...]) -> str:
    return ".".join(map(str, version))


def _count(n: int, thing: str) -> str:
    return f"{n} {thing}" if n == 1 else f"{n} {thing}s"


def _git(repo: Repo) -> Check:
    try:
        version = _version(gitx.version(repo.root))
    except ChargehandError as e:
        return Check("git", "error", str(e))
    if version is None or version < GIT_MIN:
        return Check("git", "error", f"git {_shown(version or (0,))} is older than 2.38")
    return Check("git", "ok", f"git {_shown(version)}")


def _python() -> Check:
    version = sys.version_info[:3]
    level = "ok" if version >= PYTHON_MIN else "error"
    return Check(
        "python",
        level,
        f"Python {_shown(version)}" + ("" if level == "ok" else ", older than 3.12"),
    )


@dataclass(frozen=True)
class _Output:
    finished: proc.Finished
    stdout: list[str]
    stderr: list[str]


def _capture(
    argv: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float, stop: proc.Stop
) -> _Output:
    """Run `argv` in its own process group with a timeout, keeping its output. A stop
    signal kills the group, and then StoppedError is raised.
    """
    out: collections.deque[str] = collections.deque(maxlen=OUTPUT_LINES)
    err: collections.deque[str] = collections.deque(maxlen=OUTPUT_LINES)
    finished = proc.run_streaming(
        argv,
        cwd=cwd,
        env=env,
        on_stdout=out.append,
        on_stderr=err.append,
        hard_timeout=timeout,
        canceled=stop,
    )
    stop.check()
    return _Output(finished, list(out), list(err))


def _agent(cfg: Config, agent: Agent, stop: proc.Stop) -> Check:
    """An agent's binary is there and new enough, and its key is set in api_key mode
    (AC8.4, AC10.5). `--version` sends no prompt; a command agent's binary only has to exist.
    """
    name = agent.name
    where = "[worker]" if name == WORKER_AGENT else f"[agents.{name}]"
    try:
        prefix, _ = adapter.resolve_binary(agent.binary, where)
    except ChargehandError as e:
        return Check(name, "error", str(e))
    if agent.auth == "api_key" and not os.environ.get(agent.api_key_env):
        return Check(
            name, "error", f"{name} signs in with an API key, but {agent.api_key_env} isn't set"
        )
    if agent.kind == "command":
        return Check(name, "ok", f"command at {prefix[0]}")
    with tempfile.TemporaryDirectory(prefix="chargehand-doctor-") as tmp:
        try:
            done = _capture(
                [*prefix, "--version"],
                Path(tmp),
                adapter.worker_env(cfg, "doctor", agent),
                TOOL_TIMEOUT,
                stop,
            )
        except StoppedError:
            raise
        except ChargehandError as e:
            return Check(name, "error", str(e))
    said = " ".join(done.stdout + done.stderr)
    version = _version(said)
    if done.finished.killed or done.finished.returncode != 0 or version is None:
        said = " ".join((done.stderr or done.stdout)[-1:])
        return Check(name, "error", f"`{prefix[0]} --version` failed: {said or 'no output'}")
    if agent.kind != "agy":
        return Check(name, "ok", f"{agent.kind} {_shown(version)} at {prefix[0]}")
    if version < AGY_MIN:
        return Check(name, "error", f"agy {_shown(version)} is older than {_shown(AGY_MIN)}")
    return Check(name, "ok", f"agy {_shown(version)} at {prefix[0]}")


def _sandbox(cfg: Config, stop: proc.Stop) -> tuple[list[Check], str | None]:
    """The mode chosen (AC7.3), and what it leaves open (SPEC §6.5, ADR 0003)."""
    try:
        choice = sandbox.choose(cfg.sandbox, canceled=stop)
    except ChargehandError as e:
        return [Check("sandbox", "error", str(e))], None
    if choice.mode == "scoped":
        detail = (
            f"scoped ({choice.detail}): setup and verify commands run unsandboxed, and agy's "
            "own permission rules apply to the worker. Its defaults let a run edit files and "
            "commit (docs/SPIKE.md P4)"
        )
        return [Check("sandbox", "warn", detail)], choice.mode
    found = [Check("sandbox", "ok", f"bwrap ({choice.detail})")]
    state_dirs = [path for agent in cfg.agents.all for path in agent.state_dirs]
    if absent := sandbox.missing(cfg.sandbox, state_dirs):
        found.append(
            Check(
                "sandbox paths",
                "warn",
                f"skipped, since they don't exist: {', '.join(map(str, absent))}",
            )
        )
    if confine.available():
        found.append(Check("landlock", "ok", "abstract unix sockets and signals are scoped"))
    else:
        found.append(
            Check(
                "landlock",
                "warn",
                "abstract unix sockets, such as the X server's, stay reachable from the "
                "sandbox: Landlock scopes need Linux 6.12 (ADR 0003)",
            )
        )
    if sandbox.session_bus() is not None:
        found.append(
            Check(
                "session bus",
                "ok",
                "the worker reaches only the Secret Service, so it can read the unlocked "
                "keyring's items (ADR 0003)",
            )
        )
    return found, choice.mode


def _gitleaks(cfg: Config, stop: proc.Stop) -> Check:
    """gitleaks 8.16 or later when the secrets gate requires it (AC4.4)."""
    setting = f'[gates] gitleaks = "{cfg.gates.gitleaks}"'
    binary = shutil.which("gitleaks")
    if binary is None:
        level = "error" if cfg.gates.gitleaks == "required" else "warn"
        return Check("gitleaks", level, f"not installed; {setting}")
    with tempfile.TemporaryDirectory(prefix="chargehand-doctor-") as tmp:
        try:
            done = _capture([binary, "version"], Path(tmp), gitx.tool_env(), TOOL_TIMEOUT, stop)
        except StoppedError:
            raise
        except ChargehandError as e:
            return Check("gitleaks", "error", str(e))
    version = _version(" ".join(done.stdout)) if done.finished.returncode == 0 else None
    if version is None:
        return Check(
            "gitleaks", "warn", "installed, but its version doesn't say; the gate uses `detect`"
        )
    if version < gates.GITLEAKS_MIN:
        level = "error" if cfg.gates.gitleaks == "required" else "warn"
        return Check("gitleaks", level, f"gitleaks {_shown(version)} is older than 8.16; {setting}")
    return Check("gitleaks", "ok", f"gitleaks {_shown(version)}")


def _tickets(repo: Repo, cfg: Config) -> Check:
    try:
        board = tickets.load(repo.root / cfg.tickets.root)
    except ChargehandError as e:
        return Check("tickets", "error", str(e))
    problems = [
        *board.warnings,
        *(f"dependency cycle: {' -> '.join((*c, c[0]))}" for c in board.cycles),
    ]
    if problems:
        return Check("tickets", "warn", "; ".join(problems))
    features = len({ticket.feature for ticket in board.tickets})
    if not board.tickets:
        return Check("tickets", "warn", f"no tickets under {cfg.tickets.root}/<feature>/issues/")
    return Check(
        "tickets", "ok", f"{_count(len(board.tickets), 'ticket')} in {_count(features, 'feature')}"
    )


def _integration(repo: Repo, cfg: Config) -> Check:
    prefix = f"refs/heads/{cfg.integration.branch_prefix}/integration/"
    checked = {
        ref: where
        for ref, where in gitx.checked_out_branches(repo.root).items()
        if ref.startswith(prefix)
    }
    if checked:
        listed = ", ".join(
            f"{ref.removeprefix('refs/heads/')} in {where}" for ref, where in checked.items()
        )
        return Check(
            "integration", "error", f"checked out, so dispatch and accept refuse: {listed}"
        )
    return Check("integration", "ok", "no integration branch is checked out")


def _tdd_skill(repo: Repo, cfg: Config) -> Check:
    """The skill where workers start (§6.2): a ticketed feature's integration branch, or
    `[integration] base` for a feature without one. A worker gets a clone of that commit,
    so a copy that's only in the working tree never reaches it.
    """
    base = cfg.integration.base
    start = gitx.commit_of(repo.root, base)
    if start is None:
        return Check("tdd skill", "warn", f"[integration] base {base!r} names no commit")
    starts = {base: start}
    for feature in sorted(_features(repo, cfg)):
        branch = f"{cfg.integration.branch_prefix}/integration/{feature}"
        if (head := gitx.commit_of(repo.root, f"refs/heads/{branch}")) is not None:
            starts[branch] = head
    missing = [
        name
        for name, commit in starts.items()
        if gitx.rev_parse(repo.root, f"{commit}:{TDD_SKILL.as_posix()}") is None
    ]
    if not missing:
        return Check("tdd skill", "ok", f"{TDD_SKILL} on {', '.join(starts)}")
    why = (
        "workers get a clone, so the copy in the working tree doesn't reach them"
        if (repo.root / TDD_SKILL).is_file()
        else "the brief tells workers to follow it when it's there"
    )
    return Check(
        "tdd skill",
        "warn",
        f"{TDD_SKILL} isn't on {', '.join(missing)}, where workers start; {why}",
    )


def _features(repo: Repo, cfg: Config) -> set[str]:
    try:
        board = tickets.load(repo.root / cfg.tickets.root)
    except ChargehandError:
        return set()  # the tickets check reports it
    return {ticket.feature for ticket in board.tickets}


def _live(cfg: Config, agent: Agent, mode: str, stop: proc.Stop) -> Check:
    """One real agy prompt in the worker's sandbox, with its bus. It spends a little quota."""
    name = "live" if agent.name == WORKER_AGENT else f"live {agent.name}"
    try:
        prefix, binary_dirs = adapter.resolve_binary(agent.binary)
    except ChargehandError as e:
        return Check(name, "error", str(e))
    argv = [*prefix, "-p", LIVE_PROMPT, "--output-format", "json", "--print-timeout", "2m"]
    address = sandbox.session_bus() if mode == "bwrap" else None
    fds: list[int] = []
    guard = None
    with tempfile.TemporaryDirectory(prefix="chargehand-doctor-") as tmp:
        workdir = Path(tmp)
        try:
            guard = _locked_guard(cfg, agent, mode, fds)
            if guard is None:
                return Check(name, "warn", BUSY)
            with sandbox.worker_bus(address) as bus:
                worker = sandbox.Worker(
                    binary_dirs, bus=bus, state_dirs=agent.state_dirs, guard=guard
                )
                command = sandbox.wrap(mode, cfg.sandbox, argv, workdir, worker)
                env = adapter.worker_env(cfg, "doctor", agent)
                done = _capture(command, workdir, env, LIVE_TIMEOUT, stop)
        except StoppedError:
            raise
        except ChargehandError as e:
            return Check(name, "error", str(e))
        finally:
            left = _left(guard, fds)
    if left:
        return Check(name, "error", left)
    try:
        envelope = json.loads("\n".join(done.stdout))
    except ValueError:
        envelope = None
    if not isinstance(envelope, dict):
        envelope = {}
    response = str(envelope.get("response") or "")
    if (
        done.finished.returncode == 0
        and envelope.get("status") == "SUCCESS"
        and "ok" in response.lower()
    ):
        tokens = (envelope.get("usage") or {}).get("total_tokens")
        return Check(
            name, "ok", f"agy answered {response.strip()!r} in {mode} mode ({tokens} tokens)"
        )
    said = f"{envelope.get('error') or ''}\n" + "\n".join(done.stderr)
    if failure := _failure(agent, said):
        return Check(name, "error", failure)
    status = envelope.get("status") or f"exit {done.finished.returncode}"
    return Check(
        name, "error", f"agy didn't answer ok ({status}): {_last_line(said) or 'no output'}"
    )


def _live_agent(cfg: Config, agent: Agent, mode: str, stop: proc.Stop) -> Check:
    """One real prompt to a codex, claude, gemini or command agent, built and read by its
    adapter, in its worker's sandbox (SPEC §6.4.1). It spends a little quota or money.
    """
    name = f"live {agent.name}"
    fds: list[int] = []
    guard = None
    with tempfile.TemporaryDirectory(prefix="chargehand-doctor-") as tmp:
        run_dir = Path(tmp)
        prompt = LIVE_PROMPT
        if agent.kind == "command":  # it answers in a file, so the prompt names it (AC10.7)
            prompt += (
                f', written to {adapter.result_file(run_dir)} as the JSON object {{"answer": "ok"}}'
            )
        brief.write(run_dir, prompt)
        ws = run_dir / paths.WS
        ws.mkdir()
        address = sandbox.session_bus() if mode == "bwrap" and adapter.wants_bus(agent) else None
        try:
            gitx.run(ws, "init", "-q")  # codex works only in a git repository
            guard = _locked_guard(cfg, agent, mode, fds)
            if guard is None:
                return Check(name, "warn", BUSY)
            with sandbox.worker_bus(address) as bus:
                command = adapter.build(cfg, "doctor", run_dir, mode, bus, agent, guard)
                done = _capture(command.argv, ws, command.env, LIVE_TIMEOUT, stop)
        except StoppedError:
            raise
        except (ChargehandError, OSError) as e:
            return Check(name, "error", str(e))
        finally:
            left = _left(guard, fds)
        reader = adapter.reader(agent)
        for line in done.stdout:
            reader.feed(line)
        result = reader.result(run_dir) or {}
    if left:
        return Check(name, "error", left)
    finished = done.finished
    if result.get("status") == "SUCCESS" and finished.returncode == 0 and not finished.killed:
        tokens = result["usage"]["total_tokens"]
        return Check(name, "ok", f"{agent.name} answered in {mode} mode ({tokens} tokens)")
    said = f"{result.get('error') or ''}\n" + "\n".join(done.stderr)
    if failure := _failure(agent, said):
        if failure.startswith("auth") and agent.kind in adapter.BWRAP_ONLY and not agent.keyring:
            failure += (
                f"; if {agent.name} signs in through the OS keyring, set keyring = true in "
                f"[agents.{agent.name}], which lets its worker read every unlocked keyring item"
            )
        return Check(name, "error", failure)
    status = result.get("status") or f"exit {finished.returncode}"
    return Check(
        name, "error", f"{agent.name} didn't answer ({status}): {_last_line(said) or 'no output'}"
    )


BUSY = (
    "not run: another run's worker can write where this one's would; run doctor --live "
    "again once it has ended"
)


def _locked_guard(cfg: Config, agent: Agent, mode: str, fds: list[int]) -> sandbox.Guard | None:
    """The live prompt's guard, worked out under the locks its agent's runs take, which
    `fds` holds until the check after the prompt (SPEC §6.5). None while a run holds one:
    the prompt would check what that run's worker left, or hand its own to that run."""
    if mode != "bwrap":  # no guard, and nothing checked after the prompt
        return sandbox.Guard()
    return sandbox.hold(lambda: adapter.guarded(cfg, agent), agent.state_dirs, fds, lambda: False)


def _left(guard: sandbox.Guard | None, fds: list[int]) -> str | None:
    """What the live prompt left where its CLI would load it on the host, moved aside like
    a worker's (SPEC §6.5), or None. Then its locks go."""
    try:
        return None if guard is None else sandbox.check(guard, "doctor")
    finally:
        sandbox.unlock(fds)


def _failure(agent: Agent, said: str) -> str | None:
    """`auth: ...` or `quota: ...` when the agent's patterns find one in what it said."""
    for kind, patterns in (("auth", agent.auth_patterns), ("quota", agent.quota_patterns)):
        if any(re.search(pattern, said) for pattern in patterns):
            return f"{kind}: {_last_line(said)}"
    return None


def _last_line(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""
