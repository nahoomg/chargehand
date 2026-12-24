"""The supervisor: drives one run to its end, detached from the CLI (SPEC §5, §6.3).

`dispatch` starts it as `python -m chargehand _supervise <run-id> --repo <path>` in a new
session, with its output going to supervisor.log. It marks the run running, runs the
setup commands and the worker under the watchdog, fetches the branch back, classifies
the outcome and runs the gates.
"""

import collections
import contextlib
import json
import os
import signal
import sys
import time
import traceback
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from chargehand import (
    adapter,
    brief,
    classify,
    config,
    cooldown,
    gates,
    paths,
    proc,
    sandbox,
    state,
    workspace,
)
from chargehand.config import Agent, Config, format_duration
from chargehand.errors import ChargehandError, ProcError
from chargehand.paths import Repo

# The supervisor waits longer for the lock than a CLI command does: a dispatch cloning a
# large repository holds it for a while, and giving up would lose the run's outcome.
LOCK_TIMEOUT = 600.0
SETUP_TAIL = 200  # lines of a failing setup command's output kept for the feedback
STDERR_TAIL = 1 << 20  # bytes at the end of stderr.log that the classifier reads
LOCK_POLL = 0.5  # seconds between tries for state directories another run has locked


def spawn(repo: Repo, run_id: str) -> int:
    """Start the supervisor for `run_id`, detached, and return its PID (SPEC §5)."""
    run_dir = repo.run_dir(run_id)
    argv = [sys.executable, "-m", "chargehand", "_supervise", run_id, "--repo", str(repo.root)]
    return proc.spawn_detached(argv, cwd=run_dir, log_path=run_dir / paths.SUPERVISOR_LOG)


def is_alive(run: state.Run) -> bool:
    """True while the run's supervisor is running (SPEC §6.3, lost supervisors).

    The process must exist, not be a zombie, and have `_supervise <run-id>` in its command
    line, so a reused PID doesn't pass. Just after exec its command line can be empty for
    a moment; a session leader in that state counts as alive.
    """
    pid = run.supervisor_pid
    if pid is None or not proc.alive(pid):
        return False
    args = proc.command_line(pid)
    if args == []:
        found = proc.info(pid)
        return found is not None and found.sid == pid
    return args is not None and "_supervise" in args and run.run_id in args


class _Stopped(Exception):
    """A signal told the supervisor to stop."""


def main(repo: Repo, run_id: str) -> int:
    """The `_supervise` command: drive `run_id` to its end. Returns the exit code.

    Whatever goes wrong, the run doesn't stay active: an error or a stop signal kills the
    worker's group and ends the run `failed` with reason `supervisor_lost` (SPEC §6.3).
    """

    def stop(signum: int, _frame: object) -> None:
        signal.signal(signum, signal.SIG_IGN)  # once is enough; let the cleanup finish
        raise _Stopped(signal.Signals(signum).name)

    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(signum, stop)
    log(f"supervisor {os.getpid()} starts {run_id}")
    supervisor = Supervisor(repo, run_id)
    try:
        supervisor.run()
    except _Stopped as e:
        give_up(repo, run_id, f"the supervisor got {e}", supervisor.left)
        return 1
    except Exception as e:
        log(traceback.format_exc())
        give_up(repo, run_id, f"supervisor error: {e}", supervisor.left)
        return 1
    log("done")
    return 0


def give_up(repo: Repo, run_id: str, detail: str, left: str | None = None) -> None:
    """Fetch an active run's branch back, then end it `failed` with reason supervisor_lost,
    or worker_error when the check after its worker found config the worker left (`left`),
    as after any worker that leaves some (SPEC §6.5).

    The worker's group is gone by now: run_streaming kills it when an error passes through.
    """
    log(detail)
    reason = "supervisor_lost"
    if left:
        detail, reason = f"{left}; {detail}", "worker_error"
    try:
        run = state.read_run(repo.run_dir(run_id))
        if run.state in state.ACTIVE_STATES:
            fetch_back_quietly(repo, run)
        state.transition(
            repo,
            run_id,
            "failed",
            reason=reason,
            detail=classify.one_line(detail),
            lock_timeout=LOCK_TIMEOUT,
        )
    except (ChargehandError, OSError) as e:  # it isn't active any more, or the disk failed
        log(f"couldn't record that: {e}")


def fetch_back_quietly(repo: Repo, run: state.Run) -> None:
    """Fetch back on a path that is failing already (AC3.5). A problem only goes in the log."""
    try:
        if workspace.fetch_back(repo, run.run_id, run.branch, run.base_sha):
            log(f"fetched {run.branch} into {run.run_ref}")
    except (ChargehandError, OSError) as e:
        log(f"couldn't fetch back: {e}")


