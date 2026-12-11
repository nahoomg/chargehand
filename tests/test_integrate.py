"""Review, accept and reject (SPEC §6.7, AC5.1 to AC5.7)."""

import json
import re

import pytest
from support import copy_toyrepo, run_cli, start_run, wait_for

from chargehand import state
from chargehand.paths import Repo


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
