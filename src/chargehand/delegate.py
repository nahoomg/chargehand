"""One agent run outside a ticket's run (SPEC §6.10): asks (AC11.4, AC11.5) and the
advisory cross-review (AC11.6).

Both run the agent the way a run's worker runs: its adapter's command, the sandbox and
its guard (§6.5), the watchdog, and the classifier, against their own result schema.
Neither has setup commands or gates, and nothing either writes reaches the main repo.
"""

import collections.abc
import contextlib
import json
import os
import re
import secrets
import shutil
import signal
import sys
import time
import traceback
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from chargehand import (
    adapter,
    brief,
    classify,
    config,
    cooldown,
    gitx,
    paths,
    proc,
    sandbox,
    state,
    workspace,
)
from chargehand.config import Agent, Config
from chargehand.errors import ChargehandError, NotFoundError, ProcError, RefusedError, UsageError
from chargehand.paths import Repo

LOCK_POLL = 0.5  # seconds between tries for state directories another worker has locked
STDERR_TAIL = 1 << 20  # bytes at the end of stderr.log that the classifier reads


@dataclass(frozen=True)
class Once:
    outcome: classify.Outcome
    result: dict | None


def locked_guard(
    stack: contextlib.ExitStack,
    cfg: Config,
    agent: Agent,
    mode: str,
    canceled: collections.abc.Callable[[], bool],
    log: collections.abc.Callable[[str], None],
    repo: Repo,
    run_id: str,
) -> sandbox.Guard | None:
    """What the worker's sandbox keeps from it (SPEC §6.5), worked out under the locks of
    sandbox.lock_modes, which `stack` holds until the worker's config check is done. So
    no other worker starts with config this one left, or checks it as its own. None if
    `canceled` turned true while another worker held them.
    """
    if mode != "bwrap":  # no guard, and nothing checked after the worker
        return sandbox.Guard()
    fds: list[int] = []
    stack.callback(sandbox.unlock, fds)
    waited = False

    def wait() -> bool:
        nonlocal waited
        if canceled():
            return False
        if not waited:
            log("waiting for another run's worker, which can write where this one can")
            waited = True
        time.sleep(LOCK_POLL)
        return True

    return sandbox.hold(
        lambda: adapter.guarded(cfg, agent),
        agent.state_dirs,
        fds,
        wait,
        lambda held: late_checks(repo, run_id, held, log),
    )


def record_guard(record: Path, guard: sandbox.Guard) -> None:
    """Record the worker's guard before it starts, for left_config and late_checks should
    this process die before the check after the worker (SPEC §6.5)."""
    if guard.watched or guard.pinned:
        state.write_json(record, sandbox.guard_record(guard))


