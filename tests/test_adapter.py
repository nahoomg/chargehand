"""adapter: the worker's argv, stdin and scrubbed environment (SPEC §6.4, AC3.1)."""

import json
import os
import shlex
import sys
from pathlib import Path

import pytest
from support import FAKE_AGY, fake_worker, merged, toml_text

from chargehand import adapter, brief, config, proc, sandbox
from chargehand.errors import ChargehandError

BRIEF = "You are an implementer.\n\n## Ticket calc/01: Add sub\nDo it.\n"


@pytest.fixture
def run_dir(tmp_path):
    run_dir = tmp_path / "runs" / "calc-01-a1"
    run_dir.mkdir(parents=True)
    brief.write(run_dir, BRIEF)
    return run_dir


def settings(**sections):
    return config.parse(toml_text(sections))


def test_argv_for_the_default_settings(run_dir, isolated_env):
    command = adapter.build(settings(), "calc-01-a1", run_dir, "scoped")
    agy = str(isolated_env / "bin" / "agy")  # the stub that conftest puts first on PATH
    assert command.argv == (
        agy,
        "-p",
        BRIEF,
        "--output-format",
        "stream-json",
        "--json-schema",
        str(run_dir / "schema.json"),
        "--print-timeout",
        "43m",
    )
    assert (command.stdin, command.input_text) == ("devnull", None)
    assert command.binary_dirs == (isolated_env / "bin",)


def test_argv_with_model_effort_and_extra_args(run_dir):
    worker = {
        "model": "gemini-4-hydrogen-high",
        "effort": "high",
        "extra_args": ["--add-dir", "/x"],
    }
    argv = adapter.build(settings(worker=worker), "calc-01-a1", run_dir, "scoped").argv
    assert argv[-6:] == ("--model", "gemini-4-hydrogen-high", "--effort", "high", "--add-dir", "/x")


def test_stream_input_drops_the_prompt_flag(run_dir):
    command = adapter.build(
        settings(worker={"prompt_via": "stream"}), "calc-01-a1", run_dir, "scoped"
    )
    assert "-p" not in command.argv
    at = command.argv.index("--output-format")
    assert command.argv[at : at + 4] == (
        "--output-format",
        "stream-json",
        "--input-format",
        "stream-json",
    )
    assert command.input_text == json.dumps({"event": "user", "message": {"content": BRIEF}}) + "\n"


@pytest.mark.parametrize(
    ("hard", "expected"),
    [("45m", "43m"), ("1h", "58m"), ("10m", "8m"), ("3m", "1m"), ("150s", "1m"), ("1s", "1m")],
)
def test_print_timeout_stays_two_minutes_under_the_hard_timeout(hard, expected):
    assert adapter.print_timeout(config.parse_duration(hard)) == expected
    assert adapter.print_timeout(3601) == "3481s"


