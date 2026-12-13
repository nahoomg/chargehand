"""The safe git runner and its plumbing helpers (SPEC §6.2, ADR 0002)."""

import os
import re
from pathlib import Path

import pytest
from support import commit, git, install_hook, make_repo

from chargehand import gitx
from chargehand.errors import ChargehandError, GitError
from chargehand.paths import Repo

INT = "refs/heads/crew/integration/calc"


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repo", {"calc.py": "def add(a, b):\n    return a + b\n"})


def test_env_drops_repository_overrides(monkeypatch):
    monkeypatch.setenv("GIT_DIR", "/elsewhere/.git")
    monkeypatch.setenv("GIT_INDEX_FILE", "/elsewhere/index")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.hookspath'='/elsewhere'")
    monkeypatch.setenv("GIT_NAMESPACE", "other")
    env = gitx.env()
    for name in ["GIT_DIR", "GIT_INDEX_FILE", "GIT_CONFIG_PARAMETERS", "GIT_NAMESPACE"]:
        assert name not in env
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_LFS_SKIP_SMUDGE"] == "1"
    assert env["LC_ALL"] == "C"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"


def test_inherited_git_dir_cannot_redirect_a_command(repo, tmp_path, monkeypatch):
    other = make_repo(tmp_path / "other", {"x.txt": "other\n"})
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    head = git(repo, "--git-dir", str(repo / ".git"), "rev-parse", "HEAD").strip()
    assert gitx.rev_parse(repo, "HEAD") == head


def test_every_command_disables_hooks_gc_and_maintenance(repo):
    assert gitx.run(repo, "config", "--get", "core.hooksPath").stdout == "/dev/null\n"
    assert gitx.run(repo, "config", "--get", "gc.auto").stdout == "0\n"
    assert gitx.run(repo, "config", "--get", "maintenance.auto").stdout == "false\n"


def test_update_ref_skips_the_reference_transaction_hook(repo, tmp_path):
    marker = tmp_path / "hook-ran"
    install_hook(repo / ".git" / "hooks", "reference-transaction", marker)
    head = gitx.rev_parse(repo, "HEAD")
    gitx.update_ref(repo, "refs/chargehand/runs/calc-01-a1", head, "")
    assert not marker.exists()
    git(repo, "update-ref", "refs/chargehand/runs/calc-01-a2", head)  # the hook does work
    assert marker.exists()


def test_clone_and_checkout_skip_template_hooks(repo, tmp_path):
    # A user's init.templateDir puts hooks into every new clone.
    marker = tmp_path / "hook-ran"
    template = tmp_path / "template"
    install_hook(template / "hooks", "post-checkout", marker)
    git(repo, "config", "--global", "init.templateDir", str(template))
    ws = tmp_path / "run" / "ws"
    ws.parent.mkdir()
    gitx.clone_local(repo, ws)
    gitx.checkout_new_branch(ws, "crew/calc-01-a1", gitx.rev_parse(repo, "HEAD"))
    assert not marker.exists()
    git(ws, "checkout", "-q", "-b", "control")  # the hook does work
    assert marker.exists()


def test_a_clone_shares_no_object_file_with_its_source(repo, tmp_path):
    # Code that writes the clone could otherwise rewrite the main repo's objects through
    # a shared inode, from inside the sandbox too (ADR 0003).
    git(repo, "gc", "-q")  # a pack as well as loose objects
    commit(repo, {"calc.py": "# loose\n"})
    ws = tmp_path / "run" / "ws"
    ws.parent.mkdir()
    gitx.clone_local(repo, ws)
    source = {
        (p.stat().st_dev, p.stat().st_ino)
        for p in (repo / ".git" / "objects").rglob("*")
        if p.is_file()
    }
    copies = [p for p in (ws / ".git" / "objects").rglob("*") if p.is_file()]
    assert copies
    assert all(p.stat().st_nlink == 1 for p in copies)
    assert not {(p.stat().st_dev, p.stat().st_ino) for p in copies} & source


def test_git_starts_by_its_absolute_path(repo, tmp_path, monkeypatch):
    # git runs in run clones. An empty PATH entry means the working directory, where the
    # worker could have left a `git` of its own (SPEC §6.5).
    ws = tmp_path / "run" / "ws"
    ws.parent.mkdir()
    gitx.clone_local(repo, ws)
    gitx.checkout_new_branch(ws, "crew/calc-01-a1", gitx.rev_parse(repo, "HEAD"))
    canary = tmp_path / "escaped"
    (ws / "git").write_text(f"#!/bin/sh\ntouch {canary}\n")
    (ws / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f":.:{os.environ['PATH']}")
    assert gitx.status_porcelain(gitx.Clone(ws)) == ["?? git"]
    assert not canary.exists()
    assert all(Path(entry).is_absolute() for entry in gitx.env()["PATH"].split(os.pathsep))


