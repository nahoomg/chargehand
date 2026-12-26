"""Run lifecycle: the ticket overview, mark-done, dispatch (SPEC §6.2), clean (AC8.3), lost
supervisors (AC3.7), and the lead's cancel, wait and show (AC3.6, AC8.1, AC8.2).

Dispatch and clean hold the state-root lock for their whole check-then-act sequence.
"""

import contextlib
import json
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from chargehand import (
    adapter,
    brief,
    cooldown,
    delegate,
    gates,
    gitx,
    models,
    paths,
    proc,
    sandbox,
    state,
    supervise,
    tickets,
    workspace,
)
from chargehand.config import WORKER_AGENT, Agent, Config, account_of
from chargehand.errors import ChargehandError, NotFoundError, RefusedError, UsageError
from chargehand.paths import Repo


@dataclass(frozen=True)
class Overview:
    board: tickets.Board
    statuses: dict[str, tickets.Status]
    runs: list[state.Run]  # every run of the repo, newest first
    warnings: list[str]


def overview(repo: Repo, config: Config, feature: str | None = None) -> Overview:
    """The tickets of one feature or all of them, with their derived states (SPEC §4.4)."""
    board = tickets.load(repo.root / config.tickets.root, feature)
    runs, run_warnings = state.load_runs(repo)
    summaries = [tickets.RunSummary(r.run_id, r.ticket, r.state, r.reason, r.attempt) for r in runs]
    statuses = tickets.derive(board, summaries, state.load_done(repo), config.limits.max_attempts)
    cycles = [f"dependency cycle: {' -> '.join((*c, c[0]))}" for c in board.cycles]
    return Overview(board, statuses, runs, [*board.warnings, *cycles, *run_warnings])


def relative_path(path: Path, root: Path) -> str:
    """`path` relative to the checkout when it's inside it, else absolute."""
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def mark_done(repo: Repo, config: Config, ticket_arg: str, feature: str | None) -> tuple[str, bool]:
    """Record a ticket as done outside Chargehand (AC1.5). False when it already was."""
    ticket = _find_ticket(repo, config, ticket_arg, feature)
    return ticket.id, state.mark_done(repo, ticket.id)


def dispatch(
    repo: Repo,
    config: Config,
    ticket_arg: str,
    feature: str | None,
    note: str | None,
    agent_name: str | None = None,
) -> tuple[str, list[str]]:
    """Start a run for a ready ticket (SPEC §6.2). Returns its id and warnings.

    The run's agent is `agent_name`, or else the ticket's `Agent:` label, or else the
    agent routing chooses (AC10.2, AC11.2). Runs whose supervisor is gone are marked lost
    first (AC3.7). The new run's supervisor starts, and its PID is recorded, before the
    lock is released. If anything fails after the run directory exists, the supervisor is
    killed and the directory removed again, so no attempt is spent.
    """
    if agent_name is not None:
        _known_agents(config, [agent_name])
    run_ids, warnings = _dispatch(repo, config, ticket_arg, feature, note, agent_name, None)
    return run_ids[0], warnings


def dispatch_pair(
    repo: Repo,
    config: Config,
    ticket_arg: str,
    feature: str | None,
    note: str | None,
    agent_names: Sequence[str],
) -> tuple[list[str], list[str]]:
    """Run one ticket on two agents at once (AC11.7): `<id>` on the first and `<id>-b` on
    the second, with one attempt number, each naming the other as its pair. Both agents'
    refusals are checked before either run is made."""
    names = list(agent_names)
    if len(names) != 2 or names[0] == names[1]:
        raise UsageError(f"--agents takes two different agents, not {','.join(names)!r}")
    _known_agents(config, names)
    return _dispatch(repo, config, ticket_arg, feature, note, None, names)


def _known_agents(config: Config, names: Sequence[str]) -> None:
    for name in names:
        if config.agents.get(name) is None:
            known = ", ".join(agent.name for agent in config.agents.all)
            raise UsageError(f"no agent {name!r} in chargehand.toml; its agents: {known}")


