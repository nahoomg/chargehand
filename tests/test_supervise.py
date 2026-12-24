"""The supervisor: detached runs, the worker's environment, the watchdog, fetch back,
lost supervisors and the commits gate (SPEC §6.3, AC2.4, AC3.1 to AC3.7).
"""

import contextlib
import fcntl
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import fake_agy
import pytest
from support import (
    FAKE_AGY,
    NO_BWRAP,
    WAIT,
    bwrap_works,
    commit,
    copy_toyrepo,
    fake_agent,
    git,
    new_run,
    run_cli,
    set_config,
    start_run,
    wait_for,
    wait_gone,
)

from chargehand import adapter, gates, gitx, proc, runs, sandbox, state, supervise
from chargehand.errors import ChargehandError
from chargehand.paths import Repo


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy repo")


@pytest.fixture
def log_dir(tmp_path):
    """Where the fake writes its record (SPEC §9.2)."""
    path = tmp_path / "fake log"
    path.mkdir()
    return path


def fake_record(log_dir, *keys, timeout=30.0):
    """The fake's record, once it has written one that holds `keys`."""
    deadline = time.monotonic() + timeout
    while True:
        for path in log_dir.glob("*.json"):
            with contextlib.suppress(ValueError):  # half written
                record = json.loads(path.read_text())
                if all(key in record for key in keys):
                    return record
        assert time.monotonic() < deadline, f"no fake record with {keys} in {log_dir}"
        time.sleep(0.02)


def run_dir(toy, run_id):
    return Repo.discover(toy).run_dir(run_id)


