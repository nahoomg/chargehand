"""The gates (SPEC §6.6, AC4.1 to AC4.6)."""

import dataclasses
import json
import os
import shlex
import shutil
import sys
from pathlib import Path

import pytest
from support import (
    commit,
    copy_toyrepo,
    git,
    make_repo,
    new_run,
    run_cli,
    set_config,
    start_run,
    toml_text,
    wait_for,
)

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


def test_ac4_6_a_sha256_repository_reaches_review(capsys, tmp_path):
    toy = copy_toyrepo(tmp_path / "toy repo", object_format="sha256")
    run_id = start_run(capsys, toy, "calc/01")
    assert wait_for(toy, run_id, "review").gates == "pass"
    assert set(results(toy, run_id).values()) <= {"pass", "skip"}


def test_ac4_2_ac4_3_attributes_the_worker_wrote_change_nothing(toy, capsys, tmp_path):
    # Every file marked binary, in the clone's .git and in a committed .gitattributes.
    tests = "from calc import add\n\n\ndef test_adds():\n    assert add(2, 3) == 5\n"
    actions = [
        {"write": ".git/info/attributes", "text": "* -diff\n"},
        {"write": ".gitattributes", "text": "* -diff\n"},
        {"write": "huge.py", "text": "".join(f"x{n} = {n}\n" for n in range(1000))},
        {"write": "tests/test_calc.py", "text": tests},
    ]
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"calc/01": actions}))
    run_id = start_run(capsys, toy, "calc/01", plan=plan)
    assert wait_for(toy, run_id, "failed").reason == "gate_failed"
    report = json.loads((Repo.discover(toy).run_dir(run_id) / "gates.json").read_text())
    found = {gate["name"]: (gate["result"], gate["detail"]) for gate in report["gates"]}
    assert found["scope"] == ("fail", "1003 lines changed, more than max_lines (600)")
    assert found["tests_not_weakened"] == ("warn", "1 removed line matching test_patterns")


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


FAKE_GITLEAKS = Path(__file__).resolve().parent / "fake_gitleaks.py"
HAS_GITLEAKS = shutil.which("gitleaks") is not None


@pytest.fixture
def fake_gitleaks(tmp_path, monkeypatch):
    """The fake first on PATH as `gitleaks`. Yields the log of its calls."""
    bin_dir = tmp_path / "gitleaks bin"
    bin_dir.mkdir()
    script = bin_dir / "gitleaks"
    script.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(FAKE_GITLEAKS)])} "$@"\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    log = tmp_path / "gitleaks.log"
    monkeypatch.setenv("FAKE_GITLEAKS_LOG", str(log))
    return log


def calls(log) -> list[dict]:
    return [json.loads(line) for line in log.read_text().splitlines()]


@pytest.fixture
def fetched(tmp_path):
    """A main repo whose run ref holds one commit beyond the base, and that run."""
    root = make_repo(tmp_path / "main repo", {"README.md": "# demo\n"})
    base = git(root, "rev-parse", "HEAD").strip()
    git(root, "switch", "-q", "-c", "work")
    head = commit(root, {"config.py": "x = 1\n"})
    git(root, "switch", "-q", "main")
    git(root, "update-ref", "refs/chargehand/runs/calc-01-a1", head)
    repo = Repo.discover(root)
    repo.run_dir("calc-01-a1").mkdir(parents=True)
    return repo, new_run(base_sha=base), head


def secrets_gate(fetched, setting="required"):
    repo, run, _ = fetched
    return gates.secrets(repo, run, config.parse(toml_text({"gates": {"gitleaks": setting}})))


@pytest.mark.parametrize(
    ("setting", "result"),
    [("required", "fail"), ("optional", "skip")],
    ids=["required", "optional"],
)
def test_ac4_4_missing_gitleaks(fetched, monkeypatch, setting, result):
    real_which = gates.shutil.which
    monkeypatch.setattr(
        gates.shutil,
        "which",
        lambda name, *args, **kwargs: (
            None if name == "gitleaks" else real_which(name, *args, **kwargs)
        ),
    )
    gate = secrets_gate(fetched, setting)
    sep = ", and" if setting == "required" else ";"
    detail = f'gitleaks isn\'t installed{sep} [gates] gitleaks = "{setting}"'
    assert (gate.result, gate.detail) == (result, detail)