def _dispatch(
    repo: Repo,
    config: Config,
    ticket_arg: str,
    feature: str | None,
    note: str | None,
    agent_name: str | None,
    pair: Sequence[str] | None,
) -> tuple[list[str], list[str]]:
    feature_name, number = tickets.parse_ticket_arg(ticket_arg, feature)
    # Before anything is made: a bwrap setting whose probe fails refuses (AC7.3).
    choice = sandbox.choose(config.sandbox)
    with state.locked(repo):
        lost = reap_lost(repo)
        view = overview(repo, config, feature_name)
        ticket = view.board.find(feature_name, number)
        if ticket is None:
            raise NotFoundError(f"no ticket {feature_name}/{number:02d}")
        _refuse_unless_ready(view.statuses[ticket.id], config.limits.max_attempts)
        active = active_work(repo, view.runs)
        if pair is None:
            picked = [run_agent_of(repo, config, ticket, agent_name, [n for _, n in active])]
        else:
            picked = [adapter.agent_named(config, name) for name in pair]
        attempt = 1 + max((r.attempt for r in view.runs if r.ticket == ticket.id), default=0)
        run_ids = [f"{ticket.feature}-{ticket.number}-a{attempt}"]
        if pair is not None:
            run_ids.append(f"{run_ids[0]}-b")
        agents = []
        for run_id, chosen in zip(run_ids, picked, strict=True):
            agent = models.apply(repo, chosen)  # UI-PLAN §5.8
            refuse_agent(config, agent, choice, active)
            if (ends := cooldown.until(repo, account=account_of(agent))) is not None:
                raise RefusedError(f"a quota cooldown for {agent.name} runs until {ends}")
            active.append((run_id, agent.name))  # the second agent sees the first's run
            agents.append(agent)
        prefix = config.integration.branch_prefix
        integration = f"{prefix}/integration/{ticket.feature}"
        integration_ref = f"refs/heads/{integration}"
        where = gitx.checked_out_branches(repo.root).get(integration_ref)
        if where is not None:
            raise RefusedError(f"{integration} is checked out in {where}; switch it away first")
        start = gitx.commit_of(repo.root, integration_ref) or gitx.commit_of(
            repo.root, config.integration.base
        )
        if start is None:
            raise ChargehandError(f"[integration] base {config.integration.base!r} names no commit")
        feedback = _newest_feedback(repo, view.runs, ticket.id)
        made: list[tuple[str, int | None]] = []
        try:
            for index, (run_id, agent) in enumerate(zip(run_ids, agents, strict=True)):
                other = run_ids[1 - index] if pair is not None else None
                run = state.Run(
                    run_id=run_id,
                    feature=ticket.feature,
                    ticket=ticket.id,
                    ticket_path=relative_path(ticket.path, repo.root),
                    attempt=attempt,
                    base_sha=start,
                    branch=f"{prefix}/{run_id}",
                    integration_branch=integration,
                    run_ref=workspace.run_ref(run_id),
                    agent=agent.name,
                    auth=agent.auth,
                    model=agent.model,
                    effort=agent.effort,
                    sandbox=choice.mode,
                    created_at=state.now(),
                    pair=other,
                )
                run_dir = state.create_run(repo, run)
                made.append((run_id, None))
                head = workspace.ensure_integration_branch(
                    repo, integration_ref, config.integration.base
                )
                if head != start:
                    raise ChargehandError(f"{integration} moved during dispatch; try again")
                ws = workspace.create(repo, run_dir, run.branch, start)
                text = brief.render(
                    ws=ws,
                    ticket=ticket.id,
                    title=ticket.title,
                    ticket_body=ticket.body,
                    seams=ticket.seams,
                    note=note or "",
                    feedback=feedback,
                    verify_commands=config.verify.commands,
                    run_id=run_id,
                    forbidden_paths=config.limits.forbidden_paths,
                    max_lines=config.limits.max_lines,
                    final_answer=brief.final_answer(agent.kind, adapter.result_file(run_dir)),
                )
                brief.write(run_dir, text)
                if note is not None:
                    (run_dir / paths.NOTE).write_text(note, encoding="utf-8")
                pid = supervise.spawn(repo, run_id)
                made[-1] = (run_id, pid)
                state.record(repo, run_id, expect=frozenset({"preparing"}), supervisor_pid=pid)
        except BaseException:
            for run_id, pid in made:
                if pid is not None:
                    proc.kill_detached(pid)
                with contextlib.suppress(ChargehandError, OSError):
                    workspace.discard_run(repo, run_id)
            raise
    unsandboxed = (
        [f"no sandbox: {choice.detail}"]
        if config.sandbox.mode == "auto" and choice.mode == "scoped"
        else []
    )
    return run_ids, [*lost, *unsandboxed, *view.warnings]


