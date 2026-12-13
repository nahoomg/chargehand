"""Command-line interface: parses arguments, prints results and maps outcomes to exit codes.

This is the only module that writes to stdout or exits the process.
"""

import argparse
import sys
from collections.abc import Sequence
from typing import NoReturn

from chargehand import __version__

EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chargehand",
        description="Run Antigravity CLI workers under a Claude Code lead.",
    )
    parser.add_argument("--version", action="version", version=f"chargehand {__version__}")
    # Later phases register their subcommands here, each with set_defaults(handler=...).
    parser.add_subparsers(dest="command", metavar="<command>")
    return parser


def run(argv: Sequence[str] | None = None) -> int:
    """Parse the arguments, run the chosen subcommand, and return its exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_usage(sys.stderr)
        return EXIT_USAGE
    return args.handler(args)


def main(argv: Sequence[str] | None = None) -> NoReturn:
    """Console entry point: exit with the code that `run` returns."""
    sys.exit(run(argv))
