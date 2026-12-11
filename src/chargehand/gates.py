"""The gates a finished run passes before review, in SPEC §6.6's order (AC4.1).

Every gate runs, even after one fails. `commits`, `scope` and `tests_not_weakened` only
read the clone's history: `commits` through git pinned to the clone (SPEC §6.5), the two
diff gates through a bare view of its objects that ignores the worker's attributes (§6.6).
`secrets` reads the run ref in the main repo. Repository code runs only in `verify` and
`extra`, after them.
"""

import collections
import functools
import json
import re
import shlex
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from chargehand import adapter, gitx, paths, proc, sandbox, state
from chargehand.config import Config, Limits, format_duration
from chargehand.errors import ProcError
from chargehand.paths import Repo

ORDER = ("commits", "scope", "tests_not_weakened", "secrets", "verify", "extra")
EVIDENCE_LINES = 200  # at most, per gate (AC4.1)


@dataclass(frozen=True)
class Gate:
    name: str
    result: str  # pass, fail, warn or skip
    detail: str
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class Report:
    overall: str  # pass or fail
    gates: tuple[Gate, ...]

    @property
    def failed(self) -> tuple[Gate, ...]:
        return tuple(gate for gate in self.gates if gate.result == "fail")


def run_all(
    repo: Repo,
    run: state.Run,
    cfg: Config,
    git_changes: Sequence[str] = (),
    *,
    test_result: str | None = None,
    canceled: Callable[[], bool] | None = None,
) -> Report:
    """Run every gate on `base..head` of the run's clone, then write gates.json and the logs.

    `head` is the commit HEAD names when the gates start, so every gate sees the same one.
    `git_changes` is what the worker changed in the clone's git setup, which
    workspace.secure has put back. `test_result` is the worker's word on its own tests,
    which `verify` reports and never trusts (AC4.5). Once `canceled` says so, gitleaks and
    the commands stop.
    """
    run_dir = repo.run_dir(run.run_id)
    ws = run_dir / paths.WS
    clone = gitx.Clone(ws)  # pinned to its own .git (SPEC §6.5)
    head = gitx.rev_parse(clone, "HEAD")
    found = [commits(clone, run.base_sha, head, run.branch, git_changes)]
    if head is None:
        found += [Gate(name, "skip", "HEAD names no commit") for name in ORDER[1:3]]
    else:
        view = gitx.object_view(clone, run_dir / paths.GATES_DIR / paths.VIEW)
        found.append(scope(view, run.base_sha, head, cfg.limits))
        found.append(tests_not_weakened(view, run.base_sha, head, cfg.limits))
    found.append(secrets(repo, run, cfg, canceled))
    # In the sandbox the worker ran in, which dispatch chose (SPEC §6.5).
    wrap = functools.partial(sandbox.wrap, run.sandbox or "scoped", cfg.sandbox, workdir=ws)
    shell = Shell(ws, adapter.base_env(cfg, run.run_id), cfg.verify.timeout, canceled, wrap)
    found.append(verify(shell, cfg.verify.commands, test_result))
    values = {"base": run.base_sha, "head": head or "HEAD", "ws": str(ws)}
    found.append(extra(shell, cfg.gates.extra, values))
    report = Report("fail" if any(g.result == "fail" for g in found) else "pass", tuple(found))
    write(run_dir, report)
    return report


def commits(
    clone: gitx.Clone, base_sha: str, head: str | None, branch: str, git_changes: Sequence[str] = ()
) -> Gate:
    """At least one commit beyond the base, on the run's branch, nothing uncommitted, and the
    clone's git setup left alone (SPEC §6.6). Ignored files don't count as uncommitted.
    """
    on = gitx.head_branch(clone)
    count = gitx.count_commits(clone, base_sha, head) if head else 0
    log = gitx.log_oneline(clone, base_sha, head, EVIDENCE_LINES) if head else []
    dirty = gitx.status_porcelain(clone)
    evidence = (
        f"$ git log --oneline {base_sha[:12]}..HEAD",
        *log,
        "$ git status --porcelain",
        *dirty,
        *(f"restored after the worker changed it: {name}" for name in git_changes),
    )
    problems = []
    if on != f"refs/heads/{branch}":
        problems.append(f"HEAD is on {on or 'a detached commit'}, not {branch}")
    if head is None:
        problems.append("HEAD names no commit")
    elif count == 0:
        problems.append("no commits beyond the base")
    if dirty:
        problems.append(_count(len(dirty), "uncommitted change"))
    if git_changes:
        problems.append(f"the worker changed the clone's git setup: {', '.join(git_changes)}")
    if problems:
        return Gate("commits", "fail", "; ".join(problems), evidence)
    return Gate("commits", "pass", f"{_count(count, 'commit')}, nothing uncommitted", evidence)