def late_checks(
    repo: Repo,
    run_id: str,
    held: collections.abc.Mapping[Path, int],
    log: collections.abc.Callable[[str], None],
) -> None:
    """Run the config check after the worker of each other run or ask whose recorded guard
    the locks `held` own (sandbox.owns): its supervisor was lost before it ran the check
    (SPEC §6.5). This runs before `run_id` works out its own guard, so its worker never
    starts with what that worker left as config the human made. What the check finds
    replaces the record, for left_config to report.
    """
    records = [*repo.runs_dir.glob(f"*/{paths.GUARD}"), *asks_dir(repo).glob(f"*/{paths.GUARD}")]
    for record in sorted(records):
        lost = record.parent.name
        if lost == run_id or not (paths.RUN_ID.fullmatch(lost) or ASK_ID.fullmatch(lost)):
            continue
        try:
            guard = sandbox.guard_from(json.loads(record.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue  # gone, checked already, or bad, which left_config reports
        if not sandbox.owns(held, guard):
            continue  # its supervisor may still hold its locks
        # Its worker dies with its supervisor, but may outlive it by a moment.
        with contextlib.suppress(ChargehandError, OSError):
            if record.parent.parent == repo.runs_dir:
                pgid = state.read_run(record.parent).worker_pgid
            else:
                pgid = _load(record.parent).get("worker_pgid")
            if isinstance(pgid, int):
                proc.kill_marked_group(pgid, "CHARGEHAND_RUN_ID", lost)
        found = sandbox.check(guard, lost)
        ran = found or "it found nothing"
        log(f"{lost} lost its supervisor before its config check, which ran here: {ran}")
        try:
            if found:
                state.write_json(record, {"found": found, "by": run_id})
            else:
                record.unlink(missing_ok=True)
        except OSError as e:
            log(f"couldn't record that: {e}")


def planted(
    command: adapter.WorkerCommand,
    run_id: str,
    log: collections.abc.Callable[[str], None],
    record: Path,
) -> str | None:
    """Why the work fails if the worker created config its CLI would load on the host, or
    replaced a symlink on the way to it, else None. What it left is moved aside, and the
    symlink put back (SPEC §6.5). Then the guard's `record` goes: the check has run."""
    why = sandbox.check(command.guard, run_id)
    if why:
        log(why)
    record.unlink(missing_ok=True)
    return why


CHECK_WAITS = "its worker's config check waits for other runs' workers to finish"


def left_config(work: Path, quiet: bool = False) -> str | None:
    """The config check after the worker of the run or ask at `work`, whose supervisor was
    lost before it ran it (SPEC §6.5), if one is pending: what it found, or why it couldn't
    run, or None.

    It runs late, so it can't tell what the worker left from what someone made since: like
    the supervisor's check, it moves aside whatever stands where the worker could have
    left config, but it leaves the run's state and reason alone. It runs only while no
    other run's worker can write there, since a run that started after the supervisor was
    lost may be using what this worker left. Until then it waits, and says so unless
    `quiet`.
    """
    record, run_id = work / paths.GUARD, work.name
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("found"), str):
            # Another run's supervisor ran the check first, when it took the locks.
            record.unlink(missing_ok=True)
            by = data.get("by") or "another run"
            return f"its worker's config, checked late by {by}: {data['found']}"
        guard = sandbox.guard_from(data)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        record.unlink(missing_ok=True)
        return f"its worker's config check can't run: {e}"
    try:
        held = sandbox.lock(sandbox.lock_modes(guard, guard.writable))
    except ChargehandError as e:
        record.unlink(missing_ok=True)
        return f"its worker's config check can't run: {e}"
    if held is None:
        return None if quiet else CHECK_WAITS
    try:
        found = sandbox.check(guard, run_id)
    finally:
        sandbox.unlock(held)
    record.unlink(missing_ok=True)
    return None if found is None else f"its worker's config, checked late: {found}"


def run_once(
    repo: Repo,
    cfg: Config,
    agent: Agent,
    mode: str,
    work: Path,
    run_id: str,
    brief_text: str,
    schema: dict,
    *,
    canceled: collections.abc.Callable[[], bool],
    log: collections.abc.Callable[[str], None],
    on_start: collections.abc.Callable[[int], None] | None = None,
    record: Path | None = None,
) -> Once:
    """Run `agent` once in `work/ws` with `brief_text`, and classify what it answered
    against `schema` (SPEC §6.3). A quota outcome starts its account's cooldown (AC6.1).
    `work` gets brief.md, schema.json, events.ndjson, stderr.log and result.json, and
    `record` (by default `work`'s guard.json) the worker's guard while it runs.
    """
    (work / paths.BRIEF).write_text(brief_text, encoding="utf-8")
    (work / paths.SCHEMA).write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
    record = record or work / paths.GUARD
    reader = adapter.reader(agent)
    address = sandbox.session_bus() if mode == "bwrap" and adapter.wants_bus(agent) else None
    with contextlib.ExitStack() as stack:
        try:
            guard = locked_guard(stack, cfg, agent, mode, canceled, log, repo, run_id)
            if guard is None:
                return Once(
                    classify.Outcome("canceled", "canceled before the worker started"), None
                )
            bus = stack.enter_context(
                sandbox.worker_bus(address, log_path=work / paths.SUPERVISOR_LOG)
            )
            command = adapter.build(cfg, run_id, work, mode, bus, agent, guard)
            record_guard(record, guard)
        except (ChargehandError, OSError) as e:
            return Once(classify.Outcome("worker_error", f"can't start the worker: {e}"), None)
        events = stack.enter_context((work / paths.EVENTS).open("a", encoding="utf-8"))
        errors = stack.enter_context((work / paths.STDERR).open("a", encoding="utf-8"))

        def on_stdout(line: str) -> None:
            events.write(line + "\n")
            events.flush()
            reader.feed(line)

        def on_stderr(line: str) -> None:
            errors.write(line + "\n")
            errors.flush()

        log(f"{agent.name} worker in {mode} mode: {command.argv[0]}")
        try:
            finished = proc.run_streaming(
                command.argv,
                cwd=work / paths.WS,
                env=command.env,
                stdin=command.stdin,
                input_text=command.input_text,
                on_stdout=on_stdout,
                on_stderr=on_stderr,
                hard_timeout=agent.hard_timeout,
                stall_timeout=agent.stall_timeout,
                canceled=canceled,
                on_start=on_start,
            )
            log(f"worker exited {finished.returncode} after {finished.seconds:.1f}s")
        except ProcError as e:  # it couldn't start, or its group wouldn't die
            failure = str(e)
        else:
            failure = None
        finally:  # however the worker ended, a stop signal included
            why = planted(command, run_id, log, record)
    if failure is not None:
        return Once(classify.Outcome("worker_error", classify.one_line(why or failure)), None)
    if why:
        return Once(classify.Outcome("worker_error", classify.one_line(why)), None)
    result = reader.result(work)
    if result is not None:
        state.write_json(work / paths.RESULT, result)
    stderr = _tail(work / paths.STDERR, STDERR_TAIL)
    outcome = classify.classify(
        canceled=finished.killed == "cancel",
        killed=finished.killed,
        returncode=finished.returncode,
        result=result,
        stderr=stderr,
        worker=agent,
        schema=schema,
    )
    if outcome.reason == "quota":
        error = str(result.get("error") or "") if result is not None else ""
        account = config.account_of(agent)
        ends = cooldown.start(repo, f"{error}\n{stderr}", account=account, lock_timeout=600.0)
        log(f"quota: dispatch waits for {account} until {ends}")
    return Once(outcome, result)


def unavailable(cfg: Config, agent: Agent, mode: str, repo: Repo) -> str | None:
    """Why `agent` can't run now, apart from its slots: a cooldown, a missing key, or
    scoped mode for codex and gemini (AC6.1, AC10.5, AC10.6). None when it can."""
    if (ends := cooldown.until(repo, account=config.account_of(agent))) is not None:
        return f"a quota cooldown for {agent.name} runs until {ends}"
    if agent.auth == "api_key" and not os.environ.get(agent.api_key_env):
        return f"{agent.name} signs in with an API key, but {agent.api_key_env} isn't set"
    if agent.kind in adapter.BWRAP_ONLY and mode != "bwrap":
        return (
            f"{agent.name} is a {agent.kind} agent, which needs bwrap mode, but the mode is scoped"
        )
    return None


def final_answer(agent: Agent, work: Path, fields: str) -> str:
    """The brief's last section: how this kind gives its answer, then the fields."""
    return brief.final_answer(agent.kind, adapter.result_file(work)) + "\n" + fields


def _tail(path: Path, size: int) -> str:
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - size))
            return f.read().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def _remove(path: Path) -> None:
    if path.is_symlink():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path, ignore_errors=True)