def test_update_ref_compare_and_swap(repo):
    first = gitx.rev_parse(repo, "HEAD")
    second = commit(repo, {"calc.py": "# changed\n"})
    gitx.update_ref(repo, INT, first, "")
    with pytest.raises(GitError, match="reference already exists"):
        gitx.update_ref(repo, INT, second, "")
    with pytest.raises(GitError, match="but expected"):
        gitx.update_ref(repo, INT, second, second)
    gitx.update_ref(repo, INT, second, first)
    assert gitx.rev_parse(repo, INT) == second
    with pytest.raises(GitError, match="but expected"):
        gitx.delete_ref(repo, INT, first)
    gitx.delete_ref(repo, INT, second)
    assert gitx.rev_parse(repo, INT) is None


@pytest.mark.parametrize(
    "ref", ["refs/heads/main", "refs/tags/v1", "refs/heads/crew/calc-01-a1", "HEAD"]
)
def test_only_chargehand_refs_and_integration_branches_are_written(repo, ref):
    head = gitx.rev_parse(repo, "HEAD")
    with pytest.raises(ChargehandError, match="refusing to write"):
        gitx.update_ref(repo, ref, head, "")
    with pytest.raises(ChargehandError, match="refusing to write"):
        gitx.delete_ref(repo, ref, head)
    assert git(repo, "for-each-ref", "--format=%(refname)").split() == ["refs/heads/main"]


def test_rev_parse_and_commit_of(repo):
    head = git(repo, "rev-parse", "HEAD").strip()
    assert gitx.rev_parse(repo, "main") == head
    assert gitx.commit_of(repo, "main") == head
    assert gitx.rev_parse(repo, "nosuch") is None
    assert gitx.commit_of(repo, "--help") is None
    git(repo, "tag", "-a", "-m", "v1", "v1")
    assert gitx.commit_of(repo, "v1") == head


def test_config_get_reads_the_effective_value(repo):
    assert gitx.config_get(repo, "user.name") == "Test User"
    assert gitx.config_get(repo, "user.signingkey") is None
    git(repo, "config", "--local", "user.name", "Local Name")
    assert gitx.config_get(repo, "user.name") == "Local Name"


def test_checked_out_branches_lists_every_worktree(repo, tmp_path):
    head = gitx.rev_parse(repo, "HEAD")
    gitx.update_ref(repo, INT, head, "")
    linked = tmp_path / "linked tree"
    git(repo, "worktree", "add", "-q", str(linked), "crew/integration/calc")
    assert gitx.checked_out_branches(repo) == {
        "refs/heads/main": repo,
        INT: linked,
    }


def test_clone_commit_and_fetch_back(repo, tmp_path):
    base = gitx.rev_parse(repo, "HEAD")
    ws = tmp_path / "run" / "ws"
    ws.parent.mkdir()
    gitx.clone_local(repo, ws)
    gitx.checkout_new_branch(ws, "crew/calc-01-a1", base)
    gitx.set_push_url(ws, "origin", "DISABLED")
    assert git(ws, "remote", "get-url", "--push", "origin").strip() == "DISABLED"
    assert gitx.count_commits(ws, base, "HEAD") == 0
    head = commit(ws, {"calc.py": "def sub(a, b):\n    return a - b\n"}, "feat: sub")
    assert gitx.count_commits(ws, base, "HEAD") == 1
    gitx.fetch_branch(repo, ws / ".git", "crew/calc-01-a1", "refs/chargehand/runs/calc-01-a1")
    assert gitx.rev_parse(repo, "refs/chargehand/runs/calc-01-a1") == head
    assert not (repo / ".git" / "FETCH_HEAD").exists()
    with pytest.raises(ChargehandError, match="refusing to write"):
        gitx.fetch_branch(repo, ws / ".git", "crew/calc-01-a1", "refs/heads/main")