def scope(view: gitx.ObjectView | gitx.Clone, base: str, head: str, limits: Limits) -> Gate:
    """No forbidden path changed, and the change is within the size limits (AC4.2).

    A renamed file's old and new paths both count. Lockfiles count toward the files but
    not the lines, and binary files count as 0 lines.
    """
    stats = gitx.diff_numstat(view, base, head)
    lines = 0
    listing = [f"$ git diff --numstat -M {base[:12]}..{head[:12]}"]
    forbidden: list[str] = []
    for stat in stats:
        locked = is_lockfile(stat.path, limits.lockfiles)
        if not locked:
            lines += (stat.added or 0) + (stat.removed or 0)
        name = f"{stat.old_path} => {stat.path}" if stat.old_path else stat.path
        added, removed = ("-" if n is None else n for n in (stat.added, stat.removed))
        listing.append(f"{added}\t{removed}\t{name}" + ("\t(lockfile)" if locked else ""))
        for path in (stat.old_path, stat.path):
            if path and path not in forbidden and matches_any(limits.forbidden_paths, path):
                forbidden.append(path)
    problems = []
    if forbidden:
        problems.append(f"forbidden paths changed: {', '.join(forbidden)}")
    if len(stats) > limits.max_files:
        problems.append(f"{len(stats)} files changed, more than max_files ({limits.max_files})")
    if lines > limits.max_lines:
        problems.append(f"{lines} lines changed, more than max_lines ({limits.max_lines})")
    evidence = (*(f"forbidden: {path}" for path in forbidden), *listing)
    if problems:
        return Gate("scope", "fail", "; ".join(problems), evidence)
    return Gate("scope", "pass", f"{_count(len(stats), 'file')}, {_count(lines, 'line')}", evidence)


def tests_not_weakened(
    view: gitx.ObjectView | gitx.Clone, base: str, head: str, limits: Limits
) -> Gate:
    """Fail when a test file is deleted, moved out of the test paths or changed into another
    type of file, such as a link. Warn when removed lines look like tests (AC4.3).
    """
    problems = []
    for change in gitx.diff_name_status(view, base, head):
        is_test = matches_any(limits.test_paths, change.path)
        if change.status == "D" and is_test:
            problems.append(f"deleted {change.path}")
        elif change.status == "T" and is_test:
            problems.append(f"changed {change.path} into another type of file")
        elif (
            change.status == "R"
            and not is_test
            and matches_any(limits.test_paths, change.old_path or "")
        ):
            problems.append(f"moved {change.old_path} out of the test paths, to {change.path}")
    patterns = [re.compile(pattern) for pattern in limits.test_patterns]
    suspects = [
        found
        for found in gitx.removed_lines(view, base, head)
        if any(pattern.search(found.line) for pattern in patterns)
    ]
    evidence = (*problems, *(f"removed from {found.path}: {found.line}" for found in suspects))
    if problems:
        return Gate("tests_not_weakened", "fail", "; ".join(problems), evidence)
    if suspects:
        detail = f"{_count(len(suspects), 'removed line')} matching test_patterns"
        return Gate("tests_not_weakened", "warn", detail, evidence)
    return Gate("tests_not_weakened", "pass", "no test file deleted, moved out or retyped")


GITLEAKS_MIN = (8, 16)
GITLEAKS_GIT = (8, 19)  # the first version with the `git` subcommand
GITLEAKS_REPORT = "gitleaks.json"
LEAKS_FOUND = 7  # gitleaks's exit code when it finds a leak (--exit-code)
VERSION_TIMEOUT = 30  # seconds for `gitleaks version`


