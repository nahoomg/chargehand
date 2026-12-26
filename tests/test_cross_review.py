"""The advisory cross-review by another agent (SPEC F11, §6.10: AC11.6)."""

import pytest
from support import copy_toyrepo, fake_agent, run_cli, set_config, start_run, wait_for

from chargehand import state
from chargehand.paths import Repo


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy repo")


def with_claude(toy, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")
    set_config(toy, agents={"claude": fake_agent("claude")["claude"]})


def reviewed(capsys, toy, **values) -> state.Run:
    run_id = start_run(capsys, toy, "calc/01", **values)
    return wait_for(toy, run_id, "review")


def test_ac11_6_cross_review_gives_advice(toy, capsys, monkeypatch):
    with_claude(toy, monkeypatch)
    set_config(toy, review={"agent": "claude"})
    run = reviewed(capsys, toy)
    assert run.advice["verdict"] == "approve"
    assert (run.advice["reviewer"], run.advice["detail"]) == ("claude", None)
    run_dir = Repo.discover(toy).run_dir(run.run_id)
    assert (run_dir / "advice.md").read_text() == "Fake review: approve."
    assert not (run_dir / "review").exists()
    assert run.review is None  # advice isn't a verdict: accept still needs the lead's
    code, _, err = run_cli(capsys, "--repo", toy, "accept", run.run_id)
    assert code == 4, err
    _, out, _ = run_cli(capsys, "--repo", toy, "show", run.run_id, "--review")
    assert out.startswith("advice: {")
    assert "Fake review: approve." in out


def test_ac11_6_changes_advice_leaves_the_run_in_review(toy, capsys, monkeypatch):
    with_claude(toy, monkeypatch)
    set_config(toy, review={"agent": "claude"})
    run = reviewed(capsys, toy, verdict="changes")
    assert (run.state, run.gates, run.advice["verdict"]) == ("review", "pass", "changes")


def test_ac11_6_no_advice_on_the_review_agents_own_run(toy, capsys):
    set_config(toy, review={"agent": "agy"})
    assert reviewed(capsys, toy).advice is None


def test_ac11_6_an_unavailable_reviewer_gives_none(toy, capsys, monkeypatch):
    with_claude(toy, monkeypatch)
    set_config(toy, review={"agent": "claude"})
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    run = reviewed(capsys, toy)
    assert run.advice["verdict"] == "none"
    assert "ANTHROPIC_API_KEY isn't set" in run.advice["detail"]


def test_ac11_6_review_agent_must_be_configured(toy, capsys):
    set_config(toy, review={"agent": "nosuch"})
    code, _, err = run_cli(capsys, "--repo", toy, "status")
    assert code == 1
    assert "[review] agent names 'nosuch', which isn't an agent" in err


def test_ac11_6_a_gemini_reviewer_in_scoped_mode_gives_none(toy, capsys):
    set_config(
        toy,
        sandbox={"mode": "scoped"},
        agents={"gemini": fake_agent("gemini")["gemini"]},
        review={"agent": "gemini"},
    )
    run = reviewed(capsys, toy)
    assert (run.state, run.advice["verdict"]) == ("review", "none")
    assert "needs bwrap mode" in run.advice["detail"]


def test_ac11_6_advice_reaches_runs_review_entries(toy, capsys, monkeypatch):
    from chargehand import autopilot

    with_claude(toy, monkeypatch)
    set_config(toy, review={"agent": "claude"})
    run = reviewed(capsys, toy, verdict="changes")
    assert autopilot._review_entry(run)["advice"] == "changes"