def test_ac2_4_supervisor_detaches(toy):
    env = {**os.environ, "FAKE_AGY_SCENARIO": "slow", "FAKE_AGY_SECONDS": "5"}
    started = time.monotonic()
    dispatch = subprocess.Popen(
        [sys.executable, "-m", "chargehand", "--repo", str(toy), "dispatch", "calc/01"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out, err = dispatch.communicate(timeout=60)
    # communicate waits for the pipes to close. A supervisor holding them, or a dispatch
    # waiting for it, would take as long as the 5-second worker.
    assert time.monotonic() - started < 5
    assert (dispatch.returncode, out, err) == (0, "calc-01-a1\n", "")
    run = state.read_run(run_dir(toy, "calc-01-a1"))
    supervisor = proc.info(run.supervisor_pid)
    assert supervisor is not None and supervisor.state != "Z"
    assert supervisor.sid == run.supervisor_pid != os.getsid(0)  # a session of its own
    assert supervisor.ppid != dispatch.pid  # it outlived the CLI process that started it
    assert proc.command_line(run.supervisor_pid)[-4:] == [
        "_supervise",
        "calc-01-a1",
        "--repo",
        str(toy),
    ]
    assert wait_for(toy, "calc-01-a1", "review").gates == "pass"


SECRETS = (
    "SSH_AUTH_SOCK",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "ANTHROPIC_API_KEY",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
)


def test_ac3_1_worker_env_and_cwd(toy, log_dir, capsys, monkeypatch):
    for name in SECRETS:
        monkeypatch.setenv(name, "secret")
    monkeypatch.setenv("LANG", "C.UTF-8")
    for name in ("LC_ALL", "CARGO_HOME", "RUSTUP_HOME", "UV_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)
    run_id = start_run(capsys, toy, "calc/01", log_dir=log_dir)
    wait_for(toy, run_id, "review")
    record = fake_record(log_dir)
    assert record["cwd"] == str(run_dir(toy, run_id) / "ws")
    env = record["env"]
    assert set(env) == {
        "HOME",
        "USER",
        "LOGNAME",
        "TERM",
        "NO_COLOR",
        "GIT_TERMINAL_PROMPT",
        "CHARGEHAND_RUN_ID",
        "AGY_CLI_DISABLE_AUTO_UPDATE",
        "PATH",
        "LANG",
        "FAKE_AGY_SCENARIO",
        "FAKE_AGY_LOG_DIR",
    }
    assert {name: env[name] for name in ("HOME", "TERM", "NO_COLOR", "GIT_TERMINAL_PROMPT")} == {
        "HOME": os.environ["HOME"],
        "TERM": "dumb",
        "NO_COLOR": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    assert (env["CHARGEHAND_RUN_ID"], env["AGY_CLI_DISABLE_AUTO_UPDATE"]) == (run_id, "true")
    assert env["USER"] == env["LOGNAME"] != ""
    assert (env["PATH"], env["LANG"]) == (os.environ["PATH"], "C.UTF-8")
    assert record["argv"][1:3] == ["-p", (run_dir(toy, run_id) / "brief.md").read_text()]


def test_ac3_2_events_and_result_captured(toy, capsys):
    run_id = start_run(capsys, toy, "calc/01", scenario="softdeny")
    run = wait_for(toy, run_id, "failed")
    assert (run.reason, run.detail) == (
        "permission_denied",
        "soft-denied: run_command requires approval",
    )
    events = [json.loads(line) for line in (run_dir(toy, run_id) / "events.ndjson").open()]
    assert [event["event"] for event in events] == ["init", "step_update", "step_update", "result"]
    result = json.loads((run_dir(toy, run_id) / "result.json").read_text())
    assert result == events[-1]["result"]
    assert (run_dir(toy, run_id) / "stderr.log").read_text() == (
        "soft-denied: run_command requires approval\n"
    )
    assert run.usage == fake_agy.USAGE
    assert run.worker_summary == "Did calc/01 (softdeny)"


def test_ac3_2_the_json_envelope_is_the_result(toy, capsys):
    set_config(toy, worker={"extra_args": ["--output-format", "json"]})
    run_id = start_run(capsys, toy, "calc/01")
    wait_for(toy, run_id, "review")
    (line,) = (run_dir(toy, run_id) / "events.ndjson").read_text().splitlines()
    assert json.loads((run_dir(toy, run_id) / "result.json").read_text()) == json.loads(line)


def test_ac3_3_stall_kills_whole_group(toy, log_dir, capsys):
    set_config(toy, worker={"stall_timeout": "1s"})
    started = time.monotonic()
    run_id = start_run(capsys, toy, "calc/01", scenario="hang", log_dir=log_dir)
    run = wait_for(toy, run_id, "failed")
    assert time.monotonic() - started < 15
    assert (run.reason, run.detail) == ("stall", "no output for 1s")
    record = fake_record(log_dir, "grandchild")
    assert run.worker_pgid == record["pgid"] == record["pid"]
    assert wait_gone(record["pid"])
    assert wait_gone(record["grandchild"])  # the fake's `sleep 300`, in the same group
    assert proc.group_members(run.worker_pgid) == []
    feedback = (run_dir(toy, run_id) / "feedback.md").read_text()
    assert feedback == f"Attempt {run_id} ended `stall`: no output for 1s\n"


def test_ac3_3_hard_timeout(toy, log_dir, capsys):
    set_config(toy, worker={"hard_timeout": "2s"})
    run_id = start_run(capsys, toy, "calc/01", scenario="slow", seconds=60, log_dir=log_dir)
    run = wait_for(toy, run_id, "failed", timeout=20)
    assert (run.reason, run.detail) == ("timeout", "still running after 2s")
    assert wait_gone(fake_record(log_dir)["pid"])
    assert proc.group_members(run.worker_pgid) == []


def test_ac3_3_sigkill_after_5_seconds(toy, capsys):
    # A worker that ignores SIGTERM; its children inherit that, as ignored signals do.
    script = "trap '' TERM; echo started; while :; do sleep 1; done"
    set_config(
        toy,
        worker={"binary": shlex.join(["sh", "-c", script, "worker"]), "stall_timeout": "1s"},
    )
    assert proc.KILL_GRACE == 5.0  # what the supervisor uses
    started = time.monotonic()
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "failed")
    elapsed = time.monotonic() - started
    assert (run.reason, run.detail) == ("stall", "no output for 1s")
    assert 1 + proc.KILL_GRACE <= elapsed < 1 + proc.KILL_GRACE + 6
    assert proc.group_members(run.worker_pgid) == []
    log = (run_dir(toy, run_id) / "supervisor.log").read_text()
    assert "worker exited -9, stopped for stall" in log


@pytest.mark.parametrize(
    ("scenario", "ends", "fetched"),
    [("ok", "review", True), ("bad_result", "failed", True), ("no_commit", "failed", False)],
)
def test_ac3_5_branch_fetched_back(toy, capsys, checkout_snapshot, scenario, ends, fetched):
    checkout_snapshot(toy)
    run_id = start_run(capsys, toy, "calc/01", scenario=scenario)
    run = wait_for(toy, run_id, ends)
    ref = gitx.rev_parse(toy, run.run_ref)
    if fetched:
        ws = run_dir(toy, run_id) / "ws"
        assert ref == git(ws, "rev-parse", f"refs/heads/{run.branch}").strip() != run.base_sha
        assert git(toy, "log", "-1", "--format=%B", ref).endswith(f"Chargehand-Run: {run_id}\n\n")
    else:
        assert ref is None


def wait_for_worker(toy, run_id):
    return wait_for(toy, run_id, "running", worker_pgid=...)


@pytest.mark.parametrize("command", ["status", "wait", "dispatch"])
def test_ac3_7_supervisor_lost(toy, log_dir, capsys, command):
    run_id = start_run(capsys, toy, "calc/01", scenario="hang", log_dir=log_dir)
    run = wait_for_worker(toy, run_id)
    record = fake_record(log_dir, "grandchild")
    os.kill(run.supervisor_pid, signal.SIGKILL)
    assert wait_gone(run.supervisor_pid)
    args = {"status": ["status"], "wait": ["wait"], "dispatch": ["dispatch", "calc/01"]}
    code, out, err = run_cli(capsys, "--repo", toy, *args[command])
    assert code == 0, err
    assert err.startswith(
        f"chargehand: warning: {run_id}: supervisor {run.supervisor_pid} is gone; "
        "marked it failed (supervisor_lost)\n"
    )
    lost = state.read_run(run_dir(toy, run_id))
    assert (lost.state, lost.reason) == ("failed", "supervisor_lost")
    # The worker's group went too, the hanging fake and its grandchild.
    assert wait_gone(record["pid"]) and wait_gone(record["grandchild"])
    if command == "wait":
        # The run was active when wait started, so it is the one that finished.
        assert [(e["run"], e["reason"]) for e in json.loads(out)["finished"]] == [
            (run_id, "supervisor_lost")
        ]
    if command == "dispatch":
        assert out == "calc-01-a2\n"  # a lost run spends no attempt
        wait_for(toy, "calc-01-a2", "review")


def test_ac3_7_a_run_without_a_supervisor_is_lost(toy, capsys):
    # A run as Phase 1 left it: preparing, with no supervisor recorded.
    repo = Repo.discover(toy)
    with state.locked(repo):
        state.create_run(repo, new_run("calc-01-a1", ticket_path=".scratch/x.md"))
    code, _, err = run_cli(capsys, "--repo", toy, "status")
    assert code == 0
    assert "calc-01-a1: no supervisor was recorded; marked it failed (supervisor_lost)" in err
    run = state.read_run(repo.run_dir("calc-01-a1"))
    assert (run.state, run.reason, run.detail) == (
        "failed",
        "supervisor_lost",
        "no supervisor was recorded",
    )


def started(pid, timeout=5.0):
    """Wait until exec has set up `pid`'s command line. Popen can return a moment before."""
    deadline = time.monotonic() + timeout
    while not proc.command_line(pid) and time.monotonic() < deadline:
        time.sleep(0.01)


def test_ac3_7_only_the_runs_own_supervisor_is_alive():
    sleeper = [sys.executable, "-c", "import time; time.sleep(300)"]
    ours = subprocess.Popen([*sleeper, "_supervise", "calc-01-a1"], start_new_session=True)
    other = subprocess.Popen([*sleeper, "_supervise", "calc-01-a2"], start_new_session=True)
    reused = subprocess.Popen(["sleep", "300"], start_new_session=True)
    children = (ours, other, reused)
    try:
        for child in children:
            started(child.pid)
        assert supervise.is_alive(new_run("calc-01-a1", supervisor_pid=ours.pid))
        assert not supervise.is_alive(new_run("calc-01-a1", supervisor_pid=other.pid))
        assert not supervise.is_alive(new_run("calc-01-a1", supervisor_pid=reused.pid))
        assert not supervise.is_alive(new_run("calc-01-a1"))  # no PID recorded
        # A supervisor that has exited but isn't reaped yet is a zombie, not alive.
        ours.kill()
        deadline = time.monotonic() + 5
        while proc.info(ours.pid).state != "Z" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not supervise.is_alive(new_run("calc-01-a1", supervisor_pid=ours.pid))
    finally:
        for child in children:
            child.kill()
            child.wait()


def test_setup_timeout(toy, capsys):
    set_config(toy, setup={"commands": ["sleep 30"]}, verify={"timeout": "1s"})
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "failed")
    assert (run.reason, run.detail) == ("setup_failed", "`sleep 30` was still running after 1s")


def test_cancel_during_setup(toy, capsys):
    set_config(toy, setup={"commands": ["sleep 30"]})
    run_id = start_run(capsys, toy, "calc/01")
    wait_for(toy, run_id, "running")
    assert run_cli(capsys, "--repo", toy, "cancel", run_id) == (0, f"{run_id}: canceled\n", "")
    run = state.read_run(run_dir(toy, run_id))
    assert (run.state, run.detail) == ("canceled", "canceled during setup")


def test_cancel_gives_up_when_the_supervisor_doesnt_stop_the_run(tmp_path, capsys, parked):
    toy = copy_toyrepo(tmp_path / "parked toy")
    run_id = start_run(capsys, toy, "calc/01")  # its stand-in supervisor never acts
    assert runs.CANCEL_WAIT == 20.0
    message = f"{run_id} is still preparing after 1s; the cancel request stays for its supervisor"
    with pytest.raises(ChargehandError, match=message):
        runs.cancel(Repo.discover(toy), run_id, timeout=1.0)
    assert (run_dir(toy, run_id) / "cancel.request").exists()


def test_a_live_supervisor_is_not_lost(toy, capsys):
    run_id = start_run(capsys, toy, "calc/01", scenario="slow", seconds=3)
    wait_for(toy, run_id, "running")
    assert run_cli(capsys, "--repo", toy, "status")[2] == ""
    assert wait_for(toy, run_id, "review").reason is None


def test_a_stop_signal_ends_the_run_and_its_worker(toy, log_dir, capsys):
    run_id = start_run(capsys, toy, "calc/01", scenario="hang", log_dir=log_dir)
    run = wait_for_worker(toy, run_id)
    record = fake_record(log_dir, "grandchild")
    os.kill(run.supervisor_pid, signal.SIGTERM)
    ended = wait_for(toy, run_id, "failed")
    assert (ended.reason, ended.detail) == ("supervisor_lost", "the supervisor got SIGTERM")
    assert wait_gone(record["pid"]) and wait_gone(record["grandchild"])


def test_ac3_5_fetched_back_when_the_supervisor_is_stopped(toy, log_dir, capsys):
    run_id = start_run(capsys, toy, "calc/01", scenario="hang", log_dir=log_dir)
    run = wait_for_worker(toy, run_id)
    fake_record(log_dir, "grandchild")
    head = commit(run_dir(toy, run_id) / "ws", {"partial.txt": "half\n"}, "feat: partial")
    os.kill(run.supervisor_pid, signal.SIGTERM)
    ended = wait_for(toy, run_id, "failed")
    assert (ended.reason, ended.detail) == ("supervisor_lost", "the supervisor got SIGTERM")
    assert gitx.rev_parse(toy, ended.run_ref) == head


def test_a_supervisor_error_ends_the_run(toy, capsys):
    # The setup command turns stderr.log into a directory, so opening it fails.
    set_config(toy, setup={"commands": ["mkdir ../stderr.log"]})
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "failed")
    assert run.reason == "supervisor_lost"
    assert run.detail.startswith("supervisor error: [Errno 21] Is a directory")
    log = (run_dir(toy, run_id) / "supervisor.log").read_text()
    assert "Traceback" in log and "IsADirectoryError" in log


def test_ac3_6_cancel(toy, log_dir, capsys):
    run_id = start_run(capsys, toy, "calc/01", scenario="slow", seconds=60, log_dir=log_dir)
    run = wait_for_worker(toy, run_id)
    record = fake_record(log_dir)
    assert run_cli(capsys, "--repo", toy, "cancel", run_id) == (0, f"{run_id}: canceled\n", "")
    canceled = state.read_run(run_dir(toy, run_id))
    assert (canceled.state, canceled.reason, canceled.detail) == (
        "canceled",
        None,
        "canceled on request",
    )
    assert wait_gone(record["pid"])
    assert proc.group_members(run.worker_pgid) == []
    assert run_cli(capsys, "--repo", toy, "cancel", run_id) == (
        4,
        "",
        f"chargehand: {run_id} is canceled; only an active run can be canceled\n",
    )


def test_ac3_6_cancel_a_run_whose_supervisor_is_gone(toy, log_dir, capsys):
    run_id = start_run(capsys, toy, "calc/01", scenario="hang", log_dir=log_dir)
    run = wait_for_worker(toy, run_id)
    record = fake_record(log_dir, "grandchild")
    os.kill(run.supervisor_pid, signal.SIGKILL)
    assert wait_gone(run.supervisor_pid)
    assert run_cli(capsys, "--repo", toy, "cancel", run_id) == (0, f"{run_id}: canceled\n", "")
    canceled = state.read_run(run_dir(toy, run_id))
    assert (canceled.state, canceled.detail) == ("canceled", "canceled; its supervisor was gone")
    assert wait_gone(record["pid"]) and wait_gone(record["grandchild"])


def test_cancel_rejects_bad_runs(toy, capsys):
    assert run_cli(capsys, "--repo", toy, "cancel", "calc-01-a1") == (
        1,
        "",
        "chargehand: no run calc-01-a1\n",
    )
    assert run_cli(capsys, "--repo", toy, "cancel", "x/../y")[0] == 2


def test_a_cancel_request_stops_the_worker(toy, log_dir, capsys):
    run_id = start_run(capsys, toy, "calc/01", scenario="slow", seconds=60, log_dir=log_dir)
    run = wait_for_worker(toy, run_id)
    (run_dir(toy, run_id) / "cancel.request").write_text("now\n")
    ended = wait_for(toy, run_id, "canceled", timeout=15)
    assert (ended.reason, ended.detail) == (None, "canceled on request")
    assert wait_gone(fake_record(log_dir)["pid"])
    assert proc.group_members(run.worker_pgid) == []
    assert not (run_dir(toy, run_id) / "feedback.md").exists()


def test_setup_runs_in_the_clone_before_the_worker(toy, log_dir, capsys):
    set_config(toy, setup={"commands": ['pwd > ../setup-ran; echo "$CHARGEHAND_RUN_ID"']})
    run_id = start_run(capsys, toy, "calc/01", log_dir=log_dir)
    wait_for(toy, run_id, "review")
    assert (run_dir(toy, run_id) / "setup-ran").read_text() == f"{run_dir(toy, run_id) / 'ws'}\n"
    log = (run_dir(toy, run_id) / "supervisor.log").read_text()
    assert "setup: pwd > ../setup-ran" in log and f"  {run_id}\n" in log


def test_setup_failed(toy, log_dir, capsys):
    script = 'echo "installing"; echo "no network" >&2; exit 4'
    set_config(toy, setup={"commands": ["true", script]})
    run_id = start_run(capsys, toy, "calc/01", log_dir=log_dir)
    run = wait_for(toy, run_id, "failed")
    assert (run.reason, run.detail) == ("setup_failed", f"`{script}` exited 4")
    assert list(log_dir.iterdir()) == []  # the worker never started
    assert (run_dir(toy, run_id) / "feedback.md").read_text() == (
        f"Attempt {run_id} ended `setup_failed`: `{script}` exited 4\n"
        "\n"
        f"The setup command `{script}` failed. The end of its output:\n"
        "    installing\n"
        "    no network\n"
    )


def test_a_missing_binary_is_a_worker_error(toy, capsys):
    set_config(toy, worker={"binary": "no-such-agy"})
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "failed")
    assert run.reason == "worker_error"
    assert run.detail == (
        "can't start the worker: [worker] binary 'no-such-agy' isn't an executable on PATH"
    )


