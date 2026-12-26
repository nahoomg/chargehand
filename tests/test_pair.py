"""Best of two: one ticket on two agents (SPEC F11, §6.10: AC11.7)."""

import json

import pytest
from support import copy_toyrepo, fake_agent, fake_env, run_cli, set_config, wait_for

from chargehand import runs, state, tickets
from chargehand.paths import Repo


@pytest.fixture
def toy(tmp_path, monkeypatch):
    toy = copy_toyrepo(tmp_path / "toy repo")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")
    set_config(toy, agents={"claude": fake_agent("claude")["claude"]})
    return toy


def pair(capsys, toy, *args, scenario="ok", **values):
    with fake_env(scenario, **values):
        return run_cli(capsys, "--repo", toy, *args)


def approve(capsys, toy, tmp_path, run_id):
    notes = tmp_path / f"{run_id}.md"
    notes.write_text("fine\n")
    code, _, err = run_cli(
        capsys, "--repo", toy, "review", run_id, "--verdict", "approve", "--notes-file", notes
    )
    assert code == 0, err


def test_ac11_7_dispatch_runs_one_ticket_on_two_agents(toy, capsys, tmp_path):
    code, out, err = pair(capsys, toy, "--json", "dispatch", "calc/01", "--agents", "agy,claude")
    assert code == 0, err
    assert json.loads(out) == {"run": "calc-01-a1", "runs": ["calc-01-a1", "calc-01-a1-b"]}
    repo = Repo.discover(toy)
    first = wait_for(toy, "calc-01-a1", "review")
    second = wait_for(toy, "calc-01-a1-b", "review")
    assert (first.agent, first.attempt, first.pair) == ("agy", 1, "calc-01-a1-b")
    assert (second.agent, second.attempt, second.pair) == ("claude", 1, "calc-01-a1")
    approve(capsys, toy, tmp_path, "calc-01-a1-b")
    code, _, err = run_cli(capsys, "--repo", toy, "accept", "calc-01-a1-b")
    assert code == 0, err
    assert "calc-01-a1: discarded: calc-01-a1-b was accepted" in err
    dropped = state.read_run(repo.run_dir("calc-01-a1"))
    assert (dropped.state, dropped.detail) == (
        "changes_requested",
        "discarded: calc-01-a1-b was accepted",
    )
    _, out, _ = run_cli(capsys, "--repo", toy, "--json", "tickets")
    found = {t["ticket"]: t for t in json.loads(out)["tickets"]}
    assert (found["calc/01"]["state"], found["calc/01"]["attempts_used"]) == ("done", 1)


def test_ac11_7_accepting_one_cancels_an_active_partner(toy, capsys):
    code, out, err = pair(
        capsys, toy, "dispatch", "calc/01", "--agents", "agy,claude", scenario="hang"
    )
    assert (code, out) == (0, "calc-01-a1\ncalc-01-a1-b\n"), err
    repo = Repo.discover(toy)
    first = wait_for(toy, "calc-01-a1", "running", worker_pgid=...)
    wait_for(toy, "calc-01-a1-b", "running", worker_pgid=...)
    assert runs.discard_pair(repo, first) == (
        "calc-01-a1-b: asked it to stop, since its pair calc-01-a1 was accepted"
    )
    wait_for(toy, "calc-01-a1-b", "canceled")
    assert run_cli(capsys, "--repo", toy, "cancel", "calc-01-a1")[0] == 0


def test_ac11_7_pair_counts_as_one_attempt():
    summaries = [
        tickets.RunSummary("calc-01-a1", "calc/01", "failed", "gate_failed", 1),
        tickets.RunSummary("calc-01-a1-b", "calc/01", "failed", "gate_failed", 1),
    ]
    ticket = tickets.Ticket("calc/01", "calc", "01", "add-sub", "Add sub", None, "", "", ())  # type: ignore[arg-type]
    board = tickets.Board((ticket,), (), frozenset(), ())
    status = tickets.derive(board, summaries, (), 2)["calc/01"]
    assert (status.attempts_used, status.state) == (1, "ready")


def test_ac11_7_usage_errors_and_refusals(toy, capsys):
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01", "--agents", "agy,agy")[0] == 2
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01", "--agents", "agy,nosuch")[0] == 2
    code, _, err = run_cli(
        capsys, "--repo", toy, "dispatch", "calc/01", "--agent", "agy", "--agents", "agy,claude"
    )
    assert code == 2
    set_config(toy, worker={"max_parallel": 1}, agents={"claude": fake_agent("claude")["claude"]})
    with fake_env("hang"):
        assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01", "--agent", "agy")[0] == 0
    run_cli(capsys, "--repo", toy, "mark-done", "calc/01")
    code, _, err = run_cli(capsys, "--repo", toy, "dispatch", "calc/02", "--agents", "agy,claude")
    assert code == 4 and "no free slot for agy" in err
    assert not Repo.discover(toy).run_dir("calc-02-a1").exists()
    assert run_cli(capsys, "--repo", toy, "cancel", "calc-01-a1")[0] == 0


def test_ac11_7_a_pair_is_accepted_once(toy, capsys, tmp_path):
    code, _, err = pair(capsys, toy, "dispatch", "calc/01", "--agents", "agy,claude")
    assert code == 0, err
    wait_for(toy, "calc-01-a1", "review")
    wait_for(toy, "calc-01-a1-b", "review")
    repo = Repo.discover(toy)
    state.transition(repo, "calc-01-a1", "integrated")  # as if accept raced the partner
    approve(capsys, toy, tmp_path, "calc-01-a1-b")
    code, _, err = run_cli(capsys, "--repo", toy, "accept", "calc-01-a1-b")
    assert (code, err) == (
        4,
        "chargehand: calc-01-a1-b's pair calc-01-a1 is already integrated\n",
    )


def test_ac11_7_agents_takes_exactly_two(toy, capsys):
    for names in ("agy", "agy,claude,agy", "agy,,claude"):
        assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01", "--agents", names)[0] == 2