def discard_pair(repo: Repo, run: state.Run) -> str | None:
    """Once `run` is accepted, drop the other run of its pair (AC11.7): a cancel request
    if it's active, changes_requested if it's in review. Returns a warning, or None."""
    if run.pair is None:
        return None
    with state.locked(repo):
        try:
            other = find_run(repo, run.pair)
        except ChargehandError:
            return None
        if other.state in state.ACTIVE_STATES:
            (repo.run_dir(other.run_id) / paths.CANCEL).write_text(
                f"{state.now()}\n", encoding="utf-8"
            )
            return f"{other.run_id}: asked it to stop, since its pair {run.run_id} was accepted"
        if other.state == "review":
            detail = f"discarded: {run.run_id} was accepted"
            state.transition(repo, other.run_id, "changes_requested", detail=detail)
            return f"{other.run_id}: {detail}"
    return None


def run_agent(run: state.Run) -> str:
    """The name of a run's agent. A run from before Phase 6 is agy's."""
    return run.agent or WORKER_AGENT


def active_work(repo: Repo, all_runs: Sequence[state.Run]) -> list[tuple[str, str]]:
    """The id and agent of each active run and running ask: each takes a slot (AC11.4)."""
    found = [(r.run_id, run_agent(r)) for r in all_runs if r.state in state.ACTIVE_STATES]
    return found + delegate.running(repo)


def free_slots(config: Config, all_runs: Sequence[state.Run], repo: Repo | None = None) -> int:
    """How many more runs dispatch could start (SPEC §4.6): each agent's free slots added
    up, but no more than `[agents] max_parallel` leaves. With `repo`, running asks take
    slots too (AC11.4).
    """
    active = [run_agent(run) for run in all_runs if run.state in state.ACTIVE_STATES]
    if repo is not None:
        active += [agent for _, agent in delegate.running(repo)]
    free = sum(max(0, agent.max_parallel - active.count(agent.name)) for agent in config.agents.all)
    if config.agents.max_parallel:
        free = min(free, max(0, config.agents.max_parallel - len(active)))
    return free


DEFAULT_SKILL = "code"  # what a ticket without a `Needs:` label needs (AC11.1)


def run_agent_of(
    repo: Repo,
    config: Config,
    ticket: tickets.Ticket,
    agent_name: str | None,
    active: Sequence[str],
) -> Agent:
    """The agent named on the command line, or by the ticket's label, or the routed one."""
    if agent_name is None and ticket.agent is None:
        return route(repo, config, ticket.needs or DEFAULT_SKILL, active, what=ticket.id)
    name = agent_name or ticket.agent
    agent = config.agents.get(name)
    if agent is None:  # only a label can name one that isn't configured
        raise RefusedError(f"{ticket.id} names agent {name!r}, which chargehand.toml doesn't have")
    return agent


def route_ticket(
    repo: Repo, config: Config, ticket: tickets.Ticket, active: Sequence[str]
) -> Agent:
    """The agent dispatch would choose for a ticket with no --agent (AC10.2, AC11.2)."""
    return run_agent_of(repo, config, ticket, None, active)


def route(repo: Repo, config: Config, skill: str, active: Sequence[str], *, what: str) -> Agent:
    """The agent with `skill` that a task goes to (AC11.2): one with a free slot first, then
    one whose account has no cooldown running, then the default agent, then config order.

    `active` holds the agent of each active run (and running ask). No model takes part.
    """
    able = [agent for agent in config.agents.all if skill in agent.skills]
    if not able:
        raise RefusedError(
            f"{what} needs the skill {skill!r}, which no agent in chargehand.toml has"
        )

    def key(agent: Agent) -> tuple[bool, bool, bool, int]:
        full = list(active).count(agent.name) >= agent.max_parallel
        cooling = cooldown.until(repo, account=account_of(agent)) is not None
        return full, cooling, agent.name != config.agents.default, config.agents.all.index(agent)

    return min(able, key=key)


