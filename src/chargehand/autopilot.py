"""The autopilot, `chargehand run --feature F` (SPEC §6.9, F12).

It does in code what the lead's loop did between decisions: dispatch the ready tickets,
wait, retry the failures that need no judgment, and wait out a short cooldown. It returns
only at a decision point, so the lead (Claude) wakes only to review or to decide. With
`[review] decides`, which only the human sets, the review agent's verdict decides a run in
review, and a feature can go from tickets to its integration branch with no lead. It calls
no model itself (ADR 0004).
"""

import contextlib
import fcntl
import json
import os
import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from chargehand import (
    config,
    cooldown,
    integrate,
    paths,
    proc,
    review,
    runs,
    state,
    tickets,
)
from chargehand.config import Agent, Config
from chargehand.errors import (
    ConflictError,
    NotFoundError,
    RefusedError,
    StateError,
    UsageError,
)
from chargehand.paths import Repo

# Newest-run endings after which a ready ticket is dispatched again (AC12.1).
RETRY_REASONS = frozenset(
    {"gate_failed", "worker_error", "setup_failed", "stall", "timeout", "quota"}
)
REDISPATCH_STATES = frozenset({"conflict", "changes_requested"})
SMALLER_STEPS_REASONS = frozenset({"stall", "timeout"})
HUMAN_REASONS = frozenset({"auth", "permission_denied"})  # `run` stops at once (AC12.3)
SMALLER_STEPS = (
    "The previous attempt ran out of time ({reason}). Work in smaller steps: run the tests "
    "and commit after each small change, so progress is saved and the run keeps printing "
    "output."
)
MAX_COOLDOWN = 30 * 60  # seconds: a longer cooldown makes `run` return (AC12.4)
TIMEOUT = 3 * 3600  # seconds without a decision point before `run` returns (AC12.5)
POLL = 1.0  # seconds between passes
QUESTION_CHARS = 500  # of a blocked worker's question, in the JSON
DETAIL_CHARS = 300
FEATURE = re.compile(r"[a-z0-9][a-z0-9-]*")  # a feature name, as in a run id (paths.RUN_ID)
_TIME = "%Y-%m-%dT%H:%M:%SZ"


@dataclass
class Outcome:
    """What `run` prints (SPEC §4.6.1)."""

    stop: str
    feature: str
    integration_branch: str
    base: str
    review: list[dict] = field(default_factory=list)
    blocked: list[dict] = field(default_factory=list)
    needs_human: list[dict] = field(default_factory=list)
    accepted: list[str] = field(default_factory=list)  # by the review agent (AC12.8)
    rejected: list[str] = field(default_factory=list)
    would_dispatch: list[dict] = field(default_factory=list)  # --dry-run (AC12.10)
    dispatched: list[str] = field(default_factory=list)
    active: list[str] = field(default_factory=list)
    held: list[dict] = field(default_factory=list)
    exhausted: list[str] = field(default_factory=list)
    waiting: list[str] = field(default_factory=list)
    cooldowns: dict[str, str] = field(default_factory=dict)  # account -> end
    warnings: list[str] = field(default_factory=list)  # for stderr, not the JSON

    _KEYS = (
        "stop",
        "feature",
        "review",
        "blocked",
        "needs_human",
        "accepted",
        "rejected",
        "would_dispatch",
        "dispatched",
        "active",
        "held",
        "exhausted",
        "waiting",
        "cooldowns",
    )

    def to_json(self) -> dict[str, object]:
        """The JSON object, with keys that would be empty or null left out."""
        out: dict[str, object] = {k: getattr(self, k) for k in self._KEYS if getattr(self, k)}
        out["integration_branch"] = self.integration_branch
        out["base"] = self.base
        return out


@dataclass(frozen=True)
class _Survey:
    """One pass's look at the feature."""

    statuses: dict[str, tickets.Status]
    review: list[state.Run]
    active: list[str]  # the feature's active runs
    active_agents: list[str]  # the agent of each active run of the repository: they take slots
    dispatchable: list[tuple[tickets.Ticket, state.Run | None]]  # with each newest run
    held: list[tuple[str, state.Run]]


