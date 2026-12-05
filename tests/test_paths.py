"""The repo key, the state root and run directory checks (SPEC §3.1, §4.3, §6.2)."""

import hashlib

import pytest

from chargehand import paths
from chargehand.paths import Repo


@pytest.fixture
def repo(tmp_path):
    return Repo.at(tmp_path / "repo", tmp_path / "repo" / ".git")


def make_run_dir(repo: Repo, run_id: str, marker: str | None) -> "paths.Path":
    run_dir = repo.runs_dir / run_id
    run_dir.mkdir(parents=True)
    if marker is not None:
        (run_dir / paths.MARKER).write_text(marker)
    return run_dir


def test_repo_key_sanitises_the_basename_and_hashes_the_common_dir(tmp_path):
    common_dir = tmp_path / "Agent Runner!" / ".git"
    digest = hashlib.sha256(str(common_dir).encode()).hexdigest()[:10]
    assert paths.repo_key(common_dir) == f"agent-runner--{digest}"


def test_repo_key_of_a_bare_common_dir_uses_its_own_name(tmp_path):
    assert paths.repo_key(tmp_path / "Proj.git").startswith("proj.git-")


def test_worktrees_of_one_repository_share_a_state_root(tmp_path):
    common_dir = tmp_path / "main" / ".git"
    main = Repo.at(tmp_path / "main", common_dir)
    linked = Repo.at(tmp_path / "linked-worktree", common_dir)
    assert main.state_root == linked.state_root
    assert main.state_root.name.startswith("main-")


def test_state_root_follows_xdg_state_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    repo = Repo.at(tmp_path / "repo", tmp_path / "repo" / ".git")
    key = paths.repo_key(tmp_path / "repo" / ".git")
    assert repo.state_root == tmp_path / "xdg" / "chargehand" / key
    assert repo.runs_dir == repo.state_root / "runs"
    assert repo.lock_file == repo.state_root / "lock"
    assert repo.done_file == repo.state_root / "done.json"


@pytest.mark.parametrize("value", ["", "relative/state"])
def test_state_root_falls_back_to_local_state(tmp_path, monkeypatch, value):
    monkeypatch.setenv("XDG_STATE_HOME", value)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert paths.state_home() == tmp_path / "home" / ".local" / "state"


def test_run_ids_are_checked_before_they_become_paths(repo):
    assert repo.run_dir("calc-01-a1") == repo.runs_dir / "calc-01-a1"
    for bad in ["../calc-01-a1", "calc-01", "calc-01-a0", "Calc-01-a1", "calc/01-a1"]:
        with pytest.raises(ValueError, match="not a run id"):
            repo.run_dir(bad)


def test_is_run_dir_needs_the_matching_marker(repo):
    good = make_run_dir(repo, "calc-01-a1", "calc-01-a1\n")
    assert repo.is_run_dir(good, "calc-01-a1")
    assert not repo.is_run_dir(good, "calc-01-a2")
    assert not repo.is_run_dir(make_run_dir(repo, "calc-02-a1", None), "calc-02-a1")
    assert not repo.is_run_dir(make_run_dir(repo, "calc-03-a1", "calc-01-a1\n"), "calc-03-a1")


def test_is_run_dir_refuses_paths_outside_the_runs_dir(repo, tmp_path):
    outside = tmp_path / "elsewhere" / "calc-01-a1"
    outside.mkdir(parents=True)
    paths.write_marker(outside, "calc-01-a1")
    assert not repo.is_run_dir(outside, "calc-01-a1")

    repo.runs_dir.mkdir(parents=True)
    link = repo.runs_dir / "calc-01-a1"
    link.symlink_to(outside)
    assert not repo.is_run_dir(link, "calc-01-a1")


def test_is_run_dir_refuses_a_linked_marker(repo, tmp_path):
    run_dir = make_run_dir(repo, "calc-01-a1", None)
    real_marker = tmp_path / "marker"
    real_marker.write_text("calc-01-a1\n")
    (run_dir / paths.MARKER).symlink_to(real_marker)
    assert not repo.is_run_dir(run_dir, "calc-01-a1")