def secrets(
    repo: Repo, run: state.Run, cfg: Config, canceled: Callable[[], bool] | None = None
) -> Gate:
    """gitleaks over the run's commits, as fetched back into the run ref (AC4.4).

    It scans the main repo, never the clone: gitleaks reads .gitleaks.toml and
    .gitleaksignore from the directory it scans, so in the clone the worker could hide its
    own secret (SPEC §6.6). The run ref holds the commits that accept merges.
    """
    head = gitx.rev_parse(repo.root, run.run_ref)
    if head is None:
        return Gate("secrets", "skip", "no commits were fetched back to scan")
    binary = shutil.which("gitleaks")
    if binary is None:
        return _without_gitleaks(cfg, "gitleaks isn't installed")
    gates_dir = repo.run_dir(run.run_id) / paths.GATES_DIR
    gates_dir.mkdir(parents=True, exist_ok=True)
    env = gitx.tool_env()
    try:
        asked = _capture([binary, "version"], gates_dir, env, VERSION_TIMEOUT, canceled)
    except ProcError as e:
        return Gate("secrets", "fail", f"gitleaks couldn't run: {e}")
    version = _version(" ".join(asked.lines)) if asked.finished.returncode == 0 else None
    if version is not None and version < GITLEAKS_MIN:
        return _without_gitleaks(cfg, f"gitleaks {'.'.join(map(str, version))} is older than 8.16")
    report = gates_dir / GITLEAKS_REPORT
    report.unlink(missing_ok=True)
    scanned = f"{run.base_sha}..{head}"
    options = [
        f"--log-opts=--no-ext-diff --no-textconv {scanned}",
        *("--report-format", "json", "--report-path", str(report)),
        *("--redact", "--no-banner", "--exit-code", str(LEAKS_FOUND)),
    ]
    if version is not None and version >= GITLEAKS_GIT:
        argv = [binary, "git", *options, str(repo.root)]
    else:  # 8.16 to 8.18, or a build that doesn't say: every 8.x has `detect`
        argv = [binary, "detect", "--source", str(repo.root), *options]
    try:
        done = _capture(argv, gates_dir, env, cfg.verify.timeout, canceled)
    except ProcError as e:
        return Gate("secrets", "fail", f"gitleaks couldn't run: {e}")
    short = f"{run.base_sha[:12]}..{head[:12]}"
    evidence = (f"$ {shlex.join(argv)}", *done.lines)
    if done.finished.killed:
        return Gate(
            "secrets", "fail", _stopped("gitleaks", done.finished, cfg.verify.timeout), evidence
        )
    if done.finished.returncode == 0:
        return Gate("secrets", "pass", f"no leaks in {short}", evidence)
    if done.finished.returncode == LEAKS_FOUND:
        leaks = _leaks(report)
        detail = f"gitleaks found {_count(len(leaks), 'leak')} in {short}"
        return Gate("secrets", "fail", detail, (*leaks, *evidence))
    return Gate("secrets", "fail", f"gitleaks exited {done.finished.returncode}", evidence)


def _without_gitleaks(cfg: Config, why: str) -> Gate:
    """A missing or unusable gitleaks fails the gate only when it's required (AC4.4)."""
    if cfg.gates.gitleaks == "required":
        return Gate("secrets", "fail", f'{why}, and [gates] gitleaks = "required"')
    return Gate("secrets", "skip", f'{why}; [gates] gitleaks = "optional"')


def _version(text: str) -> tuple[int, int, int] | None:
    """The version in `gitleaks version`'s output, like 8.16.1 or v8.21.2."""
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    return (int(match[1]), int(match[2]), int(match[3] or 0)) if match else None


def _leaks(report: Path) -> list[str]:
    """Each finding in a gitleaks JSON report: rule, file, line and commit, never the secret."""
    try:
        findings = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"couldn't read {report.name}: {e}"]
    if not isinstance(findings, list):
        return [f"{report.name} isn't a list of findings"]
    return [
        f"{f.get('RuleID')} in {f.get('File')}:{f.get('StartLine')}"
        f" (commit {str(f.get('Commit') or '')[:12]})"
        for f in findings
        if isinstance(f, dict)
    ]


@dataclass(frozen=True)
class Shell:
    """Where and how the verify and extra commands run: in the clone, with repository
    code's environment (SPEC §6.4), each with `[verify] timeout`, and in bwrap mode inside
    the sandbox, which `wrap` adds (SPEC §6.5).
    """

    ws: Path
    env: dict[str, str]
    timeout: int  # seconds
    canceled: Callable[[], bool] | None = None
    wrap: Callable[[list[str]], list[str]] = list


def verify(shell: Shell, commands: Sequence[str], test_result: str | None) -> Gate:
    """Run each `[verify] command` here, whatever the worker said about its tests (AC4.5)."""
    worker = f"the worker reported test_result {test_result or 'nothing'}"
    if not commands:
        return Gate("verify", "skip", f"no [verify] commands; {worker}")
    failures, evidence = run_commands(shell, commands)
    if failures:
        return Gate("verify", "fail", f"{'; '.join(failures)}; {worker}", evidence)
    return Gate("verify", "pass", f"{_count(len(commands), 'command')} passed; {worker}", evidence)


def extra(shell: Shell, commands: Sequence[str], values: Mapping[str, str]) -> Gate:
    """Run each `[gates] extra` command, with {base}, {head} and {ws} filled in."""
    if not commands:
        return Gate("extra", "skip", "no [gates] extra commands")
    failures, evidence = run_commands(shell, [substitute(c, values) for c in commands])
    if failures:
        return Gate("extra", "fail", "; ".join(failures), evidence)
    return Gate("extra", "pass", f"{_count(len(commands), 'command')} passed", evidence)


_PLACEHOLDER = re.compile(r"\{(base|head|ws)\}")


