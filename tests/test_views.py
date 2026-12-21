"""The lead's views: wait (AC8.1) and show (AC8.2)."""

import json
import re
import time

import pytest
from support import cancel_active, copy_toyrepo, run_cli, set_config, start_run, wait_for

from chargehand import runs
from chargehand.paths import Repo


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy repo")


def wait_cli(capsys, toy, *args):
    code, out, err = run_cli(capsys, "--repo", toy, "wait", *args)
    return code, json.loads(out), err


def two_runs(capsys, toy, first="slow", second="hang"):
    """calc-02-a1 and calc-03-a1, both ready once calc/01 is marked done."""
    assert run_cli(capsys, "--repo", toy, "mark-done", "calc/01")[0] == 0
    a = start_run(capsys, toy, "calc/02", scenario=first, seconds=1.5)
    b = start_run(capsys, toy, "calc/03", scenario=second, seconds=1.5)
    return a, b


def test_ac8_1_wait(toy, capsys):
    # --any (the default) returns as soon as one watched run finishes.
    slow, hanging = two_runs(capsys, toy)
    code, board, err = wait_cli(capsys, toy, "--timeout", "30s")
    assert (code, err) == (0, "")
    assert board == {
        "finished": [
            {
                "run": slow,
                "ticket": "calc/02",
                "state": "review",
                "reason": None,
                "gates": "pass",
                "summary": "Did calc/02 (slow)",
            }
        ],
        "active": [hanging],
        "slots_free": 1,
        "cooldown_until": None,
        "cooldowns": {},
    }
    # --all runs out of time while one run is still going: exit 3, and the finished one listed.
    code, board, _ = wait_cli(capsys, toy, "--all", "--timeout", "1s", slow, hanging)
    assert code == 3
    assert [entry["run"] for entry in board["finished"]] == [slow]
    assert board["active"] == [hanging]
    # --any with nothing finishing in time: exit 3 and nothing finished.
    started = time.monotonic()
    code, board, _ = wait_cli(capsys, toy, "--any", "--timeout", "1s", hanging)
    assert (code, board["finished"], board["active"]) == (3, [], [hanging])
    assert 1 <= time.monotonic() - started < 5
    cancel_active(toy)
    # Every watched run has finished: --all returns at once, with each of them.
    code, board, _ = wait_cli(capsys, toy, "--all", slow, hanging)
    assert code == 0
    assert [(e["run"], e["state"]) for e in board["finished"]] == [
        (slow, "review"),
        (hanging, "canceled"),
    ]
    assert (board["active"], board["slots_free"]) == ([], 2)


def test_wait_without_active_runs_returns_at_once(toy, capsys):
    started = time.monotonic()
    code, board, _ = wait_cli(capsys, toy, "--timeout", "1m")
    assert (code, board["finished"], board["active"]) == (0, [], [])
    assert time.monotonic() - started < 2


def test_wait_all_returns_when_every_run_has_finished(toy, capsys):
    first, second = two_runs(capsys, toy, first="slow", second="ok")
    code, board, _ = wait_cli(capsys, toy, "--all", "--timeout", "30s")
    assert code == 0
    assert sorted(entry["run"] for entry in board["finished"]) == sorted([first, second])
    assert board["active"] == []


@pytest.mark.parametrize(
    ("args", "code", "message"),
    [
        (["calc-01-a1"], 1, "chargehand: no run calc-01-a1\n"),
        (["../x"], 2, "chargehand: not a run id: '../x'\n"),
        (["--timeout", "soon"], 2, "is not a duration"),
        (["--any", "--all"], 2, "not allowed with argument"),
    ],
)
def test_wait_rejects_bad_arguments(toy, capsys, args, code, message):
    result, out, err = run_cli(capsys, "--repo", toy, "wait", *args)
    assert (result, out) == (code, "")
    assert message in err


@pytest.fixture
def huge_run(toy, capsys):
    """A run in review whose diff has over 1000 lines, with a review written as Phase 3 will."""
    set_config(toy, limits={"max_lines": 2000})  # so the scope gate lets it through
    run_id = start_run(capsys, toy, "calc/01", scenario="huge")
    wait_for(toy, run_id, "review")
    run_dir = Repo.discover(toy).run_dir(run_id)
    review = {"verdict": "approve", "reviewer": "claude", "at": "2027-01-20T09:40:00Z"}
    (run_dir / "review.json").write_text(json.dumps(review))
    (run_dir / "review-notes.md").write_text("VERDICT: approve\nLooks right.\n")
    return run_id


def show(capsys, toy, *args):
    code, out, err = run_cli(capsys, "--repo", toy, "show", *args)
    assert (code, err) == (0, ""), err
    return out


@pytest.mark.parametrize("view", [v for v in runs.VIEWS if v != "stderr"])
def test_ac8_2_show_truncates(toy, capsys, huge_run, view):
    full = show(capsys, toy, huge_run, f"--{view}", "--max-lines", "100000").splitlines()
    assert len(full) > 2
    cut = show(capsys, toy, huge_run, f"--{view}", "--max-lines", "2").splitlines()
    assert cut == [*full[:2], f"[... {len(full) - 2} more lines]"]


