"""doctor: the setup checks of SPEC §4.1, through the CLI (AC8.4, AC7.3)."""

import json
import shutil

import pytest
from support import NO_BWRAP, bwrap_works, copy_toyrepo, fake_env, git, run_cli, set_config


def doctor(capsys, repo, *args):
    """`chargehand doctor` on `repo`. Returns the exit code, {check: (level, detail)} and the
    last line, which names the sandbox mode.
    """
    code, out, err = run_cli(capsys, "--repo", repo, "doctor", *args)
    assert err == ""
    *lines, last = out.splitlines()
    checks = {}
    for line in lines:
        level, rest = line.split(None, 1)
        name, _, detail = rest.partition(": ")
        checks[name] = (level, detail)
    return code, checks, last


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy")


def test_ac8_4_doctor(toy, capsys):
    code, checks, last = doctor(capsys, toy)
    assert code == 0  # warnings allowed
    assert last == "sandbox: scoped"  # the toy repo sets it (AC7.3: doctor shows the mode)
    assert checks["git"][0] == "ok"
    assert checks["python"][0] == "ok"
    assert checks["config"] == ("ok", "1 verify command")
    assert checks["agy"][0] == "ok"
    assert checks["agy"][1].startswith("agy 1.5.17 at ")
    assert checks["sandbox"][0] == "warn"
    assert "setup and verify commands run unsandboxed" in checks["sandbox"][1]
    # The toy repo makes gitleaks optional: never an error. A distribution build that
    # doesn't stamp its version, like Ubuntu's, is a warning too.
    assert checks["gitleaks"][0] in (("ok", "warn") if shutil.which("gitleaks") else ("warn",))
    assert checks["tickets"] == ("ok", "3 tickets in 1 feature")
    assert checks["integration"][0] == "ok"
    assert checks["tdd skill"][0] == "warn"
    # The same checks as JSON.
    code, out, _ = run_cli(capsys, "--repo", toy, "doctor", "--json")
    report = json.loads(out)
    assert (code, report["sandbox"], report["errors"]) == (0, "scoped", 0)
    assert [c["name"] for c in report["checks"]][:3] == ["git", "python", "config"]


def test_doctor_errors_exit_1(toy, capsys, tmp_path):
    # An agy older than the spike's 1.5.17.
    set_config(toy, worker={"binary": "sh -c 'echo 1.4.0' agy"})
    code, checks, _ = doctor(capsys, toy)
    assert code == 1
    assert checks["agy"] == ("error", "agy 1.4.0 is older than 1.5.17")
    # An integration branch checked out in a worktree.
    set_config(toy, worker={"binary": "agy-that-isnt-there"})
    git(toy, "branch", "crew/integration/calc")
    git(toy, "worktree", "add", "-q", str(tmp_path / "wt"), "crew/integration/calc")
    code, checks, _ = doctor(capsys, toy)
    assert code == 1
    assert checks["agy"] == (
        "error",
        "[worker] binary 'agy-that-isnt-there' isn't an executable on PATH",
    )
    assert checks["integration"][0] == "error"
    assert "crew/integration/calc in " in checks["integration"][1]
    # A config that doesn't parse stops the checks that need it.
    (toy / "chargehand.toml").write_text("[nope]\n")
    code, checks, last = doctor(capsys, toy)
    assert code == 1
    assert checks["config"][0] == "error"
    assert "unknown section [nope]" in checks["config"][1]
    assert last == "sandbox: none"


def test_doctor_live_prompt(toy, capsys):
    code, checks, _ = doctor(capsys, toy, "--live")
    assert code == 0
    assert checks["live"] == ("ok", "agy answered 'ok' in scoped mode (1234 tokens)")
    with fake_env("quota"):
        code, checks, _ = doctor(capsys, toy, "--live")
    assert code == 1
    assert checks["live"][0] == "error"
    assert checks["live"][1].startswith("quota: ")


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_doctor_chooses_bwrap_and_runs_the_live_prompt_in_it(toy, capsys):
    set_config(toy, sandbox={"mode": "auto"})
    code, checks, last = doctor(capsys, toy, "--live")
    assert code == 0
    assert last == "sandbox: bwrap"
    assert checks["sandbox"] == ("ok", "bwrap (bubblewrap's probe passed)")
    assert checks["landlock"][0] in ("ok", "warn")
    assert checks["live"] == ("ok", "agy answered 'ok' in bwrap mode (1234 tokens)")
