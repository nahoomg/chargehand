"""usage: token totals per UTC day, with a cost only when [pricing] is set (AC6.2)."""

import json
from dataclasses import replace

import pytest
from support import copy_toyrepo, new_run, run_cli, set_config

from chargehand import config, paths, state, usage
from chargehand.paths import Repo


def tokens(input_tokens, output_tokens, thinking=0, cache=0):
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "thinking_tokens": thinking,
        "cache_read_tokens": cache,
        "total_tokens": input_tokens + output_tokens,
    }


@pytest.fixture
def toy(tmp_path):
    """The toy repo with four ended runs on two UTC days, and one still going."""
    toy = copy_toyrepo(tmp_path / "toy repo")
    repo = Repo.discover(toy)
    ended = [
        ("calc-01-a1", "2027-01-20T23:59:59Z", tokens(1000, 100, 10, 5)),
        ("calc-01-a2", "2027-01-21T00:00:00Z", tokens(2000, 200)),
        ("calc-02-a1", "2027-01-21T09:30:00Z", tokens(500_000, 50_000)),
        ("calc-03-a1", "2027-01-19T12:00:00Z", tokens(7, 3)),
    ]
    with state.locked(repo):
        for run_id, at, counts in [*ended, ("calc-03-a2", None, tokens(9, 9))]:
            run_dir = state.create_run(repo, new_run(run_id))
            final = "failed" if at else "running"
            run = replace(state.read_run(run_dir), state=final, ended_at=at, usage=counts)
            if final == "failed":
                run = replace(run, reason="stall")
            state.write_json(run_dir / paths.RUN_JSON, run.to_json())
    return toy


def test_ac6_2_usage_totals(toy, capsys):
    assert run_cli(capsys, "--repo", toy, "usage") == (
        0,
        "DATE        AGENT  RUNS  INPUT   OUTPUT  THINKING  CACHE_READ  TOTAL\n"
        "2027-01-19  agy    1     7       3       0         0           10\n"
        "2027-01-20  agy    1     1000    100     10        5           1100\n"
        "2027-01-21  agy    2     502000  50200   0         0           552200\n"
        "total       -      4     503007  50303   10        5           553310\n",
        "",
    )
    code, out, _ = run_cli(capsys, "--repo", toy, "usage", "--since", "2027-01-20", "--json")
    assert code == 0
    assert json.loads(out) == {
        "days": [
            {"date": "2027-01-20", "agent": "agy", "runs": 1, **tokens(1000, 100, 10, 5)},
            {"date": "2027-01-21", "agent": "agy", "runs": 2, **tokens(502_000, 50_200)},
        ],
        "total": {"runs": 3, **tokens(503_000, 50_300, 10, 5)},
    }


def test_ac6_2_cost_only_with_pricing(toy, capsys):
    set_config(toy, pricing={"input_per_mtok": 2.0, "output_per_mtok": 10.0})
    code, out, _ = run_cli(capsys, "--repo", toy, "usage", "--since", "2027-01-21")
    assert code == 0
    assert out == (
        "DATE        AGENT  RUNS  INPUT   OUTPUT  THINKING  CACHE_READ  TOTAL   COST\n"
        "2027-01-21  agy    2     502000  50200   0         0           552200  1.5060\n"
        "total       -      2     502000  50200   0         0           552200  1.5060\n"
    )
    code, out, _ = run_cli(capsys, "--repo", toy, "usage", "--since", "2027-01-21", "--json")
    assert json.loads(out)["total"]["cost"] == 1.506


def test_cost_formula():
    pricing = config.parse("[pricing]\ninput_per_mtok = 3\n").pricing
    assert usage.cost(tokens(2_000_000, 1_000_000), pricing) == 6.0
    assert usage.cost(tokens(1, 1), config.parse("").pricing) is None


def test_usage_rejects_a_bad_date(toy, capsys):
    code, out, err = run_cli(capsys, "--repo", toy, "usage", "--since", "21-01-2027")
    assert (code, out) == (2, "")
    assert "is not a date like 2027-01-20" in err


def test_usage_with_no_runs(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy repo")
    assert run_cli(capsys, "--repo", toy, "usage", "--json") == (
        0,
        json.dumps({"days": [], "total": {"runs": 0, **tokens(0, 0)}}, indent=2) + "\n",
        "",
    )


def test_ac6_2_usage_per_agent(toy, capsys):
    run_dir = Repo.discover(toy).run_dir("calc-02-a1")
    run = replace(state.read_run(run_dir), agent="codex")
    state.write_json(run_dir / paths.RUN_JSON, run.to_json())
    set_config(toy, pricing={"input_per_mtok": 2.0, "output_per_mtok": 10.0})
    code, out, _ = run_cli(capsys, "--repo", toy, "usage", "--since", "2027-01-21")
    assert code == 0
    # [pricing] prices the agy agent's tokens; other agents show no cost.
    assert out == (
        "DATE        AGENT  RUNS  INPUT   OUTPUT  THINKING  CACHE_READ  TOTAL   COST\n"
        "2027-01-21  agy    1     2000    200     0         0           2200    0.0060\n"
        "2027-01-21  codex  1     500000  50000   0         0           550000  -\n"
        "total       -      2     502000  50200   0         0           552200  0.0060\n"
    )
    code, out, _ = run_cli(capsys, "--repo", toy, "usage", "--since", "2027-01-21", "--json")
    found = json.loads(out)
    assert [(d["agent"], d["cost"]) for d in found["days"]] == [("agy", 0.006), ("codex", None)]
    assert found["total"]["cost"] == 0.006