def test_ac8_2_show_truncates_stderr(toy, capsys):
    assert run_cli(capsys, "--repo", toy, "mark-done", "calc/01")[0] == 0
    run_id = start_run(capsys, toy, "calc/02", scenario="quota")
    wait_for(toy, run_id, "failed")
    full = show(capsys, toy, run_id, "--stderr").splitlines()
    assert len(full) == 2 and full[1].startswith("AGY_ERROR: ")
    assert show(capsys, toy, run_id, "--stderr", "--max-lines", "1").splitlines() == [
        full[0],
        "[... 1 more lines]",
    ]


def test_ac8_2_show_cuts_at_200_lines_by_default(toy, capsys, huge_run):
    lines = show(capsys, toy, huge_run, "--diff").splitlines()
    assert len(lines) == 201
    assert re.fullmatch(r"\[\.\.\. \d+ more lines\]", lines[-1])


def test_show_views(toy, capsys, huge_run):
    assert show(capsys, toy, huge_run) == show(capsys, toy, huge_run, "--result")
    result = show(capsys, toy, huge_run).splitlines()
    assert result[:3] == [
        f"{huge_run} (calc/01, attempt 1): review",
        "status: SUCCESS",
        "structured_output:",
    ]
    assert json.loads("\n".join(result[3:]))["summary"] == "Did calc/01 (huge)"
    gates = show(capsys, toy, huge_run, "--gates").splitlines()
    assert gates[:3] == [
        "overall: pass",
        "commits: pass (1 commit, nothing uncommitted)",
        "scope: pass (1 file, 1000 lines)",
    ]
    diff = show(capsys, toy, huge_run, "--diff", "--max-lines", "2").splitlines()
    assert diff[0].startswith(" huge.txt | 1000 +")
    assert diff[1] == " 1 file changed, 1000 insertions(+)"
    assert re.fullmatch(r"\[\.\.\. \d+ more lines\]", diff[2])
    assert show(capsys, toy, huge_run, "--review").endswith("VERDICT: approve\nLooks right.\n")
    events = show(capsys, toy, huge_run, "--events").splitlines()
    assert [json.loads(line)["event"] for line in events] == [
        "init",
        "step_update",
        "step_update",
        "result",
    ]


def test_show_says_what_a_run_lacks(toy, capsys):
    run_id = start_run(capsys, toy, "calc/01", scenario="crash")
    wait_for(toy, run_id, "failed")
    assert show(capsys, toy, run_id) == (
        f"{run_id} (calc/01, attempt 1): failed, worker_error: exit 3 with no result\n"
        "no result: the worker reported nothing\n"
    )
    assert show(capsys, toy, run_id, "--gates") == (
        f"{run_id} (calc/01, attempt 1): failed, worker_error: exit 3 with no result\n"
        "no gates have run\n"
    )
    assert show(capsys, toy, run_id, "--diff") == (
        f"{run_id} has no commits fetched back into refs/chargehand/runs/{run_id}\n"
    )
    assert show(capsys, toy, run_id, "--review") == f"{run_id} has no review yet\n"


def test_show_a_failed_gate_with_its_evidence(toy, capsys):
    run_id = start_run(capsys, toy, "calc/01", scenario="no_commit")
    wait_for(toy, run_id, "failed")
    lines = show(capsys, toy, run_id, "--gates").splitlines()
    assert lines[:2] == [
        "overall: fail",
        "commits: fail (no commits beyond the base; 1 uncommitted change)",
    ]
    assert lines[-4:] == [
        "commits evidence:",
        lines[-3],
        "$ git status --porcelain",
        "?? fake-calc-01.txt",
    ]
    assert lines[-3].startswith("$ git log --oneline ")


@pytest.mark.parametrize(
    ("args", "code", "message"),
    [
        (["calc-01-a9"], 1, "chargehand: no run calc-01-a9\n"),
        (["calc-01-a1", "--max-lines", "0"], 2, "is not a whole number of at least 1"),
        (["calc-01-a1", "--brief", "--diff"], 2, "not allowed with argument"),
    ],
)
def test_show_rejects_bad_arguments(toy, capsys, args, code, message):
    result, out, err = run_cli(capsys, "--repo", toy, "show", *args)
    assert (result, out) == (code, "")
    assert message in err


def test_ac8_5_show_diff_leaves_out_lockfile_patches(toy, capsys, tmp_path):
    tests = "from calc import add\n\n\ndef test_adds():\n    assert add(2, 3) == 5\n"
    actions = [
        {"write": "app/uv.lock", "text": "".join(f"pin-{n} = 1\n" for n in range(50))},
        {"write": "tests/test_calc.py", "text": tests},
    ]
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"calc/01": actions}))
    run_id = start_run(capsys, toy, "calc/01", plan=plan)
    run = wait_for(toy, run_id, "review")
    out = show(capsys, toy, run_id, "--diff", "--max-lines", "100000")
    assert "app/uv.lock" in out.split("diff --git")[0]  # the stat still lists it
    assert "pin-1 = 1" not in out and "+++ b/app/uv.lock" not in out
    assert "+++ b/tests/test_calc.py" in out
    assert out.splitlines()[-1] == (
        "[lockfile patches left out: app/uv.lock; "
        f"see `git diff {run.base_sha[:12]} {run.run_ref} -- app/uv.lock`]"
    )
