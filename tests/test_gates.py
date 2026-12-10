"""The gates (SPEC §6.6, AC4.1 to AC4.6)."""

import dataclasses
import json

import pytest
from support import commit, copy_toyrepo, git, make_repo, start_run, wait_for

from chargehand import config, gates, gitx
from chargehand.paths import Repo

LIMITS = config.parse("").limits
BASE_FILES = {
    "README.md": "# demo\n",
    "calc.py": "def add(a, b):\n    return a + b\n",
    "tests/test_calc.py": "def test_add():\n    assert True\n\n\ndef test_more():\n    pass\n",
    ".github/workflows/ci.yml": "on: push\n",
}


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy repo")


@pytest.fixture
def ws(tmp_path):
    """A repository standing in for a run clone, with its base commit."""
    repo = make_repo(tmp_path / "ws", BASE_FILES)
    return repo, git(repo, "rev-parse", "HEAD").strip()


def change(repo, *, write=None, binary=None, delete=(), move=None, link=None) -> str:
    """Commit the given changes on top of HEAD. Returns the new HEAD."""
    for path, data in (binary or {}).items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_bytes(data)
    for path in delete:
        git(repo, "rm", "-q", path)
    for old, new in (move or {}).items():
        (repo / new).parent.mkdir(parents=True, exist_ok=True)
        git(repo, "mv", old, new)
    for path, target in (link or {}).items():
        (repo / path).unlink()
        (repo / path).symlink_to(target)
    return commit(repo, write or {}, "change")


def results(toy, run_id) -> dict[str, str]:
    report = json.loads((Repo.discover(toy).run_dir(run_id) / "gates.json").read_text())
    return {gate["name"]: gate["result"] for gate in report["gates"]}


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        (".github/**", ".github/workflows/x.yml", True),
        (".github/**", ".github", True),
        (".github/**", ".githubx/y", False),
        ("CLAUDE.md", "CLAUDE.md", True),
        ("CLAUDE.md", "docs/CLAUDE.md", False),
        ("**/test_*.py", "test_a.py", True),
        ("**/test_*.py", "a/b/test_c.py", True),
        ("**/test_*.py", "a/btest_c.py", False),
        ("**/*.test.*", "src/a.test.ts", True),
        ("tests/**", "tests/x/y.py", True),
        ("*.md", "a/b.md", False),
        ("a/**/b", "a/b", True),
        ("a/**/b", "a/x/y/b", True),
        ("a?b", "a/b", False),
        ("a?b", "axb", True),
        ("x.py", "xxpy", False),
        ("**", "any/where", True),
        ("tests/**", "tests/a\nb", True),
        ("*.py", "a\nb.py", True),
    ],
)
def test_glob_matcher(pattern, path, expected):
    assert gates.matches(pattern, path) is expected


@pytest.mark.parametrize(
    ("path", "lockfiles", "expected"),
    [
        ("uv.lock", ("uv.lock",), True),
        ("api/uv.lock", ("uv.lock",), True),
        ("package-lock.json", ("frontend/package-lock.json",), False),
        ("frontend/package-lock.json", ("frontend/package-lock.json",), True),
        ("crates/x/Cargo.lock", ("*.lock",), True),
        ("uv.lock.bak", ("uv.lock",), False),
    ],
)
def test_lockfile_names(path, lockfiles, expected):
    assert gates.is_lockfile(path, lockfiles) is expected


SCOPE_CASES = {
    "within limits": (
        {"write": {"calc.py": BASE_FILES["calc.py"] + "x = 1\n", "new.txt": "a\nb\n"}},
        {},
        "pass",
        "2 files, 3 lines",
    ),
    "forbidden path": (
        {"write": {".github/workflows/x.yml": "on: push\n"}},
        {},
        "fail",
        "forbidden paths changed: .github/workflows/x.yml",
    ),
    "moved out of a forbidden path": (
        {"move": {".github/workflows/ci.yml": "ci.yml"}},
        {},
        "fail",
        "forbidden paths changed: .github/workflows/ci.yml",
    ),
    "too many files": (
        {"write": {"a.txt": "a\n", "b.txt": "b\n", "c.txt": "c\n"}},
        {"max_files": 2},
        "fail",
        "3 files changed, more than max_files (2)",
    ),
    "too many lines": (
        {"write": {"big.txt": "line\n" * 11}},
        {"max_lines": 10},
        "fail",
        "11 lines changed, more than max_lines (10)",
    ),
    "lockfile lines don't count": (
        {"write": {"api/uv.lock": "pin\n" * 50}},
        {"max_lines": 10},
        "pass",
        "1 file, 0 lines",
    ),
    "lockfiles count as files": (
        {"write": {"uv.lock": "pin\n", "a.txt": "a\n"}},
        {"max_files": 1},
        "fail",
        "2 files changed, more than max_files (1)",
    ),
    "binary files count 0 lines": (
        {"binary": {"blob.bin": b"\0\1\2\n" * 300}},
        {"max_lines": 10},
        "pass",
        "1 file, 0 lines",
    ),
}


