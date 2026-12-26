"""Asks (SPEC F11, §6.10: AC11.4 and AC11.5)."""

import fcntl
import json
import os
import signal
import time
from pathlib import Path

import pytest
from support import (
    NO_BWRAP,
    bwrap_works,
    copy_toyrepo,
    fake_agent,
    fake_env,
    run_cli,
    set_config,
    snapshot,
    wait_gone,
)

from chargehand import cooldown, delegate, gitx, proc, sandbox
from chargehand.paths import Repo


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy repo")


@pytest.fixture
def log_dir(tmp_path):
    path = tmp_path / "fake-log"
    path.mkdir()
    return path


def with_claude(toy, monkeypatch, **claude):
    """A claude agent besides agy, with its key set."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")
    table = {**fake_agent("claude")["claude"], **claude}
    set_config(toy, agents={"claude": table})


def ask(capsys, toy, *args, scenario="ok", **values):
    with fake_env(scenario, **values):
        code, out, err = run_cli(capsys, "--repo", toy, "--json", "ask", *args)
    return code, (json.loads(out) if out else None), err


def test_ac11_4_ask_runs_in_a_scratch_clone_and_returns_files(toy, tmp_path, capsys):
    before = snapshot(toy)
    notes = tmp_path / "notes.txt"
    notes.write_text("some notes\n")
    code, found, err = ask(capsys, toy, "code", "Summarise the notes", "--input", notes, "--wait")
    assert code == 0, err
    assert (found["state"], found["agent"], found["skill"], found["reason"]) == (
        "done",
        "agy",
        "code",
        None,
    )
    where = Path(found["dir"])
    assert where.parent == Repo.discover(toy).state_root / "asks"
    assert Path(found["answer"]).read_text() == "Fake answer. Inputs: notes.txt."
    assert found["files"] == [str(where / "out/fake-answer.txt")]
    assert Path(found["files"][0]).read_text() == "a fake answer file\n"
    assert (where / "in/notes.txt").read_text() == "some notes\n"
    assert not (where / "ws").exists()  # the scratch clone is gone
    assert "## Task\nSummarise the notes" in (where / "brief.md").read_text()
    assert snapshot(toy) == before  # nothing in the user's checkout (AC2.3)
    assert gitx.rev_parse(toy, "refs/heads/crew/integration/calc") is None


def test_ac11_4_ask_routes_by_skill(toy, capsys, monkeypatch):
    with_claude(toy, monkeypatch, skills=["image"])
    code, found, err = ask(capsys, toy, "image", "Draw a logo", "--wait")
    assert (code, found["agent"], found["state"]) == (0, "claude", "done"), err
    code, found, err = ask(capsys, toy, "image", "Draw it again", "--agent", "agy", "--wait")
    assert (code, found["agent"], found["state"]) == (0, "agy", "done"), err


def test_ac11_4_ask_refusals(toy, tmp_path, capsys, monkeypatch):
    with_claude(toy, monkeypatch, skills=["image"])
    assert ask(capsys, toy, "code", "x", "--agent", "nosuch")[0] == 2
    assert ask(capsys, toy, "code", "x", "--input", tmp_path / "missing.txt")[0] == 2
    code, _, err = ask(capsys, toy, "research", "x")
    assert (code, err) == (
        4,
        "chargehand: the ask needs the skill 'research', which no agent in chargehand.toml has\n",
    )
    cooldown.start(Repo.discover(toy), "Resets in 1h0m0s", account="claude")
    code, _, err = ask(capsys, toy, "image", "x")
    assert code == 4 and "a quota cooldown for claude runs until" in err
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    cooldown.clear(Repo.discover(toy), account="claude")
    code, _, err = ask(capsys, toy, "image", "x")
    assert code == 4 and "ANTHROPIC_API_KEY isn't set" in err
    assert not (Repo.discover(toy).state_root / "asks").exists() or not any(
        (Repo.discover(toy).state_root / "asks").iterdir()
    )


def test_ac11_4_running_asks_take_slots(toy, capsys):
    set_config(toy, worker={"max_parallel": 1})
    code, found, err = ask(capsys, toy, "code", "slow one", scenario="slow", seconds=2)
    assert (code, found["state"]) == (0, "running"), err
    code, _, err = ask(capsys, toy, "code", "another")
    assert code == 4 and "no free slot for agy" in err
    code, _, err = run_cli(capsys, "--repo", toy, "answer", found["ask"], "--wait")
    assert code == 0, err


def test_ac11_5_answer_later_and_timeout(toy, capsys):
    code, found, _ = ask(capsys, toy, "code", "slow", scenario="slow", seconds=2)
    assert (code, found["state"], found["answer"], found["files"]) == (0, "running", None, [])
    ask_id = found["ask"]
    code, out, _ = run_cli(capsys, "--repo", toy, "answer", ask_id, "--wait", "--timeout", "1s")
    assert code == 3
    assert out.startswith(f"ask: {ask_id}\nstate: running\nanswer: -\n")
    code, out, _ = run_cli(capsys, "--repo", toy, "answer", ask_id, "--wait")
    assert code == 0
    where = Repo.discover(toy).state_root / "asks" / ask_id
    assert out == (
        f"ask: {ask_id}\nstate: done\nanswer: {where / 'answer.md'}\n"
        f"file: {where / 'out/fake-answer.txt'}\n"
    )
    assert run_cli(capsys, "--repo", toy, "answer", "../runs")[0] == 2
    assert run_cli(capsys, "--repo", toy, "answer", "20270101T000000-abcdef")[0] == 1


def test_ac11_5_a_quota_ask_fails_and_starts_the_cooldown(toy, capsys):
    code, found, err = ask(capsys, toy, "code", "x", "--wait", scenario="quota")
    assert (code, found["state"], found["reason"]) == (0, "failed", "quota"), err
    assert cooldown.until(Repo.discover(toy), account="agy") is not None
    assert Path(found["answer"]).read_text().startswith("No answer: quota:")


def test_ac11_5_only_files_under_out_are_kept(toy, tmp_path, capsys):
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps({"ask": [{"write": "out/a.txt", "text": "a"}, {"write": "b.txt", "text": "b"}]})
    )
    code, found, err = ask(capsys, toy, "code", "x", "--wait", plan=plan)
    assert (code, [Path(f).name for f in found["files"]]) == (0, ["a.txt"]), err


def test_ac11_5_a_lost_runner_fails_the_ask(toy, capsys):
    code, found, _ = ask(capsys, toy, "code", "x", scenario="hang")
    where = Path(found["dir"])
    deadline = time.monotonic() + 30
    while json.loads((where / "ask.json").read_text()).get("worker_pgid") is None:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    record = json.loads((where / "ask.json").read_text())
    os.killpg(record["runner_pid"], signal.SIGKILL)
    deadline = time.monotonic() + 10
    while proc.alive(record["runner_pid"]) and time.monotonic() < deadline:
        time.sleep(0.05)
    code, out, _ = run_cli(capsys, "--repo", toy, "--json", "answer", found["ask"])
    assert (code, json.loads(out)["state"], json.loads(out)["reason"]) == (
        0,
        "failed",
        "supervisor_lost",
    )


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
@pytest.mark.parametrize("waits", [False, True])
def test_ac11_5_a_lost_asks_config_check_runs_late(tmp_path, capsys, log_dir, waits):
    # What an ask's worker planted in ~/.codex must not stay there because its runner died.
    codex_dir = Path.home() / ".codex"
    codex_dir.mkdir()
    bwrap = {"mode": "bwrap", "rw_paths": [str(log_dir)]}
    toy = copy_toyrepo(tmp_path / "toy", sandbox=bwrap, agents=fake_agent("codex"))
    args = ("code", "x", "--agent", "codex")
    code, found, err = ask(capsys, toy, *args, scenario="plant", seconds=60, log_dir=log_dir)
    assert code == 0, err
    deadline = time.monotonic() + 30
    while not (codex_dir / "config.toml").exists() or not (codex_dir / "AGENTS.md").exists():
        assert time.monotonic() < deadline, "the worker never planted config"
        time.sleep(0.05)
    where = Path(found["dir"])
    runner = json.loads((where / "ask.json").read_text())["runner_pid"]
    assert (where / "guard.json").exists()
    os.kill(runner, signal.SIGKILL)
    assert wait_gone(runner)
    if waits:
        held = sandbox.lock({codex_dir: fcntl.LOCK_EX})  # as another codex worker would
        assert held is not None
        code, out, _ = run_cli(capsys, "--repo", toy, "--json", "answer", found["ask"])
        sandbox.unlock(held)
        assert "config check waits" in json.loads(out)["detail"]
        assert (codex_dir / "config.toml").exists()
    code, out, _ = run_cli(capsys, "--repo", toy, "--json", "answer", found["ask"])
    ended = json.loads(out)
    assert (code, ended["state"], ended["reason"]) == (0, "failed", "supervisor_lost")
    assert "its worker's config, checked late: the worker created config" in ended["detail"]
    names = ("AGENTS.md", "config.toml")
    aside = [codex_dir / f"{name}.chargehand-{found['ask']}" for name in names]
    assert sorted(codex_dir.iterdir()) == aside
    assert not (where / "guard.json").exists()


def test_ask_schema_has_a_status_for_the_classifier():
    for schema in (delegate.ASK_SCHEMA, delegate.REVIEW_SCHEMA):
        assert "status" in schema["required"]


def test_ac11_4_running_asks_take_dispatch_slots(toy, capsys):
    set_config(toy, worker={"max_parallel": 1})
    code, found, err = ask(capsys, toy, "code", "slow one", scenario="slow", seconds=2)
    assert (code, found["state"]) == (0, "running"), err
    code, _, err = run_cli(capsys, "--repo", toy, "dispatch", "calc/01")
    assert code == 4
    assert f"its max_parallel is 1 and these runs of it are active: {found['ask']}" in err
    _, out, _ = run_cli(capsys, "--repo", toy, "--json", "status")
    board = json.loads(out)
    assert board["slots_free"] == 0
    assert (board["agents"][0]["active"], board["agents"][0]["slots_free"]) == (1, 0)
    assert run_cli(capsys, "--repo", toy, "answer", found["ask"], "--wait")[0] == 0


def test_ac11_4_inputs_never_come_from_private_places(toy, capsys):
    secret = Path.home() / ".ssh" / "id_ed25519"
    secret.parent.mkdir()
    secret.write_text("not a real key\n")
    code, _, err = ask(capsys, toy, "code", "x", "--input", secret)
    assert code == 2 and "which Chargehand never copies" in err
    gemini = Path.home() / ".gemini" / "oauth_creds.json"
    gemini.parent.mkdir()
    gemini.write_text("{}\n")
    assert ask(capsys, toy, "code", "x", "--input", gemini)[0] == 2
    link = toy.parent / "innocent.txt"
    link.symlink_to(secret)
    assert ask(capsys, toy, "code", "x", "--input", link)[0] == 2
