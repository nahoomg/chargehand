"""The gates a finished run passes before review, in SPEC §6.6's order (AC4.1).

Every gate runs, even after one fails. `commits`, `scope` and `tests_not_weakened` only
read the clone's history, through git pinned to the clone (SPEC §6.5).
"""

import functools
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from chargehand import gitx, paths, state
from chargehand.config import Config, Limits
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


def run_all(repo: Repo, run: state.Run, cfg: Config, git_changes: Sequence[str] = ()) -> Report:
    """Run every gate on `base..head` of the run's clone, then write gates.json and the logs.

    `head` is the commit HEAD names when the gates start, so every gate sees the same one.
    `git_changes` is what the worker changed in the clone's git setup, which
    workspace.secure has put back.
    """
    run_dir = repo.run_dir(run.run_id)
    clone = gitx.Clone(run_dir / paths.WS)  # pinned to its own .git (SPEC §6.5)
    head = gitx.rev_parse(clone, "HEAD")
    found = [commits(clone, run.base_sha, head, run.branch, git_changes)]
    if head is None:
        found += [Gate(name, "skip", "HEAD names no commit") for name in ORDER[1:3]]
    else:
        found.append(scope(clone, run.base_sha, head, cfg.limits))
        found.append(tests_not_weakened(clone, run.base_sha, head, cfg.limits))
    found += [Gate(name, "skip", "added in Phase 3") for name in ORDER[3:]]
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


def scope(clone: gitx.Clone, base: str, head: str, limits: Limits) -> Gate:
    """No forbidden path changed, and the change is within the size limits (AC4.2).

    A renamed file's old and new paths both count. Lockfiles count toward the files but
    not the lines, and binary files count as 0 lines.
    """
    stats = gitx.diff_numstat(clone, base, head)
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


def tests_not_weakened(clone: gitx.Clone, base: str, head: str, limits: Limits) -> Gate:
    """Fail when a test file is deleted, moved out of the test paths or changed into another
    type of file, such as a link. Warn when removed lines look like tests (AC4.3).
    """
    problems = []
    for change in gitx.diff_name_status(clone, base, head):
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
        for found in gitx.removed_lines(clone, base, head)
        if any(pattern.search(found.line) for pattern in patterns)
    ]
    evidence = (*problems, *(f"removed from {found.path}: {found.line}" for found in suspects))
    if problems:
        return Gate("tests_not_weakened", "fail", "; ".join(problems), evidence)
    if suspects:
        detail = f"{_count(len(suspects), 'removed line')} matching test_patterns"
        return Gate("tests_not_weakened", "warn", detail, evidence)
    return Gate("tests_not_weakened", "pass", "no test file deleted, moved out or retyped")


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