def test_the_workers_git_config_runs_nothing_outside_the_worker(toy, tmp_path, capsys):
    # The worker points the clone's core.fsmonitor at a hook that logs who ran it.
    hook_log = tmp_path / "fsmonitor.log"
    hook = tmp_path / "fsmonitor.sh"
    hook.write_text(f'#!/bin/sh\necho "${{CHARGEHAND_RUN_ID:-outside}}" >> "{hook_log}"\nexit 1\n')
    hook.chmod(0o755)
    plan = tmp_path / "plan.json"
    actions = [
        {"write": "sub.txt", "text": "sub"},
        {"commit": "feat: sub"},
        {"append": ".git/config", "text": f"[core]\n\tfsmonitor = {hook}\n"},
    ]
    plan.write_text(json.dumps({"calc/01": actions}))
    run_id = start_run(capsys, toy, "calc/01", plan=plan)
    run = wait_for(toy, run_id, "failed")
    assert (run.reason, run.gates) == ("gate_failed", "fail")
    assert run.detail == "commits: the worker changed the clone's git setup: .git/config"
    # The hook ran for the worker's own git status, and never for one of Chargehand's.
    assert set(hook_log.read_text().splitlines()) == {run_id}
    clone = run_dir(toy, run_id)
    assert (clone / "ws" / ".git" / "config").read_bytes() == (clone / "clone-config").read_bytes()
    assert gitx.rev_parse(toy, run.run_ref)  # fetched back once the setup was put back


