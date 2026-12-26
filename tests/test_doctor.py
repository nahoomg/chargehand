"""doctor: the setup checks of SPEC §4.1, through the CLI (AC8.4, AC7.3)."""

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from support import (
    NO_BWRAP,
    bwrap_works,
    commit,
    copy_toyrepo,
    fake_agent,
    fake_env,
    git,
    run_cli,
    set_config,
    wait_gone,
    write,
)

from chargehand import confine, sandbox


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


def test_ac8_4_doctor_looks_for_the_tdd_skill_where_workers_start(toy, capsys):
    # A worker gets a clone of its feature's integration branch, or of the base when there's
    # none, never the working tree. The vetkit trial (Phase 5) caught doctor reading only
    # the working tree, which was wrong both ways.
    skill = {".agents/skills/tdd/SKILL.md": "# TDD\n"}
    write(toy, skill)  # untracked
    _, checks, _ = doctor(capsys, toy)
    assert checks["tdd skill"] == (
        "warn",
        ".agents/skills/tdd/SKILL.md isn't on main, where workers start; workers get a "
        "clone, so the copy in the working tree doesn't reach them",
    )
    # Committed on main after calc's integration branch was made, and gone from the
    # checkout, which is on another branch.
    git(toy, "branch", "crew/integration/calc")
    commit(toy, skill, "add the tdd skill")
    git(toy, "switch", "-q", "-c", "elsewhere", "crew/integration/calc")
    assert not (toy / ".agents/skills/tdd/SKILL.md").exists()
    _, checks, _ = doctor(capsys, toy)
    assert checks["tdd skill"] == (
        "warn",
        ".agents/skills/tdd/SKILL.md isn't on crew/integration/calc, where workers start; "
        "the brief tells workers to follow it when it's there",
    )
    git(toy, "branch", "-D", "crew/integration/calc")
    _, checks, _ = doctor(capsys, toy)
    assert checks["tdd skill"] == ("ok", ".agents/skills/tdd/SKILL.md on main")
    git(toy, "branch", "crew/integration/calc", "main")
    _, checks, _ = doctor(capsys, toy)
    assert checks["tdd skill"] == (
        "ok",
        ".agents/skills/tdd/SKILL.md on main, crew/integration/calc",
    )
    # A base that names no commit leaves nowhere to look.
    set_config(toy, integration={"base": "nope"})
    _, checks, _ = doctor(capsys, toy)
    assert checks["tdd skill"] == ("warn", "[integration] base 'nope' names no commit")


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