# --- Cross-review (AC11.6) ---------------------------------------------------------------

REVIEW_DIR = "review"
ADVICE_NOTES = "advice.md"
DIFF_LINES = 2000
REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "verdict", "notes"],
    "properties": {
        "status": {"type": "string", "enum": ["done", "blocked"]},
        "verdict": {"type": "string", "enum": ["approve", "changes"]},
        "notes": {"type": "string"},
        "blocked_reason": {"type": "string"},
    },
}
REVIEW_FIELDS = """\
- status: "done", or "blocked" if you can't review it
- verdict: "approve" when the change does what the ticket asks, safely and with tests; else "changes"
- notes: what you found, most important first, with paths and lines"""  # noqa: E501

REVIEW_TEMPLATE = """\
You are a code reviewer. Another agent made the change below for one ticket. Review it; don't change anything.
This checkout is at the change's head. Run `git diff {base} HEAD` to see the change, and read any file you need.
Don't edit, commit, push, or change git config. Nothing you write is kept.

## Ticket {ticket}
{ticket_body}

## Change to review
{diff}

## Final answer
{final_answer}
"""  # noqa: E501


def remove_review_clone(run_dir: Path) -> None:
    """Remove a cross-review's throwaway clone that a lost supervisor left (AC11.6)."""
    _remove(run_dir / REVIEW_DIR)


