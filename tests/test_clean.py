"""clean: only marked run directories, never active runs, purge only final ones (AC8.3)."""

import pytest
from support import commit, copy_toyrepo, run_cli

from chargehand import gitx, paths, state, workspace
from chargehand.paths import Repo


@pytest.fixture
def toy(tmp_path, parked):
    """The toy repo, where dispatch starts a stand-in supervisor so runs stay preparing."""
    return copy_toyrepo(tmp_path / "toy repo")


def names(path):
    return sorted(p.name for p in path.iterdir())


def test_ac8_3_clean_only_marked(toy, capsys):
    repo = Repo.discover(toy)
    # calc-01-a1 ends failed, with a merged/ directory and a run ref.
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01")[0] == 0
    first = repo.run_dir("calc-01-a1")
    commit(first / "ws", {"calc.py": "# work\n"}, "feat: work")
    run = state.read_run(first)
    workspace.fetch_back(repo, "calc-01-a1", run.branch, run.base_sha)
    (first / "merged").mkdir()
    state.transition(repo, "calc-01-a1", "failed", reason="worker_error")
    # calc-02-a1 stays active; calc-03-a1 waits in review.
    for args in (["mark-done", "calc/01"], ["dispatch", "calc/02"], ["dispatch", "calc/03"]):
        assert run_cli(capsys, "--repo", toy, *args)[0] == 0
    for step in ("running", "gating", "review"):
        state.transition(repo, "calc-03-a1", step)
    # Directories under runs/ without the right marker aren't runs.
    unmarked = repo.runs_dir / "calc-09-a1" / "ws"
    unmarked.mkdir(parents=True)
    wrong = repo.runs_dir / "calc-08-a1"
    (wrong / "ws").mkdir(parents=True)
    (wrong / paths.MARKER).write_text("calc-07-a1\n")
    metadata = [
        paths.MARKER,
        "brief.md",
        "clone-config",
        "run.json",
        "schema.json",
        "supervisor.log",
    ]

    assert run_cli(capsys, "--repo", toy, "clean") == (
        0,
        "calc-01-a1: removed ws and merged\n",
        "",
    )
    assert names(first) == metadata
    assert names(repo.run_dir("calc-02-a1")) == sorted([*metadata, "ws"])
    assert names(repo.run_dir("calc-03-a1")) == sorted([*metadata, "ws"])
    assert unmarked.is_dir()
    assert (wrong / "ws").is_dir()
    run_ref = gitx.rev_parse(toy, "refs/chargehand/runs/calc-01-a1")
    assert run_ref

    refusals = [
        (["--run", "calc-02-a1"], "calc-02-a1 is preparing; clean never touches an active run"),
        (["--run", "calc-02-a1", "--purge"], "calc-02-a1 is preparing; clean never touches"),
        (["--run", "calc-03-a1", "--purge"], "calc-03-a1 is review; --purge applies only to"),
    ]
    for args, reason in refusals:
        code, out, err = run_cli(capsys, "--repo", toy, "clean", *args)
        assert (code, out) == (4, "")
        assert err.startswith(f"chargehand: {reason}")
    assert run_cli(capsys, "--repo", toy, "clean", "--run", "calc-03-a1") == (
        0,
        "calc-03-a1: removed ws\n",
        "",
    )

    assert run_cli(capsys, "--repo", toy, "clean", "--finished", "--purge") == (
        0,
        "calc-01-a1: removed refs/chargehand/runs/calc-01-a1, brief.md, clone-config,"
        " schema.json and supervisor.log\n",
        "",
    )
    assert names(first) == [paths.MARKER, "run.json"]
    assert gitx.rev_parse(toy, "refs/chargehand/runs/calc-01-a1") is None
    assert names(repo.run_dir("calc-02-a1")) == sorted([*metadata, "ws"])
    assert names(repo.run_dir("calc-03-a1")) == metadata
    assert unmarked.is_dir()
    assert (wrong / "ws").is_dir()
    assert run_cli(capsys, "--repo", toy, "clean") == (0, "calc-01-a1: nothing to remove\n", "")


@pytest.mark.parametrize(
    ("args", "code", "message"),
    [
        (["--run", "calc-08-a1"], 1, "chargehand: no run calc-08-a1\n"),
        (["--run", "../calc-01-a1"], 2, "chargehand: not a run id: '../calc-01-a1'\n"),
        (["--run", "calc-01-a1", "--finished"], 2, "not allowed with argument"),
    ],
)
def test_clean_rejects_bad_runs(toy, capsys, args, code, message):
    result, out, err = run_cli(capsys, "--repo", toy, "clean", *args)
    assert (result, out) == (code, "")
    assert message in err


def test_ac8_3_purge_keeps_what_ticket_states_need(toy, capsys):
    repo = Repo.discover(toy)
    # An integrated ticket stays done after its run is purged.
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01")[0] == 0
    for step in ("running", "gating", "review", "integrated"):
        state.transition(repo, "calc-01-a1", step)
    assert run_cli(capsys, "--repo", toy, "clean", "--purge")[0] == 0
    assert run_cli(capsys, "--repo", toy, "frontier") == (0, "calc/02\ncalc/03\n", "")
    # Spent attempts stay spent, and run ids aren't reused.
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/02")[0] == 0
    state.transition(repo, "calc-02-a1", "failed", reason="gate_failed")
    assert run_cli(capsys, "--repo", toy, "clean", "--run", "calc-02-a1", "--purge")[0] == 0
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/02") == (0, "calc-02-a2\n", "")
    state.transition(repo, "calc-02-a2", "failed", reason="stall")
    assert run_cli(capsys, "--repo", toy, "clean", "--purge")[0] == 0
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/02") == (
        4,
        "",
        "chargehand: calc/02 has no attempts left (2 of 2)\n",
    )


def test_ac8_3_purge_keeps_the_feedback_for_the_next_brief(toy, capsys):
    (toy / "chargehand.toml").write_text("[limits]\nmax_attempts = 3\n")
    repo = Repo.discover(toy)
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01")[0] == 0
    state.transition(repo, "calc-01-a1", "failed", reason="gate_failed")
    (repo.run_dir("calc-01-a1") / "feedback.md").write_text("F1: the scope gate failed.\n")
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01")[0] == 0
    for step in ("running", "gating", "review", "changes_requested"):
        state.transition(repo, "calc-01-a2", step)
    (repo.run_dir("calc-01-a2") / "feedback.md").write_text("F2: rename sub to subtract.\n")
    assert run_cli(capsys, "--repo", toy, "clean", "--run", "calc-01-a2", "--purge") == (
        0,
        "calc-01-a2: removed brief.md, clone-config, schema.json, supervisor.log and ws\n",
        "",
    )
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01") == (0, "calc-01-a3\n", "")
    brief = (repo.run_dir("calc-01-a3") / "brief.md").read_text()
    assert "## Feedback from the previous attempt\nF2: rename sub to subtract.\n" in brief
    assert "F1" not in brief