def test_skip_permissions_only_in_bwrap_mode(run_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(proc, "which", lambda name: f"/opt/bin/{name}")
    scoped = adapter.build(settings(), "calc-01-a1", run_dir, "scoped").argv
    assert "--dangerously-skip-permissions" not in scoped
    bus = tmp_path / "bus"
    bwrap = adapter.build(settings(), "calc-01-a1", run_dir, "bwrap", bus).argv
    assert "--dangerously-skip-permissions" in bwrap
    # In bwrap mode agy runs in the worker's sandbox: the schema bound, the bus where agy
    # looks for it, and the clone writable (SPEC §6.5).
    at = bwrap.index("--")
    assert "/opt/bin/bwrap" in bwrap[:at]
    assert bwrap[at + 1] == scoped[0]
    prefix = " ".join(bwrap[:at])
    assert f"--ro-bind {run_dir / 'schema.json'} {run_dir / 'schema.json'}" in prefix
    assert f"--bind {bus} {sandbox.bus_path()}" in prefix
    assert prefix.endswith(f"--bind {run_dir / 'ws'} {run_dir / 'ws'} --chdir {run_dir / 'ws'}")


def test_binary_is_split_with_shlex(run_dir, tmp_path):
    script = tmp_path / "a dir" / "fake agy.py"
    binary = shlex.join([sys.executable, str(script)])
    command = adapter.build(settings(worker={"binary": binary}), "calc-01-a1", run_dir, "scoped")
    assert command.argv[:3] == (str(Path(sys.executable).absolute()), str(script), "-p")
    python = Path(sys.executable).absolute()
    assert command.binary_dirs == tuple(dict.fromkeys((python.parent, python.resolve().parent)))


@pytest.mark.parametrize(
    ("binary", "message"),
    [
        ("no-such-agy", "binary 'no-such-agy' isn't an executable on PATH"),
        ("agy 'unclosed", "doesn't split into words"),
    ],
)
def test_a_bad_binary_is_an_error(run_dir, binary, message):
    with pytest.raises(ChargehandError, match=message):
        adapter.build(settings(worker={"binary": binary}), "calc-01-a1", run_dir, "scoped")


SECRETS = (
    "SSH_AUTH_SOCK",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "ANTHROPIC_API_KEY",
    "AWS_SECRET_ACCESS_KEY",
)


def test_worker_env_is_built_from_scratch(monkeypatch):
    for name in SECRETS:
        monkeypatch.setenv(name, "secret")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("TERM", "xterm-256color")
    for name in ("LC_ALL", "CARGO_HOME", "RUSTUP_HOME", "UV_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)
    env_allow = ["PATH", "LANG", "LC_ALL", "CARGO_HOME", "TERM"]
    env = adapter.worker_env(settings(sandbox={"env_allow": env_allow}), "calc-01-a1")
    user = env["USER"]
    assert env == {
        "HOME": os.environ["HOME"],
        "USER": user,
        "LOGNAME": user,
        "TERM": "dumb",  # the fixed values win over env_allow
        "NO_COLOR": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "CHARGEHAND_RUN_ID": "calc-01-a1",
        "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
        "PATH": os.environ["PATH"],
        "LANG": "C.UTF-8",
    }
    assert user
    base = adapter.base_env(settings(sandbox={"env_allow": env_allow}), "calc-01-a1")
    assert base == {k: v for k, v in env.items() if k != "AGY_CLI_DISABLE_AUTO_UPDATE"}


def test_api_key_mode_passes_only_the_named_variable(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "key")
    monkeypatch.setenv("GOOGLE_API_KEY", "other key")
    account = adapter.worker_env(settings(worker={"api_key_env": "GEMINI_API_KEY"}), "r-01-a1")
    assert "GEMINI_API_KEY" not in account
    worker = {"auth": "api_key", "api_key_env": "GEMINI_API_KEY"}
    env = adapter.worker_env(settings(worker=worker), "r-01-a1")
    assert env["GEMINI_API_KEY"] == "key"
    assert "GOOGLE_API_KEY" not in env
    assert "GEMINI_API_KEY" not in adapter.base_env(settings(worker=worker), "r-01-a1")


@pytest.mark.parametrize(
    ("worker", "via", "isatty"),
    [
        ({}, "argv", False),
        ({"stdin_mode": "pty"}, "argv", True),
        ({"prompt_via": "stream"}, "stream", False),
    ],
)
def test_the_fake_gets_the_brief_each_way(run_dir, tmp_path, monkeypatch, worker, via, isatty):
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    monkeypatch.setenv("FAKE_AGY_LOG_DIR", str(log_dir))
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "blocked")  # answers without touching git
    sections = merged(fake_worker(), {"worker": worker})
    command = adapter.build(config.parse(toml_text(sections)), "calc-01-a1", run_dir, "scoped")
    events, errors = [], []
    finished = proc.run_streaming(
        command.argv,
        cwd=tmp_path,
        env=command.env,
        stdin=command.stdin,
        input_text=command.input_text,
        on_stdout=lambda line: events.append(json.loads(line)),
        on_stderr=errors.append,
        hard_timeout=30,
    )
    assert (finished.returncode, errors) == (0, [])
    assert [e["event"] for e in events] == ["init", "step_update", "result"]
    assert events[-1]["result"]["json_schema"] == brief.SCHEMA
    (record_path,) = log_dir.glob("*.json")
    record = json.loads(record_path.read_text())
    assert (record["prompt_via"], record["stdin_isatty"], record["ticket"]) == (
        via,
        isatty,
        "calc/01",
    )
    assert record["brief"] == BRIEF
    assert record["argv"][0] == str(FAKE_AGY)