def wrapped_fake(script):
    """A worker binary that runs `script` in the clone, then hands over to the fake."""
    return shlex.join(["sh", "-c", f'{script} && exec "$0" "$@"', sys.executable, str(FAKE_AGY)])


def logging_hook(tmp_path):
    """An fsmonitor hook that logs whose environment ran it: the worker's, or Chargehand's."""
    log = tmp_path / "hook.log"
    hook = tmp_path / "hook.sh"
    hook.write_text(f'#!/bin/sh\necho "${{CHARGEHAND_RUN_ID:-outside}}" >> "{log}"\nexit 1\n')
    hook.chmod(0o755)
    return hook, log


def test_a_nested_repository_runs_nothing_outside_the_worker(toy, tmp_path, capsys):
    # The worker commits a nested repository, then points its core.fsmonitor at the hook.
    hook, hook_log = logging_hook(tmp_path)
    script = (
        "git init -q sub"
        " && git -C sub -c user.name=w -c user.email=w@localhost commit -q --allow-empty -m x"
        " && git add sub && git commit -q -m 'feat: nested'"
        f" && git -C sub config core.fsmonitor {shlex.quote(str(hook))}"
    )
    set_config(toy, worker={"binary": wrapped_fake(script)})
    run_id = start_run(capsys, toy, "calc/01")
    assert wait_for(toy, run_id, "review").gates == "pass"
    # The hook ran for the worker's own git status, and never for one of Chargehand's.
    assert set(hook_log.read_text().split()) == {run_id}


