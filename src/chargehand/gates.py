"""The gates a finished run passes before review, in SPEC §6.6's order (AC4.1).

Phase 2 runs `commits`. The other five record `skip` until Phase 3 adds them.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from chargehand import gitx, paths, state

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
    run_dir: Path, ws: Path, base_sha: str, branch: str, git_changes: Sequence[str] = ()
) -> Report:
    """Run every gate on `base_sha..HEAD` of the clone, then write gates.json and the logs.

    Every gate runs, even after one fails (AC4.1). `git_changes` is what the worker changed
    in the clone's git setup, which workspace.secure has put back.
    """
    found = [commits(ws, base_sha, branch, git_changes)]
    found += [Gate(name, "skip", "added in Phase 3") for name in ORDER[1:]]
    report = Report("fail" if any(g.result == "fail" for g in found) else "pass", tuple(found))
    write(run_dir, report)
    return report


def commits(ws: Path, base_sha: str, branch: str, git_changes: Sequence[str] = ()) -> Gate:
    """At least one commit beyond the base, on the run's branch, nothing uncommitted, and the
    clone's git setup left alone (SPEC §6.6). Ignored files don't count as uncommitted.
    """
    clone = gitx.Clone(ws)  # pinned to its own .git (SPEC §6.5)
    head = gitx.head_branch(clone)
    count = gitx.count_commits(clone, base_sha, "HEAD")
    log = gitx.log_oneline(clone, base_sha, "HEAD", EVIDENCE_LINES)
    dirty = gitx.status_porcelain(clone)
    evidence = (
        f"$ git log --oneline {base_sha[:12]}..HEAD",
        *log,
        "$ git status --porcelain",
        *dirty,
        *(f"restored after the worker changed it: {name}" for name in git_changes),
    )
    problems = []
    if head != f"refs/heads/{branch}":
        problems.append(f"HEAD is on {head or 'a detached commit'}, not {branch}")
    if count == 0:
        problems.append("no commits beyond the base")
    if dirty:
        problems.append(_count(len(dirty), "uncommitted change"))
    if git_changes:
        problems.append(f"the worker changed the clone's git setup: {', '.join(git_changes)}")
    if problems:
        return Gate("commits", "fail", "; ".join(problems), evidence)
    return Gate("commits", "pass", f"{_count(count, 'commit')}, nothing uncommitted", evidence)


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
