"""Command-line interface: parses arguments, prints results and maps outcomes to exit codes.

This is the only module that writes to stdout or exits the process. Results go to stdout,
and warnings and errors to stderr (SPEC §4.1, §4.8).
"""

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from chargehand import (
    __version__,
    autopilot,
    classify,
    config,
    cooldown,
    doctor,
    integrate,
    mcp,
    paths,
    review,
    runs,
    state,
    supervise,
    tickets,
    usage,
)
from chargehand.errors import ChargehandError, ConflictError, UsageError
from chargehand.paths import Repo

EXIT_USAGE = 2
EXIT_TIMEOUT = 3  # wait ran out of time (SPEC §4.8)
STATUS_LIMIT = 50  # runs shown by `status` (SPEC §4.6)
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
    command("status", cmd_status, "list runs, free slots and the cooldown")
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
    for view in runs.VIEWS:
        views.add_argument(f"--{view}", dest="view", action="store_const", const=view)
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
    sub = command("doctor", cmd_doctor, "check tools, config, sandbox and agy")
    sub.add_argument("--live", action="store_true", help="also send agy one tiny real prompt")
    command("mcp", cmd_mcp, "serve this repository to an MCP client over stdio")
    # The supervisor's entry point (SPEC §5). Without help= it stays out of the listing.
    sub = commands.add_parser("_supervise")
    _add_global_options(sub)
    sub.add_argument("run_id")
    sub.set_defaults(handler=cmd_supervise)
    return parser


def run(argv: Sequence[str] | None = None) -> int:
    """Parse the arguments, run the chosen subcommand, and return its exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_usage(sys.stderr)
        return EXIT_USAGE
    try:
        return args.handler(args)
    except ChargehandError as e:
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


def main(argv: Sequence[str] | None = None) -> NoReturn:
    """Console entry point: exit with the code that `run` returns."""
    sys.exit(run(argv))


def _repo(args: argparse.Namespace) -> Repo:
    return Repo.discover(args.repo or Path.cwd())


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
    run_id, warnings = runs.dispatch(repo, cfg, args.ticket, args.feature, note)
    _warn(warnings)
    if args.json:
        _print_json({"run": run_id})
    else:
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
        "slots_free": max(0, cfg.worker.max_parallel - len(active)),
        "cooldown_until": cooldown.until(repo),
    }


def cmd_status(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    _warn(runs.reap_lost(repo))
    all_runs, warnings = state.load_runs(repo)
    _warn(warnings)
    shown = all_runs[:STATUS_LIMIT]
    active = [r.run_id for r in all_runs if r.state in state.ACTIVE_STATES]
    board = _board(cfg, repo, shown, active)
    slots_free, cooldown_until = board["slots_free"], board["cooldown_until"]
    if args.json:
        _print_json(board)
        return 0
    now = datetime.now(UTC)
    if shown:
        rows = [
            (r.run_id, r.ticket, r.state, r.reason or "-", r.gates or "-", _age(r.created_at, now))
            for r in shown
        ]
        _print_table(("RUN", "TICKET", "STATE", "REASON", "GATES", "AGE"), rows)
    print(f"slots_free: {slots_free}")
    print(f"cooldown_until: {cooldown_until or '-'}")
    return 0


def cmd_wait(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    waited = runs.wait(repo, args.runs, every=args.every, timeout=args.timeout)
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
    )
    _warn(outcome.warnings)
    print(json.dumps(outcome.to_json(), separators=(",", ":")))  # one line (SPEC §4.6.1)
    return EXIT_TIMEOUT if outcome.stop == "timeout" else 0


def cmd_show(args: argparse.Namespace) -> int:
    print(runs.show(_repo(args), args.run, args.view, args.max_lines), end="")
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
            values["cost"] = round(usage.cost(day.tokens, cfg.pricing) or 0.0, 6)
        return values

    if args.json:
        _print_json(
            {"days": [{"date": day.label, **entry(day)} for day in days], "total": entry(total)}
        )
        return 0
    header = ["DATE", "RUNS", "INPUT", "OUTPUT", "THINKING", "CACHE_READ", "TOTAL"]
    rows = []
    for day in [*days, total]:
        row = [day.label, str(day.runs), *(str(day.tokens[key]) for key in classify.USAGE_KEYS)]
        if priced:
            row.append(f"{usage.cost(day.tokens, cfg.pricing):.4f}")
        rows.append(row)
    _print_table([*header, "COST"] if priced else header, rows)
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