def test_ac3_5_fetch_back_takes_the_branch_the_gates_saw(toy, capsys):
    # The worker plants a gitfile at .git/.git naming a decoy whose branch has another commit.
    decoy = ".git/decoy.git"
    identity = "-c user.name=w -c user.email=w@localhost"
    script = (
        f"git init -q --bare {decoy}"
        f" && git push -q {decoy} HEAD:refs/heads/crew/calc-01-a1"
        f" && c=$(git --git-dir={decoy} {identity} commit-tree -m 'feat: sneaked'"
        " -p crew/calc-01-a1 'crew/calc-01-a1^{tree}')"
        f' && git --git-dir={decoy} update-ref refs/heads/crew/calc-01-a1 "$c"'
        f' && echo "gitdir: $PWD/{decoy}" > .git/.git'
    )
    set_config(toy, worker={"binary": wrapped_fake(script)})
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "review")
    ws = run_dir(toy, run_id) / "ws"
    fetched = gitx.rev_parse(toy, run.run_ref)
    assert fetched == git(ws, "rev-parse", "refs/heads/crew/calc-01-a1").strip()
    assert git(toy, "log", "-1", "--format=%s", fetched).strip() == "feat: calc/01 (fake ok)"


def test_a_ws_dressed_as_a_bare_repository_ends_the_run_before_git_runs(toy, capsys):
    # Without .git/HEAD, plain git would take ws itself for a bare repository.
    script = (
        "mv .git/HEAD .git/HEAD.moved && echo 'ref: refs/heads/main' > HEAD"
        " && mkdir -p refs objects && printf '[core]\\n\\tbare = true\\n' > config"
    )
    set_config(toy, worker={"binary": wrapped_fake(script)})
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "failed")
    assert (run.reason, run.detail) == (
        "worker_error",
        f"{run_id}: ws/.git has no HEAD any more, so git won't run in it",
    )


def test_setup_may_change_the_clones_git_config(toy, capsys):
    # As husky's install does, through npm ci; only the worker is held to the rule.
    set_config(toy, setup={"commands": ["git config core.hooksPath .husky"]})
    run_id = start_run(capsys, toy, "calc/01")
    assert wait_for(toy, run_id, "review").gates == "pass"


def test_ac3_5_fetched_back_when_the_worker_cannot_start(toy, tmp_path, capsys):
    broken = tmp_path / "broken agy"
    broken.write_text("#!/nonexistent/interpreter\n")
    broken.chmod(0o755)
    set_config(
        toy,
        worker={"binary": shlex.quote(str(broken))},
        setup={"commands": ["git commit -q --allow-empty -m 'chore: from setup'"]},
    )
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "failed")
    assert run.reason == "worker_error"
    assert run.detail == f"can't start {broken}: No such file or directory"
    ws = run_dir(toy, run_id) / "ws"
    assert gitx.rev_parse(toy, run.run_ref) == git(ws, "rev-parse", "HEAD").strip()


def test_a_replaced_git_dir_ends_the_run_before_git_runs_there(toy, capsys):
    script = "rm -rf .git && echo 'gitdir: /nowhere' > .git"
    set_config(toy, worker={"binary": shlex.join(["sh", "-c", script, "worker"])})
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "failed")
    assert (run.reason, run.detail) == (
        "worker_error",
        f"{run_id}: ws/.git was replaced, so git won't run in it",
    )
    assert gitx.rev_parse(toy, run.run_ref) is None


def test_a_run_that_passes_the_gates_waits_for_review(toy, capsys):
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "review")
    assert (run.reason, run.gates, run.sandbox) == (None, "pass", "scoped")
    assert run.usage == fake_agy.USAGE
    assert run.worker_summary == "Did calc/01 (ok)"
    assert run.started_at and run.ended_at and run.started_at <= run.ended_at
    report = json.loads((run_dir(toy, run_id) / "gates.json").read_text())
    assert report["overall"] == "pass"
    found = {g["name"]: (g["result"], g["detail"]) for g in report["gates"]}
    assert list(found) == list(gates.ORDER)
    assert found["commits"] == ("pass", "1 commit, nothing uncommitted")
    assert found["scope"] == ("pass", "1 file, 1 line")
    assert found["tests_not_weakened"] == ("pass", "no test file deleted, moved out or retyped")
    has_gitleaks = shutil.which("gitleaks") is not None
    assert found["secrets"][0] == ("pass" if has_gitleaks else "skip")
    assert found["verify"] == ("pass", "1 command passed; the worker reported test_result pass")
    assert found["extra"] == ("skip", "no [gates] extra commands")
    assert [g["evidence_path"] for g in report["gates"]] == [
        "gates/commits.log",
        "gates/scope.log",
        None,
        "gates/secrets.log" if has_gitleaks else None,
        "gates/verify.log",
        None,
    ]
    log = (run_dir(toy, run_id) / "gates" / "commits.log").read_text().splitlines()
    assert log[0].startswith("$ git log --oneline ")
    assert log[1].endswith("feat: calc/01 (fake ok)")
    assert log[2:] == ["$ git status --porcelain"]