def run(
    repo: Repo,
    cfg: Config,
    feature: str,
    *,
    notes_dir: Path | None = None,
    retry: Sequence[str] = (),
    max_cooldown: float = MAX_COOLDOWN,
    timeout: float = TIMEOUT,
    max_runs: int | None = None,
    dry_run: bool = False,
) -> Outcome:
    """Drive `feature` until a decision point (SPEC §6.9).

    `max_runs` caps the runs this call starts (AC12.9). `dry_run` only says what the first
    pass would dispatch (AC12.10).
    """
    if not FEATURE.fullmatch(feature):
        raise UsageError(f"not a feature name: {feature!r}")
    if max_runs is not None and max_runs < 1:
        raise UsageError(f"--max-runs must be at least 1, not {max_runs}")
    integration = f"{cfg.integration.branch_prefix}/integration/{feature}"
    deadline = time.monotonic() + timeout
    warnings: dict[str, None] = {}  # in order, once each
    dispatched: list[str] = []
    accepted: list[str] = []
    rejected: list[str] = []

    def outcome(stop: str, survey: _Survey, **lists: list[dict]) -> Outcome:
        return Outcome(
            stop,
            feature,
            integration,
            cfg.integration.base,
            review=[_review_entry(r) for r in survey.review],
            accepted=list(accepted),
            rejected=list(rejected),
            dispatched=list(dispatched),
            active=list(survey.active),
            held=[
                {"ticket": t, "run": r.run_id, "reason": r.reason or r.state}
                for t, r in survey.held
            ],
            exhausted=[i for i, s in survey.statuses.items() if s.state == "exhausted"],
            waiting=[i for i, s in survey.statuses.items() if s.state == "blocked"],
            cooldowns=_cooldowns(repo, cfg),
            warnings=list(warnings),
            **lists,
        )

    if dry_run:  # no lock, no reaping: nothing is written
        view = _overview(repo, cfg, feature)
        warnings.update(dict.fromkeys(view.warnings))
        survey = _survey(repo, view, cfg, _named(view, feature, retry))
        planned, refusals = _plan(repo, cfg, survey, max_runs)
        warnings.update(dict.fromkeys(refusals))
        return outcome("dry_run", survey, would_dispatch=planned)

    with _exclusive(repo, feature), proc.stop_on_signals() as stop:
        reported = _load_reported(repo, feature)
        released: set[str] | None = None
        while True:
            stop.check()
            warnings.update(dict.fromkeys(runs.reap_lost(repo)))
            view = _overview(repo, cfg, feature)
            if released is None:  # the first pass: --retry frees the tickets it names
                warnings.update(dict.fromkeys(view.warnings))
                released = _named(view, feature, retry)
            survey = _survey(repo, view, cfg, released)
            fresh = [(t, r) for t, r in survey.held if r.run_id not in reported]

            human = [(t, r) for t, r in fresh if r.reason in HUMAN_REASONS]
            if human:
                _report(repo, feature, reported, [r for _, r in fresh])
                return outcome("needs_human", survey, needs_human=[_human(t, r) for t, r in human])

            if cfg.review.decides:
                yes, no, refusal = _decide(repo, cfg, survey.review, warnings, stop)
                accepted += yes
                rejected += no
                if refusal is not None:
                    survey = _survey(repo, _overview(repo, cfg, feature), cfg, released)
                    return outcome("needs_human", survey, needs_human=[refusal])
                if len(survey.review) > len(_undecided(repo, survey.review)):
                    continue  # look again: a merge can free other tickets

            left = None if max_runs is None else max_runs - len(dispatched)
            started, refusal = _fill_slots(repo, cfg, survey, notes_dir, stop, left)
            dispatched += [run_id for _, run_id in started]
            released -= {ticket_id for ticket_id, _ in started}
            if refusal is not None:
                survey = _survey(repo, _overview(repo, cfg, feature), cfg, released)
                return outcome("needs_human", survey, needs_human=[refusal])
            if started:
                continue  # look again, now that the new runs are active

            blocked = [(t, r) for t, r in fresh if r.reason == "blocked"]
            if survey.review or blocked:
                _report(repo, feature, reported, [r for _, r in fresh])
                entries = [_blocked(repo, t, r) for t, r in blocked]
                return outcome("review" if survey.review else "blocked", survey, blocked=entries)

            if not survey.active:
                if all(s.state == "done" for s in survey.statuses.values()):
                    return outcome("done", survey)
                if not survey.dispatchable:
                    return outcome("stuck", survey)
                if left == 0:
                    return outcome("max_runs", survey)
                ends = [
                    _cooling(repo, _agent_of(repo, cfg, t, survey.active_agents))
                    for t, _ in survey.dispatchable
                ]
                if all(ends) and min(_seconds_until(e) for e in ends if e) > max_cooldown:
                    return outcome("cooldown", survey)
                # Otherwise a short cooldown, or slots taken by other features' runs: wait.
            if time.monotonic() >= deadline:
                return outcome("timeout", survey)
            time.sleep(max(0.0, min(POLL, deadline - time.monotonic())))