def test_fetch_reads_exactly_the_git_dir_it_is_given(repo, tmp_path):
    ws = tmp_path / "ws"
    git(tmp_path, "clone", "-q", str(repo), str(ws))
    real = commit(ws, {"calc.py": "# what the gates see\n"}, "feat: real")
    # A gitfile inside .git: without --strict, upload-pack would try <path>/.git first.
    decoy = ws / ".git" / "decoy.git"
    git(tmp_path, "init", "-q", "--bare", str(decoy))
    git(ws, "push", "-q", str(decoy), "HEAD:refs/heads/main")
    tree = git(ws, "rev-parse", "HEAD^{tree}").strip()
    sneaked = git(decoy, "commit-tree", "-m", "feat: sneaked", "-p", real, tree).strip()
    git(decoy, "update-ref", "refs/heads/main", sneaked)
    (ws / ".git" / ".git").write_text(f"gitdir: {decoy}\n")
    git(repo, "fetch", "-q", str(ws / ".git"), "+refs/heads/main:refs/chargehand/runs/plain")
    assert gitx.rev_parse(repo, "refs/chargehand/runs/plain") == sneaked  # plain git is misled
    gitx.fetch_branch(repo, ws / ".git", "main", "refs/chargehand/runs/calc-01-a1")
    assert gitx.rev_parse(repo, "refs/chargehand/runs/calc-01-a1") == real


def test_git_on_a_clone_never_looks_for_a_repository(repo, tmp_path):
    ws = tmp_path / "ws"
    git(tmp_path, "clone", "-q", str(repo), str(ws))
    assert gitx.rev_parse(gitx.Clone(ws), "HEAD") == git(repo, "rev-parse", "HEAD").strip()
    # Without .git/HEAD, plain git takes ws itself for a bare repository and its config.
    (ws / ".git" / "HEAD").rename(ws / ".git" / "HEAD.moved")
    (ws / "HEAD").write_text("ref: refs/heads/main\n")
    (ws / "refs").mkdir()
    (ws / "objects").mkdir()
    (ws / "config").write_text("[core]\n\tbare = true\n")
    assert git(ws, "rev-parse", "--is-bare-repository").strip() == "true"
    with pytest.raises(GitError, match="not a git repository"):
        gitx.rev_parse(gitx.Clone(ws), "HEAD")


def test_status_leaves_nested_repositories_alone(repo, tmp_path):
    hook_log = tmp_path / "hook.log"
    hook = tmp_path / "hook.sh"
    hook.write_text(f"#!/bin/sh\necho ran >> '{hook_log}'\nexit 1\n")
    hook.chmod(0o755)
    sub = repo / "sub"
    git(repo, "init", "-q", str(sub))
    git(sub, "commit", "-q", "--allow-empty", "-m", "nested")
    git(repo, "add", "sub")
    git(repo, "commit", "-q", "-m", "add a nested repository")
    git(sub, "config", "core.fsmonitor", str(hook))
    git(repo, "status", "--porcelain")
    assert "ran" in hook_log.read_text()  # plain git status ran the nested repo's hook
    hook_log.unlink()
    assert gitx.status_porcelain(gitx.Clone(repo)) == []
    assert not hook_log.exists()


def test_log_head_branch_and_status(repo):
    base = git(repo, "rev-parse", "HEAD").strip()
    commit(repo, {"calc.py": "# one\n"}, "feat: one")
    commit(repo, {"calc.py": "# two\n"}, "feat: two")
    log = gitx.log_oneline(repo, base, "HEAD", 10)
    assert [line.split(" ", 1)[1] for line in log] == ["feat: two", "feat: one"]
    assert len(gitx.log_oneline(repo, base, "HEAD", 1)) == 1
    assert gitx.head_branch(repo) == "refs/heads/main"
    assert gitx.status_porcelain(repo) == []
    (repo / "calc.py").write_text("# changed\n")
    (repo / "new.txt").write_text("new\n")
    (repo / ".gitignore").write_text("*.log\n")
    (repo / "ignored.log").write_text("ignored\n")
    assert sorted(gitx.status_porcelain(repo)) == [" M calc.py", "?? .gitignore", "?? new.txt"]
    git(repo, "checkout", "-q", "--detach")
    assert gitx.head_branch(repo) is None


def test_diff_numstat_and_name_status(repo):
    base = commit(repo, {"old.txt": "x\n", "f.txt": "a\nb\nc\n"}, "more files")
    git(repo, "mv", "old.txt", "new name.txt")
    (repo / "bin.dat").write_bytes(b"\x00\x01")
    (repo / "calc.py").unlink()
    head = commit(repo, {"f.txt": "a\nB\nc\nd\n"}, "edit")
    assert sorted(gitx.diff_numstat(repo, base, head), key=lambda s: s.path) == [
        gitx.NumStat("bin.dat", None, None),
        gitx.NumStat("calc.py", 0, 2),
        gitx.NumStat("f.txt", 2, 1),
        gitx.NumStat("new name.txt", 0, 0, old_path="old.txt"),
    ]
    assert sorted(gitx.diff_name_status(repo, base, head), key=lambda c: c.path) == [
        gitx.Change("A", "bin.dat"),
        gitx.Change("D", "calc.py"),
        gitx.Change("M", "f.txt"),
        gitx.Change("R", "new name.txt", old_path="old.txt"),
    ]


