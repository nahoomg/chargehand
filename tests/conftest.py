"""Fixtures shared by every test."""

import pytest
from support import snapshot

# The toy repo's own tests belong to the toy repo, not to this suite.
collect_ignore_glob = ["fixtures/*"]

# Variables that point git at another repository or inject config (`git rev-parse
# --local-env-vars`). A test must not inherit them from the shell that runs pytest.
GIT_LOCAL_VARS = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CONFIG",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_REPLACE_REF_BASE",
    "GIT_PREFIX",
    "GIT_SHALLOW_FILE",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path_factory, monkeypatch):
    """Give every test its own state root, home directory and git global config (SPEC §9.1).

    No test then writes to the real state root or `~/.gemini`, or reads the developer's
    git config. The global config holds a commit identity, so test repos can commit.
    """
    base = tmp_path_factory.mktemp("env")
    home = base / "home"
    home.mkdir()
    gitconfig = base / "gitconfig"
    gitconfig.write_text("[user]\n\tname = Test User\n\temail = test@example.com\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(base / "state"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in GIT_LOCAL_VARS:
        monkeypatch.delenv(name, raising=False)
    return base


@pytest.fixture
def checkout_snapshot():
    """Snapshot a checkout's AC2.3 invariants; each must hold again when the test ends.

    `take(repo)` returns the snapshot, so a test can also compare it at any point.
    """
    taken = []

    def take(repo):
        before = snapshot(repo)
        taken.append((repo, before))
        return before

    yield take
    for repo, before in taken:
        assert snapshot(repo) == before, f"the checkout at {repo} changed"
