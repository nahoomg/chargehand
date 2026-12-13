"""Run records, transitions, atomic writes, done marks and the lock (SPEC §4.3 to §4.5)."""

import fcntl
import json
import os
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from support import new_run, spec_block, spec_section

from chargehand import paths, state, tickets
from chargehand.errors import StateError
from chargehand.paths import Repo

RUN_ID = "calc-01-a1"
ALL_PAIRS = [(a, b) for a in sorted(state.STATES) for b in sorted(state.STATES)]


@pytest.fixture
def repo(tmp_path):
    return Repo.at(tmp_path / "repo", tmp_path / "repo" / ".git")


def make_run(repo: Repo, run_id: str = RUN_ID, in_state: str = "preparing", **overrides) -> Path:
    """A run on disk. Tests may start it in any state; real runs start in preparing."""
    with state.locked(repo):
        run_dir = state.create_run(repo, new_run(run_id, **overrides))
    if in_state != "preparing":
        state.write_json(
            run_dir / paths.RUN_JSON, replace(state.read_run(run_dir), state=in_state).to_json()
        )
    return run_dir


def test_run_json_keys_follow_spec():
    example = json.loads(spec_block("### 4.5", "json"))
    assert list(new_run().to_json()) == list(example)
    assert state.Run.from_json(example, Path("example")).to_json() == example


def test_transition_table_matches_spec():
    section = spec_section("### 4.4")
    rows = re.findall(r"^\| `(\w+)` \| (.+) \|$", section, re.M)
    assert {start: frozenset(re.findall(r"`(\w+)`", to)) for start, to in rows} == state.TRANSITIONS
    final = re.search(r"^(.*) are final\.", section, re.M)[1]
    assert frozenset(re.findall(r"`(\w+)`", final)) == state.FINAL_STATES
    reasons = re.search(r"A failed run has a reason: (.*)\.", section)[1]
    assert frozenset(re.findall(r"`(\w+)`", reasons)) == state.FAILED_REASONS
    active = re.search(r"\*\*Active run:\*\* (.*)", spec_section("### 3.1"))[1]
    assert frozenset(re.findall(r"`(\w+)`", active)) == state.ACTIVE_STATES


def test_state_names_agree_with_tickets():
    assert tickets.ACTIVE_STATES == state.ACTIVE_STATES
    assert tickets.FINAL_STATES == state.FINAL_STATES


@pytest.mark.parametrize(("start", "to"), ALL_PAIRS, ids=[f"{a}->{b}" for a, b in ALL_PAIRS])
def test_transitions_follow_the_table(repo, start, to):
    run_dir = make_run(repo, in_state=start)
    reason = "worker_error" if to == "failed" else None
    before = (run_dir / paths.RUN_JSON).read_text()
    if to in state.TRANSITIONS.get(start, ()):
        moved = state.transition(repo, RUN_ID, to, reason=reason)
        assert moved.state == to
        assert state.read_run(run_dir) == moved
    else:
        with pytest.raises(StateError, match=f"can't go from {start} to {to}"):
            state.transition(repo, RUN_ID, to, reason=reason)
        assert (run_dir / paths.RUN_JSON).read_text() == before


def test_failed_needs_a_known_reason(repo):
    make_run(repo, in_state="running")
    for to, reason in [("failed", None), ("failed", "bored"), ("gating", "stall")]:
        with pytest.raises(StateError, match="can't have reason"):
            state.transition(repo, RUN_ID, to, reason=reason)
    failed = state.transition(repo, RUN_ID, "failed", reason="stall", detail="no output for 15m")
    assert (failed.state, failed.reason, failed.detail) == ("failed", "stall", "no output for 15m")


def test_leaving_the_active_states_sets_ended_at(repo):
    make_run(repo, in_state="running")
    assert state.transition(repo, RUN_ID, "gating").ended_at is None
    reviewed = state.transition(repo, RUN_ID, "review")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", reviewed.ended_at)
    merged = state.transition(repo, RUN_ID, "integrated", integrated_sha="a" * 40)
    assert (merged.ended_at, merged.integrated_sha) == (reviewed.ended_at, "a" * 40)


def test_transition_keeps_its_own_fields_out_of_changes(repo):
    make_run(repo)
    with pytest.raises(ValueError, match="can't set state"):
        state.transition(repo, RUN_ID, "running", **{"state": "review"})
    started = state.transition(repo, RUN_ID, "running", started_at="2027-01-20T09:12:05Z")
    assert started.started_at == "2027-01-20T09:12:05Z"


def test_record_saves_fields_without_changing_the_state(repo):
    run_dir = make_run(repo, in_state="running")
    updated = state.record(repo, RUN_ID, expect=frozenset({"running"}), worker_pgid=4242)
    assert (updated.state, updated.worker_pgid) == ("running", 4242)
    assert state.read_run(run_dir) == updated