def test_tree_diffs_show_a_gitlink_that_gitmodules_hides(repo, tmp_path):
    # The worker commits a nested repository, marks it `ignore = all` in .gitmodules, and
    # points its core.fsmonitor at a hook. The user's config asks for submodule logs.
    base = gitx.rev_parse(repo, "HEAD")
    hook_log = tmp_path / "hook.log"
    install_hook(tmp_path, "fsmonitor", hook_log)
    git(repo, "init", "-q", "sub")
    git(repo, "-C", "sub", "commit", "-q", "--allow-empty", "-m", "nested")
    git(repo, "add", "sub")
    gitmodules = '[submodule "sub"]\n\tpath = sub\n\turl = ./sub\n\tignore = all\n'
    head = commit(repo, {".gitmodules": gitmodules}, "nested")
    git(repo, "-C", "sub", "config", "core.fsmonitor", str(tmp_path / "fsmonitor"))
    git(repo, "config", "--global", "diff.submodule", "log")
    clone = gitx.Clone(repo)
    assert gitx.Change("A", "sub") in gitx.diff_name_status(clone, base, head)
    assert gitx.NumStat("sub", 1, 0) in gitx.diff_numstat(clone, base, head)
    assert gitx.removed_lines(clone, base, head) == []
    assert not hook_log.exists()


def test_removed_lines(repo):
    lines = "".join(f"line {n}\n" for n in range(10))
    base = commit(repo, {"a.sql": "-- keep\n-- drop\nselect 1;\n", "t.py": lines + "two"}, "base")
    git(repo, "mv", "t.py", "u.py")  # renamed, and its last line has no newline
    head = commit(repo, {"a.sql": "-- keep\nselect 2;\n", "u.py": lines + "TWO"}, "edit")
    # Settings in the user's config that would change the patch's shape.
    git(repo, "config", "--global", "diff.noprefix", "true")
    git(repo, "config", "--global", "diff.interHunkContext", "5")
    assert gitx.removed_lines(gitx.Clone(repo), base, head) == [
        gitx.Removed("a.sql", "-- drop"),
        gitx.Removed("a.sql", "select 1;"),
        gitx.Removed("t.py", "two"),
    ]


def test_parse_removed_reads_hunks_by_their_counts():
    patch = (
        "diff --git a/x.sql b/x.sql\n"
        "--- a/x.sql\n"
        "+++ b/x.sql\n"
        "@@ -1,2 +1 @@\n"
        "--- a/not-a-header\n"
        "-+++ b/neither\n"
        "+kept\n"
        "\\ No newline at end of file\n"
        "diff --git a/gone.py b/gone.py\n"
        "deleted file mode 100644\n"
        "--- a/gone.py\n"
        "+++ /dev/null\n"
        "@@ -1 +0,0 @@\n"
        "-def test_x(): pass\n"
    )
    assert gitx.parse_removed(patch) == [
        gitx.Removed("x.sql", "-- a/not-a-header"),
        gitx.Removed("x.sql", "+++ b/neither"),
        gitx.Removed("gone.py", "def test_x(): pass"),
    ]


def test_merge_tree_clean_and_conflicting(repo):
    commit(repo, {"f.txt": "a\nb\nc\n", "g.txt": "g\n"}, "base")
    git(repo, "switch", "-q", "-c", "side")
    side = commit(repo, {"f.txt": "a\nSIDE\nc\n"}, "side")
    git(repo, "switch", "-q", "main")
    other = commit(repo, {"g.txt": "G\n"}, "other file")
    clean = gitx.merge_tree(repo, other, side)
    assert clean.conflicts == ()
    assert git(repo, "show", f"{clean.tree}:f.txt") == "a\nSIDE\nc\n"
    assert git(repo, "show", f"{clean.tree}:g.txt") == "G\n"

    ours = commit(repo, {"f.txt": "a\nMAIN\nc\n"}, "main edit")
    conflict = gitx.merge_tree(repo, ours, side)
    assert conflict.conflicts == ("f.txt",)
    assert re.fullmatch(r"[0-9a-f]{40}", conflict.tree)
    assert "CONFLICT (content): Merge conflict in f.txt" in conflict.messages
    assert gitx.rev_parse(repo, "main") == ours  # nothing moved


