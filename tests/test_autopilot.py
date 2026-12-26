"""F12: the autopilot, `chargehand run --feature F` (SPEC §6.9), driven with the fake worker."""

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from support import cancel_active, copy_toyrepo, fake_env, git, run_cli, wait_for

from chargehand import autopilot, state
from chargehand.paths import Repo

INTEGRATION = "crew/integration/calc"
PLAN = Path(__file__).parent / "fixtures" / "calc-plan.json"


@pytest.fixture(autouse=True)
def quick_passes(monkeypatch):
    monkeypatch.setattr(autopilot, "POLL", 0.2)


def run_autopilot(capsys, toy, *args, scenario="ok", script=None, **values):
    """`chargehand run --feature calc <args>` in this process, with the fake set up.

    Returns the exit code, the parsed one-line JSON, and stderr.
    """
    if script is not None:
        path = toy.parent / "script.json"
        path.write_text(json.dumps(script))
        values["script"] = path
    with fake_env(scenario, plan=PLAN, **values):
        code, out, err = run_cli(capsys, "--repo", toy, "run", "--feature", "calc", *args)
    assert out.count("\n") == 1, (out, err)  # one line of JSON (SPEC §4.6.1)
    return code, json.loads(out), err


def approve_and_accept(capsys, toy, run_id, notes):
    assert run_cli(capsys, "--repo", toy, "review", run_id, "--verdict", "approve",
                   "--notes-file", notes)[0] == 0  # fmt: skip
    code, _, err = run_cli(capsys, "--repo", toy, "accept", run_id)
    assert code in (0, 5), err  # 5: a conflict sends the ticket back to the frontier


