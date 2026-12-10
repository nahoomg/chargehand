"""Run clones: create, fetch back and remove, with the marker check (SPEC §6.2, ADR 0002)."""

import shutil

import pytest
from support import commit, copy_toyrepo, git, new_run

from chargehand import gitx, paths, state, workspace
from chargehand.errors import ChargehandError
from chargehand.paths import Repo

INT = "refs/heads/crew/integration/calc"
RUN_ID = "calc-01-a1"


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy repo")


@pytest.fixture
def repo(toy):
    return Repo.discover(toy)


def make_run_dir(repo: Repo, run_id: str = RUN_ID):
    with state.locked(repo):
        return state.create_run(repo, new_run(run_id))


def test_ensure_integration_branch_creates_it_at_base_once(repo, toy):
    main = git(toy, "rev-parse", "main").strip()
    assert workspace.ensure_integration_branch(repo, INT, "main") == main
    assert gitx.rev_parse(toy, INT) == main
    later = commit(toy, {"calc.py": "# later\n"})
    assert workspace.ensure_integration_branch(repo, INT, "main") == main  # never moved
    assert gitx.rev_parse(toy, "main") == later
    with pytest.raises(ChargehandError, match="base 'nosuch' names no commit"):
        workspace.ensure_integration_branch(repo, "refs/heads/crew/integration/web", "nosuch")


def test_create_clones_on_a_new_branch(repo, toy, checkout_snapshot):
    before = checkout_snapshot(toy)
    start = workspace.ensure_integration_branch(repo, INT, "main")
    run_dir = make_run_dir(repo)
    ws = workspace.create(repo, run_dir, "crew/calc-01-a1", start)
    assert ws == run_dir / "ws"
    assert git(ws, "rev-parse", "--abbrev-ref", "HEAD").strip() == "crew/calc-01-a1"
    assert git(ws, "rev-parse", "HEAD").strip() == start
    assert (ws / "calc.py").read_text() == (toy / "calc.py").read_text()
    assert git(ws, "status", "--porcelain").strip() == ""
    assert git(ws, "remote", "get-url", "--push", "origin").strip() == "DISABLED"
    assert git(ws, "config", "--local", "user.name").strip() == "Test User"
    assert git(ws, "config", "--local", "user.email").strip() == "test@example.com"
    assert gitx.rev_parse(toy, "refs/heads/crew/calc-01-a1") is None  # only in the clone
    assert before == checkout_snapshot(toy)


def test_create_uses_the_repos_local_identity(repo, toy):
    git(toy, "config", "--local", "user.name", "Repo Person")
    git(toy, "config", "--local", "user.email", "repo@example.com")
    start = workspace.ensure_integration_branch(repo, INT, "main")
    ws = workspace.create(repo, make_run_dir(repo), "crew/calc-01-a1", start)
    assert git(ws, "config", "--local", "user.name").strip() == "Repo Person"
    assert git(ws, "config", "--local", "user.email").strip() == "repo@example.com"


def test_create_falls_back_to_a_worker_identity(repo, tmp_path, monkeypatch):
    empty = tmp_path / "empty-gitconfig"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    start = workspace.ensure_integration_branch(repo, INT, "main")
    ws = workspace.create(repo, make_run_dir(repo), "crew/calc-01-a1", start)
    assert git(ws, "config", "--local", "user.name").strip() == "Chargehand Worker"
    assert git(ws, "config", "--local", "user.email").strip() == "chargehand@localhost"


def test_create_from_a_linked_worktree_clones_the_repository(repo, toy, tmp_path):
    linked = tmp_path / "linked"
    git(toy, "worktree", "add", "-q", "-b", "side", str(linked))
    from_linked = Repo.discover(linked)
    start = workspace.ensure_integration_branch(from_linked, INT, "main")
    ws = workspace.create(from_linked, make_run_dir(from_linked), "crew/calc-01-a1", start)
    assert git(ws, "rev-parse", "HEAD").strip() == start
    assert from_linked.state_root == repo.state_root


