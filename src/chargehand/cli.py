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

from chargehand import __version__, config, paths, runs, state, supervise, tickets
from chargehand.errors import ChargehandError, UsageError
from chargehand.paths import Repo

EXIT_USAGE = 2
STATUS_LIMIT = 50  # runs shown by `status` (SPEC §4.6)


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
    command("status", cmd_status, "list runs, free slots and the cooldown")
    sub = command("clean", cmd_clean, "remove run clones (with --purge, all but the record)")
    which = sub.add_mutually_exclusive_group()
    which.add_argument("--run", metavar="R", help="one run instead of every finished one")
    which.add_argument("--finished", action="store_true", help="every finished run (default)")
    sub.add_argument(
        "--purge",
        action="store_true",
        help="keep only run.json and feedback.md, and delete the run ref",
    )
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


def cmd_dispatch(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    note = None
    if args.note_file is not None:
        try:
            note = args.note_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise ChargehandError(f"can't read the note file {args.note_file}: {e}") from None
    run_id, warnings = runs.dispatch(repo, cfg, args.ticket, args.feature, note)
    _warn(warnings)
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


def cmd_status(args: argparse.Namespace) -> int:
    repo = _repo(args)
    cfg = config.load(repo.root)
    _warn(runs.reap_lost(repo))
    all_runs, warnings = state.load_runs(repo)
    _warn(warnings)
    shown = all_runs[:STATUS_LIMIT]
    active = [r.run_id for r in all_runs if r.state in state.ACTIVE_STATES]
    slots_free = max(0, cfg.worker.max_parallel - len(active))
    cooldown_until = None  # the quota cooldown arrives in Phase 2
    if args.json:
        _print_json(
            {
                "finished": [
                    {
                        "run": r.run_id,
                        "ticket": r.ticket,
                        "state": r.state,
                        "reason": r.reason,
                        "gates": r.gates,
                        "summary": r.worker_summary,
                    }
                    for r in shown
                ],
                "active": active,
                "slots_free": slots_free,
                "cooldown_until": cooldown_until,
            }
        )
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