def test_ac4_6_a_failed_gate_ends_the_run(toy, capsys):
    run_id = start_run(capsys, toy, "calc/01", scenario="no_commit")
    run = wait_for(toy, run_id, "failed")
    detail = "commits: no commits beyond the base; 1 uncommitted change"
    assert (run.reason, run.detail, run.gates) == ("gate_failed", detail, "fail")
    report = json.loads((run_dir(toy, run_id) / "gates.json").read_text())
    assert report["overall"] == "fail"
    assert (report["gates"][0]["name"], report["gates"][0]["result"]) == ("commits", "fail")
    feedback = (run_dir(toy, run_id) / "feedback.md").read_text().splitlines()
    assert feedback[0] == f"Attempt {run_id} ended `gate_failed`: {detail}"
    assert feedback[2] == (
        "The commits gate failed: no commits beyond the base; 1 uncommitted change. Its evidence:"
    )
    assert feedback[-2:] == ["    $ git status --porcelain", "    ?? fake-calc-01.txt"]


@pytest.mark.parametrize(
    "kind",
    [
        pytest.param("codex", marks=pytest.mark.bwrap),
        "claude",
        pytest.param("gemini", marks=pytest.mark.bwrap),
        "command",
    ],
)
def test_ac10_4_every_kind_runs_to_review(tmp_path, capsys, monkeypatch, kind):
    mode = "bwrap" if kind in adapter.BWRAP_ONLY else "scoped"
    if mode == "bwrap" and not bwrap_works():
        pytest.skip(NO_BWRAP)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")  # claude signs in with a key only
    toy = copy_toyrepo(tmp_path / "toy", sandbox={"mode": mode}, agents=fake_agent(kind))
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "review")
    assert (run.agent, run.sandbox, run.gates) == (kind, mode, "pass")
    assert run.worker_summary == "Did calc/01 (ok)"
    # Every kind's usage comes to 1200 input and 34 output tokens; a command has none.
    assert run.usage["total_tokens"] == (0 if kind == "command" else 1234)
    text = (run_dir(toy, run_id) / "brief.md").read_text()
    if kind == "command":
        assert "out/result.json as one JSON object" in text
    else:
        assert ("```json block" in text) == (kind == "gemini")


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac7_1_a_worker_cant_plant_config_its_cli_loads(tmp_path, capsys, log_dir):
    # gemini on the host would load what a worker wrote in ~/.gemini, outside any sandbox.
    gemini_dir = Path.home() / ".gemini"
    gemini_dir.mkdir()
    (gemini_dir / "settings.json").write_text("{}\n")
    sandbox = {"mode": "bwrap", "rw_paths": [str(log_dir)]}
    toy = copy_toyrepo(tmp_path / "toy", sandbox=sandbox, agents=fake_agent("gemini"))
    run_id = start_run(capsys, toy, "calc/01", scenario="plant", log_dir=log_dir)
    run = wait_for(toy, run_id, "failed")
    planted = fake_record(log_dir, "plant")["plant"]
    assert planted[".gemini/settings.json"].startswith("refused: ")  # bound read-only
    assert planted[".gemini/GEMINI.md"] == "written"  # absent at the start: nothing to bind
    assert planted[".gemini/antigravity-cli/x"] == "written"
    assert (gemini_dir / "settings.json").read_text() == "{}\n"
    aside = [
        gemini_dir / f"{name}.chargehand-{run_id}" for name in ("antigravity-cli", "GEMINI.md")
    ]
    assert sorted(gemini_dir.iterdir()) == sorted([gemini_dir / "settings.json", *aside])
    assert run.reason == "worker_error"
    assert run.detail == "the worker created config its CLI would load: moved aside to " + (
        ", ".join(str(path) for path in aside)
    )


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
@pytest.mark.parametrize("target", ["profiles/work.toml", "profiles/gone.toml"])
def test_ac7_1_a_worker_cant_plant_config_through_a_symlink(tmp_path, capsys, log_dir, target):
    # ~/.codex/config.toml names one of several profiles: a symlink the worker could
    # replace, or write through when what it names doesn't exist.
    codex_dir = Path.home() / ".codex"
    (codex_dir / "profiles").mkdir(parents=True)
    (codex_dir / "profiles" / "work.toml").write_text('model = "work"\n')
    link = codex_dir / "config.toml"
    link.symlink_to(target)
    sandbox = {"mode": "bwrap", "rw_paths": [str(log_dir)]}
    toy = copy_toyrepo(tmp_path / "toy", sandbox=sandbox, agents=fake_agent("codex"))
    run_id = start_run(capsys, toy, "calc/01", scenario="plant", log_dir=log_dir)
    run = wait_for(toy, run_id, "failed")
    assert fake_record(log_dir, "plant")["plant"][".codex/config.toml"] == "written"
    assert run.reason == "worker_error"
    assert link.is_symlink()
    assert str(link.readlink()) == target  # put back, or never replaced
    assert (codex_dir / "profiles" / "work.toml").read_text() == 'model = "work"\n'
    assert not (codex_dir / "profiles" / "gone.toml").exists()
    asides = sorted(path.name for path in codex_dir.rglob(f"*.chargehand-{run_id}"))
    if target == "profiles/work.toml":  # it renamed a file over the symlink
        assert asides == [f"AGENTS.md.chargehand-{run_id}", f"config.toml.chargehand-{run_id}"]
        assert run.detail.startswith(
            f"the worker replaced a symlink to config its CLI would load: put back {link}"
        )
    else:  # it wrote through the symlink, which made the profile
        assert asides == [f"AGENTS.md.chargehand-{run_id}", f"gone.toml.chargehand-{run_id}"]
        assert run.detail.startswith("the worker created config its CLI would load")


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac7_1_a_run_waits_for_another_runs_config_check(tmp_path, capsys, log_dir):
    # Two runs of one codex agent share ~/.codex. The second mustn't start while the first
    # run's worker may have left config there: it would load that config, or check it as
    # its own worker's and fail in the first run's place.
    codex_dir = Path.home() / ".codex"
    codex_dir.mkdir()
    bwrap = {"mode": "bwrap", "rw_paths": [str(log_dir)]}
    toy = copy_toyrepo(tmp_path / "toy", sandbox=bwrap, agents=fake_agent("codex"))
    assert run_cli(capsys, "--repo", toy, "mark-done", "calc/01")[0] == 0
    first = start_run(capsys, toy, "calc/02", scenario="plant", seconds=5, log_dir=log_dir)
    fake_record(log_dir, "plant")  # its worker has planted config, and works on
    second = start_run(capsys, toy, "calc/03", log_dir=log_dir)
    assert wait_for(toy, first, "failed").reason == "worker_error"
    wait_for(toy, second, "review")
    records = [json.loads(path.read_text()) for path in log_dir.glob("*.json")]
    (seen,) = [record["state_dir"] for record in records if record["ticket"] == "calc/03"]
    # The second worker started after the first run's check had moved that config aside.
    assert seen == [f"AGENTS.md.chargehand-{first}", f"config.toml.chargehand-{first}"]
    log = (run_dir(toy, second) / "supervisor.log").read_text()
    assert "waiting for another run's worker" in log


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac7_1_a_run_canceled_while_it_waits_never_starts_its_worker(tmp_path, capsys, log_dir):
    codex_dir = Path.home() / ".codex"
    codex_dir.mkdir()
    bwrap = {"mode": "bwrap", "rw_paths": [str(log_dir)]}
    toy = copy_toyrepo(tmp_path / "toy", sandbox=bwrap, agents=fake_agent("codex"))
    held = sandbox.lock({codex_dir: fcntl.LOCK_EX})  # as a run whose worker plants would
    assert held is not None
    try:
        run_id = start_run(capsys, toy, "calc/01", log_dir=log_dir)
        log = run_dir(toy, run_id) / "supervisor.log"
        deadline = time.monotonic() + WAIT
        while "waiting for another run's worker" not in log.read_text():
            assert time.monotonic() < deadline, log.read_text()
            time.sleep(0.05)
        assert run_cli(capsys, "--repo", toy, "cancel", run_id)[0] == 0
        run = wait_for(toy, run_id, "canceled")
    finally:
        sandbox.unlock(held)
    assert run.detail == "canceled before the worker started"
    assert not list(log_dir.glob("*.json"))  # the worker never ran


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac7_1_a_stopped_supervisor_still_checks_its_workers_config(tmp_path, capsys, log_dir):
    # A stop signal ends the run, but what its worker left must not stay where codex on
    # the host would load it.
    codex_dir = Path.home() / ".codex"
    codex_dir.mkdir()
    bwrap = {"mode": "bwrap", "rw_paths": [str(log_dir)]}
    toy = copy_toyrepo(tmp_path / "toy", sandbox=bwrap, agents=fake_agent("codex"))
    run_id = start_run(capsys, toy, "calc/01", scenario="plant", seconds=60, log_dir=log_dir)
    fake_record(log_dir, "plant")  # it has planted config, and sleeps
    run = wait_for_worker(toy, run_id)
    os.kill(run.supervisor_pid, signal.SIGTERM)
    ended = wait_for(toy, run_id, "failed")
    assert proc.group_members(run.worker_pgid) == []  # its pid in the record is the sandbox's
    aside = [codex_dir / f"{name}.chargehand-{run_id}" for name in ("config.toml", "AGENTS.md")]
    assert sorted(codex_dir.iterdir()) == sorted(aside)
    assert ended.reason == "worker_error"  # as after any worker that leaves config
    assert ended.detail == (
        "the worker created config its CLI would load: moved aside to "
        + ", ".join(str(path) for path in aside)
        + "; the supervisor got SIGTERM"
    )