def cross_review(
    repo: Repo,
    cfg: Config,
    run: state.Run,
    mode: str,
    *,
    canceled: collections.abc.Callable[[], bool],
    log: collections.abc.Callable[[str], None],
) -> dict | None:
    """The review agent's advice on a run whose gates passed (AC11.6), or None when there
    is no review agent, the run is its own, or the run was canceled meanwhile."""
    name = cfg.review.agent
    if not name or name == (run.agent or config.WORKER_AGENT):
        return None
    reviewer = adapter.agent_named(cfg, name)
    run_dir = repo.run_dir(run.run_id)

    def advice(verdict: str, detail: str | None) -> dict:
        return {"verdict": verdict, "reviewer": name, "at": state.now(), "detail": detail}

    if (why := unavailable(cfg, reviewer, mode, repo)) is not None:
        log(f"no cross-review: {why}")
        return advice("none", why)
    work = run_dir / REVIEW_DIR
    _remove(work)
    work.mkdir()
    try:
        head = gitx.rev_parse(repo.root, run.run_ref) or run.base_sha
        workspace.create(repo, work, f"{cfg.integration.branch_prefix}/review/{run.run_id}", head)
        diff = gitx.diff_patch(repo.root, run.base_sha, head, ())
        lines = diff.splitlines()
        if len(lines) > DIFF_LINES:
            diff = "\n".join(lines[:DIFF_LINES]) + f"\n[... {len(lines) - DIFF_LINES} more lines]"
        ticket_path = repo.root / run.ticket_path
        try:
            body = ticket_path.read_text(encoding="utf-8", errors="replace").rstrip()
        except OSError:
            body = f"(the ticket file {run.ticket_path} can't be read)"
        values = {
            "base": run.base_sha,
            "ticket": run.ticket,
            "ticket_body": body,
            "diff": f"```diff\n{diff.rstrip()}\n```",
            "final_answer": final_answer(reviewer, work, REVIEW_FIELDS),
        }
        text = re.sub(r"\{(\w+)\}", lambda m: values[m[1]], REVIEW_TEMPLATE)
        log(f"cross-review by {name}")

        def started(pgid: int) -> None:  # so a lost supervisor's cleanup stops it (AC3.7)
            state.record(
                repo, run.run_id, expect=frozenset({"gating"}), lock_timeout=600.0,
                worker_pgid=pgid,
            )  # fmt: skip

        once = run_once(
            repo, cfg, reviewer, mode, work, run.run_id, text, REVIEW_SCHEMA,
            canceled=canceled, log=log, on_start=started,
            record=repo.run_dir(run.run_id) / paths.GUARD,  # reap_lost looks there
        )  # fmt: skip
    except (ChargehandError, OSError) as e:
        return advice("none", classify.one_line(f"the cross-review couldn't start: {e}"))
    finally:
        _remove(work)
    if once.outcome.reason == "canceled":
        return None
    if once.outcome.reason is not None:
        return advice("none", f"{once.outcome.reason}: {once.outcome.detail}")
    output = once.outcome.output or {}
    (run_dir / ADVICE_NOTES).write_text(str(output.get("notes", "")), encoding="utf-8")
    return advice(str(output["verdict"]), None)