def _overview(repo: Repo, cfg: Config, feature: str) -> runs.Overview:
    view = runs.overview(repo, cfg, feature)
    if not view.statuses:
        raise NotFoundError(f"no tickets for feature {feature}")
    return view


def _decide(
    repo: Repo,
    cfg: Config,
    waiting: Sequence[state.Run],
    warnings: dict[str, None],
    stop: proc.Stop,
) -> tuple[list[str], list[str], dict | None]:
    """Accept or reject each run in review as its review agent advised (AC12.8).

    Returns the runs accepted and rejected, and a needs_human entry when accept refuses for
    a reason that isn't the run's own, such as a checked-out integration branch. A run with
    no verdict stays in review, for the lead or the human.
    """
    accepted: list[str] = []
    rejected: list[str] = []
    for run in waiting:
        verdict = (run.advice or {}).get("verdict")
        if verdict not in review.VERDICTS or run.gates != "pass":
            continue
        stop.check()  # between runs, never inside one
        run_id, reviewer = run.run_id, str(run.advice.get("reviewer") or cfg.review.agent)
        try:
            notes = (repo.run_dir(run_id) / runs.ADVICE_NOTES).read_text(
                encoding="utf-8", errors="replace"
            )
        except FileNotFoundError:
            notes = ""
        try:
            review.record(repo, run_id, verdict, notes, reviewer)
            if verdict == "approve":
                done = integrate.accept(repo, cfg, run_id, stop)
                warnings.update(dict.fromkeys(done.warnings))
                accepted.append(run_id)
            else:
                text = notes.strip() or f"{reviewer} asked for changes, without notes."
                integrate.reject(repo, run_id, text + "\n", by=reviewer)
                rejected.append(run_id)
        except ConflictError:
            continue  # the run is `conflict`: its ticket goes again (AC12.1)
        except RefusedError as e:
            if state.read_run(repo.run_dir(run_id)).state != "review":
                continue  # its merged verify failed, or its pair was accepted meanwhile
            entry = {"run": run_id, "ticket": run.ticket, "reason": "refused"}
            return accepted, rejected, {**entry, "detail": str(e)[:DETAIL_CHARS]}
    return accepted, rejected, None


def _undecided(repo: Repo, waiting: Sequence[state.Run]) -> list[state.Run]:
    """The runs that are still in review."""
    return [r for r in waiting if state.read_run(repo.run_dir(r.run_id)).state == "review"]


def _plan(
    repo: Repo, cfg: Config, survey: _Survey, limit: int | None
) -> tuple[list[dict], list[str]]:
    """What the first pass would dispatch, in order, with each run's agent (AC12.10), and
    why a ticket would be refused, which would stop a real `run`."""
    planned: list[dict] = []
    refusals: list[str] = []
    active = list(survey.active_agents)
    for ticket, newest in survey.dispatchable:
        if limit is not None and len(planned) >= limit:
            break
        try:
            agent = runs.route_ticket(repo, cfg, ticket, active)
        except RefusedError as e:
            refusals.append(f"{ticket.id} would be refused: {e}")
            continue
        if _cooling(repo, agent) or not _has_slot(cfg, agent, active):
            continue
        attempt = newest.attempt + 1 if newest is not None else 1
        planned.append({"ticket": ticket.id, "agent": agent.name, "attempt": attempt})
        active.append(agent.name)
    return planned, refusals