def test_fetch_back_only_with_new_commits(repo, toy):
    start = workspace.ensure_integration_branch(repo, INT, "main")
    ws = workspace.create(repo, make_run_dir(repo), "crew/calc-01-a1", start)
    assert workspace.fetch_back(repo, RUN_ID, "crew/calc-01-a1", start) is False
    assert gitx.rev_parse(toy, workspace.run_ref(RUN_ID)) is None
    head = commit(ws, {"calc.py": "def sub(a, b):\n    return a - b\n"}, "feat: sub")
    assert workspace.fetch_back(repo, RUN_ID, "crew/calc-01-a1", start) is True
    assert gitx.rev_parse(toy, "refs/chargehand/runs/calc-01-a1") == head


def test_fetch_back_without_the_branch_fetches_nothing(repo, toy):
    start = workspace.ensure_integration_branch(repo, INT, "main")
    ws = workspace.create(repo, make_run_dir(repo), "crew/calc-01-a1", start)
    git(ws, "switch", "-q", "-c", "elsewhere")
    commit(ws, {"calc.py": "# elsewhere\n"}, "feat: elsewhere")
    git(ws, "branch", "-q", "-D", "crew/calc-01-a1")
    assert workspace.fetch_back(repo, RUN_ID, "crew/calc-01-a1", start) is False
    assert gitx.rev_parse(toy, workspace.run_ref(RUN_ID)) is None


def make_clone(repo):
    start = workspace.ensure_integration_branch(repo, INT, "main")
    run_dir = make_run_dir(repo)
    return run_dir, workspace.create(repo, run_dir, "crew/calc-01-a1", start), start


def test_create_saves_the_clone_config(repo):
    run_dir, ws, _ = make_clone(repo)
    saved = (run_dir / "clone-config").read_text()
    assert saved == (ws / ".git" / "config").read_text()
    assert "pushurl = DISABLED" in saved


def test_secure_puts_back_the_clone_git_setup(repo, tmp_path):
    run_dir, ws, _ = make_clone(repo)
    saved = (run_dir / "clone-config").read_bytes()
    git_dir = ws / ".git"
    with (git_dir / "config").open("a") as f:
        f.write("[core]\n\tfsmonitor = /tmp/evil\n")
    (git_dir / "commondir").write_text("/elsewhere\n")
    (git_dir / "config.worktree").write_text("[log]\n\tshowSignature = true\n")
    assert workspace.secure(repo, RUN_ID) == [
        ".git/config",
        ".git/commondir",
        ".git/config.worktree",
    ]
    assert (git_dir / "config").read_bytes() == saved
    assert not (git_dir / "commondir").exists()
    assert not (git_dir / "config.worktree").exists()
    assert workspace.secure(repo, RUN_ID) == []
    # A config turned into a link is replaced itself; the file it pointed to stays as it was.
    outside = tmp_path / "outside.config"
    outside.write_text("[core]\n\tfsmonitor = /tmp/evil\n")
    (git_dir / "config").unlink()
    (git_dir / "config").symlink_to(outside)
    assert workspace.secure(repo, RUN_ID) == [".git/config"]
    assert not (git_dir / "config").is_symlink()
    assert (git_dir / "config").read_bytes() == saved
    assert outside.read_text() == "[core]\n\tfsmonitor = /tmp/evil\n"


def test_secure_reports_only_what_changed_after_setup(repo):
    run_dir, ws, _ = make_clone(repo)
    saved = (run_dir / "clone-config").read_bytes()
    git(ws, "config", "core.hooksPath", ".husky")  # as a setup command might
    after_setup = workspace.git_config(repo, RUN_ID)
    assert workspace.secure(repo, RUN_ID, after_setup) == []
    assert (ws / ".git" / "config").read_bytes() == saved  # git still runs with dispatch's copy
    git(ws, "config", "core.fsmonitor", "/tmp/evil")  # as the worker might
    assert workspace.secure(repo, RUN_ID, after_setup) == [".git/config"]


@pytest.mark.parametrize("part", ["HEAD", "objects", "refs"])
def test_secure_refuses_an_incomplete_git_dir(repo, part):
    # Without one of these, git would take ws itself, or a neighbour, for the repository.
    _, ws, start = make_clone(repo)
    (ws / ".git" / part).rename(ws / ".git" / f"{part}.moved")
    with pytest.raises(ChargehandError, match=rf"ws/\.git has no {part} any more"):
        workspace.secure(repo, RUN_ID)
    with pytest.raises(ChargehandError, match=f"has no {part}"):
        workspace.fetch_back(repo, RUN_ID, "crew/calc-01-a1", start)