def log(message: str) -> None:
    """One line of supervisor.log, which is this process's stderr."""
    print(f"{state.now()} {message}", file=sys.stderr, flush=True)


class Supervisor:
    def __init__(self, repo: Repo, run_id: str) -> None:
        self.repo = repo
        self.run_id = run_id
        self.run_dir = repo.run_dir(run_id)
        self.ws = self.run_dir / paths.WS
        self.left: str | None = None  # what the check after the worker found it had left

    def canceled(self) -> bool:
        """True once `cancel` has asked for this run to stop (SPEC §6.3 step 5)."""
        return (self.run_dir / paths.CANCEL).exists()

    def run(self) -> None:
        current = state.read_run(self.run_dir)
        if current.state != "preparing":
            log(f"{self.run_id} is {current.state}; nothing to do")
            return
        if self.canceled():
            self.end("canceled", detail="canceled before the worker started")
            return
        try:
            cfg = config.load(self.repo.root)
            # dispatch chose the agent and the mode, and recorded them (AC10.2, AC7.3).
            agent = adapter.agent_named(cfg, current.agent or config.WORKER_AGENT)
            # The model and effort dispatch chose, which may be the human's pick (§5.8).
            agent = replace(agent, model=current.model or agent.model)
            if current.effort is not None:
                agent = replace(agent, effort=current.effort)
            mode = current.sandbox or sandbox.choose(cfg.sandbox).mode
        except ChargehandError as e:
            self.end("failed", reason="setup_failed", detail=str(e))
            return
        current = self.move("running", started_at=state.now(), sandbox=mode)
        if self.setup(cfg, mode):
            # What the setup commands left, so only the worker is blamed for later changes.
            setup_config = workspace.git_config(self.repo, self.run_id)
            self.work(cfg, agent, current, mode, setup_config)

    def setup(self, cfg: Config, mode: str) -> bool:
        """Run the `[setup] commands` in the clone, in the run's sandbox (SPEC §6.3 step 2).
        False if the run ended.
        """
        env = adapter.base_env(cfg, self.run_id)
        for command in cfg.setup.commands:
            log(f"setup: {command}")
            tail: collections.deque[str] = collections.deque(maxlen=SETUP_TAIL)

            def keep(line: str, tail: collections.deque[str] = tail) -> None:
                tail.append(line)
                log(f"  {line}")

            finished = proc.run_streaming(
                sandbox.wrap(mode, cfg.sandbox, ["sh", "-c", command], self.ws),
                cwd=self.ws,
                env=env,
                on_stdout=keep,
                on_stderr=keep,
                hard_timeout=cfg.verify.timeout,
                canceled=self.canceled,
            )
            if finished.killed == "cancel":
                self.end("canceled", detail="canceled during setup")
                return False
            if finished.killed or finished.returncode != 0:
                if finished.killed:
                    why = (
                        f"`{command}` was still running after {format_duration(cfg.verify.timeout)}"
                    )
                else:
                    why = f"`{command}` exited {finished.returncode}"
                title = f"The setup command `{command}` failed. The end of its output:"
                evidence = [classify.Evidence(title, list(tail))]
                self.end("failed", reason="setup_failed", detail=why, evidence=evidence)
                return False
        return True

    def work(
        self,
        cfg: Config,
        agent: Agent,
        current: state.Run,
        mode: str,
        setup_config: bytes | None,
    ) -> None:
        """Run the agent's worker, fetch its branch back, classify the outcome, then gate it.

        In bwrap mode the worker's filtered session bus runs only while the worker does.
        """
        events_path, stderr_path = self.run_dir / paths.EVENTS, self.run_dir / paths.STDERR
        reader = adapter.reader(agent)
        wanted = mode == "bwrap" and adapter.wants_bus(agent)
        address = sandbox.session_bus() if wanted else None
        with contextlib.ExitStack() as stack:
            try:
                guard = self.locked_guard(stack, cfg, agent, mode)
            except (ChargehandError, OSError) as e:
                self.end("failed", reason="worker_error", detail=f"can't start the worker: {e}")
                return
            if guard is None:
                self.end("canceled", detail="canceled before the worker started")
                return
            try:
                bus = stack.enter_context(
                    sandbox.worker_bus(address, log_path=self.run_dir / paths.SUPERVISOR_LOG)
                )
                command = adapter.build(cfg, self.run_id, self.run_dir, mode, bus, agent, guard)
                if guard.watched or guard.pinned:  # for reap_lost, should this process die
                    state.write_json(self.run_dir / paths.GUARD, sandbox.guard_record(guard))
            except (ChargehandError, OSError) as e:
                self.end("failed", reason="worker_error", detail=f"can't start the worker: {e}")
                return
            events = stack.enter_context(events_path.open("a", encoding="utf-8"))
            errors = stack.enter_context(stderr_path.open("a", encoding="utf-8"))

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
                    cwd=self.ws,
                    env=command.env,
                    stdin=command.stdin,
                    input_text=command.input_text,
                    on_stdout=on_stdout,
                    on_stderr=on_stderr,
                    hard_timeout=agent.hard_timeout,
                    stall_timeout=agent.stall_timeout,
                    on_start=self.started,
                    canceled=self.canceled,
                )
                killed = f", stopped for {finished.killed}" if finished.killed else ""
                log(f"worker exited {finished.returncode}{killed} after {finished.seconds:.1f}s")
            except ProcError as e:  # it couldn't start, or its group wouldn't die
                failure = str(e)
            else:
                failure = None
            finally:
                # However the worker ended, a stop signal included, and while no other run
                # can have touched its config. main() reports what a stop left.
                self.left = self.planted(command)
            if failure is not None:
                fetch_back_quietly(self.repo, current)
                self.end("failed", reason="worker_error", detail=self.left or failure)
                return
        if self.left:
            fetch_back_quietly(self.repo, current)
            self.end("failed", reason="worker_error", detail=self.left)
            return
        result = reader.result(self.run_dir)
        if result is not None:
            state.write_json(self.run_dir / paths.RESULT, result)
        output = result.get("structured_output") if result is not None else None
        summary = output.get("summary") if isinstance(output, dict) else None
        changes = {
            "usage": classify.usage(result),
            "worker_summary": summary if isinstance(summary, str) else None,
        }
        try:  # before any git command in the clone (SPEC §6.5)
            git_changes = workspace.secure(self.repo, self.run_id, setup_config)
        except (ChargehandError, OSError) as e:
            self.end("failed", reason="worker_error", detail=str(e), **changes)
            return
        if git_changes:
            log(f"put back what the worker changed in the clone's git setup: {git_changes}")
        if workspace.fetch_back(self.repo, self.run_id, current.branch, current.base_sha):
            log(f"fetched {current.branch} into {current.run_ref}")
        stderr = _tail(stderr_path, STDERR_TAIL)
        outcome = classify.classify(
            canceled=finished.killed == "cancel",
            killed=finished.killed,
            returncode=finished.returncode,
            result=result,
            stderr=stderr,
            worker=agent,
            schema=brief.SCHEMA,
        )
        if outcome.reason == "quota":  # before the run ends, so its end shows the cooldown
            error = str(result.get("error") or "") if result is not None else ""
            text = f"{error}\n{stderr}"
            account = config.account_of(agent)
            ends = cooldown.start(self.repo, text, lock_timeout=LOCK_TIMEOUT, account=account)
            log(f"quota: dispatch waits for {account} until {ends}")
        if outcome.reason is None and self.canceled():
            outcome = classify.Outcome("canceled", "canceled after the worker finished")
        if outcome.reason == "canceled":
            self.end("canceled", detail=outcome.detail, **changes)
            return
        if outcome.reason is not None:
            self.end(
                "failed", reason=outcome.reason, detail=outcome.detail, outcome=outcome, **changes
            )
            return
        current = self.move("gating", **changes)
        self.gate(cfg, agent, current, git_changes, outcome.output)

    def locked_guard(
        self, stack: contextlib.ExitStack, cfg: Config, agent: Agent, mode: str
    ) -> sandbox.Guard | None:
        """What the worker's sandbox keeps from it (SPEC §6.5), worked out under the locks
        of sandbox.lock_modes, which `stack` holds until the run's config check is done. So
        no other run starts with config this run's worker left, or checks it as its own.
        None if the run was canceled while another run held them.
        """
        if mode != "bwrap":  # no guard, and nothing checked after the worker
            return sandbox.Guard()
        fds: list[int] = []
        stack.callback(sandbox.unlock, fds)
        waited = False

        def wait() -> bool:
            nonlocal waited
            if self.canceled():
                return False
            if not waited:
                log("waiting for another run's worker, which can write where this one can")
                waited = True
            time.sleep(LOCK_POLL)
            return True

        return sandbox.hold(
            lambda: adapter.guarded(cfg, agent), agent.state_dirs, fds, wait, self.late_checks
        )

    def late_checks(self, held: Mapping[Path, int]) -> None:
        """Run the config check after the worker of each other run whose recorded guard the
        locks `held` own (sandbox.owns): its supervisor was lost before it ran the check
        (SPEC §6.5). This runs before this run works out its own guard, so its worker never
        starts with what that worker left as config the human made. What the check finds
        replaces the record, for reap_lost to report with that run.
        """
        for record in sorted(self.repo.runs_dir.glob(f"*/{paths.GUARD}")):
            run_id = record.parent.name
            if run_id == self.run_id or not paths.RUN_ID.fullmatch(run_id):
                continue
            try:
                guard = sandbox.guard_from(json.loads(record.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue  # gone, checked already, or bad, which reap_lost reports
            if not sandbox.owns(held, guard):
                continue  # its supervisor may still hold its locks
            # Its worker dies with its supervisor, but may outlive it by a moment.
            with contextlib.suppress(ChargehandError, OSError):
                lost = state.read_run(record.parent)
                if lost.worker_pgid is not None:
                    proc.kill_marked_group(lost.worker_pgid, "CHARGEHAND_RUN_ID", run_id)
            found = sandbox.check(guard, run_id)
            ran = found or "it found nothing"
            log(f"{run_id} lost its supervisor before its config check, which ran here: {ran}")
            try:
                if found:
                    state.write_json(record, {"found": found, "by": self.run_id})
                else:
                    record.unlink(missing_ok=True)
            except OSError as e:
                log(f"couldn't record that: {e}")

    def planted(self, command: adapter.WorkerCommand) -> str | None:
        """Why the run fails if the worker created config its CLI would load on the host,
        or replaced a symlink on the way to it, else None. What it left is moved aside, and
        the symlink put back (SPEC §6.5). Then the guard's record goes: the check has run."""
        why = sandbox.check(command.guard, self.run_id)
        if why:
            log(why)
        (self.run_dir / paths.GUARD).unlink(missing_ok=True)
        return why

    def gate(
        self,
        cfg: Config,
        agent: Agent,
        current: state.Run,
        git_changes: list[str],
        output: dict | None,
    ) -> None:
        """Run the gates; the run goes to review only when none failed (AC4.6)."""
        report = gates.run_all(
            self.repo,
            current,
            cfg,
            git_changes,
            test_result=output.get("test_result") if output else None,
            canceled=self.canceled,
        )
        log(f"gates: {report.overall}")
        if self.canceled():
            self.end("canceled", detail="canceled during the gates", gates=report.overall)
        elif report.failed:
            detail = "; ".join(f"{gate.name}: {gate.detail}" for gate in report.failed)
            evidence = [
                classify.Evidence(
                    f"The {g.name} gate failed: {g.detail}. Its evidence:", g.evidence
                )
                for g in report.failed
            ]
            self.end("failed", reason="gate_failed", detail=detail, evidence=evidence, gates="fail")
        else:
            # A run on its account got through (AC6.1).
            account = config.account_of(agent)
            cooldown.clear(self.repo, lock_timeout=LOCK_TIMEOUT, account=account)
            self.move("review", gates="pass")

    def started(self, pgid: int) -> None:
        log(f"worker group {pgid}")
        state.record(
            self.repo,
            self.run_id,
            expect=frozenset({"running"}),
            lock_timeout=LOCK_TIMEOUT,
            worker_pgid=pgid,
        )

    def end(
        self,
        to: str,
        *,
        reason: str | None = None,
        detail: str | None = None,
        outcome: classify.Outcome | None = None,
        evidence: list[classify.Evidence] | None = None,
        **changes: object,
    ) -> None:
        """Write the feedback the next attempt needs, then move the run to its last state."""
        if reason in classify.FEEDBACK_REASONS:
            text = classify.feedback(
                run_id=self.run_id,
                reason=reason,
                detail=detail,
                output=outcome.output if outcome else None,
                problems=outcome.problems if outcome else (),
                evidence=evidence or (),
            )
            (self.run_dir / paths.FEEDBACK).write_text(text, encoding="utf-8")
        log(f"{to}" + (f" ({reason})" if reason else "") + (f": {detail}" if detail else ""))
        self.move(to, reason=reason, detail=detail and classify.one_line(detail), **changes)

    def move(self, to: str, **changes: object) -> state.Run:
        return state.transition(self.repo, self.run_id, to, lock_timeout=LOCK_TIMEOUT, **changes)


def _tail(path: Path, size: int) -> str:
    """The last `size` bytes of a file, decoded with replacement characters."""
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - size))
            return f.read().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""