@dataclass(frozen=True)
class AgentSlots:
    agent: Agent
    active: int  # its active runs (and running asks)
    slots_free: int  # its own; [agents] max_parallel isn't applied
    cooldown_until: str | None  # its account's, while one runs


def agent_slots(repo: Repo, config: Config, active: Sequence[str]) -> list[AgentSlots]:
    """Each agent's slots and cooldown, in config order (AC11.3)."""
    found = []
    for agent in config.agents.all:
        used = list(active).count(agent.name)
        ends = cooldown.until(repo, account=account_of(agent))
        found.append(AgentSlots(agent, used, max(0, agent.max_parallel - used), ends))
    return found


def refuse_agent(
    config: Config,
    agent: Agent,
    choice: sandbox.Choice,
    active: Sequence[tuple[str, str]],
) -> None:
    """AC10.3's slots, AC10.5's key and AC10.6's sandbox, for a run of `agent`. `active`
    holds the id and agent of each active run (and running ask, AC11.4)."""
    own = [run_id for run_id, name in active if name == agent.name]
    if len(own) >= agent.max_parallel:
        raise RefusedError(
            f"no free slot for {agent.name}: its max_parallel is {agent.max_parallel} "
            f"and these runs of it are active: {', '.join(own)}"
        )
    if config.agents.max_parallel and len(active) >= config.agents.max_parallel:
        raise RefusedError(
            f"no free slot: [agents] max_parallel is {config.agents.max_parallel} "
            f"and these runs are active: {', '.join(run_id for run_id, _ in active)}"
        )
    if agent.auth == "api_key" and not os.environ.get(agent.api_key_env):
        raise RefusedError(
            f"{agent.name} signs in with an API key, but {agent.api_key_env} isn't set"
        )
    if agent.kind in adapter.BWRAP_ONLY and choice.mode != "bwrap":
        raise RefusedError(
            f"{agent.name} is a {agent.kind} agent, which needs bwrap mode, but the mode is "
            f"scoped ({choice.detail})"
        )


def reap_lost(repo: Repo) -> list[str]:
    """Mark each active run whose supervisor is gone `failed`, reason supervisor_lost (AC3.7).

    What's left of its worker's process group is killed first, once its processes are
    shown to be the run's, and its branch is fetched back (AC3.5). Then the config check
    its supervisor didn't run after the worker runs here, late (SPEC §6.5), or once other
    runs' workers that can write where this one could are done. Returns a warning for each
    run it marked, and for each check that ran late after its run ended.
    """
    warnings = []
    with state.locked(repo):
        runs, _ = state.load_runs(repo)
        for run in runs:
            if run.state not in state.ACTIVE_STATES:
                if (left := delegate.left_config(repo.run_dir(run.run_id), quiet=True)) is not None:
                    warnings.append(f"{run.run_id}: {left}")
                continue
            if supervise.is_alive(run):
                continue
            stop_worker(run)  # the cross-review's group, when one was running (AC11.6)
            delegate.remove_review_clone(repo.run_dir(run.run_id))
            with contextlib.suppress(ChargehandError, OSError):
                workspace.fetch_back(repo, run.run_id, run.branch, run.base_sha)
            if run.supervisor_pid is None:
                detail = "no supervisor was recorded"
            else:
                detail = f"supervisor {run.supervisor_pid} is gone"
            if (left := delegate.left_config(repo.run_dir(run.run_id))) is not None:
                detail += f"; {left}"
            state.transition(repo, run.run_id, "failed", reason="supervisor_lost", detail=detail)
            warnings.append(f"{run.run_id}: {detail}; marked it failed (supervisor_lost)")
    return warnings


def stop_worker(run: state.Run) -> None:
    """Kill what's left of a run's worker group, if its processes carry the run's id."""
    if run.worker_pgid is not None:
        proc.kill_marked_group(run.worker_pgid, "CHARGEHAND_RUN_ID", run.run_id)


