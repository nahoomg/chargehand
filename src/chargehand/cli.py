"""Command-line interface: parses arguments, prints results and maps outcomes to exit codes.

This is the only module that writes to stdout or exits the process. Results go to stdout,
and warnings and errors to stderr (SPEC §4.1, §4.8).
"""

import argparse
import json
import shutil
import signal
import sys
import threading
import time
import webbrowser
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from chargehand import (
    __version__,
    adapter,
    autopilot,
    classify,
    config,
    cooldown,
    delegate,
    doctor,
    integrate,
    lead,
    mcp,
    models,
    notes,
    paths,
    review,
    runs,
    state,
    supervise,
    tickets,
    ui,
    usage,
    view,
    watch,
)
from chargehand.errors import ChargehandError, ConflictError, UsageError
from chargehand.paths import Repo

EXIT_USAGE = 2
EXIT_TIMEOUT = 3  # wait ran out of time (SPEC §4.8)
STATUS_LIMIT = 50  # runs shown by `status` (SPEC §4.6)
WATCH_SECONDS = 1.0  # between redraws of `status --watch`
WAIT_TIMEOUT = "9m"


def _duration(text: str) -> int:
    try:
        return config.parse_duration(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _positive(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number of at least 1")
    return int(text)


def _day(text: str) -> str:
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date like 2027-01-20") from None


def _add_global_options(parser: argparse.ArgumentParser, *, top: bool = False) -> None:
    """`--repo` and `--json`, accepted before or after the subcommand (SPEC §4.1).

    The subcommand's copies default to SUPPRESS, so they never overwrite a value given
    before the subcommand.
    """
    parser.add_argument(
        "--repo",
        type=Path,
        metavar="PATH",
        default=None if top else argparse.SUPPRESS,
        help="the repository (default: the git top level of the current directory)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=False if top else argparse.SUPPRESS,
        help="print JSON instead of a table",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chargehand",
        description="Run Antigravity CLI workers under a Claude Code lead.",
    )
    parser.add_argument("--version", action="version", version=f"chargehand {__version__}")
    _add_global_options(parser, top=True)
    commands = parser.add_subparsers(dest="command", metavar="<command>")

    def command(name: str, handler, help_text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text, description=help_text)
        _add_global_options(sub)
        sub.set_defaults(handler=handler)
        return sub

    command("init", cmd_init, "write chargehand.toml from the template if it's missing")
    sub = command("tickets", cmd_tickets, "list tickets with their derived state")
    sub.add_argument("--feature", metavar="F")
    sub = command("frontier", cmd_frontier, "list the ready tickets, in id order")
    sub.add_argument("--feature", metavar="F")
    sub = command("mark-done", cmd_mark_done, "record a ticket as done outside Chargehand")
    sub.add_argument("ticket", help="feature/NN, or NN with --feature")
    sub.add_argument("--feature", metavar="F")
    sub = command("dispatch", cmd_dispatch, "prepare a run for a ready ticket")
    sub.add_argument("ticket", help="feature/NN, or NN with --feature")
    sub.add_argument("--feature", metavar="F")
    sub.add_argument("--note-file", type=Path, metavar="P", help="a note for the worker's brief")
    agents = sub.add_mutually_exclusive_group()
    agents.add_argument(
        "--agent", metavar="A", help="the agent to run it (default: the ticket's, or routed)"
    )
    agents.add_argument(
        "--agents",
        metavar="A,B",
        help="run it on two agents at once; accepting one drops the other",
    )
    sub = command("run", cmd_run, "dispatch, wait and retry until a decision point (autopilot)")
    sub.add_argument("--feature", required=True, metavar="F")
    sub.add_argument(
        "--notes-dir",
        type=Path,
        metavar="D",
        help="put D/<feature>-<NN>.md into each ticket's note",
    )
    sub.add_argument(
        "--retry",
        action="append",
        default=[],
        metavar="TICKET",
        help="dispatch a held ticket once more (repeatable)",
    )
    sub.add_argument(
        "--max-cooldown",
        type=_duration,
        default=autopilot.MAX_COOLDOWN,
        metavar="D",
        help="wait out a quota cooldown up to D, else return (default 30m)",
    )
    sub.add_argument(
        "--timeout",
        type=_duration,
        default=autopilot.TIMEOUT,
        metavar="D",
        help="return after D with no decision point (default 3h)",
    )
    sub.add_argument("--max-runs", type=int, metavar="N", help="start at most N runs, then return")
    sub.add_argument(
        "--dry-run", action="store_true", help="say what it would dispatch first, and stop"
    )
    sub = command("status", cmd_status, "list runs, free slots and the cooldown")
    sub.add_argument(
        "--watch", action="store_true", help="keep the view on screen until Ctrl-C (plain text)"
    )
    sub = command("wait", cmd_wait, "block until watched runs leave the active states")
    sub.add_argument(
        "runs", nargs="*", metavar="RUN", help="the runs to watch (default: all active)"
    )
    which = sub.add_mutually_exclusive_group()
    which.add_argument(
        "--any", dest="every", action="store_false", help="return when one finishes (default)"
    )
    which.add_argument("--all", dest="every", action="store_true", help="return when all have")
    sub.set_defaults(every=False)  # store_false alone would make --all the default
    sub.add_argument(
        "--timeout",
        type=_duration,
        default=config.parse_duration(WAIT_TIMEOUT),
        metavar="D",
        help=f"give up after D, like 90s or 9m (default {WAIT_TIMEOUT})",
    )
    sub = command("show", cmd_show, "print one view of a run")
    sub.add_argument("run")
    views = sub.add_mutually_exclusive_group()
    for name in runs.VIEWS:
        views.add_argument(f"--{name}", dest="view", action="store_const", const=name)
    sub.set_defaults(view="result")
    sub.add_argument(
        "--max-lines",
        type=_positive,
        default=runs.SHOW_LINES,
        metavar="N",
        help=f"print at most N lines (default {runs.SHOW_LINES})",
    )
    sub = command("review", cmd_review, "record the lead's verdict on a run in review")
    sub.add_argument("run")
    sub.add_argument("--verdict", required=True, choices=review.VERDICTS)
    sub.add_argument("--notes-file", required=True, type=Path, metavar="P")
    sub.add_argument(
        "--reviewer",
        default=review.DEFAULT_REVIEWER,
        metavar="NAME",
        help=f"who reviewed it (default {review.DEFAULT_REVIEWER})",
    )
    sub = command("accept", cmd_accept, "merge an approved run into its integration branch")
    sub.add_argument("run")
    sub = command("reject", cmd_reject, "send a run in review back with feedback")
    sub.add_argument("run")
    sub.add_argument("--feedback-file", required=True, type=Path, metavar="P")
    sub = command("cancel", cmd_cancel, "stop an active run")
    sub.add_argument("run")
    sub = command("usage", cmd_usage, "token totals per day, and the cost if [pricing] is set")
    sub.add_argument("--since", type=_day, metavar="YYYY-MM-DD", help="leave out earlier days")
    sub = command("clean", cmd_clean, "remove run clones (with --purge, all but the record)")
    which = sub.add_mutually_exclusive_group()
    which.add_argument("--run", metavar="R", help="one run instead of every finished one")
    which.add_argument("--finished", action="store_true", help="every finished run (default)")
    sub.add_argument(
        "--purge",
        action="store_true",
        help="keep only run.json and feedback.md, and delete the run ref",
    )
    sub = command("models", cmd_models, "list each agent's models, and the ones picked")
    sub.add_argument("--agent", metavar="A", help="only this agent")
    sub.add_argument(
        "--refresh", action="store_true", help="ask the agent's CLI for its models again"
    )
    sub = command("pick", cmd_pick, "pick a model and effort for an agent's next runs")
    sub.add_argument("agent")
    sub.add_argument("--model", default="", metavar="M", help="a model it offers")
    sub.add_argument("--effort", default="", metavar="E", help="a thinking level it takes")
    sub.add_argument("--clear", action="store_true", help="go back to chargehand.toml's")
    command(
        "activity",
        cmd_activity,
        "record what the lead's Claude Code session is doing, from a hook event on stdin",
    )
    sub = command("notes", cmd_notes, "list the notes the human left on the live view")
    sub.add_argument(
        "--take", action="store_true", help="print only the waiting notes and mark them read"
    )
    sub = command("ui", cmd_ui, "serve the live 2.5D view on 127.0.0.1")
    sub.add_argument("--port", type=int, default=0, metavar="N", help="port (default: any free)")
    sub.add_argument("--no-open", action="store_true", help="don't open a browser")
    sub.add_argument(
        "--show-output", action="store_true", help="show workers' output text, redacted"
    )
    sub.add_argument(
        "--show-prompts", action="store_true", help="show each run's brief and note, redacted"
    )
    sub = command("doctor", cmd_doctor, "check tools, config, sandbox and agy")
    sub.add_argument("--live", action="store_true", help="also send agy one tiny real prompt")
    command("mcp", cmd_mcp, "serve this repository to an MCP client over stdio")
    sub = command("ask", cmd_ask, "run a one-off task on an agent with a skill, no gates or merge")
    sub.add_argument("skill", help="the skill it needs, like image or research")
    sub.add_argument("task", help="what to do")
    sub.add_argument(
        "--input", action="append", default=[], type=Path, metavar="FILE", help="repeatable"
    )
    sub.add_argument("--agent", metavar="A", help="the agent to ask (default: routed by skill)")
    sub.add_argument("--wait", action="store_true", help="wait until it ends")
    sub.add_argument(
        "--timeout",
        type=_duration,
        default=delegate.WAIT_TIMEOUT,
        metavar="D",
        help="with --wait, give up after D (default 30m)",
    )
    sub = command("answer", cmd_answer, "print an ask's state, answer and files")
    sub.add_argument("ask_id", metavar="ID")
    sub.add_argument("--wait", action="store_true", help="wait until it ends")
    sub.add_argument(
        "--timeout",
        type=_duration,
        default=delegate.WAIT_TIMEOUT,
        metavar="D",
        help="with --wait, give up after D (default 30m)",
    )
    # The supervisor's entry point (SPEC §5). Without help= it stays out of the listing.
    sub = commands.add_parser("_supervise")
    _add_global_options(sub)
    sub.add_argument("run_id")
    sub.set_defaults(handler=cmd_supervise)
    sub = commands.add_parser("_ask")  # an ask's runner (SPEC §6.10)
    _add_global_options(sub)
    sub.add_argument("ask_id")
    sub.set_defaults(handler=cmd_ask_runner)
    return parser


def run(argv: Sequence[str] | None = None) -> int:
    """Parse the arguments, run the chosen subcommand, and return its exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_usage(sys.stderr)
        return EXIT_USAGE
    code = 1
    try:
        code = args.handler(args)
        return code
    except ChargehandError as e:
        code = e.exit_code
        message = str(e).replace("\n", " ")
        print(f"chargehand: {message}", file=sys.stderr)
        return e.exit_code
    except OSError as e:  # I/O on the state root or the files named on the command line
        reason = e.strerror or str(e)
        print(
            f"chargehand: {reason}: {e.filename}" if e.filename else f"chargehand: {reason}",
            file=sys.stderr,
        )
        return ChargehandError.exit_code
    finally:
        _log_lead(args, code)


def _log_lead(args: argparse.Namespace, code: int) -> None:
    """Record a lead command in lead.ndjson for the live views (docs/UI-PLAN.md §2.3)."""
    repo = getattr(args, "repo_found", None)
    if repo is None or args.command in ("wait", "activity"):  # they log their own lines
        return
    if getattr(args, "dry_run", False) or getattr(args, "watch", False):  # they only read
        return
    lead.log(
        repo,
        args.command,
        run=getattr(args, "run", None) if isinstance(getattr(args, "run", None), str) else None,
        ticket=getattr(args, "ticket", None),
        view=(
            getattr(args, "view", None)
            if args.command == "show"
            else ("take" if args.command == "notes" and args.take else None)
        ),
        ok=code == 0,
    )


def main(argv: Sequence[str] | None = None) -> NoReturn:
    """Console entry point: exit with the code that `run` returns."""
    sys.exit(run(argv))


def _repo(args: argparse.Namespace) -> Repo:
    repo = Repo.discover(args.repo or Path.cwd())
    args.repo_found = repo
    return repo


def _warn(warnings: Sequence[str]) -> None:
    for warning in warnings:
        print(f"chargehand: warning: {warning}", file=sys.stderr)


def _print_json(value: object) -> None:
    print(json.dumps(value, indent=2))


def _print_table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    widths = [max(len(str(cell)) for cell in column) for column in zip(header, *rows, strict=True)]
    for row in (header, *rows):
        cells = (str(cell).ljust(width) for cell, width in zip(row, widths, strict=True))
        print("  ".join(cells).rstrip())


def cmd_init(args: argparse.Namespace) -> int:
    repo = _repo(args)
    target = repo.root / config.FILENAME
    if config.write_template(repo.root):
        print(f"Wrote {target}.")
    else:
        print(f"{target} already exists; left it unchanged.")
    print(f"Next: set [verify] commands in {config.FILENAME}, then run `chargehand doctor`.")
    return 0


def _ticket_note(status: tickets.Status) -> str:
    if status.state == "blocked":
        parts = [f"waiting on {', '.join(status.waiting_on)}"] if status.waiting_on else []
        parts += ["in a dependency cycle"] if status.in_cycle else []
        return f" ({'; '.join(parts)})"
    if status.state in ("active", "review"):
        live = [r.run_id for r in status.runs if r.state in (*tickets.ACTIVE_STATES, "review")]
        return f" (run {', '.join(live)})"
    if status.state == "exhausted":
        return f" ({status.attempts_used} attempts used)"
    return ""


def cmd_tickets(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    view = runs.overview(repo, cfg, args.feature)
    _warn(view.warnings)
    if args.json:
        _print_json(
            {
                "tickets": [
                    {
                        "ticket": s.ticket.id,
                        "feature": s.ticket.feature,
                        "number": s.ticket.number,
                        "title": s.ticket.title,
                        "path": runs.relative_path(s.ticket.path, repo.root),
                        "state": s.state,
                        "blocked_by": list(s.ticket.blocked_by),
                        "waiting_on": list(s.waiting_on),
                        "in_cycle": s.in_cycle,
                        "attempts_used": s.attempts_used,
                    }
                    for s in view.statuses.values()
                ],
                "cycles": [list(cycle) for cycle in view.board.cycles],
                "warnings": view.warnings,
            }
        )
    elif view.statuses:
        rows = [
            (s.ticket.id, s.state, s.ticket.title + _ticket_note(s)) for s in view.statuses.values()
        ]
        _print_table(("TICKET", "STATE", "TITLE"), rows)
    return 0


def cmd_frontier(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    view = runs.overview(repo, cfg, args.feature)
    _warn(view.warnings)
    ready = tickets.frontier(view.statuses)
    if args.json:
        _print_json(
            [
                {
                    "ticket": t.id,
                    "title": t.title,
                    "path": runs.relative_path(t.path, repo.root),
                }
                for t in ready
            ]
        )
    else:
        for ticket in ready:
            print(ticket.id)
    return 0


def cmd_mark_done(args: argparse.Namespace) -> int:
    repo = _repo(args)
    ticket_id, recorded = runs.mark_done(repo, config.load(repo.root), args.ticket, args.feature)
    print(f"{ticket_id} marked done" if recorded else f"{ticket_id} was already marked done")
    return 0


def _read_text(path: Path, what: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise ChargehandError(f"can't read the {what} file {path}: {e}") from None


def cmd_dispatch(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    note = None if args.note_file is None else _read_text(args.note_file, "note")
    if args.agents is not None:
        names = [name.strip() for name in args.agents.split(",")]
        run_ids, warnings = runs.dispatch_pair(repo, cfg, args.ticket, args.feature, note, names)
    else:
        run_id, warnings = runs.dispatch(repo, cfg, args.ticket, args.feature, note, args.agent)
        run_ids = [run_id]
    _warn(warnings)
    if args.json:
        _print_json(
            {"run": run_ids[0], "runs": run_ids} if len(run_ids) > 1 else {"run": run_ids[0]}
        )
    else:
        for run_id in run_ids:
            print(run_id)
    return 0


def _age(created_at: str, now: datetime) -> str:
    try:
        then = datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return "?"
    seconds = max(0, int((now - then).total_seconds()))
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def _board(
    cfg: config.Config, repo: Repo, finished: Sequence[state.Run], active: Sequence[str]
) -> dict[str, object]:
    """The JSON that `status` and `wait` print (SPEC §4.6)."""
    return {
        "finished": [
            {
                "run": r.run_id,
                "ticket": r.ticket,
                "state": r.state,
                "reason": r.reason,
                "gates": r.gates,
                "summary": r.worker_summary,
            }
            for r in finished
        ],
        "active": list(active),
        "slots_free": runs.free_slots(cfg, state.load_runs(repo)[0], repo),
        "cooldown_until": cooldown.until(
            repo, account=config.account_of(cfg.agents.get(cfg.agents.default))
        ),
        "cooldowns": _cooldowns(cfg, repo),
    }


def _cooldowns(cfg: config.Config, repo: Repo) -> dict[str, str]:
    """Each configured agent's account with a cooldown running, and when it ends (AC6.1)."""
    accounts = sorted({config.account_of(agent) for agent in cfg.agents.all})
    found = {account: cooldown.until(repo, account=account) for account in accounts}
    return {account: until for account, until in found.items() if until is not None}


def _watch(repo: Repo, cfg: config.Config) -> int:
    """`status --watch`: redraw in place on a terminal, else print a block per change."""
    terminal = sys.stdout.isatty()
    seen = None
    try:
        if terminal:
            print("\x1b[2J", end="")
        while True:
            snap = view.snapshot(repo, cfg)
            now = datetime.now(UTC)
            if terminal:
                size = shutil.get_terminal_size()
                lines = watch.render(snap, now, size.columns, max(2, size.lines - 1))
                print("\x1b[H" + "".join(f"{line}\x1b[K\n" for line in lines) + "\x1b[J", end="")
            elif (key := watch.key(snap)) != seen:
                print("\n".join(watch.render(snap, now, 160)), end="\n\n")
                seen = key
            sys.stdout.flush()
            time.sleep(WATCH_SECONDS)
    except KeyboardInterrupt:
        return 0


def cmd_status(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    if args.watch:
        if args.json:
            raise UsageError("--watch prints text; leave out --json")
        return _watch(repo, cfg)
    _warn(runs.reap_lost(repo))
    all_runs, warnings = state.load_runs(repo)
    _warn(warnings)
    shown = all_runs[:STATUS_LIMIT]
    active = [r.run_id for r in all_runs if r.state in state.ACTIVE_STATES]
    board = _board(cfg, repo, shown, active)
    slots_free, cooldown_until = board["slots_free"], board["cooldown_until"]
    active_agents = [agent for _, agent in runs.active_work(repo, all_runs)]
    agents = runs.agent_slots(repo, cfg, active_agents)
    if args.json:
        board["agents"] = [
            {
                "name": slot.agent.name,
                "kind": slot.agent.kind,
                "skills": list(slot.agent.skills),
                "active": slot.active,
                "max_parallel": slot.agent.max_parallel,
                "slots_free": slot.slots_free,
                "cooldown_until": slot.cooldown_until,
            }
            for slot in agents
        ]
        _print_json(board)
        return 0
    now = datetime.now(UTC)
    if shown:
        rows = [
            (
                r.run_id,
                r.ticket,
                runs.run_agent(r),
                r.state,
                r.reason or "-",
                r.gates or "-",
                _age(r.created_at, now),
            )
            for r in shown
        ]
        _print_table(("RUN", "TICKET", "AGENT", "STATE", "REASON", "GATES", "AGE"), rows)
        print()
    rows = [
        (
            slot.agent.name,
            slot.agent.kind,
            ",".join(slot.agent.skills) or "-",
            str(slot.active),
            f"{slot.slots_free}/{slot.agent.max_parallel}",
            slot.cooldown_until or "-",
        )
        for slot in agents
    ]
    _print_table(("AGENT", "KIND", "SKILLS", "ACTIVE", "FREE", "COOLDOWN"), rows)
    print(f"slots_free: {slots_free}")
    print(f"cooldown_until: {cooldown_until or '-'}")
    others = {a: u for a, u in board["cooldowns"].items() if u != cooldown_until}
    if others:  # the other accounts' cooldowns, when one runs
        print("cooldowns: " + ", ".join(f"{a} until {u}" for a, u in others.items()))
    return 0


def cmd_wait(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    lead.log(repo, "wait")
    try:
        waited = runs.wait(repo, args.runs, every=args.every, timeout=args.timeout)
    finally:
        lead.log(repo, "wait-end")
    _warn(waited.warnings)
    _print_json(_board(cfg, repo, waited.finished, waited.active))
    return EXIT_TIMEOUT if waited.timed_out else 0


def cmd_run(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    outcome = autopilot.run(
        repo,
        cfg,
        args.feature,
        notes_dir=args.notes_dir,
        retry=args.retry,
        max_cooldown=args.max_cooldown,
        timeout=args.timeout,
        max_runs=args.max_runs,
        dry_run=args.dry_run,
    )
    _warn(outcome.warnings)
    print(json.dumps(outcome.to_json(), separators=(",", ":")))  # one line (SPEC §4.6.1)
    return EXIT_TIMEOUT if outcome.stop == "timeout" else 0


def cmd_show(args: argparse.Namespace) -> int:
    repo = _repo(args)
    lockfiles = config.load(repo.root).limits.lockfiles if args.view == "diff" else ()
    print(runs.show(repo, args.run, args.view, args.max_lines, lockfiles), end="")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    repo = _repo(args)
    run = runs.find_run(repo, args.run)
    notes = _read_text(args.notes_file, "notes")
    updated = review.record(repo, run.run_id, args.verdict, notes, args.reviewer)
    reviewer = updated.review["reviewer"]
    if args.json:
        _print_json({"run": updated.run_id, "verdict": args.verdict, "reviewer": reviewer})
    else:
        print(f"{updated.run_id}: {args.verdict}, by {reviewer}")
    return 0


def cmd_accept(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    run = runs.find_run(repo, args.run)
    try:
        accepted = integrate.accept(repo, cfg, run.run_id)
    except ConflictError as e:
        if args.json:
            _print_json({"run": run.run_id, "conflicts": list(e.paths)})
        else:
            for path in e.paths:  # the result: the conflicting paths, one per line (SPEC §4.1)
                print(path)
        raise
    done = accepted.run
    _warn(list(accepted.warnings))
    if args.json:
        _print_json(
            {
                "run": done.run_id,
                "integration_branch": done.integration_branch,
                "integrated_sha": done.integrated_sha,
                "log": list(accepted.log),
            }
        )
        return 0
    print(f"{done.run_id}: integrated into {done.integration_branch} at {done.integrated_sha}")
    for line in accepted.log:
        print(line)
    return 0


def cmd_reject(args: argparse.Namespace) -> int:
    repo = _repo(args)
    run = runs.find_run(repo, args.run)
    feedback = _read_text(args.feedback_file, "feedback")
    rejected = integrate.reject(repo, run.run_id, feedback)
    if args.json:
        _print_json({"run": rejected.run_id, "state": rejected.state})
    else:
        print(f"{rejected.run_id}: {rejected.state}")
    return 0


def cmd_cancel(args: argparse.Namespace) -> int:
    run = runs.cancel(_repo(args), args.run)
    if args.json:
        _print_json({"run": run.run_id, "state": run.state})
    elif run.state == "canceled":
        print(f"{run.run_id}: canceled")
    else:
        print(f"{run.run_id}: {run.state}, before the cancel took effect")
    return 0


def cmd_usage(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    all_runs, warnings = state.load_runs(repo)
    _warn(warnings)
    days, total = usage.by_day(all_runs, args.since)
    priced = usage.cost(total.tokens, cfg.pricing) is not None

    def entry(day: usage.Total) -> dict[str, object]:
        values: dict[str, object] = {"runs": day.runs, **day.tokens}
        if priced:
            spent = usage.row_cost(day, days, cfg.pricing)
            values["cost"] = None if spent is None else round(spent, 6)
        return values

    if args.json:
        listed = [{"date": day.label, "agent": day.agent, **entry(day)} for day in days]
        _print_json({"days": listed, "total": entry(total)})
        return 0
    header = ["DATE", "AGENT", "RUNS", "INPUT", "OUTPUT", "THINKING", "CACHE_READ", "TOTAL"]
    rows = []
    for day in [*days, total]:
        tokens = (str(day.tokens[key]) for key in classify.USAGE_KEYS)
        row = [day.label, day.agent or "-", str(day.runs), *tokens]
        if priced:
            spent = usage.row_cost(day, days, cfg.pricing)
            row.append("-" if spent is None else f"{spent:.4f}")
        rows.append(row)
    _print_table([*header, "COST"] if priced else header, rows)
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    """Each agent's models, configured and picked ones (UI-PLAN §5.8)."""
    repo = _repo(args)
    cfg = config.load(repo.root)
    agents = [adapter.agent_named(cfg, args.agent)] if args.agent else list(cfg.agents.all)
    warnings = []
    if args.refresh:
        for agent in agents:
            if agent.kind in models.LISTS:
                try:
                    models.refresh(repo, cfg, agent)
                except ChargehandError as e:
                    warnings.append(str(e))
    _warn(warnings)
    offered = [o for o in models.offer(repo, cfg) if o["agent"] in {a.name for a in agents}]
    if args.json:
        _print_json({"agents": offered})
        return 0
    rows = []
    for o in offered:
        ids = [lv["id"] for f in o["families"] for lv in f["levels"]] or o["suggested"]
        using = o["using"]
        rows.append(
            (
                o["agent"],
                o["kind"],
                using["model"] or "(default)",
                using["effort"] or "-",
                "yes" if o["pick"] else "-",
                ", ".join(ids) or ("-" if o["lists"] else "any"),
            )
        )
    _print_table(("AGENT", "KIND", "MODEL", "EFFORT", "PICKED", "OFFERS"), rows)
    return 0


def cmd_pick(args: argparse.Namespace) -> int:
    """Pick a model and effort for an agent's next runs, or clear the pick (UI-PLAN §5.8)."""
    repo = _repo(args)
    cfg = config.load(repo.root)
    if args.clear and (args.model or args.effort):
        raise UsageError("--clear takes no --model or --effort")
    if not args.clear and not (args.model or args.effort):
        raise UsageError("give --model, --effort or --clear")
    picked = models.pick(repo, cfg, args.agent, args.model, args.effort)
    if args.json:
        _print_json({"agent": args.agent, **picked})
    elif args.clear:
        print(f"{args.agent}: back to chargehand.toml's model and effort")
    else:
        print(f"{args.agent}: {picked['model'] or '(its model)'} {picked['effort']}".rstrip())
    return 0


def cmd_activity(args: argparse.Namespace) -> int:
    """Log a phrase for the hook event on stdin (UI-PLAN §2.4). A plugin hook runs it on
    every tool call, so it prints nothing and exits 0 whatever happens."""
    try:
        event = json.loads(sys.stdin.read(1 << 20))
        if not isinstance(event, dict):
            return 0
        cwd = event.get("cwd") if isinstance(event.get("cwd"), str) else None
        repo = Repo.discover(Path(args.repo or cwd or Path.cwd()))
        text = lead.phrase(event)
        if event.get("tool_name") in (lead.PLAN_TOOL, "TaskUpdate"):
            plan_path = repo.state_root / lead.PLAN_FILE
            try:
                saved = json.loads(plan_path.read_text(encoding="utf-8"))
                steps, status = list(saved["steps"]), list(saved["status"])
            except (OSError, ValueError, KeyError, TypeError):
                steps, status = [], []
            text = lead.plan_phrase(event, steps, status)
            plan_path.parent.mkdir(parents=True, exist_ok=True)
            plan_path.write_text(json.dumps({"steps": steps, "status": status}), encoding="utf-8")
        if text is None:
            return 0
        lead.log(repo, "activity", text=lead.clean(text))
    except (ValueError, OSError, ChargehandError):
        pass
    return 0


def cmd_notes(args: argparse.Namespace) -> int:
    """List notes from the live view; with --take, hand over the waiting ones (UI-PLAN §5.6)."""
    repo = _repo(args)
    found = notes.take(repo) if args.take else notes.recent(repo)
    if args.json:
        _print_json({"notes": found})
        return 0
    if args.take:
        if found:
            print(notes.as_text(found))
        return 0
    if found:
        _print_table(
            ("NOTE", "AT", "STATUS", "TEXT"),
            [(n["id"], n["at"], n["status"], " ".join(n["text"].split())[:60]) for n in found],
        )
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    """Serve the live view until Ctrl-C, SIGTERM or SIGHUP (docs/UI-PLAN.md §3.1)."""
    repo = _repo(args)
    cfg = config.load(repo.root)
    if not 0 <= args.port <= 65535:
        raise UsageError(f"--port {args.port} isn't a port number")
    app = ui.App(repo, cfg, show_output=args.show_output, show_prompts=args.show_prompts)
    try:
        server = ui.Server(app, args.port)
    except OSError as e:
        raise ChargehandError(f"can't listen on {ui.HOST}:{args.port}: {e.strerror}") from None
    stop = threading.Event()
    previous = {
        sig: signal.signal(sig, lambda *_: stop.set()) for sig in (signal.SIGTERM, signal.SIGHUP)
    }
    server.start()
    try:
        print(server.url, flush=True)
        if args.show_output or args.show_prompts:
            print(
                "chargehand: warning: the page shows worker text; it's redacted, not vetted",
                file=sys.stderr,
            )
        if not args.no_open:
            webbrowser.open(server.url)
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    report = doctor.run(_repo(args), live=args.live)
    if args.json:
        checks = [{"name": c.name, "level": c.level, "detail": c.detail} for c in report.checks]
        _print_json({"sandbox": report.sandbox, "errors": report.errors, "checks": checks})
    else:
        for check in report.checks:
            print(f"{check.level:<5}  {check.name}: {check.detail}")
        print(f"sandbox: {report.sandbox or 'none'}")
    return 1 if report.errors else 0


def cmd_mcp(args: argparse.Namespace) -> int:
    repo = _repo(args)
    protocol = sys.stdout.buffer
    sys.stdout = sys.stderr  # stdout carries protocol messages only (SPEC §4.9)
    return mcp.serve(repo, sys.stdin.buffer, protocol)


def _print_ask(ask: delegate.Ask, as_json: bool) -> None:
    if as_json:
        _print_json(ask.to_json())
        return
    print(f"ask: {ask.ask_id}")
    end = f" ({ask.reason}: {ask.detail})" if ask.reason else ""
    print(f"state: {ask.state}{end}")
    print(f"answer: {ask.answer or '-'}")
    for path in ask.files:
        print(f"file: {path}")


def cmd_ask(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    ask = delegate.start(repo, cfg, args.skill, args.task, args.input, args.agent)
    timed_out = False
    if args.wait:
        ask, timed_out = delegate.wait(repo, ask.ask_id, args.timeout)
    _print_ask(ask, args.json)
    return EXIT_TIMEOUT if timed_out else 0


def cmd_answer(args: argparse.Namespace) -> int:
    repo = _repo(args)
    if args.wait:
        ask, timed_out = delegate.wait(repo, args.ask_id, args.timeout)
    else:
        ask, timed_out = delegate.read(repo, args.ask_id), False
    _print_ask(ask, args.json)
    return EXIT_TIMEOUT if timed_out else 0


def cmd_ask_runner(args: argparse.Namespace) -> int:
    if not delegate.ASK_ID.fullmatch(args.ask_id):
        raise UsageError(f"not an ask id: {args.ask_id!r}")
    return delegate.main(_repo(args), args.ask_id)


def cmd_supervise(args: argparse.Namespace) -> int:
    if not paths.RUN_ID.fullmatch(args.run_id):
        raise UsageError(f"not a run id: {args.run_id!r}")
    return supervise.main(_repo(args), args.run_id)


def cmd_clean(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cleaned, warnings = runs.clean(repo, args.run, args.purge)
    _warn(warnings)
    for entry in cleaned:
        if entry.removed:
            *rest, last = entry.removed
            print(f"{entry.run_id}: removed {', '.join(rest) + ' and ' if rest else ''}{last}")
        else:
            print(f"{entry.run_id}: nothing to remove")
    if not cleaned:
        print("nothing to clean")
    return 0