def _survey(repo: Repo, view: runs.Overview, cfg: Config, released: set[str]) -> _Survey:
    """Sort the feature's tickets into dispatchable and held, and find its decision points."""
    by_id = {r.run_id: r for r in view.runs}
    ids = {s.ticket.id for s in view.statuses.values()}
    feature_runs = [r for r in view.runs if r.ticket in ids]
    dispatchable, held = [], []
    for status in view.statuses.values():
        if status.state != "ready":
            continue
        newest = max(status.runs, key=lambda r: r.attempt, default=None)
        run = by_id.get(newest.run_id) if newest is not None else None
        if run is None or _retryable(run) or status.ticket.id in released:
            dispatchable.append((status.ticket, run))
        else:
            held.append((status.ticket.id, run))
    return _Survey(
        statuses=view.statuses,
        review=sorted((r for r in feature_runs if r.state == "review"), key=lambda r: r.run_id),
        active=sorted(r.run_id for r in feature_runs if r.state in state.ACTIVE_STATES),
        active_agents=[agent for _, agent in runs.active_work(repo, view.runs)],  # AC11.4
        dispatchable=dispatchable,
        held=held,
    )


def _named(view: runs.Overview, feature: str, args: Sequence[str]) -> set[str]:
    """The ids of the tickets that `--retry` names, as `feature/NN` or `NN`."""
    named = set()
    for arg in args:
        _, number = tickets.parse_ticket_arg(arg, feature)
        found = view.board.find(feature, number)
        if found is None:
            raise NotFoundError(f"no ticket {feature}/{number:02d}")
        named.add(found.id)
    return named


def _retryable(run: state.Run) -> bool:
    """Whether a ticket whose newest run is `run` is dispatched again without asking."""
    if run.state in REDISPATCH_STATES:
        return True
    return run.state == "failed" and run.reason in RETRY_REASONS


def _fill_slots(
    repo: Repo,
    cfg: Config,
    survey: _Survey,
    notes_dir: Path | None,
    stop: proc.Stop,
    limit: int | None,
) -> tuple[list[tuple[str, str]], dict | None]:
    """Dispatch each dispatchable ticket whose agent has a free slot and no cooldown, up to
    `limit` of them.

    Returns the (ticket, run) pairs started, and a needs_human entry for a refusal that a
    cooldown, a full slot or a changed ticket state doesn't explain.
    """
    started: list[tuple[str, str]] = []
    active = list(survey.active_agents)
    for ticket, newest in survey.dispatchable:
        if limit is not None and len(started) >= limit:
            break
        agent = _agent_of(repo, cfg, ticket, active)
        if _cooling(repo, agent) is not None or not _has_slot(cfg, agent, active):
            continue
        stop.check()  # between dispatches, never inside one
        note = _note(ticket, newest, notes_dir)
        try:
            run_id, _ = runs.dispatch(repo, cfg, ticket.id, ticket.feature, note)
        except RefusedError as e:
            if _refusal_explained(repo, cfg, ticket):
                continue
            detail = str(e)[:DETAIL_CHARS]
            return started, {"ticket": ticket.id, "reason": "refused", "detail": detail}
        started.append((ticket.id, run_id))
        active.append(runs.run_agent(state.read_run(repo.run_dir(run_id))))
    return started, None


def _agent_of(
    repo: Repo, cfg: Config, ticket: tickets.Ticket, active: Sequence[str]
) -> Agent | None:
    """The agent dispatch would choose for the ticket: its label's, or the one routing
    chooses (AC10.2, AC11.2). None when that names no agent: dispatch refuses it, and the
    refusal is reported."""
    try:
        return runs.route_ticket(repo, cfg, ticket, active)
    except RefusedError:
        return None


def _cooling(repo: Repo, agent: Agent | None) -> str | None:
    """When the cooldown of the agent's account ends, while one runs (AC6.1)."""
    return None if agent is None else cooldown.until(repo, account=config.account_of(agent))


def _has_slot(cfg: Config, agent: Agent | None, active: list[str]) -> bool:
    """Whether a run of `agent` fits its own slots and the overall cap (AC10.3).

    An agent that isn't configured fits: dispatch refuses it, and the refusal is reported.
    """
    if agent is None:
        return True
    if active.count(agent.name) >= agent.max_parallel:
        return False
    return not (cfg.agents.max_parallel and len(active) >= cfg.agents.max_parallel)


def _cooldowns(repo: Repo, cfg: Config) -> dict[str, str]:
    """Each configured agent's account with a cooldown running, and when it ends."""
    accounts = sorted({config.account_of(agent) for agent in cfg.agents.all})
    found = {account: cooldown.until(repo, account=account) for account in accounts}
    return {account: until for account, until in found.items() if until is not None}