@pytest.mark.parametrize("case", SCOPE_CASES, ids=SCOPE_CASES)
def test_ac4_2_scope_gate(ws, case):
    repo, base = ws
    changes, limits, result, detail = SCOPE_CASES[case]
    head = change(repo, **changes)
    gate = gates.scope(gitx.Clone(repo), base, head, dataclasses.replace(LIMITS, **limits))
    assert (gate.name, gate.result, gate.detail) == ("scope", result, detail)
    assert f"$ git diff --numstat -M {base[:12]}..{head[:12]}" in gate.evidence


def test_scope_evidence_lists_each_file(ws):
    repo, base = ws
    head = change(repo, write={"uv.lock": "pin\n"}, move={"README.md": "docs/README.md"})
    gate = gates.scope(gitx.Clone(repo), base, head, LIMITS)
    assert sorted(gate.evidence[1:]) == [
        "0\t0\tREADME.md => docs/README.md",
        "1\t0\tuv.lock\t(lockfile)",
    ]


WEAKENING_CASES = {
    "unrelated change": ({"write": {"calc.py": "x = 1\n"}}, "pass", None),
    "deleted test": ({"delete": ["tests/test_calc.py"]}, "fail", "deleted tests/test_calc.py"),
    "moved out of the test paths": (
        {"move": {"tests/test_calc.py": "src/calc_check.py"}},
        "fail",
        "moved tests/test_calc.py out of the test paths, to src/calc_check.py",
    ),
    "moved within the test paths": (
        {"move": {"tests/test_calc.py": "tests/unit/test_calc.py"}},
        "pass",
        None,
    ),
    "test replaced by a link": (
        {"link": {"tests/test_calc.py": "../calc.py"}},
        "fail",
        "changed tests/test_calc.py into another type of file",
    ),
    "test removed from a file": (
        {"write": {"tests/test_calc.py": "def test_add():\n    assert True\n"}},
        "warn",
        "1 removed line matching test_patterns",
    ),
}


@pytest.mark.parametrize("case", WEAKENING_CASES, ids=WEAKENING_CASES)
def test_ac4_3_tests_not_weakened(ws, case):
    repo, base = ws
    changes, result, detail = WEAKENING_CASES[case]
    head = change(repo, **changes)
    gate = gates.tests_not_weakened(gitx.Clone(repo), base, head, LIMITS)
    assert (gate.name, gate.result) == ("tests_not_weakened", result)
    assert gate.detail == (detail or "no test file deleted, moved out or retyped")


def test_ac4_3_warning_lists_each_removed_test(ws):
    repo, base = ws
    head = change(repo, write={"tests/test_calc.py": "x = 1\n", "calc.py": "def test_x():\n"})
    head = change(repo, write={"calc.py": "y = 2\n"})
    gate = gates.tests_not_weakened(gitx.Clone(repo), base, head, LIMITS)
    assert gate.result == "warn"
    assert sorted(gate.evidence) == [
        "removed from tests/test_calc.py: def test_add():",
        "removed from tests/test_calc.py: def test_more():",
    ]


@pytest.mark.parametrize(
    ("scenario", "gate", "result"),
    [
        ("ok", "scope", "pass"),
        ("forbidden", "scope", "fail"),
        ("huge", "scope", "fail"),
        ("delete_test", "tests_not_weakened", "fail"),
        ("weaken_test", "tests_not_weakened", "warn"),
    ],
)
def test_fake_scenarios_meet_their_gate(toy, capsys, scenario, gate, result):
    run_id = start_run(capsys, toy, "calc/01", scenario=scenario)
    run = wait_for(toy, run_id, "review", "failed")
    assert results(toy, run_id)[gate] == result
    if result == "fail":
        assert (run.state, run.reason) == ("failed", "gate_failed")
        assert run.detail.startswith(f"{gate}: ")