# --- Asks (AC11.4, AC11.5) ---------------------------------------------------------------

ASKS = "asks"
ASK_JSON = "ask.json"
ANSWER = "answer.md"
INPUTS = "in"
RUNNER_LOG = "runner.log"
ASK_ID = re.compile(r"\d{8}T\d{6}-[0-9a-f]{6}")
SKILL = re.compile(r"[a-z][a-z0-9-]*")
MAX_FILES = 200
MAX_BYTES = 100 << 20
WAIT_TIMEOUT = 30 * 60  # seconds: ask --wait and answer --wait (AC11.5)
POLL = 0.25
ASK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "answer"],
    "properties": {
        "status": {"type": "string", "enum": ["done", "blocked"]},
        "answer": {"type": "string"},
        "files": {"type": "array", "items": {"type": "string"}},
        "blocked_reason": {"type": "string"},
    },
}
ASK_FIELDS = """\
- status: "done", or "blocked" when something stops you
- answer: your answer to the task, in Markdown
- files: the paths of the files you wrote under out/
- blocked_reason: only when you stop"""

ASK_TEMPLATE = """\
You are working alone on one task in this repository checkout. Nobody can answer questions during this run.

## Task
{task}

## Inputs
{inputs}

## How to work
- Write every file you make under out/ in this checkout. Only files under out/ are kept.
- Don't commit, push, stash, or change git config or remotes. Nothing else you change is kept.
- Never add secrets, tokens or keys to your answer or your files.

## Final answer
{final_answer}
"""  # noqa: E501


@dataclass(frozen=True)
class Ask:
    ask_id: str
    skill: str
    agent: str
    state: str  # running, done or failed
    reason: str | None
    detail: str | None
    dir: Path
    answer: Path | None
    files: list[Path]

    def to_json(self) -> dict:
        return {
            "ask": self.ask_id,
            "skill": self.skill,
            "agent": self.agent,
            "state": self.state,
            "reason": self.reason,
            "detail": self.detail,
            "dir": str(self.dir),
            "answer": None if self.answer is None else str(self.answer),
            "files": [str(path) for path in self.files],
        }


def running(repo: Repo) -> list[tuple[str, str]]:
    """The id and agent of each running ask: each takes its agent's slot (AC11.4)."""
    return [(ask.ask_id, ask.agent) for ask in _all(repo) if ask.state == "running"]


def asks_dir(repo: Repo) -> Path:
    return repo.state_root / ASKS


def ask_dir(repo: Repo, ask_id: str) -> Path:
    if not ASK_ID.fullmatch(ask_id):
        raise UsageError(f"not an ask id: {ask_id!r}")
    return asks_dir(repo) / ask_id