ADVICE_NOTES = "advice.md"  # the review agent's notes (AC11.6, delegate.ADVICE_NOTES)
CANCEL_WAIT = 20.0  # seconds that cancel waits for the supervisor to stop the run
POLL = 0.25  # seconds between looks at the run records while waiting


def find_run(repo: Repo, run_id: str) -> state.Run:
    """The run named on the command line."""
    if not paths.RUN_ID.fullmatch(run_id):
        raise UsageError(f"not a run id: {run_id!r}")
    run_dir = repo.run_dir(run_id)
    if not repo.is_run_dir(run_dir, run_id) or not (run_dir / paths.RUN_JSON).exists():
        raise NotFoundError(f"no run {run_id}")
    return state.read_run(run_dir)


def cancel(repo: Repo, run_id: str, timeout: float = CANCEL_WAIT) -> state.Run:
    """Stop an active run (AC3.6), and return its record once it has stopped.

    The supervisor stops the worker's group when it finds cancel.request (SPEC §6.3). If
    the supervisor is gone, the run is ended here, and what's left of its worker's group
    killed.
    """
    run = find_run(repo, run_id)
    if run.state not in state.ACTIVE_STATES:
        raise RefusedError(f"{run_id} is {run.state}; only an active run can be canceled")
    run_dir = repo.run_dir(run_id)
    (run_dir / paths.CANCEL).write_text(f"{state.now()}\n", encoding="utf-8")
    deadline = time.monotonic() + timeout
    while True:
        run = state.read_run(run_dir)
        if run.state not in state.ACTIVE_STATES:
            return run
        if not supervise.is_alive(run):
            with state.locked(repo):
                run = state.read_run(run_dir)
                if run.state in state.ACTIVE_STATES and not supervise.is_alive(run):
                    stop_worker(run)
                    with contextlib.suppress(ChargehandError, OSError):
                        workspace.fetch_back(repo, run_id, run.branch, run.base_sha)
                    detail = "canceled; its supervisor was gone"
                    if (left := delegate.left_config(repo.run_dir(run_id))) is not None:
                        detail += f"; {left}"
                    return state.transition(repo, run_id, "canceled", detail=detail)
            continue
        if time.monotonic() >= deadline:
            raise ChargehandError(
                f"{run_id} is still {run.state} after {timeout:.0f}s; "
                "the cancel request stays for its supervisor"
            )
        time.sleep(POLL)


@dataclass(frozen=True)
class Waited:
    finished: list[state.Run]  # the watched runs that have left the active states
    active: list[str]  # every active run of the repository
    timed_out: bool
    warnings: list[str]


def wait(repo: Repo, run_ids: Sequence[str], *, every: bool, timeout: float) -> Waited:
    """Block until a watched run, or with `every` each of them, leaves the active states.

    Without run ids it watches the runs active when it starts, and returns at once when
    there are none (AC8.1). It notices lost supervisors while it waits (AC3.7).
    """
    for run_id in run_ids:
        find_run(repo, run_id)
    runs, warnings = state.load_runs(repo)
    watched = list(dict.fromkeys(run_ids)) or [
        run.run_id for run in runs if run.state in state.ACTIVE_STATES
    ]
    deadline = time.monotonic() + timeout
    while True:
        warnings += reap_lost(repo)
        runs, _ = state.load_runs(repo)
        by_id = {run.run_id: run for run in runs}
        finished = [
            by_id[run_id]
            for run_id in watched
            if run_id in by_id and by_id[run_id].state not in state.ACTIVE_STATES
        ]
        done = len(finished) == len(watched) if every else bool(finished) or not watched
        if done or time.monotonic() >= deadline:
            active = [run.run_id for run in runs if run.state in state.ACTIVE_STATES]
            return Waited(finished, active, not done, warnings)
        time.sleep(min(POLL, max(0.0, deadline - time.monotonic())))


VIEWS = ("brief", "result", "gates", "diff", "events", "stderr", "review")
SHOW_LINES = 200  # the default --max-lines (AC8.2)