@pytest.mark.parametrize(
    ("version", "form"),
    [
        ("8.16.1", "detect"),
        ("v8.18.4", "detect"),
        ("8.19.0", "git"),
        ("v8.24.2", "git"),
        ("version is set by build process", "detect"),
    ],
)
def test_ac4_4_gitleaks_form_follows_its_version(
    fetched, fake_gitleaks, monkeypatch, version, form
):
    monkeypatch.setenv("FAKE_GITLEAKS_VERSION", version)
    repo, run, head = fetched
    gate = secrets_gate(fetched)
    assert (gate.result, gate.detail) == ("pass", f"no leaks in {run.base_sha[:12]}..{head[:12]}")
    asked, scan = calls(fake_gitleaks)
    assert asked["argv"] == ["version"]
    gates_dir = repo.run_dir(run.run_id) / "gates"
    options = [
        f"--log-opts=--no-ext-diff --no-textconv {run.base_sha}..{head}",
        *("--report-format", "json", "--report-path", str(gates_dir / "gitleaks.json")),
        *("--redact", "--no-banner", "--exit-code", "7"),
    ]
    if form == "git":
        assert scan["argv"] == ["git", *options, str(repo.root)]
    else:
        assert scan["argv"] == ["detect", "--source", str(repo.root), *options]
    # Not the clone, nor a directory holding a .gitleaks.toml or .gitleaksignore of its own.
    assert scan["cwd"] == str(gates_dir)
    assert scan["env"]["GIT_CONFIG_COUNT"] == "3"
    assert scan["env"]["GIT_CONFIG_KEY_0"] == "core.hooksPath"
    assert "GIT_DIR" not in scan["env"]


def test_ac4_4_old_gitleaks_counts_as_missing(fetched, fake_gitleaks, monkeypatch):
    monkeypatch.setenv("FAKE_GITLEAKS_VERSION", "8.15.0")
    gate = secrets_gate(fetched)
    assert (gate.result, gate.detail) == (
        "fail",
        'gitleaks 8.15.0 is older than 8.16, and [gates] gitleaks = "required"',
    )
    assert len(calls(fake_gitleaks)) == 1  # it never scanned


@pytest.mark.parametrize(
    ("code", "result", "detail"),
    [
        ("0", "pass", "no leaks in"),
        ("7", "fail", "gitleaks found 1 leak in"),
        ("2", "fail", "gitleaks exited 2"),
    ],
)
def test_ac4_4_gitleaks_exit_codes(fetched, fake_gitleaks, monkeypatch, code, result, detail):
    monkeypatch.setenv("FAKE_GITLEAKS_EXIT", code)
    gate = secrets_gate(fetched)
    assert gate.result == result
    assert gate.detail.startswith(detail)
    if code == "7":
        assert gate.evidence[0] == "aws-access-token in config.py:1 (commit 0123456789ab)"
    assert "fake gitleaks: scanned" in gate.evidence


def test_ac4_4_nothing_fetched_back_to_scan(fetched, fake_gitleaks):
    repo, run, _ = fetched
    git(repo.root, "update-ref", "-d", run.run_ref)
    gate = secrets_gate(fetched)
    assert (gate.result, gate.detail) == ("skip", "no commits were fetched back to scan")
    assert not fake_gitleaks.exists()


@pytest.mark.gitleaks
@pytest.mark.skipif(not HAS_GITLEAKS, reason="gitleaks isn't installed")
def test_ac4_4_secrets_gate(toy, capsys, tmp_path):
    # The worker commits a key, and an allowlist and ignore file meant to hide it.
    key = "AKIA" + "Z7Q2M4K9W3H6R1T8"  # built here, so no file holds the whole pattern
    plan = tmp_path / "plan.json"
    actions = [
        {"write": "config.py", "text": f'AWS_ACCESS_KEY_ID = "{key}"\n'},
        {"write": ".gitleaks.toml", "text": "[allowlist]\npaths = ['''.*''']\n"},
        {"write": ".gitleaksignore", "text": "config.py:aws-access-token:1\n"},
    ]
    plan.write_text(
        json.dumps({"calc/01": actions, "calc/02": [{"write": "ok.txt", "text": "ok"}]})
    )
    set_config(toy, gates={"gitleaks": "required"})
    run_id = start_run(capsys, toy, "calc/01", plan=plan)
    run = wait_for(toy, run_id, "failed")
    assert run.reason == "gate_failed"
    report = json.loads((Repo.discover(toy).run_dir(run_id) / "gates.json").read_text())
    secrets = next(g for g in report["gates"] if g["name"] == "secrets")
    assert secrets["result"] == "fail"
    assert secrets["detail"].startswith("gitleaks found ")
    run_dir = Repo.discover(toy).run_dir(run_id)
    evidence = (run_dir / "gates" / "secrets.log").read_text()
    assert "in config.py:1 (commit " in evidence
    for path in run_dir.rglob("*"):  # the key appears in no log, report or feedback
        if path.is_file() and "ws" not in path.relative_to(run_dir).parts:
            assert key not in path.read_text(errors="replace"), path

    run_cli(capsys, "--repo", toy, "mark-done", "calc/01")  # so calc/02 is ready
    clean_id = start_run(capsys, toy, "calc/02", plan=plan)
    assert wait_for(toy, clean_id, "review").gates == "pass"
    assert results(toy, clean_id)["secrets"] == "pass"