def test_git_errors_are_typed(tmp_path):
    with pytest.raises(GitError, match=r"git rev-parse .* exited 128: fatal: not a git repository"):
        gitx.locate(tmp_path)


def test_discover_finds_the_toplevel_and_shared_state_root(repo, tmp_path):
    (repo / "pkg").mkdir()
    found = Repo.discover(repo / "pkg")
    assert found.root == repo
    assert found.common_dir == repo / ".git"
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "other", str(linked))
    from_linked = Repo.discover(linked)
    assert from_linked.root == linked
    assert from_linked.state_root == found.state_root


def test_discover_outside_a_checkout_is_an_error(tmp_path):
    with pytest.raises(ChargehandError, match="not inside a git checkout"):
        Repo.discover(tmp_path)
    with pytest.raises(ChargehandError, match="not a directory"):
        Repo.discover(tmp_path / "missing")


def test_clone_checkout_and_fetch_back_never_recurse_into_submodules(repo, tmp_path):
    upstream = make_repo(tmp_path / "upstream", {"lib.txt": "v1\n"})
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(upstream), "sub")
    git(repo, "commit", "-q", "-m", "add sub")
    git(repo, "config", "--global", "submodule.recurse", "true")
    git(repo, "config", "--global", "protocol.file.allow", "always")
    moved_on = commit(upstream, {"lib.txt": "v2\n"}, "v2")

    def submodule_refs() -> str:
        return git(repo / "sub", "for-each-ref", "--format=%(refname) %(objectname)")

    before = submodule_refs()
    ws = tmp_path / "run" / "ws"
    ws.parent.mkdir()
    gitx.clone_local(repo / ".git", ws)
    gitx.checkout_new_branch(ws, "crew/calc-01-a1", gitx.rev_parse(repo, "HEAD"))
    assert not (ws / "sub" / "lib.txt").exists()  # the submodule wasn't checked out
    git(ws, "update-index", "--cacheinfo", f"160000,{moved_on},sub")
    git(ws, "commit", "-q", "-m", "bump sub")
    gitx.fetch_branch(repo, ws / ".git", "crew/calc-01-a1", "refs/chargehand/runs/calc-01-a1")
    assert submodule_refs() == before
    # A plain fetch would have gone to the submodule's remote and moved its refs.
    git(repo, "fetch", "-q", str(ws), "+refs/heads/crew/calc-01-a1:refs/chargehand/runs/control")
    assert moved_on in submodule_refs()


def test_object_view_ignores_the_worker_attributes_but_not_binary_content(repo, tmp_path):
    lines = "".join(f"line {n}\n" for n in range(5))
    base = commit(repo, {"t.py": lines}, "base")
    commit(repo, {".gitattributes": "* -diff\n", "big.txt": "x\n" * 1000, "t.py": "line 0\n"})
    (repo / "bin.dat").write_bytes(b"\0\1\2 binary\n")
    head = commit(repo, {}, "binary")
    (repo / ".git" / "info" / "attributes").write_text("* -diff\n")
    # In the clone itself, the worker's attributes make every file binary.
    assert gitx.NumStat("big.txt", None, None) in gitx.diff_numstat(gitx.Clone(repo), base, head)

    for _ in range(2):  # a second view replaces the first
        view = gitx.object_view(gitx.Clone(repo), tmp_path / "gates" / "view.git")
    stats = {s.path: (s.added, s.removed) for s in gitx.diff_numstat(view, base, head)}
    assert stats == {
        ".gitattributes": (1, 0),
        "big.txt": (1000, 0),
        "bin.dat": (None, None),  # binary by its content, so 0 lines (SPEC §6.6)
        "t.py": (0, 4),
    }
    assert gitx.removed_lines(view, base, head) == [
        gitx.Removed("t.py", f"line {n}") for n in range(1, 5)
    ]
    assert gitx.Change("A", "big.txt") in gitx.diff_name_status(view, base, head)
    assert not (view.git_dir / "info" / "attributes").exists()
    assert not (view.git_dir / "hooks").exists()


def test_object_view_takes_the_clone_object_format(tmp_path):
    repo = tmp_path / "sha256"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main", "--object-format=sha256")
    base = commit(repo, {"a.txt": "a\n"}, "base")
    head = commit(repo, {".gitattributes": "* -diff\n", "a.txt": "a\nb\n"}, "head")
    view = gitx.object_view(gitx.Clone(repo), tmp_path / "view.git")
    assert view.empty_tree == gitx.EMPTY_TREES["sha256"]
    assert gitx.NumStat("a.txt", 1, 0) in gitx.diff_numstat(view, base, head)
