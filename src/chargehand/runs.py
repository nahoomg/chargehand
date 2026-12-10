"""Run lifecycle: the ticket overview, mark-done, dispatch (SPEC §6.2), clean (AC8.3) and
lost supervisors (AC3.7).

Dispatch and clean hold the state-root lock for their whole check-then-act sequence.
"""

import contextlib
from dataclasses import dataclass
from pathlib import Path

from chargehand import adapter, brief, gitx, paths, proc, state, supervise, tickets, workspace
from chargehand.config import Config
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
    repo: Repo, config: Config, ticket_arg: str, feature: str | None, note: str | None
) -> tuple[str, list[str]]:
    """Start a run for a ready ticket (SPEC §6.2). Returns its id and warnings.

    Runs whose supervisor is gone are marked lost first (AC3.7). The new run's supervisor
    starts, and its PID is recorded, before the lock is released. If anything fails after
    the run directory exists, the supervisor is killed and the directory removed again,
    so no attempt is spent.
    """
    feature_name, number = tickets.parse_ticket_arg(ticket_arg, feature)
    adapter.sandbox_mode(config)  # refuses bwrap until Phase 4, before anything is made
    with state.locked(repo):
        lost = reap_lost(repo)
        view = overview(repo, config, feature_name)
        ticket = view.board.find(feature_name, number)
        if ticket is None:
            raise NotFoundError(f"no ticket {feature_name}/{number:02d}")
        _refuse_unless_ready(view.statuses[ticket.id], config.limits.max_attempts)
        active = [r.run_id for r in view.runs if r.state in state.ACTIVE_STATES]
        if len(active) >= config.worker.max_parallel:
            raise RefusedError(
                f"no free slot: max_parallel is {config.worker.max_parallel} "
                f"and these runs are active: {', '.join(active)}"
            )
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

        attempt = 1 + max((r.attempt for r in view.runs if r.ticket == ticket.id), default=0)
        run_id = f"{ticket.feature}-{ticket.number}-a{attempt}"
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
            auth=config.worker.auth,
            model=config.worker.model,
            created_at=state.now(),
        )
        run_dir = state.create_run(repo, run)
        pid = None
        try:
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
                feedback=_newest_feedback(repo, view.runs, ticket.id),
                verify_commands=config.verify.commands,
                run_id=run_id,
                forbidden_paths=config.limits.forbidden_paths,
                max_lines=config.limits.max_lines,
            )
            brief.write(run_dir, text)
            if note is not None:
                (run_dir / paths.NOTE).write_text(note, encoding="utf-8")
            pid = supervise.spawn(repo, run_id)
            state.record(repo, run_id, expect=frozenset({"preparing"}), supervisor_pid=pid)
        except BaseException:
            if pid is not None:
                proc.kill_detached(pid)
            with contextlib.suppress(ChargehandError, OSError):
                workspace.discard_run(repo, run_id)
            raise
    return run_id, [*lost, *view.warnings]


def reap_lost(repo: Repo) -> list[str]:
    """Mark each active run whose supervisor is gone `failed`, reason supervisor_lost (AC3.7).

    What's left of its worker's process group is killed first, once its processes are
    shown to be the run's, and its branch is fetched back (AC3.5). Returns a warning for
    each run it marked.
    """
    warnings = []
    with state.locked(repo):
        runs, _ = state.load_runs(repo)
        for run in runs:
            if run.state not in state.ACTIVE_STATES or supervise.is_alive(run):
                continue
            stop_worker(run)
            with contextlib.suppress(ChargehandError, OSError):
                workspace.fetch_back(repo, run.run_id, run.branch, run.base_sha)
            if run.supervisor_pid is None:
                detail = "no supervisor was recorded"
            else:
                detail = f"supervisor {run.supervisor_pid} is gone"
            state.transition(repo, run.run_id, "failed", reason="supervisor_lost", detail=detail)
            warnings.append(f"{run.run_id}: {detail}; marked it failed (supervisor_lost)")
    return warnings


def stop_worker(run: state.Run) -> None:
    """Kill what's left of a run's worker group, if its processes carry the run's id."""
    if run.worker_pgid is not None:
        proc.kill_marked_group(run.worker_pgid, "CHARGEHAND_RUN_ID", run.run_id)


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