def _refusal_explained(repo: Repo, cfg: Config, ticket: tickets.Ticket) -> bool:
    """Whether a cooldown, a full slot or the ticket's own state now explains a refusal."""
    view = runs.overview(repo, cfg, ticket.feature)
    active = [agent for _, agent in runs.active_work(repo, view.runs)]
    agent = _agent_of(repo, cfg, ticket, active)
    if _cooling(repo, agent) is not None:
        return True
    if agent is not None and not _has_slot(cfg, agent, active):
        return True
    status = view.statuses.get(ticket.id)
    return status is None or status.state != "ready"


def _note(ticket: tickets.Ticket, newest: state.Run | None, notes_dir: Path | None) -> str | None:
    """The lead's notes file for the ticket, then the smaller-steps note after a stall."""
    parts = []
    if notes_dir is not None:
        path = notes_dir / f"{ticket.feature}-{ticket.number}.md"
        with contextlib.suppress(FileNotFoundError, IsADirectoryError):
            parts.append(path.read_text(encoding="utf-8", errors="replace").strip())
    if newest is not None and newest.reason in SMALLER_STEPS_REASONS:
        parts.append(SMALLER_STEPS.format(reason=newest.reason))
    parts = [part for part in parts if part]
    return "\n\n".join(parts) if parts else None


def _review_entry(run: state.Run) -> dict:
    entry: dict[str, object] = {
        "run": run.run_id,
        "ticket": run.ticket,
        "gates": run.gates,
        "summary": run.worker_summary,
    }
    if run.advice is not None:  # the review agent's verdict, advice only (AC11.6)
        entry["advice"] = run.advice.get("verdict")
    if run.pair is not None:  # the other run of a best-of-two dispatch (AC11.7)
        entry["pair"] = run.pair
    return entry


def _human(ticket_id: str, run: state.Run) -> dict:
    entry = {"run": run.run_id, "ticket": ticket_id, "reason": run.reason}
    if run.detail:
        entry["detail"] = run.detail[:DETAIL_CHARS]
    return entry


def _blocked(repo: Repo, ticket_id: str, run: state.Run) -> dict:
    """A blocked run, with the worker's question from its result (SPEC §4.7)."""
    entry = {"run": run.run_id, "ticket": ticket_id}
    try:
        result = json.loads((repo.run_dir(run.run_id) / paths.RESULT).read_text(encoding="utf-8"))
        output = result.get("structured_output") or {}
        parts = [str(output.get("blocked_reason") or "")]
        parts += [str(q) for q in output.get("open_questions") or []]
    except (OSError, ValueError, AttributeError, TypeError):
        parts = []
    question = " ".join(part.strip() for part in parts if part.strip())
    if question:
        entry["question"] = question[:QUESTION_CHARS]
    return entry


def _seconds_until(when: str) -> float:
    ends = datetime.strptime(when, _TIME).replace(tzinfo=UTC)
    return (ends - datetime.now(UTC)).total_seconds()


def _reported_file(repo: Repo, feature: str) -> Path:
    return repo.state_root / f"autopilot-{feature}.json"


def _load_reported(repo: Repo, feature: str) -> set[str]:
    """The held runs that an earlier `run` already returned for (AC12.3)."""
    path = _reported_file(repo, feature)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    except (OSError, ValueError) as e:
        raise StateError(f"can't read {path}: {e}") from None
    if not isinstance(data, dict) or not isinstance(data.get("reported"), list):
        raise StateError(f"{path} isn't an autopilot record")
    return {str(run_id) for run_id in data["reported"]}


def _report(repo: Repo, feature: str, reported: set[str], held: list[state.Run]) -> None:
    """Record that `run` returned for these held runs, so it doesn't again."""
    new = {r.run_id for r in held} - reported
    if new:
        reported |= new
        state.write_json(_reported_file(repo, feature), {"reported": sorted(reported)})


@contextlib.contextmanager
def _exclusive(repo: Repo, feature: str) -> Iterator[None]:
    """Hold `autopilot-<feature>.lock`, so only one `run` drives a feature (AC12.6)."""
    repo.state_root.mkdir(parents=True, exist_ok=True)
    path = repo.state_root / f"autopilot-{feature}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RefusedError(f"another `chargehand run --feature {feature}` is running") from None
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock
