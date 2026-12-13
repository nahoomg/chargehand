"""Review, accept and reject (SPEC §6.7, AC5.1 to AC5.7)."""

import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from support import (
    commit,
    copy_toyrepo,
    git,
    run_cli,
    set_config,
    start_run,
    wait_for,
    wait_gone,
)

from chargehand import integrate, state, workspace
from chargehand.paths import Repo

INTEGRATION = "crew/integration/calc"
# calc/01 adds sub() at the end of calc.py, with its test in a file of its own.
SUB = {
    "calc/01": [
        {"append": "calc.py", "text": "\n\ndef sub(a, b):\n    return a - b\n"},
        {
            "write": "tests/test_sub.py",
            "text": "from calc import sub\n\n\ndef test_sub():\n    assert sub(5, 3) == 2\n",
        },
    ]
}


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy repo")


def cli(capsys, toy, *args):
    return run_cli(capsys, "--repo", toy, *args)


def in_review(capsys, toy, ticket="calc/01", **values) -> str:
    run_id = start_run(capsys, toy, ticket, **values)
    wait_for(toy, run_id, "review")
    return run_id


def text_file(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


def approved(capsys, toy, tmp_path, ticket="calc/01") -> str:
    """A run of `ticket` in review, with the lead's approval, made with the SUB plan."""
    plan = text_file(tmp_path, "plan.json", json.dumps(SUB))
    run_id = in_review(capsys, toy, ticket, plan=plan)
    notes = text_file(tmp_path, "notes.md", "Looks right.\n")
    assert cli(capsys, toy, "review", run_id, "--verdict", "approve", "--notes-file", notes)[0] == 0
    return run_id


def head(toy, ref=INTEGRATION) -> str:
    return git(toy, "rev-parse", ref).strip()


def advance(toy, tmp_path, files: dict[str, str]) -> str:
    """Commit `files` on top of the integration branch elsewhere, as another accept would."""
    other = tmp_path / f"other-{len(list(tmp_path.glob('other-*')))}"
    git(tmp_path, "clone", "-q", "--branch", INTEGRATION, str(toy), str(other))
    moved = commit(other, files, "moved by someone else")
    git(toy, "fetch", "-q", str(other), f"HEAD:refs/heads/{INTEGRATION}")
    return moved


def test_ac5_1_review_record(toy, capsys, tmp_path):
    run_id = in_review(capsys, toy)
    notes = text_file(tmp_path, "notes.md", "VERDICT: approve\nLooks right.\n")
    args = ("review", run_id, "--verdict", "approve", "--notes-file", notes)
    assert cli(capsys, toy, *args) == (0, f"{run_id}: approve, by claude\n", "")
    run_dir = Repo.discover(toy).run_dir(run_id)
    run = state.read_run(run_dir)
    assert run.state == "review"
    assert run.review == json.loads((run_dir / "review.json").read_text())
    assert (run.review["verdict"], run.review["reviewer"]) == ("approve", "claude")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", run.review["at"])
    notes.write_text("edited later")  # the run keeps a copy
    assert (run_dir / "review-notes.md").read_text() == "VERDICT: approve\nLooks right.\n"

    # A later review replaces the earlier one.
    again = text_file(tmp_path, "again.md", "Needs a test for negatives.\n")
    args = ("review", run_id, "--verdict", "changes", "--notes-file", again)
    code, out, _ = cli(capsys, toy, *args, "--reviewer", "chargehand-reviewer")
    assert (code, out) == (0, f"{run_id}: changes, by chargehand-reviewer\n")
    run = state.read_run(run_dir)
    assert (run.state, run.review["verdict"]) == ("review", "changes")
    assert run.review["reviewer"] == "chargehand-reviewer"
    shown = cli(capsys, toy, "show", run_id, "--review")[1]
    assert '"verdict": "changes"' in shown
    assert shown.endswith("Needs a test for negatives.\n")


@pytest.mark.parametrize(
    ("args", "code", "message"),
    [
        (
            ["{failed}", "--verdict", "approve"],
            4,
            "is failed; only a run in review takes a verdict",
        ),
        (["calc-09-a1", "--verdict", "approve"], 1, "no run calc-09-a1"),
        (["{failed}", "--verdict", "maybe"], 2, "invalid choice: 'maybe'"),
        (["{failed}", "--verdict", "approve", "--reviewer", " "], 2, "reviewer's name is empty"),
    ],
)
def test_ac5_1_review_refusals(toy, capsys, tmp_path, args, code, message):
    failed = start_run(capsys, toy, "calc/01", scenario="no_commit")
    wait_for(toy, failed, "failed")
    notes = text_file(tmp_path, "notes.md", "notes\n")
    args = [arg.format(failed=failed) for arg in args]
    result, out, err = cli(capsys, toy, "review", *args, "--notes-file", notes)
    assert (result, out) == (code, "")
    assert message in err
    assert state.read_run(Repo.discover(toy).run_dir(failed)).review is None


def test_review_needs_a_readable_notes_file(toy, capsys, tmp_path):
    run_id = in_review(capsys, toy)
    missing = tmp_path / "missing.md"
    code, _, err = cli(
        capsys, toy, "review", run_id, "--verdict", "approve", "--notes-file", missing
    )
    assert code == 1
    assert f"can't read the notes file {missing}" in err


def test_ac5_2_accept_preconditions(toy, capsys, tmp_path):
    failed = start_run(capsys, toy, "calc/01", scenario="no_commit")
    wait_for(toy, failed, "failed")
    code, out, err = cli(capsys, toy, "accept", failed)
    assert (code, out) == (4, "")
    assert "is failed; only a run in review can be accepted" in err

    run_id = in_review(capsys, toy)
    start = head(toy)
    run_dir = Repo.discover(toy).run_dir(run_id)

    def refused(message):
        code, out, err = cli(capsys, toy, "accept", run_id)
        assert (code, out) == (4, ""), err
        assert message in err
        assert head(toy) == start
        assert state.read_run(run_dir).state == "review"

    refused("verdict is not recorded")
    notes = text_file(tmp_path, "notes.md", "Needs work.\n")
    cli(capsys, toy, "review", run_id, "--verdict", "changes", "--notes-file", notes)
    refused("verdict is changes")
    cli(capsys, toy, "review", run_id, "--verdict", "approve", "--notes-file", notes)
    repo = Repo.discover(toy)
    state.record(repo, run_id, expect=frozenset({"review"}), gates="fail")
    refused("gates are fail, not pass")
    state.record(repo, run_id, expect=frozenset({"review"}), gates="pass")
    worktree = tmp_path / "wt"
    git(toy, "worktree", "add", "-q", str(worktree), INTEGRATION)
    refused(f"{INTEGRATION} is checked out in {worktree}")
    git(toy, "worktree", "remove", str(worktree))

    assert cli(capsys, toy, "accept", run_id)[0] == 0
    assert state.read_run(run_dir).state == "integrated"


@pytest.mark.parametrize("identity", ["repo", "none"])
def test_ac5_3_accept_merges_without_checkout(toy, capsys, tmp_path, checkout_snapshot, identity):
    checkout_snapshot(toy)
    run_id = approved(capsys, toy, tmp_path)
    old = head(toy)
    theirs = head(toy, f"refs/chargehand/runs/{run_id}")
    if identity == "none":  # the main repo has no user.name or user.email
        Path(os.environ["GIT_CONFIG_GLOBAL"]).write_text("")

    code, out, err = cli(capsys, toy, "accept", run_id)
    assert code == 0, err
    new = head(toy)
    first, *log = out.splitlines()
    assert first == f"{run_id}: integrated into {INTEGRATION} at {new}"
    assert log == git(toy, "log", "--oneline", f"main..{new}").splitlines()
    assert log[0].endswith(f"Merge calc/01 ({run_id})")
    run = state.read_run(Repo.discover(toy).run_dir(run_id))
    assert (run.state, run.integrated_sha) == ("integrated", new)

    assert git(toy, "rev-list", "--parents", "-n1", new).split() == [new, old, theirs]
    assert git(toy, "rev-parse", f"{new}^{{tree}}") == git(toy, "rev-parse", f"{theirs}^{{tree}}")
    assert git(toy, "log", "-1", "--format=%B", new) == (
        f"Merge calc/01 ({run_id})\n\n"
        f"Ticket: calc/01\nChargehand-Run: {run_id}\nReviewed-by: claude\n\n"
    )
    who = git(toy, "log", "-1", "--format=%an <%ae>|%cn <%ce>", new).strip()
    name = (
        "Test User <test@example.com>"
        if identity == "repo"
        else ("Chargehand Worker <chargehand@localhost>")
    )
    assert who == f"{name}|{name}"
    # The merged verify left nothing behind.
    assert git(toy, "for-each-ref", "refs/chargehand/verify/") == ""
    assert not (Repo.discover(toy).run_dir(run_id) / "merged").exists()


def test_ac5_4_conflict(toy, capsys, tmp_path):
    run_id = approved(capsys, toy, tmp_path)
    moved = advance(
        toy,
        tmp_path,
        {"calc.py": "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"},
    )

    code, out, err = cli(capsys, toy, "accept", run_id)
    assert (code, out) == (5, "calc.py\n")
    assert f"{run_id} doesn't merge cleanly into {INTEGRATION}" in err
    assert head(toy) == moved
    run_dir = Repo.discover(toy).run_dir(run_id)
    run = state.read_run(run_dir)
    assert (run.state, run.detail, run.integrated_sha) == ("conflict", "conflicts in calc.py", None)
    feedback = (run_dir / "feedback.md").read_text()
    assert feedback.startswith(
        f"Attempt {run_id} ended `conflict`: rebase your change onto the latest integration "
        "head; conflicts in: calc.py\n"
    )
    assert "CONFLICT (content): Merge conflict in calc.py" in feedback
    assert cli(capsys, toy, "accept", run_id)[0] == 4  # conflict is final


@pytest.mark.parametrize("verify_merged", [True, False])
def test_ac5_5_verify_merged(capsys, tmp_path, verify_merged):
    toy = copy_toyrepo(tmp_path / "toy repo", integration={"verify_merged": verify_merged})
    run_id = approved(capsys, toy, tmp_path)
    # Passes alone, and the run passes alone, but not together: the merge needs verifying.
    broken = "def test_broken():\n    assert False, 'broken on the integration branch'\n"
    moved = advance(toy, tmp_path, {"tests/test_broken.py": broken})

    code, out, err = cli(capsys, toy, "accept", run_id)
    run_dir = Repo.discover(toy).run_dir(run_id)
    run = state.read_run(run_dir)
    if not verify_merged:
        assert (code, run.state) == (0, "integrated")
        assert git(toy, "rev-parse", f"{head(toy)}^1").strip() == moved
        return
    assert (code, out) == (4, "")
    assert f"{run_id} is now changes_requested: `python -m pytest -q` exited 1" in err
    assert head(toy) == moved
    assert (run.state, run.detail) == ("changes_requested", "verify failed on the merge result")
    feedback = (run_dir / "feedback.md").read_text()
    assert feedback.startswith(f"Attempt {run_id} ended `changes_requested`: `python -m pytest")
    assert "broken on the integration branch" in feedback
    assert git(toy, "for-each-ref", "refs/chargehand/verify/") == ""
    assert not (run_dir / "merged").exists()


@pytest.mark.parametrize("moves", [1, 2])
def test_accept_merges_again_when_the_branch_moves(toy, capsys, tmp_path, monkeypatch, moves):
    run_id = approved(capsys, toy, tmp_path)
    verify = integrate._verify_merged
    merges, moved = [], []

    def moving(repo, cfg, run, new, stop):
        merges.append(new)
        verify(repo, cfg, run, new, stop)
        if len(merges) <= moves:  # another accept moves the branch while this one verifies
            moved.append(advance(toy, tmp_path, {f"other-{len(merges)}.txt": "x\n"}))

    monkeypatch.setattr(integrate, "_verify_merged", moving)
    code, out, err = cli(capsys, toy, "accept", run_id)
    run = state.read_run(Repo.discover(toy).run_dir(run_id))
    assert len(merges) == 2
    if moves == 2:
        assert (code, out) == (1, "")
        assert f"{INTEGRATION} kept moving during accept; try again" in err
        assert (head(toy), run.state) == (moved[-1], "review")
        return
    assert code == 0, err
    assert (head(toy), run.state, run.integrated_sha) == (merges[1], "integrated", merges[1])
    assert git(toy, "rev-parse", f"{merges[1]}^1").strip() == moved[0]


@pytest.mark.parametrize("how", ["reject", "conflict", "verify_merged"])
def test_ac5_6_reject_feedback_in_next_brief(toy, capsys, tmp_path, how):
    run_id = approved(capsys, toy, tmp_path)
    run_dir = Repo.discover(toy).run_dir(run_id)
    if how == "reject":
        feedback = text_file(tmp_path, "feedback.md", "Use the seam the ticket names.\n")
        code, out, _ = cli(capsys, toy, "reject", run_id, "--feedback-file", feedback)
        assert (code, out) == (0, f"{run_id}: changes_requested\n")
        run = state.read_run(run_dir)
        assert (run.state, run.detail) == ("changes_requested", "rejected by the lead")
        assert (run_dir / "feedback.md").read_text() == "Use the seam the ticket names.\n"
        code, _, err = cli(capsys, toy, "reject", run_id, "--feedback-file", feedback)
        assert code == 4
        assert "is changes_requested; only a run in review can be rejected" in err
    elif how == "conflict":
        advance(toy, tmp_path, {"calc.py": "def add(a, b):\n    return a + b\n\n\nX = 1\n"})
        assert cli(capsys, toy, "accept", run_id)[0] == 5
    else:
        advance(toy, tmp_path, {"tests/test_broken.py": "def test_broken():\n    assert False\n"})
        assert cli(capsys, toy, "accept", run_id)[0] == 4
    sent_back = (run_dir / "feedback.md").read_text()

    # The next attempt's brief carries the newest feedback, whatever wrote it.
    again = start_run(capsys, toy, "calc/01")
    assert again == "calc-01-a2"
    brief = (Repo.discover(toy).run_dir(again) / "brief.md").read_text()
    assert f"## Feedback from the previous attempt\n{sent_back.strip()}\n" in brief
    wait_for(toy, again, *state.FINAL_STATES, "review")


def test_ac5_6_reject_needs_a_readable_feedback_file(toy, capsys, tmp_path):
    run_id = in_review(capsys, toy)
    missing = tmp_path / "missing.md"
    code, out, err = cli(capsys, toy, "reject", run_id, "--feedback-file", missing)
    assert (code, out) == (1, "")
    assert f"can't read the feedback file {missing}" in err
    assert state.read_run(Repo.discover(toy).run_dir(run_id)).state == "review"


def test_ac5_7_attempt_limits(toy, capsys):
    repo = Repo.discover(toy)

    def ended(scenario, *states):
        run_id = start_run(capsys, toy, "calc/01", scenario=scenario)
        return wait_for(toy, run_id, *states)

    # Runs that end quota, auth or canceled cost no attempt (supervisor_lost: test_tickets).
    assert ended("quota", "failed").reason == "quota"
    repo.cooldown_file.unlink()  # the quota outcome started a cooldown
    assert ended("auth", "failed").reason == "auth"
    hung = start_run(capsys, toy, "calc/01", scenario="hang")
    wait_for(toy, hung, "running", worker_pgid=...)
    assert cli(capsys, toy, "cancel", hung)[0] == 0
    wait_for(toy, hung, "canceled")
    # max_attempts is 2: two runs that count use them up.
    assert ended("no_commit", "failed").reason == "gate_failed"
    assert ended("no_commit", "failed").run_id == "calc-01-a5"
    code, out, err = cli(capsys, toy, "dispatch", "calc/01")
    assert (code, out) == (4, "")
    assert "calc/01 has no attempts left (2 of 2)" in err
    assert "calc/01" not in cli(capsys, toy, "frontier")[1]


def start_accept(toy, run_id, *wrapper: str) -> subprocess.Popen:
    """`chargehand accept` in a process of its own, so a test can signal it."""
    argv = [*wrapper, sys.executable, "-m", "chargehand", "--repo", str(toy), "accept", run_id]
    return subprocess.Popen(
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )


def verify_started(accept: subprocess.Popen, pid_file) -> int:
    """Wait until the merged verify's command has written its PID, and return it."""
    deadline = time.monotonic() + 60
    while not (pid_file.exists() and pid_file.read_text().strip()):
        assert accept.poll() is None, accept.communicate()
        assert time.monotonic() < deadline, "the merged verify never started"
        time.sleep(0.05)
    return int(pid_file.read_text())


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP])
def test_ac5_5_a_stopped_accept_stops_the_merged_verify(toy, capsys, tmp_path, signum):
    run_id = approved(capsys, toy, tmp_path)
    start = head(toy)
    pid_file = tmp_path / "verify.pid"
    set_config(
        toy, verify={"commands": [f"echo $$ > {shlex.quote(str(pid_file))}; exec sleep 117"]}
    )
    accept = start_accept(toy, run_id)
    verify_pid = verify_started(accept, pid_file)

    accept.send_signal(signum)
    out, err = accept.communicate(timeout=30)
    assert (accept.returncode, out) == (128 + signum, "")
    assert f"chargehand: stopped by {signal.Signals(signum).name}" in err
    assert wait_gone(verify_pid)
    run_dir = Repo.discover(toy).run_dir(run_id)
    assert not (run_dir / "merged").exists()
    assert git(toy, "for-each-ref", "refs/chargehand/verify/") == ""
    assert (head(toy), state.read_run(run_dir).state) == (start, "review")


def test_a_signal_during_the_cleanup_still_stops_accept(toy, capsys, tmp_path, monkeypatch):
    run_id = approved(capsys, toy, tmp_path)
    start = head(toy)
    remove = workspace.remove_merged

    def remove_after_a_signal(repo, run):
        assert signal.getsignal(signal.SIGTERM) not in (signal.SIG_DFL, None)
        os.kill(os.getpid(), signal.SIGTERM)  # it lands while the cleanup runs
        remove(repo, run)

    monkeypatch.setattr(workspace, "remove_merged", remove_after_a_signal)
    code, out, err = cli(capsys, toy, "accept", run_id)
    assert (code, out) == (143, "")
    assert "chargehand: stopped by SIGTERM" in err
    run_dir = Repo.discover(toy).run_dir(run_id)
    assert not (run_dir / "merged").exists()
    assert git(toy, "for-each-ref", "refs/chargehand/verify/") == ""
    assert (head(toy), state.read_run(run_dir).state) == (start, "review")


def test_accept_under_nohup_ignores_a_hangup(toy, capsys, tmp_path):
    run_id = approved(capsys, toy, tmp_path)
    pid_file = tmp_path / "verify.pid"
    set_config(toy, verify={"commands": [f"echo $$ > {shlex.quote(str(pid_file))}; sleep 3"]})
    accept = start_accept(toy, run_id, "nohup")
    verify_started(accept, pid_file)

    accept.send_signal(signal.SIGHUP)
    _, err = accept.communicate(timeout=60)
    assert accept.returncode == 0, err
    assert state.read_run(Repo.discover(toy).run_dir(run_id)).state == "integrated"


def test_ac5_5_merged_verify_refuses_a_bwrap_whose_probe_fails(toy, capsys, tmp_path, monkeypatch):
    # Phase 4 replaced Phase 3's refusal: the merged verify never runs without the sandbox
    # the config asks for (SPEC §6.7).
    run_id = approved(capsys, toy, tmp_path)
    start = head(toy)
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "bwrap").write_text("#!/bin/sh\nexit 1\n")
    (broken / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", f"{broken}{os.pathsep}{os.environ['PATH']}")
    set_config(toy, sandbox={"mode": "bwrap"})
    code, out, err = cli(capsys, toy, "accept", run_id)
    assert (code, out) == (1, "")
    assert '[sandbox] mode = "bwrap", but its probe failed: `true` exited 1' in err
    run_dir = Repo.discover(toy).run_dir(run_id)
    assert (head(toy), state.read_run(run_dir).state) == (start, "review")
    assert not (run_dir / "merged").exists()