def substitute(command: str, values: Mapping[str, str]) -> str:
    """`command` with each {base}, {head} and {ws} replaced by its shell-quoted value.

    One pass, so a value that contains a placeholder's text is left alone.
    """
    return _PLACEHOLDER.sub(lambda match: shlex.quote(values[match[1]]), command)


def run_commands(shell: Shell, commands: Sequence[str]) -> tuple[list[str], tuple[str, ...]]:
    """Run each command as `sh -c` in the clone. Returns what failed, and the last lines.

    Every command runs, even after one fails, unless the run is canceled.
    """
    failures = []
    tail: collections.deque[str] = collections.deque(maxlen=EVIDENCE_LINES)
    for command in commands:
        tail.append(f"$ {command}")
        try:
            done = _capture(
                shell.wrap(["sh", "-c", command]),
                shell.ws,
                shell.env,
                shell.timeout,
                shell.canceled,
                tail,
            )
        except ProcError as e:
            failures.append(f"`{command}` couldn't run: {e}")
            tail.append(f"couldn't run: {e}")
            continue
        finished = done.finished
        if finished.killed or finished.returncode != 0:
            why = _stopped(f"`{command}`", finished, shell.timeout)
            failures.append(why)
            tail.append(why)
        if finished.killed == "cancel":
            break
    return failures, tuple(tail)


@dataclass(frozen=True)
class _Captured:
    finished: proc.Finished
    lines: Sequence[str]


def _capture(
    argv: Sequence[str],
    cwd: Path,
    env: Mapping[str, str],
    timeout: int,
    canceled: Callable[[], bool] | None,
    tail: collections.deque[str] | None = None,
) -> _Captured:
    """Run `argv` in its own process group, keeping the last EVIDENCE_LINES lines of output."""
    if tail is None:
        tail = collections.deque(maxlen=EVIDENCE_LINES)
    finished = proc.run_streaming(
        argv,
        cwd=cwd,
        env=env,
        on_stdout=tail.append,
        on_stderr=tail.append,
        hard_timeout=timeout,
        canceled=canceled,
    )
    return _Captured(finished, tail)


def _stopped(what: str, finished: proc.Finished, timeout: int) -> str:
    """Why a command didn't pass: canceled, too slow, or its exit code."""
    if finished.killed == "cancel":
        return f"{what} was canceled"
    if finished.killed:
        return f"{what} was still running after {format_duration(timeout)}"
    return f"{what} exited {finished.returncode}"


@functools.cache
def _glob(pattern: str) -> re.Pattern[str]:
    """`pattern` as a regex for a whole path (SPEC §6.6).

    `**` matches across directories: `**/` also matches no directory at all, and a trailing
    `/**` also matches the directory's own path. `*` and `?` stay within one segment.
    """
    tail = ""
    if pattern.endswith("/**"):
        pattern, tail = pattern[:-3], "(?:/.*)?"
    parts, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i) and (i == 0 or pattern[i - 1] == "/"):
            parts.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        else:
            char = pattern[i]
            parts.append({"*": "[^/]*", "?": "[^/]"}.get(char) or re.escape(char))
            i += 1
    return re.compile("".join(parts) + tail, re.DOTALL)


def matches(pattern: str, path: str) -> bool:
    """True when the glob `pattern` matches all of `path`."""
    return _glob(pattern).fullmatch(path) is not None


def matches_any(patterns: Sequence[str], path: str) -> bool:
    return any(matches(pattern, path) for pattern in patterns)


def is_lockfile(path: str, lockfiles: Sequence[str]) -> bool:
    """An entry without a slash matches the file name at any depth; one with a slash, the
    whole path (SPEC §6.6).
    """
    name = path.rpartition("/")[2]
    return any(matches(entry, path if "/" in entry else name) for entry in lockfiles)


def _count(n: int, thing: str) -> str:
    return f"{n} {thing}" if n == 1 else f"{n} {thing}s"


def write(run_dir: Path, report: Report) -> None:
    """gates.json (SPEC §6.6) and each gate's evidence in gates/<gate>.log."""
    (run_dir / paths.GATES_DIR).mkdir(exist_ok=True)
    records = []
    for gate in report.gates:
        evidence_path = None
        if gate.evidence:
            evidence_path = f"{paths.GATES_DIR}/{gate.name}.log"
            text = "\n".join(gate.evidence[:EVIDENCE_LINES]) + "\n"
            (run_dir / evidence_path).write_text(text, encoding="utf-8")
        records.append(
            {
                "name": gate.name,
                "result": gate.result,
                "detail": gate.detail,
                "evidence_path": evidence_path,
            }
        )
    state.write_json(run_dir / paths.GATES, {"overall": report.overall, "gates": records})
