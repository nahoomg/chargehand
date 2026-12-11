"""Typed errors. Each one carries the exit code the CLI returns for it (SPEC §4.8)."""


class ChargehandError(Exception):
    """A failure the CLI reports as one line on stderr, then exits with `exit_code`."""

    exit_code = 1


class ConfigError(ChargehandError):
    """`chargehand.toml` doesn't parse, or has an unknown key or a bad value."""


class GitError(ChargehandError):
    """A git command failed or timed out."""

    def __init__(self, args: list[str], returncode: int | None, stderr: str) -> None:
        self.args_list = args
        self.returncode = returncode
        self.stderr = stderr
        last = stderr.strip().splitlines()[-1] if stderr.strip() else "no error output"
        status = "timed out" if returncode is None else f"exited {returncode}"
        super().__init__(f"git {' '.join(args)} {status}: {last}")


class ProcError(ChargehandError):
    """A child process couldn't be started, or its process group wouldn't die."""


class StateError(ChargehandError):
    """The state root can't be used: a broken run record, a disallowed transition, a held lock."""


class NotFoundError(ChargehandError):
    """A ticket or run named on the command line doesn't exist."""


class UsageError(ChargehandError):
    """An argument is malformed in a way argparse can't check."""

    exit_code = 2


class StoppedError(ChargehandError):
    """A signal stopped the command. The exit code is 128 plus the signal's number."""

    def __init__(self, signal_name: str, signum: int) -> None:
        self.exit_code = 128 + signum
        super().__init__(f"stopped by {signal_name}")


class RefusedError(ChargehandError):
    """A policy refused the command: not ready, no free slot, no attempts, branch checked out."""

    exit_code = 4


class ConflictError(ChargehandError):
    """`accept` found that the run doesn't merge cleanly into the integration branch (AC5.4).

    The CLI prints `paths`, the conflicting paths, on stdout.
    """

    exit_code = 5

    def __init__(self, message: str, paths: tuple[str, ...]) -> None:
        self.paths = paths
        super().__init__(message)