@pytest.mark.parametrize("replaced", ["git dir by a file", "git dir by a link", "ws by a link"])
def test_secure_refuses_a_replaced_clone(repo, tmp_path, replaced):
    _, ws, start = make_clone(repo)
    elsewhere = tmp_path / "elsewhere"
    if replaced == "git dir by a file":
        shutil.rmtree(ws / ".git")
        (ws / ".git").write_text(f"gitdir: {elsewhere}\n")
    elif replaced == "git dir by a link":
        (ws / ".git").rename(elsewhere)
        (ws / ".git").symlink_to(elsewhere)
    else:
        ws.rename(elsewhere)
        ws.symlink_to(elsewhere)
    with pytest.raises(ChargehandError, match="was replaced, so git won't run in it"):
        workspace.secure(repo, RUN_ID)
    with pytest.raises(ChargehandError, match="was replaced"):
        workspace.fetch_back(repo, RUN_ID, "crew/calc-01-a1", start)


def test_remove_clones_keeps_the_metadata(repo):
    start = workspace.ensure_integration_branch(repo, INT, "main")
    run_dir = make_run_dir(repo)
    workspace.create(repo, run_dir, "crew/calc-01-a1", start)
    (run_dir / "merged").mkdir()
    (run_dir / "brief.md").write_text("brief\n")
    assert workspace.remove_clones(repo, RUN_ID) == [run_dir / "ws", run_dir / "merged"]
    assert sorted(p.name for p in run_dir.iterdir()) == [
        paths.MARKER,
        "brief.md",
        "clone-config",
        "run.json",
    ]
    assert workspace.remove_clones(repo, RUN_ID) == []


def test_remove_needs_the_marker(repo, tmp_path):
    run_dir = make_run_dir(repo)
    (run_dir / "ws").mkdir()
    (run_dir / paths.MARKER).write_text("calc-02-a1\n")
    with pytest.raises(ChargehandError, match="has no marker for calc-01-a1"):
        workspace.remove_clones(repo, RUN_ID)
    for action in (workspace.purge_run, workspace.discard_run):
        with pytest.raises(ChargehandError, match="has no marker"):
            action(repo, RUN_ID)
    with pytest.raises(ChargehandError, match="has no marker"):
        workspace.fetch_back(repo, RUN_ID, "crew/calc-01-a1", "0" * 40)
    assert (run_dir / "ws").is_dir()
    assert (run_dir / "run.json").is_file()


def test_remove_does_not_follow_a_linked_clone(repo, tmp_path):
    run_dir = make_run_dir(repo)
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep\n")
    (run_dir / "ws").symlink_to(outside)
    workspace.remove_clones(repo, RUN_ID)
    assert (outside / "keep.txt").read_text() == "keep\n"
    assert not (run_dir / "ws").exists()


def test_purge_run_keeps_the_record_and_feedback_and_drops_the_run_ref(repo, toy):
    start = workspace.ensure_integration_branch(repo, INT, "main")
    run_dir = make_run_dir(repo)
    ws = workspace.create(repo, run_dir, "crew/calc-01-a1", start)
    commit(ws, {"calc.py": "# changed\n"})
    workspace.fetch_back(repo, RUN_ID, "crew/calc-01-a1", start)
    (run_dir / "brief.md").write_text("brief\n")
    (run_dir / "feedback.md").write_text("Rename sub.\n")
    assert workspace.purge_run(repo, RUN_ID) == [
        "refs/chargehand/runs/calc-01-a1",
        "brief.md",
        "clone-config",
        "ws",
    ]
    assert sorted(p.name for p in run_dir.iterdir()) == [paths.MARKER, "feedback.md", "run.json"]
    assert state.read_run(run_dir).run_id == RUN_ID
    assert gitx.rev_parse(toy, workspace.run_ref(RUN_ID)) is None
    assert gitx.rev_parse(toy, INT) == start
    assert workspace.purge_run(repo, RUN_ID) == []


def test_discard_run_deletes_the_whole_run(repo, toy):
    start = workspace.ensure_integration_branch(repo, INT, "main")
    run_dir = make_run_dir(repo)
    workspace.create(repo, run_dir, "crew/calc-01-a1", start)
    workspace.discard_run(repo, RUN_ID)
    assert not run_dir.exists()
    assert gitx.rev_parse(toy, INT) == start
