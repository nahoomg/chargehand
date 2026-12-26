"""`chargehand status --watch`, the terminal's live view (SPEC F12: AC12.11)."""

import os
import signal
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from support import copy_toyrepo, new_run, run_cli, tree_hash, wait_until

from chargehand import config, paths, state, view, watch
from chargehand.paths import Repo

NOW = datetime(2027, 1, 20, 9, 20, 0, tzinfo=UTC)


def iso(**ago) -> str:
    return (NOW - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy")


def add_run(toy, run_id="calc-01-a1", **fields) -> Repo:
    repo = Repo.discover(toy)
    with state.locked(repo):
        run_dir = state.create_run(repo, new_run(run_id))
    run = state.read_run(run_dir)
    for key, value in fields.items():
        setattr(run, key, value)
    state.write_json(run_dir / paths.RUN_JSON, run.to_json())
    return repo


def lines(repo, **size) -> list[str]:
    return watch.render(view.snapshot(repo, config.load(repo.root), now=NOW), NOW, **size)


def test_ac12_11_shows_agents_runs_and_ready_tickets(toy):
    repo = add_run(toy, state="running", started_at=iso(minutes=4, seconds=5))
    text = "\n".join(lines(repo, width=160))
    assert "1 running, 0 in review" in text
    assert "agy" in text and "calc-01-a1" in text
    assert "4m05s" in text
    assert "supervisor gone" in text  # shown, and not marked lost: the view only reads
    assert state.read_run(repo.run_dir("calc-01-a1")).state == "running"
    assert "ready: -" in text


def test_ac12_11_fits_the_terminal_and_strips_control_characters(toy):
    repo = add_run(toy, state="failed", reason="stall", ended_at=iso(minutes=1))
    snap = view.snapshot(repo, config.load(repo.root), now=NOW)
    snap["warnings"] = ["bad \x1b]0;title\x07 ticket\r\n"]
    text = watch.render(snap, NOW, width=30, height=6)
    assert len(text) == 6 and all(len(line) <= 30 for line in text)
    assert text[-1].startswith("[... ") and "more lines]" in text[-1]
    full = watch.render(snap, NOW, width=160)
    assert all(line.isprintable() for line in full)
    assert any(line.startswith("warning: bad") for line in full)


def test_ac12_11_key_ignores_the_clock(toy):
    repo = add_run(toy, state="running", started_at=iso(minutes=4))
    cfg = config.load(repo.root)
    first = view.snapshot(repo, cfg, now=NOW)
    assert watch.key(first) == watch.key(view.snapshot(repo, cfg, now=NOW + timedelta(minutes=1)))
    first["runs"][0]["state"] = "review"
    assert watch.key(first) != watch.key(view.snapshot(repo, cfg, now=NOW))


def test_ac12_11_ctrl_c_exits_0_and_nothing_is_written(toy, tmp_path):
    repo = add_run(toy, state="review", gates="pass")
    before = tree_hash(repo.state_root)
    out = tmp_path / "out.txt"
    with out.open("wb") as log:
        watching = subprocess.Popen(
            [sys.executable, "-m", "chargehand", "--repo", str(toy), "status", "--watch"],
            stdout=log,
            stderr=subprocess.STDOUT,
            env=dict(os.environ),
        )
        try:
            wait_until(lambda: b"calc-01-a1" in out.read_bytes())
            watching.send_signal(signal.SIGINT)
            assert watching.wait(10) == 0
        finally:
            watching.kill()
            watching.wait()
    text = out.read_text()
    assert text.count("chargehand  toy") == 1  # nothing changed, so one block
    assert "\x1b" not in text and "Traceback" not in text
    assert tree_hash(repo.state_root) == before


def test_ac12_11_refuses_json(toy, capsys):
    code, _, err = run_cli(capsys, "--repo", toy, "status", "--watch", "--json")
    assert (code, "--watch prints text" in err) == (2, True)