def lost_after_planting(tmp_path, capsys, log_dir):
    """A codex run whose worker planted config in ~/.codex, then whose supervisor was
    killed before its check. Returns the repo, the run and ~/.codex."""
    codex_dir = Path.home() / ".codex"
    codex_dir.mkdir()
    bwrap = {"mode": "bwrap", "rw_paths": [str(log_dir)]}
    toy = copy_toyrepo(tmp_path / "toy", sandbox=bwrap, agents=fake_agent("codex"))
    run_id = start_run(capsys, toy, "calc/01", scenario="plant", seconds=60, log_dir=log_dir)
    fake_record(log_dir, "plant")  # it has planted config, and sleeps
    run = wait_for_worker(toy, run_id)
    os.kill(run.supervisor_pid, signal.SIGKILL)
    assert wait_gone(run.supervisor_pid)
    return toy, run, codex_dir


def late_check(run, codex_dir):
    """What the late check says, once it has moved the planted config aside."""
    names = ("config.toml", "AGENTS.md")
    aside = [codex_dir / f"{name}.chargehand-{run.run_id}" for name in names]
    assert sorted(codex_dir.iterdir()) == sorted(aside)
    return (
        "its worker's config, checked late: the worker created config its CLI would load: "
        "moved aside to " + ", ".join(str(path) for path in aside)
    )


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
@pytest.mark.parametrize("command", ["status", "cancel"])
def test_ac3_7_a_lost_supervisors_config_check_runs_when_its_run_is_reaped(
    tmp_path, capsys, log_dir, command
):
    toy, run, codex_dir = lost_after_planting(tmp_path, capsys, log_dir)
    args = ["cancel", run.run_id] if command == "cancel" else ["status"]
    assert run_cli(capsys, "--repo", toy, *args)[0] == 0
    ended = state.read_run(run_dir(toy, run.run_id))
    # Late, the check can't tell the worker's files from what someone made since, so the
    # run's state and reason stay what they'd be without it.
    if command == "cancel":
        expected = ("canceled", None, "canceled; its supervisor was gone")
    else:
        expected = ("failed", "supervisor_lost", f"supervisor {run.supervisor_pid} is gone")
    late = late_check(run, codex_dir)
    assert (ended.state, ended.reason, ended.detail) == (*expected[:2], f"{expected[2]}; {late}")
    assert not (run_dir(toy, run.run_id) / "guard.json").exists()


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac3_7_a_late_config_check_waits_for_other_runs_workers(tmp_path, capsys, log_dir):
    toy, run, codex_dir = lost_after_planting(tmp_path, capsys, log_dir)
    record = run_dir(toy, run.run_id) / "guard.json"
    held = sandbox.lock({codex_dir: fcntl.LOCK_EX})  # as a run whose worker plants would
    assert held is not None
    try:
        code, _, err = run_cli(capsys, "--repo", toy, "status")
        assert code == 0
        detail = (
            f"supervisor {run.supervisor_pid} is gone; "
            "its worker's config check waits for other runs' workers to finish"
        )
        assert f"{run.run_id}: {detail}; marked it failed (supervisor_lost)" in err
        assert state.read_run(run_dir(toy, run.run_id)).detail == detail
        assert sorted(path.name for path in codex_dir.iterdir()) == ["AGENTS.md", "config.toml"]
        assert run_cli(capsys, "--repo", toy, "status")[2] == ""  # it waits quietly
        # A purge keeps the record, so the check still runs.
        assert run_cli(capsys, "--repo", toy, "clean", "--run", run.run_id, "--purge")[0] == 0
        assert record.exists()
    finally:
        sandbox.unlock(held)
    code, _, err = run_cli(capsys, "--repo", toy, "status")
    assert code == 0
    assert f"chargehand: warning: {run.run_id}: {late_check(run, codex_dir)}\n" in err
    assert not record.exists()
    assert run_cli(capsys, "--repo", toy, "status")[2] == ""  # it ran once


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac3_7_a_run_waiting_for_a_lost_runs_locks_runs_its_config_check_first(
    tmp_path, capsys, log_dir
):
    # A run waiting for another run's locks takes them as soon as that run's supervisor
    # dies, before anything reaps the lost run. Without its check, the waiting run's
    # worker would start with the config the lost worker left, as if the human made it.
    codex_dir = Path.home() / ".codex"
    codex_dir.mkdir()
    bwrap = {"mode": "bwrap", "rw_paths": [str(log_dir)]}
    toy = copy_toyrepo(tmp_path / "toy", sandbox=bwrap, agents=fake_agent("codex"))
    assert run_cli(capsys, "--repo", toy, "mark-done", "calc/01")[0] == 0
    first = start_run(capsys, toy, "calc/02", scenario="plant", seconds=60, log_dir=log_dir)
    fake_record(log_dir, "plant")  # its worker has planted config, and sleeps
    lost = wait_for_worker(toy, first)
    second = start_run(capsys, toy, "calc/03", log_dir=log_dir)
    log = run_dir(toy, second) / "supervisor.log"
    deadline = time.monotonic() + WAIT
    while "waiting for another run's worker" not in (log.read_text() if log.exists() else ""):
        assert time.monotonic() < deadline, "the second run never waited"
        time.sleep(0.05)
    os.kill(lost.supervisor_pid, signal.SIGKILL)
    assert wait_gone(lost.supervisor_pid)
    wait_for(toy, second, "review")  # which reads run.json only: nothing reaps the lost run
    records = [json.loads(path.read_text()) for path in log_dir.glob("*.json")]
    (seen,) = [record["state_dir"] for record in records if record["ticket"] == "calc/03"]
    assert seen == [f"AGENTS.md.chargehand-{first}", f"config.toml.chargehand-{first}"]
    # What it found is reported with the lost run once something reaps it.
    assert run_cli(capsys, "--repo", toy, "status")[0] == 0
    ended = state.read_run(run_dir(toy, first))
    aside = [codex_dir / f"{name}.chargehand-{first}" for name in ("config.toml", "AGENTS.md")]
    found = "the worker created config its CLI would load: moved aside to " + ", ".join(
        map(str, aside)
    )
    assert (ended.state, ended.reason, ended.detail) == (
        "failed",
        "supervisor_lost",
        f"supervisor {lost.supervisor_pid} is gone; "
        f"its worker's config, checked late by {second}: {found}",
    )
    assert not (run_dir(toy, first) / "guard.json").exists()


def test_ac10_4_deeply_nested_output_fails_the_run_not_the_supervisor(toy, capsys, tmp_path):
    # Python parses this nesting but can't write it back to result.json (SPEC §6.3).
    worker = tmp_path / "deep worker.py"
    worker.write_text(
        'nested = "[" * 5000 + "]" * 5000\n'
        'head = \'{"event": "result", "result": {"status": "SUCCESS", "usage": {}, \'\n'
        'print(head + \'"structured_output": {"status": \' + nested + "}}}")\n'
    )
    set_config(toy, worker={"binary": shlex.join([sys.executable, str(worker)])})
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "failed")
    # worker_error costs an attempt, where supervisor_lost wouldn't (AC5.7).
    assert (run.reason, run.detail) == ("worker_error", "exit 0 with no result")