def start(
    repo: Repo,
    cfg: Config,
    skill: str,
    task: str,
    inputs: collections.abc.Sequence[Path],
    agent_name: str | None,
) -> Ask:
    """Make an ask and start its runner (AC11.4). Returns the ask as it is now."""
    from chargehand import runs  # runs imports supervise, which imports this module

    if not SKILL.fullmatch(skill):
        raise UsageError(f"{skill!r} isn't a skill name like image")
    if not task.strip():
        raise UsageError("the task is empty")
    for path in inputs:
        if not path.is_file() or not os.access(path, os.R_OK):
            raise UsageError(f"the input {path} isn't a readable regular file")
        _refuse_private(cfg, repo, path)
    if agent_name is not None and cfg.agents.get(agent_name) is None:
        names = ", ".join(agent.name for agent in cfg.agents.all)
        raise UsageError(f"no agent {agent_name!r} in chargehand.toml; its agents: {names}")
    choice = sandbox.choose(cfg.sandbox)
    with state.locked(repo):
        runs.reap_lost(repo)
        reap(repo)
        all_runs, _ = state.load_runs(repo)
        active = runs.active_work(repo, all_runs)
        if agent_name is None:
            agent = runs.route(repo, cfg, skill, [name for _, name in active], what="the ask")
        else:
            agent = adapter.agent_named(cfg, agent_name)
        runs.refuse_agent(cfg, agent, choice, active)
        if (ends := cooldown.until(repo, account=config.account_of(agent))) is not None:
            raise RefusedError(f"a quota cooldown for {agent.name} runs until {ends}")
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        ask_id = f"{stamp}-{secrets.token_hex(3)}"
        where = ask_dir(repo, ask_id)
        start_sha = gitx.commit_of(repo.root, cfg.integration.base)
        if start_sha is None:
            raise ChargehandError(f"[integration] base {cfg.integration.base!r} names no commit")
        where.mkdir(parents=True)
        try:
            record = {
                "schema": 1,
                "ask": ask_id,
                "skill": skill,
                "agent": agent.name,
                "task": task,
                "state": "running",
                "reason": None,
                "detail": None,
                "sandbox": choice.mode,
                "created_at": state.now(),
                "ended_at": None,
                "runner_pid": None,
                "worker_pgid": None,
                "answer": None,
                "files": [],
            }
            state.write_json(where / ASK_JSON, record)
            ws = workspace.create(
                repo, where, f"{cfg.integration.branch_prefix}/ask/{ask_id}", start_sha
            )
            if (ws / INPUTS).is_symlink() or (ws / INPUTS).is_file():
                (ws / INPUTS).unlink()  # a tracked link must not take the copies elsewhere
            for path in inputs:
                for target in (where / INPUTS, ws / INPUTS):
                    target.mkdir(exist_ok=True)
                    shutil.copyfile(path, _free_name(target, path.name))
            argv = [sys.executable, "-m", "chargehand", "_ask", ask_id, "--repo", str(repo.root)]
            pid = proc.spawn_detached(argv, cwd=where, log_path=where / RUNNER_LOG)
            record["runner_pid"] = pid
            state.write_json(where / ASK_JSON, record)
        except BaseException:
            shutil.rmtree(where, ignore_errors=True)
            raise
    return read(repo, ask_id, reap_lost=False)


def _refuse_private(cfg: Config, repo: Repo, path: Path) -> None:
    """Refuse an input inside an agent's state directory, the state root, `~/.ssh` or
    `~/.gnupg`: Chargehand never copies a provider's credentials or files (SPEC §7)."""
    real = path.resolve()
    home = Path.home()
    private = [repo.state_root, home / ".ssh", home / ".gnupg", home / ".config/gh"]
    private += [d for agent in cfg.agents.all for d in agent.state_dirs]
    private.append(cfg.sandbox.agy_state_dir.parent)  # ~/.gemini, with agy's sign-in
    for place in private:
        place = place.resolve()
        if real == place or place in real.parents:
            raise UsageError(f"the input {path} is inside {place}, which Chargehand never copies")


def _free_name(directory: Path, name: str) -> Path:
    target = directory / name
    stem, suffix, n = target.stem, target.suffix, 1
    while target.exists():
        n += 1
        target = directory / f"{stem}-{n}{suffix}"
    return target


