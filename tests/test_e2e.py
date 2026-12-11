"""SPEC §12.1: the whole feature flow with the fake worker, as the lead drives it."""

import json
import subprocess
import sys
from pathlib import Path

from support import copy_toyrepo, git, run_cli, start_run, wait_for

from chargehand.paths import Repo

INTEGRATION = "crew/integration/calc"
# Each ticket appends one function to calc.py and writes its test in a file of its own,
# so only calc.py conflicts when calc/02 and calc/03 both build on calc/01.
PLAN = Path(__file__).parent / "fixtures" / "calc-plan.json"


def test_e2e_feature_flow(tmp_path, capsys, checkout_snapshot):
    toy = copy_toyrepo(tmp_path / "toy repo")
    checkout_snapshot(toy)
    main = git(toy, "rev-parse", "main").strip()
    notes = tmp_path / "notes.md"
    notes.write_text("VERDICT: approve\n")

    def cli(*args):
        return run_cli(capsys, "--repo", toy, *args)

    def frontier():
        code, out, _ = cli("frontier")
        assert code == 0
        return out.splitlines()

    def accept(run_id, expect=0):
        assert cli("review", run_id, "--verdict", "approve", "--notes-file", notes)[0] == 0
        code, out, err = cli("accept", run_id)
        assert code == expect, err
        return out

    def dispatch(ticket):
        return start_run(capsys, toy, ticket, plan=PLAN)

    assert frontier() == ["calc/01"]
    first = dispatch("calc/01")
    code, out, _ = cli("wait", first)
    assert code == 0
    (finished,) = json.loads(out)["finished"]
    assert (finished["run"], finished["state"], finished["gates"]) == (first, "review", "pass")
    accept(first)
    assert (
        wait_for(toy, first, "integrated").integrated_sha
        == git(toy, "rev-parse", INTEGRATION).strip()
    )
    assert merges(toy) == [f"Merge calc/01 ({first})"]
    assert git(toy, "rev-parse", "main").strip() == main

    assert frontier() == ["calc/02", "calc/03"]
    mul, div = dispatch("calc/02"), dispatch("calc/03")
    code, out, _ = cli("wait", "--all", mul, div)
    assert code == 0
    assert {(r["run"], r["state"]) for r in json.loads(out)["finished"]} == {
        (mul, "review"),
        (div, "review"),
    }
    accept(mul)
    assert accept(div, expect=5) == "calc.py\n"
    assert wait_for(toy, div, "conflict").detail == "conflicts in calc.py"

    assert frontier() == ["calc/03"]  # attempt 2 is available
    retry = dispatch("calc/03")
    assert retry == "calc-03-a2"
    brief = (Repo.discover(toy).run_dir(retry) / "brief.md").read_text()
    assert "## Feedback from the previous attempt\n" in brief
    assert f"Attempt {div} ended `conflict`: rebase your change onto the latest" in brief
    wait_for(toy, retry, "review")
    accept(retry)
    wait_for(toy, retry, "integrated")

    assert merges(toy) == [
        f"Merge calc/03 ({retry})",
        f"Merge calc/02 ({mul})",
        f"Merge calc/01 ({first})",
    ]
    assert git(toy, "rev-parse", "main").strip() == main
    head = tmp_path / "head"
    git(tmp_path, "clone", "-q", "--branch", INTEGRATION, str(toy), str(head))
    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=head,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert tests.returncode == 0, tests.stdout + tests.stderr
    assert "5 passed" in tests.stdout


def merges(toy) -> list[str]:
    """The subjects of the merge commits on the integration branch, newest first."""
    return git(toy, "log", "--merges", "--format=%s", INTEGRATION).splitlines()