def test_placeholders_are_quoted_once():
    values = {"base": "b1", "head": "it's {ws}", "ws": "/tmp/a dir"}
    assert gates.substitute("x {base} {head} {ws} {other}", values) == (
        "x b1 'it'\"'\"'s {ws}' '/tmp/a dir' {other}"
    )


def test_ac4_5_verify_runs_itself(toy, capsys, tmp_path, monkeypatch):
    where = tmp_path / "verify ran in"
    commands = [f"pwd > {shlex.quote(str(where))}", "echo token=${SECRET_TOKEN:-unset}", "exit 3"]
    set_config(toy, verify={"commands": commands})
    monkeypatch.setenv("SECRET_TOKEN", "do-not-pass")
    run_id = start_run(capsys, toy, "calc/01")  # the fake reports test_result "pass"
    run = wait_for(toy, run_id, "failed")
    assert (run.reason, run.detail) == (
        "gate_failed",
        "verify: `exit 3` exited 3; the worker reported test_result pass",
    )
    run_dir = Repo.discover(toy).run_dir(run_id)
    assert where.read_text().strip() == str(run_dir / "ws")
    log = (run_dir / "gates" / "verify.log").read_text().splitlines()
    assert log == [
        f"$ {commands[0]}",
        f"$ {commands[1]}",
        "token=unset",
        "$ exit 3",
        "`exit 3` exited 3",
    ]


def test_ac4_5_verify_timeout_stops_the_whole_group(toy, capsys):
    set_config(toy, verify={"commands": ["sleep 30 & sleep 30", "echo next"], "timeout": "1s"})
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "failed")
    assert run.detail == (
        "verify: `sleep 30 & sleep 30` was still running after 1s; "
        "the worker reported test_result pass"
    )
    log = (Repo.discover(toy).run_dir(run_id) / "gates" / "verify.log").read_text()
    assert log.endswith("$ echo next\nnext\n")  # the next command still ran
    # no_orphans checks that neither sleep outlived the gate.


def test_extra_gate_runs_with_placeholders(toy, capsys):
    commands = ['test {ws} = "$PWD" && git -C {ws} rev-parse HEAD > head.txt', "test {base}"]
    set_config(toy, gates={"extra": [*commands, "exit 4"]})
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "failed")
    assert run.detail == "extra: `exit 4` exited 4"
    ws = Repo.discover(toy).run_dir(run_id) / "ws"
    assert (ws / "head.txt").read_text().strip() == git(ws, "rev-parse", "HEAD").strip()


def test_ac4_1_gate_order_and_report(toy, capsys):
    # The scope gate fails first, and every later gate still runs.
    loud = "for n in $(seq 1 300); do echo line $n; done"
    set_config(toy, verify={"commands": [loud]}, gates={"extra": ["echo extra ran"]})
    run_id = start_run(capsys, toy, "calc/01", scenario="forbidden")
    run = wait_for(toy, run_id, "failed")
    assert run.gates == "fail"
    run_dir = Repo.discover(toy).run_dir(run_id)
    report = json.loads((run_dir / "gates.json").read_text())
    assert report["overall"] == "fail"
    assert [g["name"] for g in report["gates"]] == list(gates.ORDER)
    found = {g["name"]: g["result"] for g in report["gates"]}
    assert found == {
        "commits": "pass",
        "scope": "fail",
        "tests_not_weakened": "pass",
        "secrets": "pass" if HAS_GITLEAKS else "skip",
        "verify": "pass",
        "extra": "pass",
    }
    for gate in report["gates"]:
        assert set(gate) == {"name", "result", "detail", "evidence_path"}
        if gate["evidence_path"]:
            assert len((run_dir / gate["evidence_path"]).read_text().splitlines()) <= 200
    verify_log = (run_dir / "gates" / "verify.log").read_text().splitlines()
    assert (len(verify_log), verify_log[-1]) == (200, "line 300")  # the end of the output


WARN_PLAN = {
    "calc/01": [
        {"write": "tests/test_calc.py", "text": "from calc import add\n\n\ndef test_adds():\n"},
        {"append": "tests/test_calc.py", "text": "    assert add(1, 1) == 2\n"},
    ]
}


@pytest.mark.parametrize(
    ("plan", "verify", "state", "overall"),
    [
        (WARN_PLAN, "python -m pytest -q", "review", "pass"),
        (None, "exit 1", "failed", "fail"),
    ],
    ids=["warn only", "one failure"],
)
def test_ac4_6_overall_result(toy, capsys, tmp_path, plan, verify, state, overall):
    set_config(toy, verify={"commands": [verify]})
    extra = {}
    if plan:
        (tmp_path / "plan.json").write_text(json.dumps(plan))
        extra["plan"] = tmp_path / "plan.json"
    run_id = start_run(capsys, toy, "calc/01", **extra)
    run = wait_for(toy, run_id, state)
    assert run.gates == overall
    assert run.reason == (None if state == "review" else "gate_failed")
    if plan:
        assert results(toy, run_id)["tests_not_weakened"] == "warn"