def broken_bwrap(tmp_path, monkeypatch):
    """A bwrap first on PATH that can't make a sandbox."""
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "bwrap").write_text("#!/bin/sh\necho 'no user namespaces' >&2\nexit 1\n")
    (broken / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", f"{broken}{os.pathsep}{os.environ['PATH']}")


def test_doctor_errors_on_a_bwrap_whose_probe_fails(toy, capsys, tmp_path, monkeypatch):
    broken_bwrap(tmp_path, monkeypatch)
    set_config(toy, sandbox={"mode": "bwrap"})
    code, checks, last = doctor(capsys, toy)
    assert code == 1
    assert checks["sandbox"][0] == "error"
    assert 'mode = "bwrap", but its probe failed: `true` exited 1' in checks["sandbox"][1]
    assert last == "sandbox: none"


def test_doctor_on_required_gitleaks_and_empty_verify(toy, capsys, monkeypatch):
    real_which = shutil.which
    monkeypatch.setattr(
        shutil,
        "which",
        lambda name, *a, **k: None if name == "gitleaks" else real_which(name, *a, **k),
    )
    set_config(toy, gates={"gitleaks": "required"}, verify={"commands": []})
    code, checks, _ = doctor(capsys, toy)
    assert code == 1
    assert checks["gitleaks"] == ("error", 'not installed; [gates] gitleaks = "required"')
    assert checks["config"] == ("warn", "[verify] commands is empty, so the verify gate skips")


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
@pytest.mark.skipif(not shutil.which("xdg-dbus-proxy"), reason="needs xdg-dbus-proxy")
def test_doctor_names_what_bwrap_leaves_open(toy, capsys, monkeypatch, tmp_path):
    # No Landlock scopes, a session bus, and the default paths missing from the test home.
    monkeypatch.setattr(confine, "available", lambda: False)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={tmp_path}/no-bus")
    set_config(toy, sandbox={"mode": "auto"})
    code, checks, last = doctor(capsys, toy)
    assert (code, last) == (0, "sandbox: bwrap")
    assert checks["landlock"] == (
        "warn",
        "abstract unix sockets, such as the X server's, stay reachable from the sandbox: "
        "Landlock scopes need Linux 6.12 (ADR 0003)",
    )
    assert checks["sandbox paths"][0] == "warn"
    assert str(Path.home() / ".cargo" / "bin") in checks["sandbox paths"][1]
    assert checks["session bus"][0] == "ok"
    assert "only the Secret Service" in checks["session bus"][1]


def test_doctor_live_stops_on_sigterm_and_kills_agy(toy, tmp_path):
    # doctor --live runs agy from the CLI, in agy's own session. A stop signal must kill that
    # whole group, the hanging fake and its grandchild, not leave them behind.
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    env = {**os.environ, "FAKE_AGY_SCENARIO": "hang", "FAKE_AGY_LOG_DIR": str(log_dir)}
    argv = [sys.executable, "-m", "chargehand", "--repo", str(toy), "doctor", "--live"]
    running = subprocess.Popen(
        argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    deadline = time.monotonic() + 60
    while not any("grandchild" in p.read_text() for p in log_dir.glob("*.json")):
        assert running.poll() is None and time.monotonic() < deadline
        time.sleep(0.05)
    running.send_signal(signal.SIGTERM)
    _, err = running.communicate(timeout=60)
    assert running.returncode == 128 + signal.SIGTERM
    assert err == "chargehand: stopped by SIGTERM\n"
    (record,) = (json.loads(p.read_text()) for p in log_dir.glob("*.json"))
    assert wait_gone(record["pid"])
    assert wait_gone(record["grandchild"])


def test_doctor_stops_on_a_signal_during_the_probe(toy, tmp_path):
    # A signal noted while bubblewrap's probe runs, or between commands, still stops doctor:
    # the probe's command is killed, and nothing prints a report.
    started = tmp_path / "probe-started"
    slow = tmp_path / "slow"
    slow.mkdir()
    (slow / "bwrap").write_text(f"#!/bin/sh\ntouch {started}\nsleep 30\nexit 1\n")
    (slow / "bwrap").chmod(0o755)
    set_config(toy, sandbox={"mode": "auto"})
    env = {**os.environ, "PATH": f"{slow}{os.pathsep}{os.environ['PATH']}"}
    argv = [sys.executable, "-m", "chargehand", "--repo", str(toy), "doctor"]
    running = subprocess.Popen(
        argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    deadline = time.monotonic() + 60
    while not started.exists():
        assert running.poll() is None and time.monotonic() < deadline
        time.sleep(0.05)
    sent = time.monotonic()
    running.send_signal(signal.SIGTERM)
    out, err = running.communicate(timeout=60)
    assert running.returncode == 128 + signal.SIGTERM
    assert (out, err) == ("", "chargehand: stopped by SIGTERM\n")
    assert time.monotonic() - sent < 15  # stopped, not waited out


def agents(*kinds):
    """An [agents] table with the fake of each kind, each named after its kind."""
    return {kind: fake_agent(kind)[kind] for kind in kinds}


def test_ac8_4_doctor_checks_every_agent(toy, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")
    set_config(toy, agents=agents("codex", "claude", "command"))
    code, checks, _ = doctor(capsys, toy)
    assert checks["agy"][0] == "ok"
    assert checks["codex"][0] == "ok"
    assert checks["codex"][1].startswith("codex 0.80.0 at ")
    assert checks["claude"][1].startswith("claude 2.1.310 at ")
    assert checks["command"][1].startswith("command at ")
    # The toy repo is scoped, where a codex worker can't commit (AC10.6).
    assert code == 1
    assert checks["codex mode"] == (
        "error",
        "a codex agent can't commit in its own sandbox, so it needs bwrap mode",
    )
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    _, checks, _ = doctor(capsys, toy)
    assert checks["claude"] == (
        "error",
        "claude signs in with an API key, but ANTHROPIC_API_KEY isn't set",
    )


def test_ac8_4_doctor_live_prompts_each_agent(toy, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")
    set_config(toy, agents=agents("claude", "command"))
    code, checks, _ = doctor(capsys, toy, "--live")
    assert code == 0
    assert checks["live"] == ("ok", "agy answered 'ok' in scoped mode (1234 tokens)")
    assert checks["live claude"] == ("ok", "claude answered in scoped mode (1234 tokens)")
    assert checks["live command"] == ("ok", "command answered in scoped mode (0 tokens)")
    with fake_env("quota"):
        code, checks, _ = doctor(capsys, toy, "--live")
    assert code == 1
    assert checks["live claude"][1].startswith("quota: API Error: Request rejected (429)")


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac8_4_doctor_live_runs_codex_and_gemini_in_bwrap(toy, capsys):
    set_config(toy, sandbox={"mode": "auto"}, agents=agents("codex", "gemini"))
    code, checks, last = doctor(capsys, toy, "--live")
    assert (code, last) == (0, "sandbox: bwrap")
    assert checks["live codex"] == ("ok", "codex answered in bwrap mode (1234 tokens)")
    assert checks["live gemini"] == ("ok", "gemini answered in bwrap mode (1234 tokens)")


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac8_4_doctor_live_moves_aside_config_its_prompt_left(toy, capsys):
    # The live prompt runs in a worker's sandbox, so what it leaves where codex on the host
    # would load it is moved aside, as a worker's is (SPEC §6.5).
    codex_dir = Path.home() / ".codex"
    codex_dir.mkdir()
    set_config(toy, sandbox={"mode": "auto"}, agents=agents("codex"))
    with fake_env("plant"):
        code, checks, _ = doctor(capsys, toy, "--live")
    assert code == 1
    aside = [codex_dir / f"{name}.chargehand-doctor" for name in ("config.toml", "AGENTS.md")]
    assert sorted(codex_dir.iterdir()) == sorted(aside)
    assert checks["live codex"] == (
        "error",
        "the worker created config its CLI would load: moved aside to "
        + ", ".join(str(path) for path in aside),
    )


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac8_4_doctor_live_waits_for_no_run_of_its_agent(toy, capsys):
    # A run's worker can write where the live prompt's can: its check and the prompt's
    # would each see what the other left.
    codex_dir = Path.home() / ".codex"
    codex_dir.mkdir()
    set_config(toy, sandbox={"mode": "auto"}, agents=agents("codex"))
    held = sandbox.lock({codex_dir: fcntl.LOCK_EX})  # as such a run's supervisor holds it
    assert held is not None
    try:
        code, checks, _ = doctor(capsys, toy, "--live")
    finally:
        sandbox.unlock(held)
    assert code == 0  # it isn't the setup's fault
    assert checks["live codex"] == (
        "warn",
        "not run: another run's worker can write where this one's would; "
        "run doctor --live again once it has ended",
    )
    assert list(codex_dir.iterdir()) == []  # the prompt never ran


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac8_4_doctor_suggests_the_keyring_when_sign_in_fails(toy, capsys):
    set_config(toy, sandbox={"mode": "auto"}, agents=agents("codex"))
    with fake_env("auth"):
        code, checks, _ = doctor(capsys, toy, "--live")
    assert code == 1
    level, detail = checks["live codex"]
    assert (level, detail.split(";")[0]) == (
        "error",
        "auth: Error: 401 Unauthorized: not logged in, run codex login",
    )
    assert "set keyring = true in [agents.codex]" in detail


def test_ac8_4_doctor_tells_a_command_agent_where_to_answer(toy, capsys, tmp_path):
    set_config(toy, agents=agents("command"))
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    with fake_env("ok", log_dir=log_dir):
        _, checks, _ = doctor(capsys, toy, "--live")
    assert checks["live command"] == ("ok", "command answered in scoped mode (0 tokens)")
    records = [json.loads(path.read_text()) for path in log_dir.glob("*.json")]
    (record,) = [r for r in records if r["kind"] == "command"]
    assert record["brief"].endswith('out/result.json as the JSON object {"answer": "ok"}')
