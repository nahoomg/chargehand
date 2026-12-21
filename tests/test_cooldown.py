"""The quota cooldown: its backoff, dispatch's refusal, and the reset (AC6.1, AC2.2)."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from support import copy_toyrepo, fake_agent, run_cli, set_config, start_run, wait_for

from chargehand import cooldown, state
from chargehand.errors import StateError
from chargehand.paths import Repo

NOW = datetime(2027, 1, 20, 9, 0, 0, tzinfo=UTC)


def at(minutes=0, **more):
    return (NOW + timedelta(minutes=minutes, **more)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def repo(tmp_path):
    return Repo.at(tmp_path / "repo", tmp_path / "repo" / ".git")


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy repo")


def test_ac6_1_quota_cooldown(repo):
    # 5, 10, 20, 40, then 60 minutes on each further quota outcome.
    for step, minutes in enumerate([5, 10, 20, 40, 60, 60, 60]):
        assert cooldown.start(repo, "error: RESOURCE_EXHAUSTED", now=NOW) == at(minutes)
        record = json.loads(repo.cooldown_file.read_text())["agy"]
        assert record == {"until": at(minutes), "step": step}
    # agy's reset time wins, and the step still counts on.
    text = "Individual quota reached. Resets in 166h54m51s."
    assert cooldown.start(repo, text, now=NOW) == at(hours=166, minutes=54, seconds=51)
    assert json.loads(repo.cooldown_file.read_text())["agy"]["step"] == 7
    # A cooldown runs only while its end is in the future, and the record stays after it.
    assert cooldown.until(repo, now=NOW) == at(hours=166, minutes=54, seconds=51)
    assert cooldown.until(repo, now=NOW + timedelta(hours=167)) is None
    assert repo.cooldown_file.exists()
    # A run reaching review resets it.
    cooldown.clear(repo)
    assert cooldown.until(repo) is None
    assert cooldown.start(repo, "429", now=NOW) == at(5)


@pytest.mark.parametrize(
    ("text", "wait"),
    [
        ("Resets in 1h0m0s.", timedelta(hours=1)),
        ("resets in 54m51s", timedelta(minutes=54, seconds=51)),
        ("Resets in 30s", timedelta(seconds=30)),
        ("Resets in 1.5s", timedelta(seconds=1.5)),
        ("Resets in soon", None),
        ("quota reached", None),
    ],
)
def test_reset_time_from_agy(text, wait):
    assert cooldown.reset_after(text) == wait


def test_a_broken_record_is_an_error_but_a_quota_outcome_starts_over(repo):
    repo.state_root.mkdir(parents=True)
    repo.cooldown_file.write_text('{"until": "soon", "step": 2}')
    with pytest.raises(StateError, match="isn't a cooldown record"):
        cooldown.until(repo)
    assert cooldown.start(repo, "429", now=NOW) == at(5)


def test_ac6_1_a_quota_outcome_starts_the_cooldown_and_review_clears_it(toy, capsys):
    assert run_cli(capsys, "--repo", toy, "mark-done", "calc/01")[0] == 0
    slow = start_run(capsys, toy, "calc/02", scenario="slow", seconds=3)
    before = datetime.now(UTC).replace(microsecond=0)
    quota = start_run(capsys, toy, "calc/03", scenario="quota")
    run = wait_for(toy, quota, "failed")
    assert run.reason == "quota"
    record = json.loads(Repo.discover(toy).cooldown_file.read_text())["agy"]
    ends = datetime.strptime(record["until"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert record["step"] == 0
    # The fake reports `Resets in 1h0m0s`.
    assert before + timedelta(hours=1) <= ends <= datetime.now(UTC) + timedelta(hours=1)
    code, out, _ = run_cli(capsys, "--repo", toy, "status", "--json")
    assert (code, json.loads(out)["cooldown_until"]) == (0, record["until"])
    assert run_cli(capsys, "--repo", toy, "status")[1].endswith(
        f"cooldown_until: {record['until']}\n"
    )
    # A quota run costs no attempt, and the slow run's review ends the cooldown.
    wait_for(toy, slow, "review")
    assert not Repo.discover(toy).cooldown_file.exists()
    code, out, _ = run_cli(capsys, "--repo", toy, "wait", slow)
    assert (code, json.loads(out)["cooldown_until"]) == (0, None)


def test_ac2_2_refuses_during_cooldown(toy, capsys):
    repo = Repo.discover(toy)
    ends = cooldown.start(repo, "Resets in 1h0m0s")
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01") == (
        4,
        "",
        f"chargehand: a quota cooldown for agy runs until {ends}\n",
    )
    assert not repo.runs_dir.exists()
    # Once it has passed, dispatch works again; the record stays for the next quota outcome.
    state.write_json(repo.cooldown_file, {"until": "2020-01-01T00:00:00Z", "step": 0})
    run_id = start_run(capsys, toy, "calc/01", scenario="quota")
    wait_for(toy, run_id, "failed")
    assert json.loads(repo.cooldown_file.read_text())["agy"]["step"] == 1


def test_ac6_1_each_account_has_its_own_cooldown(repo):
    assert cooldown.start(repo, "429", now=NOW, account="codex") == at(5)
    assert cooldown.until(repo, now=NOW, account="codex") == at(5)
    assert cooldown.until(repo, now=NOW) is None  # agy's, the default
    assert cooldown.start(repo, "429", now=NOW, account="codex") == at(10)
    assert cooldown.start(repo, "429", now=NOW) == at(5)
    cooldown.clear(repo, account="codex")
    assert cooldown.until(repo, now=NOW, account="codex") is None
    assert cooldown.until(repo, now=NOW) == at(5)
    cooldown.clear(repo)
    assert not repo.cooldown_file.exists()


def test_ac6_1_an_old_cooldown_file_is_agys(repo):
    repo.state_root.mkdir(parents=True)
    state.write_json(repo.cooldown_file, {"until": at(30), "step": 2})
    assert cooldown.until(repo, now=NOW) == at(30)
    assert cooldown.until(repo, now=NOW, account="codex") is None
    assert cooldown.start(repo, "429", now=NOW) == at(40)  # step 3


def test_ac6_1_dispatch_refuses_only_the_agent_in_cooldown(toy, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")
    set_config(toy, agents={"claude": fake_agent("claude")["claude"]})
    ends = cooldown.start(Repo.discover(toy), "429", account="claude")
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01", "--agent", "claude") == (
        4,
        "",
        f"chargehand: a quota cooldown for claude runs until {ends}\n",
    )
    run_id = start_run(capsys, toy, "calc/01")  # agy isn't in a cooldown
    wait_for(toy, run_id, "review")


def test_ac6_1_a_quota_cooldown_pauses_every_agent_of_its_account(toy, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")
    claude = fake_agent("claude")["claude"]
    set_config(toy, agents={"claude": claude, "sonnet": {**claude, "model": "sonnet"}})
    ends = cooldown.start(Repo.discover(toy), "429", account="claude")
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01", "--agent", "sonnet") == (
        4,
        "",
        f"chargehand: a quota cooldown for sonnet runs until {ends}\n",
    )


def test_ac6_1_an_account_named_until_is_not_the_old_shape(repo):
    assert cooldown.start(repo, "429", now=NOW, account="until") == at(5)
    assert cooldown.start(repo, "429", now=NOW, account="codex") == at(5)
    assert cooldown.until(repo, now=NOW, account="until") == at(5)
    assert cooldown.until(repo, now=NOW) is None  # agy's: none
    cooldown.clear(repo, account="codex")
    assert cooldown.until(repo, now=NOW, account="until") == at(5)


def test_ac6_1_status_shows_every_accounts_cooldown(toy, capsys):
    # agy is the default agent; codex, another account, cools down on its own.
    set_config(toy, agents={"codex": fake_agent("codex")["codex"]})
    repo = Repo.discover(toy)
    ends = cooldown.start(repo, "Resets in 1h0m0s", account="codex")
    code, out, _ = run_cli(capsys, "--repo", toy, "status", "--json")
    board = json.loads(out)
    assert (code, board["cooldown_until"], board["cooldowns"]) == (0, None, {"codex": ends})
    text = run_cli(capsys, "--repo", toy, "status")[1]
    assert text.endswith(f"cooldown_until: -\ncooldowns: codex until {ends}\n")
    agy_ends = cooldown.start(repo, "Resets in 2h0m0s")
    code, out, _ = run_cli(capsys, "--repo", toy, "status", "--json")
    assert json.loads(out)["cooldowns"] == {"agy": agy_ends, "codex": ends}
    text = run_cli(capsys, "--repo", toy, "status")[1]
    assert text.endswith(f"cooldown_until: {agy_ends}\ncooldowns: codex until {ends}\n")