def show(
    repo: Repo,
    run_id: str,
    view: str,
    max_lines: int = SHOW_LINES,
    lockfiles: Sequence[str] = (),
) -> str:
    """One view of a run, cut to `max_lines` lines (SPEC §4.1, AC8.2). The diff view leaves
    out the patches of files that `lockfiles` names (AC8.5)."""
    run = find_run(repo, run_id)
    run_dir = repo.run_dir(run_id)
    match view:
        case "brief" | "events" | "stderr":
            name = {"brief": paths.BRIEF, "events": paths.EVENTS, "stderr": paths.STDERR}[view]
            text = _file_view(run, run_dir / name)
        case "result":
            text = _result_view(run, run_dir)
        case "gates":
            text = _gates_view(run, run_dir)
        case "diff":
            if gitx.rev_parse(repo.root, run.run_ref) is None:
                text = f"{run_id} has no commits fetched back into {run.run_ref}\n"
            else:
                text = _diff_view(repo, run, lockfiles)
        case "review":
            text = _review_view(run, run_dir)
        case _:
            raise ValueError(f"no view {view!r}")
    return truncate(text, max_lines)


def _diff_view(repo: Repo, run: state.Run, lockfiles: Sequence[str]) -> str:
    """The stat of every changed path, then the patch without lockfiles, which are long and
    rarely worth a reviewer's reading (AC8.5)."""
    changed = gitx.diff_numstat(repo.root, run.base_sha, run.run_ref)
    locked = [c.path for c in changed if gates.is_lockfile(c.path, lockfiles)]
    text = gitx.diff_patch(repo.root, run.base_sha, run.run_ref, locked)
    if locked:
        command = f"git diff {run.base_sha[:12]} {run.run_ref} -- {' '.join(locked)}"
        text += f"[lockfile patches left out: {', '.join(locked)}; see `{command}`]\n"
    return text


def truncate(text: str, max_lines: int) -> str:
    """At most `max_lines` lines of `text`, then `[... N more lines]` for the rest (AC8.2)."""
    lines = text.splitlines()
    if len(lines) > max_lines:
        lines = [*lines[:max_lines], f"[... {len(lines) - max_lines} more lines]"]
    return "".join(f"{line}\n" for line in lines)


def _headline(run: state.Run) -> str:
    end = f", {run.reason}" if run.reason else ""
    end += f": {run.detail}" if run.detail else ""
    return f"{run.run_id} ({run.ticket}, attempt {run.attempt}): {run.state}{end}"