def test_ac12_1_drives_the_toy_feature_waking_only_for_reviews(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy")
    notes = tmp_path / "notes.md"
    notes.write_text("VERDICT: approve\n")
    wakes, started = [], []
    while True:
        code, out, err = run_autopilot(capsys, toy)
        assert code == 0, err
        wakes.append(out["stop"])
        started += out.get("dispatched", [])
        if out["stop"] == "done":
            break
        assert out["stop"] == "review", out
        for entry in out["review"]:
            approve_and_accept(capsys, toy, entry["run"], notes)
        assert len(wakes) < 8, wakes
    assert out["integration_branch"] == INTEGRATION and out["base"] == "main"
    assert started[:3] == ["calc-01-a1", "calc-02-a1", "calc-03-a1"]
    # calc/02 and calc/03 conflict on calc.py. The one accepted second conflicts, so it
    # goes again without the lead asking. Which one that is depends on which reaches
    # review first.
    assert started[3:] in (["calc-03-a2"], ["calc-02-a2"])
    again = started[3]
    first = "calc-02-a1" if again == "calc-03-a2" else "calc-03-a1"
    subjects = git(toy, "log", "--merges", "--format=%s", INTEGRATION).splitlines()
    assert sorted(subjects) == sorted(
        [
            "Merge calc/01 (calc-01-a1)",
            f"Merge {first[:4]}/{first[5:7]} ({first})",
            f"Merge {again[:4]}/{again[5:7]} ({again})",
        ]
    )


@pytest.mark.parametrize(
    ("first", "reason", "smaller"),
    [
        ("hang", "stall", True),
        ("crash", "worker_error", False),
        ("forbidden", "gate_failed", False),
    ],
)
def test_ac12_1_retries_failures_without_returning(tmp_path, capsys, first, reason, smaller):
    toy = copy_toyrepo(tmp_path / "toy", worker={"stall_timeout": "2s"})
    notes_dir = tmp_path / "lead-notes"
    notes_dir.mkdir()
    (notes_dir / "calc-01.md").write_text("Test seam: calc.sub(a, b).\n")
    code, out, err = run_autopilot(
        capsys, toy, "--notes-dir", notes_dir, script={"calc/01": [first, "ok"]}
    )
    assert code == 0, err
    assert (out["stop"], out["dispatched"]) == ("review", ["calc-01-a1", "calc-01-a2"])
    assert [r["run"] for r in out["review"]] == ["calc-01-a2"]
    repo = Repo.discover(toy)
    assert state.read_run(repo.run_dir("calc-01-a1")).reason == reason
    note = (repo.run_dir("calc-01-a2") / "note.md").read_text()
    assert "Test seam: calc.sub(a, b)." in note
    assert ("Work in smaller steps" in note) is smaller
    assert "Test seam" in (repo.run_dir("calc-01-a1") / "note.md").read_text()


def test_ac12_1_redispatches_changes_requested(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy")
    code, out, _ = run_autopilot(capsys, toy)
    assert (code, out["stop"], out["dispatched"]) == (0, "review", ["calc-01-a1"])
    feedback = tmp_path / "feedback.md"
    feedback.write_text("Add a test for negative results.\n")
    assert (
        run_cli(capsys, "--repo", toy, "reject", "calc-01-a1", "--feedback-file", feedback)[0] == 0
    )
    code, out, _ = run_autopilot(capsys, toy)
    assert (code, out["stop"], out["dispatched"]) == (0, "review", ["calc-01-a2"])


def test_ac12_2_holds_a_blocked_ticket_until_retried(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy")
    script = {"calc/01": ["blocked", "ok"]}
    code, out, _ = run_autopilot(capsys, toy, script=script)
    assert (code, out["stop"], out["dispatched"]) == (0, "blocked", ["calc-01-a1"])
    (asked,) = out["blocked"]
    assert asked["run"] == "calc-01-a1"
    assert "round half up or half to even" in asked["question"]

    # Reported once: the next call holds the ticket instead of returning for it again.
    code, out, _ = run_autopilot(capsys, toy, script=script)
    assert (code, out["stop"]) == (0, "stuck")
    assert "dispatched" not in out and "blocked" not in out
    assert out["held"] == [{"ticket": "calc/01", "run": "calc-01-a1", "reason": "blocked"}]
    assert out["waiting"] == ["calc/02", "calc/03"]

    code, out, _ = run_autopilot(capsys, toy, "--retry", "01", script=script)
    assert (code, out["stop"], out["dispatched"]) == (0, "review", ["calc-01-a2"])


@pytest.mark.parametrize(
    ("scenario", "reason"), [("auth", "auth"), ("softdeny", "permission_denied")]
)
def test_ac12_3_returns_for_the_human_once(tmp_path, capsys, scenario, reason):
    toy = copy_toyrepo(tmp_path / "toy")
    code, out, _ = run_autopilot(capsys, toy, scenario=scenario)
    assert (code, out["stop"], out["dispatched"]) == (0, "needs_human", ["calc-01-a1"])
    (entry,) = out["needs_human"]
    assert (entry["run"], entry["reason"]) == ("calc-01-a1", reason)
    code, out, _ = run_autopilot(capsys, toy, scenario=scenario)
    assert (code, out["stop"]) == (0, "stuck")
    assert out["held"] == [{"ticket": "calc/01", "run": "calc-01-a1", "reason": reason}]


def test_ac12_4_waits_out_a_short_cooldown_and_returns_for_a_long_one(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy")
    repo = Repo.discover(toy)
    repo.state_root.mkdir(parents=True, exist_ok=True)
    soon = (datetime.now(UTC) + timedelta(seconds=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    later = (datetime.now(UTC) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # agy's account cools down briefly; another account's long cooldown doesn't hold agy.
    cooling = {"agy": {"until": soon, "step": 0}, "codex": {"until": later, "step": 0}}
    state.write_json(repo.cooldown_file, cooling)
    started = time.monotonic()
    code, out, _ = run_autopilot(capsys, toy, script={"calc/01": ["quota", "ok"]})
    assert time.monotonic() - started >= 2
    # The quota outcome starts a 1h cooldown, longer than --max-cooldown's 30m.
    assert (code, out["stop"], out["dispatched"]) == (0, "cooldown", ["calc-01-a1"])
    assert state.read_run(repo.run_dir("calc-01-a1")).reason == "quota"
    assert set(out["cooldowns"]) == {"agy"}  # only configured agents' accounts

    code, out, _ = run_autopilot(capsys, toy, "--max-cooldown", "2h", "--timeout", "2s")
    assert (code, out["stop"]) == (3, "timeout")  # it would wait the hour out
    assert "dispatched" not in out


def test_ac12_5_never_returns_while_runs_only_work(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy")
    code, out, _ = run_autopilot(capsys, toy, "--timeout", "3s", scenario="hang")
    assert (code, out["stop"], out["active"]) == (3, "timeout", ["calc-01-a1"])
    cancel_active(toy)


def test_ac12_6_one_autopilot_per_feature_and_signals(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy")
    repo = Repo.discover(toy)
    repo.state_root.mkdir(parents=True, exist_ok=True)
    fd = os.open(repo.state_root / "autopilot-calc.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        code, out, err = run_cli(capsys, "--repo", toy, "run", "--feature", "calc")
        assert (code, out) == (4, "")
        assert "another `chargehand run --feature calc` is running" in err
    finally:
        os.close(fd)

    env = {**os.environ, "FAKE_AGY_SCENARIO": "hang"}
    command = [sys.executable, "-m", "chargehand", "--repo", str(toy), "run", "--feature", "calc"]
    pilot = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 30
        while not (repo.run_dir("calc-01-a1") / "run.json").exists():
            assert time.monotonic() < deadline and pilot.poll() is None
            time.sleep(0.1)
        wait_for(toy, "calc-01-a1", "running")
        pilot.send_signal(signal.SIGTERM)
        out, err = pilot.communicate(timeout=20)
    finally:
        if pilot.poll() is None:
            pilot.kill()
            pilot.wait()
    assert pilot.returncode == 128 + signal.SIGTERM, err
    assert b"stopped by SIGTERM" in err
    assert state.read_run(repo.run_dir("calc-01-a1")).state in state.ACTIVE_STATES
    cancel_active(toy)


def test_ac12_7_leaves_reviews_to_the_lead(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy")
    code, out, _ = run_autopilot(capsys, toy)
    assert (code, out["stop"]) == (0, "review")
    (entry,) = out["review"]
    assert entry == {
        "run": "calc-01-a1",
        "ticket": "calc/01",
        "gates": "pass",
        "summary": "Did calc/01 (ok)",
    }
    run = state.read_run(Repo.discover(toy).run_dir("calc-01-a1"))
    assert (run.state, run.review, run.integrated_sha) == ("review", None, None)
    assert git(toy, "rev-parse", INTEGRATION).strip() == git(toy, "rev-parse", "main").strip()


def test_ac11_2_run_routes_tickets_by_skill(tmp_path, capsys, monkeypatch):
    from support import fake_agent, set_config

    toy = copy_toyrepo(tmp_path / "toy")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")
    set_config(toy, agents={"claude": {**fake_agent("claude")["claude"], "skills": ["image"]}})
    ticket = toy / ".scratch/calc/issues/01-add-sub.md"
    ticket.write_text(ticket.read_text() + "\nNeeds: image\n")
    code, out, err = run_autopilot(capsys, toy)
    assert (code, out["stop"]) == (0, "review"), err
    assert out["dispatched"][0] == "calc-01-a1"
    run = state.read_run(Repo.discover(toy).run_dir("calc-01-a1"))
    assert run.agent == "claude"  # the only agent with the skill