def _load(where: Path) -> dict:
    try:
        found = json.loads((where / ASK_JSON).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise NotFoundError(f"no ask {where.name}") from None
    except (OSError, ValueError) as e:
        raise ChargehandError(f"can't read {where / ASK_JSON}: {e}") from None
    if not isinstance(found, dict):
        raise ChargehandError(f"{where / ASK_JSON} isn't a JSON object")
    return found


def _ask(where: Path, record: dict) -> Ask:
    answer = record.get("answer")
    return Ask(
        ask_id=str(record.get("ask")),
        skill=str(record.get("skill")),
        agent=str(record.get("agent")),
        state=str(record.get("state")),
        reason=record.get("reason"),
        detail=record.get("detail"),
        dir=where,
        answer=where / answer if isinstance(answer, str) else None,
        files=[where / name for name in record.get("files") or [] if isinstance(name, str)],
    )


def _all(repo: Repo) -> list[Ask]:
    found = []
    try:
        entries = sorted(asks_dir(repo).iterdir())
    except FileNotFoundError:
        return []
    for where in entries:
        if ASK_ID.fullmatch(where.name):
            with contextlib.suppress(ChargehandError):
                found.append(_ask(where, _load(where)))
    return found


def _runner_alive(record: dict) -> bool:
    pid = record.get("runner_pid")
    if not isinstance(pid, int) or not proc.alive(pid):
        return False
    args = proc.command_line(pid)
    if args == []:
        found = proc.info(pid)
        return found is not None and found.sid == pid
    return args is not None and "_ask" in args and str(record.get("ask")) in args


def reap(repo: Repo) -> None:
    """Mark each running ask whose runner is gone failed, reason supervisor_lost (AC11.5).
    The caller holds the state-root lock."""
    for ask in _all(repo):
        if ask.state != "running":
            # A lost ask's config check that had to wait may run now (SPEC §6.5).
            if (left := left_config(ask.dir, quiet=True)) is not None:
                record = _load(ask.dir)
                record["detail"] = f"{record.get('detail')}; {left}"
                state.write_json(ask.dir / ASK_JSON, record)
            continue
        record = _load(ask.dir)
        if record.get("runner_pid") is None or _runner_alive(record):
            continue  # start() records the PID under the lock this caller holds
        if isinstance(pgid := record.get("worker_pgid"), int):
            proc.kill_marked_group(pgid, "CHARGEHAND_RUN_ID", ask.ask_id)
        detail = f"its runner {record.get('runner_pid')} is gone"
        if (left := left_config(ask.dir)) is not None:
            detail += f"; {left}"
        record.update(
            state="failed",
            reason="supervisor_lost",
            detail=detail,
            ended_at=state.now(),
        )
        state.write_json(ask.dir / ASK_JSON, record)
        _remove(ask.dir / paths.WS)


def read(repo: Repo, ask_id: str, *, reap_lost: bool = True) -> Ask:
    where = ask_dir(repo, ask_id)
    _load(where)  # NotFoundError first
    if reap_lost:
        with state.locked(repo):
            reap(repo)
    return _ask(where, _load(where))


def wait(repo: Repo, ask_id: str, timeout: float) -> tuple[Ask, bool]:
    """The ask once it has ended, or as it is when `timeout` passes (then True)."""
    deadline = time.monotonic() + timeout
    while True:
        ask = read(repo, ask_id)
        if ask.state != "running":
            return ask, False
        if time.monotonic() >= deadline:
            return ask, True
        time.sleep(min(POLL, max(0.0, deadline - time.monotonic())))


class _Stopped(Exception):
    pass


def _log(message: str) -> None:
    print(f"{state.now()} {message}", file=sys.stderr, flush=True)


def main(repo: Repo, ask_id: str) -> int:
    """The `_ask` command: run one ask to its end (SPEC §6.10)."""

    def stop(signum: int, _frame: object) -> None:
        signal.signal(signum, signal.SIG_IGN)
        raise _Stopped(signal.Signals(signum).name)

    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(signum, stop)
    where = ask_dir(repo, ask_id)
    try:
        _run(repo, where)
    except _Stopped as e:
        _remove(where / paths.WS)
        _end(repo, where, "failed", "supervisor_lost", f"the runner got {e}")
        return 1
    except Exception as e:
        _log(traceback.format_exc())
        _remove(where / paths.WS)
        _end(repo, where, "failed", "supervisor_lost", classify.one_line(f"runner error: {e}"))
        return 1
    return 0


def _run(repo: Repo, where: Path) -> None:
    record = _load(where)
    if record.get("state") != "running":
        return
    cfg = config.load(repo.root)
    agent = adapter.agent_named(cfg, str(record["agent"]))
    mode = str(record.get("sandbox") or sandbox.choose(cfg.sandbox).mode)
    ws = where / paths.WS
    names = sorted(p.name for p in (ws / INPUTS).iterdir()) if (ws / INPUTS).is_dir() else []
    values = {
        "task": str(record["task"]).strip(),
        "inputs": "\n".join(f"- in/{name}" for name in names) or "None.",
        "final_answer": final_answer(agent, where, ASK_FIELDS),
    }
    text = re.sub(r"\{(\w+)\}", lambda m: values[m[1]], ASK_TEMPLATE)
    once = run_once(
        repo, cfg, agent, mode, where, str(record["ask"]), text, ASK_SCHEMA,
        canceled=lambda: False, log=_log, on_start=lambda pgid: _record(repo, where, pgid),
    )  # fmt: skip
    files, skipped = _copy_out(ws / paths.OUT, where / paths.OUT)
    output = once.outcome.output or {}
    answer = output.get("answer") if isinstance(output.get("answer"), str) else None
    if answer is None and once.outcome.reason is not None:
        answer = f"No answer: {once.outcome.reason}: {once.outcome.detail}"
    notes = ""
    if skipped:
        notes = "\n\n## Notes\n" + "".join(f"- not kept: {line}\n" for line in skipped)
    if answer is not None or notes:
        (where / ANSWER).write_text((answer or "") + notes, encoding="utf-8")
    _remove(ws)
    to = "done" if once.outcome.reason is None else "failed"
    _end(
        repo,
        where,
        to,
        once.outcome.reason,
        once.outcome.detail,
        answer=ANSWER if (where / ANSWER).exists() else None,
        files=[str(path.relative_to(where)) for path in files],
        usage=classify.usage(once.result),
    )


def _record(repo: Repo, where: Path, pgid: int) -> None:
    """Note the worker's process group, so a lost runner's worker can be stopped."""
    with state.locked(repo, timeout=600.0):
        record = _load(where)
        record["worker_pgid"] = pgid
        state.write_json(where / ASK_JSON, record)


def _copy_out(source: Path, target: Path) -> tuple[list[Path], list[str]]:
    """Copy the regular files under `source` to `target` (AC11.5): no links, no special
    files, at most MAX_FILES files and MAX_BYTES bytes. Returns what was copied, and a line
    for each thing left out."""
    copied: list[Path] = []
    skipped: list[str] = []
    if source.is_symlink() or not source.is_dir():
        if source.is_symlink():
            skipped.append("out/ is a link")
        return copied, skipped
    total = 0
    for root, dirs, names in os.walk(source, followlinks=False):
        here = Path(root)
        for name in sorted(dirs):
            if (here / name).is_symlink():
                skipped.append(f"{(here / name).relative_to(source.parent)} (a link)")
        for name in sorted(names):
            path = here / name
            shown = path.relative_to(source.parent)
            if path.is_symlink() or not path.is_file():
                skipped.append(f"{shown} (not a regular file)")
                continue
            size = path.stat().st_size
            if len(copied) >= MAX_FILES or total + size > MAX_BYTES:
                skipped.append(f"{shown} (over the limit of {MAX_FILES} files and 100 MiB)")
                continue
            dest = target / path.relative_to(source)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest)
            copied.append(dest)
            total += size
    return copied, skipped


def _end(
    repo: Repo, where: Path, to: str, reason: str | None, detail: str | None, **changes: object
) -> None:
    _log(f"{to}" + (f" ({reason})" if reason else "") + (f": {detail}" if detail else ""))
    with state.locked(repo, timeout=600.0):
        record = _load(where)
        if record.get("state") != "running":
            return
        record.update(state=to, reason=reason, detail=detail, ended_at=state.now(), **changes)
        state.write_json(where / ASK_JSON, record)