def test_record_refuses_a_run_that_moved_on(repo):
    run_dir = make_run(repo, in_state="canceled")
    with pytest.raises(StateError, match="calc-01-a1 is canceled, not running"):
        state.record(repo, RUN_ID, expect=frozenset({"running"}), worker_pgid=4242)
    assert state.read_run(run_dir).worker_pgid is None
    with pytest.raises(ValueError, match="record can't set state"):
        state.record(repo, RUN_ID, expect=frozenset({"canceled"}), state="running")


def test_writes_are_atomic(repo, monkeypatch):
    run_dir = make_run(repo)
    before = (run_dir / paths.RUN_JSON).read_text()

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(state.json, "dump", fail)
    with pytest.raises(OSError, match="disk full"):
        state.transition(repo, RUN_ID, "running")
    assert (run_dir / paths.RUN_JSON).read_text() == before
    assert sorted(p.name for p in run_dir.iterdir()) == [paths.MARKER, paths.RUN_JSON]


def test_create_run_leaves_nothing_when_a_write_fails(repo, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(state, "write_json", fail)
        with state.locked(repo), pytest.raises(OSError, match="No space left"):
            state.create_run(repo, new_run())
    assert list(repo.runs_dir.iterdir()) == []
    assert state.read_run(make_run(repo)).run_id == RUN_ID


def test_create_run_is_exclusive_and_starts_preparing(repo):
    run_dir = make_run(repo)
    assert (run_dir / paths.MARKER).read_text() == f"{RUN_ID}\n"
    assert state.read_run(run_dir).state == "preparing"
    with state.locked(repo), pytest.raises(StateError, match="already exists"):
        state.create_run(repo, new_run())
    with state.locked(repo), pytest.raises(StateError, match="starts in preparing"):
        state.create_run(repo, new_run("calc-02-a1", state="running"))


def test_load_runs_newest_first_and_skips_broken_records(repo):
    make_run(repo, "calc-01-a1", created_at="2027-01-20T09:00:00Z")
    make_run(repo, "calc-02-a1", created_at="2027-01-20T10:00:00Z")
    make_run(repo, "web-01-a1", created_at="2027-01-20T09:30:00Z")
    (make_run(repo, "calc-03-a1") / paths.RUN_JSON).write_text("{not json")
    extra = make_run(repo, "calc-04-a1")
    data = json.loads((extra / paths.RUN_JSON).read_text())
    (extra / paths.RUN_JSON).write_text(json.dumps({**data, "colour": "red"}))
    renamed = make_run(repo, "calc-05-a1")
    data = json.loads((renamed / paths.RUN_JSON).read_text())
    (renamed / paths.RUN_JSON).write_text(json.dumps({**data, "run_id": "calc-06-a1"}))
    (make_run(repo, "calc-07-a1") / paths.RUN_JSON).unlink()
    (repo.runs_dir / "calc-08-a1").mkdir()  # no marker: not a run
    runs, warnings = state.load_runs(repo)
    assert [r.run_id for r in runs] == ["calc-02-a1", "web-01-a1", "calc-01-a1"]
    assert len(warnings) == 4
    assert warnings[0].startswith("skipped run calc-03-a1: can't read")
    assert warnings[1].endswith("unknown keys colour")
    assert warnings[2] == "skipped run calc-05-a1: run.json names calc-06-a1"
    assert warnings[3] == "skipped run calc-07-a1: run.json is missing"


def test_mark_done_records_once(repo):
    assert state.load_done(repo) == {}
    assert state.mark_done(repo, "calc/01") is True
    first = state.load_done(repo)["calc/01"]["at"]
    assert state.mark_done(repo, "calc/01") is False
    assert state.load_done(repo) == {"calc/01": {"at": first}}


def test_broken_done_file_is_an_error(repo):
    repo.state_root.mkdir(parents=True)
    repo.done_file.write_text("[]")
    with pytest.raises(StateError, match="not a JSON object"):
        state.load_done(repo)


def test_lock_nests_within_one_process(repo):
    with state.locked(repo), state.locked(repo):
        state.mark_done(repo, "calc/01")
    with state.locked(repo, timeout=0.2):
        pass


def test_lock_excludes_another_holder(repo):
    repo.state_root.mkdir(parents=True)
    fd = os.open(repo.lock_file, os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        with (
            pytest.raises(StateError, match="another chargehand command holds"),
            state.locked(repo, timeout=0.2),
        ):
            pass
    finally:
        os.close(fd)
    with state.locked(repo, timeout=0.2):
        pass


def test_lock_excludes_another_process(repo):
    repo.state_root.mkdir(parents=True)
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import fcntl, os, sys, time\n"
            "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)\n"
            "fcntl.flock(fd, fcntl.LOCK_EX)\n"
            "print('held', flush=True)\n"
            "time.sleep(60)\n",
            str(repo.lock_file),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline() == "held\n"
        with pytest.raises(StateError, match="holds"), state.locked(repo, timeout=0.3):
            pass
    finally:
        holder.kill()
        holder.wait(timeout=10)
        holder.stdout.close()
    with state.locked(repo, timeout=5):
        pass