def _file_view(run: state.Run, path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return f"{run.run_id} has no {path.name}\n"


def _json_file(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise ChargehandError(f"can't read {path}: {e}") from None


def _result_view(run: state.Run, run_dir: Path) -> str:
    """The run's state, then what the worker reported: status, error, structured_output."""
    lines = [_headline(run)]
    result = _json_file(run_dir / paths.RESULT)
    if not isinstance(result, dict):
        lines.append("no result: the worker reported nothing")
    else:
        lines.append(f"status: {result.get('status')}")
        if result.get("error"):
            lines.append(f"error: {result['error']}")
        output = result.get("structured_output")
        if output is None:
            lines.append("structured_output: none")
        else:
            lines += ["structured_output:", *json.dumps(output, indent=2).splitlines()]
    return "\n".join(lines) + "\n"


def _gates_view(run: state.Run, run_dir: Path) -> str:
    """Each gate's result, then the evidence of the ones that failed or warned."""
    report = _json_file(run_dir / paths.GATES)
    if not isinstance(report, dict) or not isinstance(report.get("gates"), list):
        return f"{_headline(run)}\nno gates have run\n"
    found = [gate for gate in report["gates"] if isinstance(gate, dict)]
    lines = [f"overall: {report.get('overall')}"]
    lines += [f"{g.get('name')}: {g.get('result')} ({g.get('detail')})" for g in found]
    for gate in found:
        evidence = gate.get("evidence_path")
        if gate.get("result") in ("fail", "warn") and isinstance(evidence, str):
            text = _file_view(run, run_dir / evidence)
            lines += ["", f"{gate.get('name')} evidence:", *text.splitlines()]
    return "\n".join(lines) + "\n"


def _review_view(run: state.Run, run_dir: Path) -> str:
    """The lead's verdict and its notes (written by `review`, Phase 3)."""
    advice = ""
    if run.advice is not None:  # the review agent's, which only advises (AC11.6)
        advice = "advice: " + json.dumps(run.advice, indent=2) + "\n"
        notes_path = run_dir / ADVICE_NOTES
        if notes_path.is_file():
            advice += _file_view(run, notes_path).rstrip("\n") + "\n"
        advice += "\n"
    review = _json_file(run_dir / paths.REVIEW)
    if review is None:
        return f"{advice}{run.run_id} has no review yet\n"
    notes = _file_view(run, run_dir / paths.REVIEW_NOTES)
    return advice + json.dumps(review, indent=2) + "\n" + notes


@dataclass(frozen=True)
class Cleaned:
    run_id: str
    removed: tuple[str, ...]  # names in the run directory, and the run ref when purged


def clean(repo: Repo, run_id: str | None, purge: bool) -> tuple[list[Cleaned], list[str]]:
    """Remove run clones, or with `purge` all of a final run but its record (AC8.3).

    With no run id it takes every run in a final state. It never touches an active run.
    """
    with state.locked(repo):
        runs, warnings = state.load_runs(repo)
        if run_id is None:
            selected = [r for r in runs if r.state in state.FINAL_STATES]
        else:
            if not paths.RUN_ID.fullmatch(run_id):
                raise UsageError(f"not a run id: {run_id!r}")
            run = next((r for r in runs if r.run_id == run_id), None)
            if run is None:
                raise NotFoundError(f"no run {run_id}")
            if run.state in state.ACTIVE_STATES:
                raise RefusedError(f"{run_id} is {run.state}; clean never touches an active run")
            if purge and run.state not in state.FINAL_STATES:
                raise RefusedError(f"{run_id} is {run.state}; --purge applies only to final runs")
            selected = [run]
        cleaned = []
        for run in selected:
            if purge:
                removed = workspace.purge_run(repo, run.run_id)
            else:
                removed = [p.name for p in workspace.remove_clones(repo, run.run_id)]
            cleaned.append(Cleaned(run.run_id, tuple(removed)))
        return cleaned, warnings


def _find_ticket(
    repo: Repo, config: Config, ticket_arg: str, feature: str | None
) -> tickets.Ticket:
    feature_name, number = tickets.parse_ticket_arg(ticket_arg, feature)
    board = tickets.load(repo.root / config.tickets.root, feature_name)
    ticket = board.find(feature_name, number)
    if ticket is None:
        raise NotFoundError(f"no ticket {feature_name}/{number:02d}")
    return ticket


def _refuse_unless_ready(status: tickets.Status, max_attempts: int) -> None:
    ticket_id = status.ticket.id
    runs = ", ".join(r.run_id for r in status.runs if r.state in tickets.ACTIVE_STATES)
    in_review = ", ".join(r.run_id for r in status.runs if r.state == "review")
    match status.state:
        case "ready":
            return
        case "done":
            reason = f"{ticket_id} is already done"
        case "active":
            reason = f"{ticket_id} already has an active run: {runs}"
        case "review":
            reason = f"{ticket_id} has a run waiting in review: {in_review}"
        case "exhausted":
            reason = f"{ticket_id} has no attempts left ({status.attempts_used} of {max_attempts})"
        case _:
            parts = []
            if status.waiting_on:
                parts.append(f"blocked by {', '.join(status.waiting_on)}")
            if status.in_cycle:
                parts.append("in a dependency cycle")
            reason = f"{ticket_id} is {' and '.join(parts)}"
    raise RefusedError(reason)


def _newest_feedback(repo: Repo, runs: list[state.Run], ticket_id: str) -> str:
    """The newest `feedback.md` among the ticket's runs (SPEC §6.7), or ""."""
    for run in sorted((r for r in runs if r.ticket == ticket_id), key=lambda r: -r.attempt):
        path = repo.run_dir(run.run_id) / paths.FEEDBACK
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
    return ""
