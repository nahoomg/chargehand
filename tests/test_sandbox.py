"""sandbox: scoped, bwrap and auto, the probe, the filtered bus and Landlock (SPEC §6.5)."""

import fcntl
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from support import (
    NO_BWRAP,
    bwrap_works,
    copy_toyrepo,
    git,
    run_cli,
    set_config,
    start_run,
    wait_for,
    write,
)

from chargehand import config, confine, proc, sandbox, state
from chargehand.errors import ChargehandError
from chargehand.paths import Repo

FAKE_DBUS = Path(__file__).resolve().parent / "fake_dbus.py"
SYSTEMD = "org.freedesktop.systemd1"
NO_LANDLOCK = "Landlock scopes need Linux 6.12 or later (ABI 6)"


def run(argv, cwd):
    """Run `argv` in its own group. Returns how it finished, and stdout and stderr lines."""
    out, err = [], []
    finished = proc.run_streaming(
        argv,
        cwd=cwd,
        env={"HOME": str(Path.home()), "PATH": os.environ["PATH"]},
        on_stdout=out.append,
        on_stderr=err.append,
        hard_timeout=60,
    )
    return finished, out, err


def settings(**values):
    return config.parse("[sandbox]\n" + "".join(f"{k} = {v!r}\n" for k, v in values.items()))


def mounts(argv):
    """The bwrap operations in `argv` that name a place, as (option, destination) pairs."""
    found, i = [], 0
    while i < len(argv) and argv[i] != "--":
        option = argv[i]
        if option in ("--ro-bind", "--bind"):
            found.append((option, argv[i + 2]))
            i += 3
        elif option in ("--tmpfs", "--dev", "--proc", "--chdir"):
            found.append((option, argv[i + 1]))
            i += 2
        else:
            i += 1
    return found


@pytest.fixture
def home_files():
    """The test home with a key, notes, and one existing path of each configured kind."""
    home = Path.home()
    write(
        home,
        {
            ".ssh/id_ed25519": "private key\n",
            ".gnupg/pubring.kbx": "keys\n",
            "notes.txt": "private\n",
            ".local/bin/tool": "#!/bin/sh\n",  # a default ro_path
            ".cache/uv/cached": "cache\n",  # a default rw_path
            ".gemini/antigravity-cli/state": "agy\n",  # the default agy_state_dir
        },
    )
    return home


def test_scoped_mode_runs_commands_as_they_are(tmp_path):
    cfg = settings(mode="scoped").sandbox
    assert sandbox.wrap("scoped", cfg, ["sh", "-c", "true"], tmp_path) == ["sh", "-c", "true"]


def test_bwrap_prefix_order(home_files, tmp_path, monkeypatch):
    monkeypatch.setattr(confine, "available", lambda: False)
    monkeypatch.setattr(proc, "which", lambda name: f"/opt/bin/{name}")
    cfg = config.parse("").sandbox
    run_dir = tmp_path / "run"
    ws, schema, agy_dir = run_dir / "ws", run_dir / "schema.json", tmp_path / "agy-bin"
    bus = tmp_path / "proxy" / "bus"
    worker = sandbox.Worker(binary_dirs=(agy_dir,), schema=schema, bus=bus)
    for path in (ws, agy_dir, bus.parent):
        path.mkdir(parents=True)
    schema.write_text("{}")
    bus.write_text("")
    argv = sandbox.wrap("bwrap", cfg, ["agy", "-p", "hi"], ws, worker)
    assert argv[:5] == [
        "/opt/bin/bwrap",
        "--die-with-parent",
        "--unshare-pid",
        "--unshare-ipc",
        "--new-session",
    ]
    assert argv[-4:] == ["--", "agy", "-p", "hi"]
    found = mounts(argv)
    home = str(home_files)
    expected = [
        ("--ro-bind", "/"),
        ("--dev", "/dev"),
        ("--proc", "/proc"),
        ("--tmpfs", "/tmp"),
        ("--tmpfs", "/run"),
        ("--tmpfs", home),
        ("--ro-bind", f"{home}/.local/bin"),
        ("--ro-bind", str(agy_dir)),
        ("--bind", f"{home}/.cache/uv"),
        ("--bind", f"{home}/.gemini/antigravity-cli"),
        ("--ro-bind", str(schema)),
        ("--bind", str(sandbox.bus_path())),
        ("--bind", str(ws)),
        ("--chdir", str(ws)),
    ]
    resolv = [m for m in found if m not in expected]
    assert [m for m in found if m in expected] == expected  # in this order
    assert all(dest.startswith("/run/") for option, dest in resolv), resolv  # only DNS settings
    assert "--dangerously-skip-permissions" not in argv
    # Repository code gets none of the worker's paths.
    code = mounts(sandbox.wrap("bwrap", cfg, ["sh"], ws))
    assert ("--bind", f"{home}/.gemini/antigravity-cli") not in code
    assert ("--ro-bind", str(schema)) not in code
    assert not any(dest == str(sandbox.bus_path()) for _, dest in code)
    # With Landlock scopes, the confine launcher comes first.
    monkeypatch.setattr(confine, "available", lambda: True)
    launched = sandbox.wrap("bwrap", cfg, ["sh"], ws)
    assert launched[:5] == [sys.executable, "-I", "-m", "chargehand.confine", "/opt/bin/bwrap"]


CHECKS = r"""
import json, os, sys
from pathlib import Path

def writes(path):
    try:
        Path(path).write_text("x\n")
    except OSError:
        return False
    return True

places = json.loads(sys.argv[1])
print(json.dumps({
    "home": sorted(os.listdir(os.environ["HOME"])),
    "sibling": os.path.exists(sys.argv[2]),
    "writes": {name: writes(path) for name, path in places.items()},
}))
"""


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac7_1_bwrap_profile(home_files, tmp_path):
    cfg = config.parse("").sandbox
    run_dir = tmp_path / "run"
    ws = run_dir / "ws"
    ws.mkdir(parents=True)
    schema = run_dir / "schema.json"
    schema.write_text("{}")
    sibling = tmp_path / "sibling.txt"  # under /tmp, outside every bound path
    sibling.write_text("hidden\n")
    checkout = Path(__file__).resolve().parent / f"sandbox-escape-{os.getpid()}"
    home = home_files
    places = {
        "clone": str(ws / "made"),
        "agy_state": str(home / ".gemini/antigravity-cli/made"),
        "rw_path": str(home / ".cache/uv/made"),
        "ro_path": str(home / ".local/bin/made"),
        "schema": str(schema),
        "home": str(home / "escape-canary"),
        "checkout": str(checkout),
        "usr": "/usr/chargehand-escape",
        "etc": "/etc/chargehand-escape",
    }
    argv = [sys.executable, "-c", CHECKS, json.dumps(places), str(sibling)]
    worker = sandbox.Worker(schema=schema)
    try:
        finished, out, err = run(sandbox.wrap("bwrap", cfg, argv, ws, worker), ws)
    finally:
        checkout.unlink(missing_ok=True)
    assert finished.returncode == 0, err
    seen = json.loads(out[-1])
    # An empty home, except the configured paths that exist.
    assert seen["home"] == [".cache", ".gemini", ".local"]
    assert not seen["sibling"]
    assert seen["writes"] == {
        "clone": True,
        "agy_state": True,
        "rw_path": True,
        "ro_path": False,
        "schema": False,
        "home": True,  # into the sandbox's own home, which vanishes with it
        "checkout": False,
        "usr": False,
        "etc": False,
    }
    assert (ws / "made").exists()
    assert (home / ".gemini/antigravity-cli/made").exists()
    assert not (home / "escape-canary").exists()
    assert not (home / ".local/bin/made").exists()
    assert schema.read_text() == "{}"


@pytest.fixture
def private_bus(monkeypatch):
    """A private session bus where two fake services own the Secret Service's name and
    systemd's. It's set as the session bus. Yields its address.
    """
    tools = ("dbus-daemon", "xdg-dbus-proxy")
    if not all(shutil.which(tool) for tool in tools):
        pytest.skip(f"needs {', '.join(tools)}")
    with tempfile.TemporaryDirectory(prefix="ch-test-bus-", dir="/tmp") as tmp:
        bus = Path(tmp) / "bus"
        conf = Path(tmp) / "bus.conf"
        conf.write_text(
            "<busconfig><type>session</type>"
            f"<listen>unix:path={bus}</listen><auth>EXTERNAL</auth>"
            '<policy context="default"><allow send_destination="*" eavesdrop="true"/>'
            '<allow eavesdrop="true"/><allow own="*"/></policy></busconfig>'
        )
        argv = ["dbus-daemon", "--nofork", f"--config-file={conf}", "--print-address"]
        started = [subprocess.Popen(argv, cwd=tmp, stdout=subprocess.PIPE, text=True)]
        try:
            assert started[0].stdout.readline().startswith("unix:"), "dbus-daemon didn't start"
            address = f"unix:path={bus}"
            for name in (sandbox.SECRET_SERVICE, SYSTEMD):
                service = [sys.executable, str(FAKE_DBUS), address, "serve", name]
                started.append(
                    subprocess.Popen(service, cwd=tmp, stdout=subprocess.PIPE, text=True)
                )
                assert started[-1].stdout.readline().strip() == "ready"
            monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
            yield address
        finally:
            for process in started:
                process.kill()
                process.wait()


def ping(name, address):
    """The fake D-Bus client calling Ping on `name`, the way agy's Go library connects."""
    return [sys.executable, str(FAKE_DBUS), address, "ping", name]


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_worker_bus_reaches_only_the_secret_service(private_bus, tmp_path):
    cfg = config.parse("").sandbox
    inside = f"unix:path={sandbox.bus_path()}"
    with sandbox.worker_bus(sandbox.session_bus()) as bus:
        worker = sandbox.Worker(bus=bus)

        def in_worker(argv):
            return run(sandbox.wrap("bwrap", cfg, argv, tmp_path, worker), tmp_path)

        secrets, _, err = in_worker(ping(sandbox.SECRET_SERVICE, inside))
        assert secrets.returncode == 0, err
        systemd, _, err = in_worker(ping(SYSTEMD, inside))
        assert systemd.returncode != 0
        assert err == ["fake_dbus: org.freedesktop.DBus.Error.ServiceUnknown"]
        uid = os.getuid()
        _, listing, _ = in_worker(["sh", "-c", f"ls -A /run/user/{uid}; echo --; ls -A /run"])
    # The same name answers on the bus itself, so it's the proxy that refuses.
    direct, _, err = run(ping(SYSTEMD, private_bus), tmp_path)
    assert direct.returncode == 0, err
    # Of /run/user/<uid> the worker sees only the bus: no SSH or gpg agent, no other socket.
    cut = listing.index("--")
    assert listing[:cut] == ["bus"]
    assert "docker.sock" not in listing[cut + 1 :]
    assert set(listing[cut + 1 :]) <= {"user", *_resolv_top()}


def _resolv_top():
    """The directory of /run that holds the file /etc/resolv.conf points to, if any."""
    target = Path("/etc/resolv.conf").resolve()
    return {target.relative_to("/run").parts[0]} if target.is_relative_to("/run") else set()


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_repository_code_sees_no_bus_and_an_empty_run(tmp_path):
    cfg = config.parse("").sandbox
    script = "ls -A /run; test ! -e /run/user && test ! -e /run/dbus && test ! -e /run/docker.sock"
    finished, listing, err = run(
        sandbox.wrap("bwrap", cfg, ["sh", "-c", script], tmp_path), tmp_path
    )
    assert finished.returncode == 0, err
    assert set(listing) <= _resolv_top()


@pytest.mark.skipif(not confine.available(), reason=NO_LANDLOCK)
def test_confine_cuts_off_abstract_sockets(tmp_path):
    name = f"\0chargehand-test-{os.getpid()}"
    code = f"import socket; socket.socket(socket.AF_UNIX).connect({name!r})"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(name)
        server.listen()
        free, _, err = run([sys.executable, "-c", code], tmp_path)
        assert free.returncode == 0, err
        confined, _, err = run(
            [sys.executable, "-I", "-m", "chargehand.confine", sys.executable, "-c", code],
            tmp_path,
        )
    assert confined.returncode != 0
    assert "PermissionError" in err[-1]


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
@pytest.mark.skipif(not confine.available(), reason=NO_LANDLOCK)
def test_bwrap_cuts_off_abstract_sockets_only_with_landlock(tmp_path, monkeypatch):
    # The X server listens on an abstract socket too: no mount can hide one.
    cfg = config.parse("").sandbox
    name = f"\0chargehand-test-{os.getpid()}"
    code = f"import socket; socket.socket(socket.AF_UNIX).connect({name!r})"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(name)
        server.listen()
        argv = [sys.executable, "-c", code]
        confined, _, _ = run(sandbox.wrap("bwrap", cfg, argv, tmp_path), tmp_path)
        monkeypatch.setattr(confine, "available", lambda: False)
        bare, _, err = run(sandbox.wrap("bwrap", cfg, argv, tmp_path), tmp_path)
    assert confined.returncode != 0
    assert bare.returncode == 0, err


@pytest.mark.skipif(not confine.available(), reason=NO_LANDLOCK)
@pytest.mark.parametrize(
    ("given", "seen"),
    [
        ({}, {}),  # Python coerces the C locale, and the launcher takes it back out
        ({"LANG": "C.UTF-8"}, {"LANG": "C.UTF-8"}),
        ({"LANG": "xx_XX.UTF-8"}, {"LANG": "xx_XX.UTF-8"}),  # not installed: coerced too
        ({"LC_CTYPE": "en_US.UTF-8"}, {"LC_CTYPE": "en_US.UTF-8"}),
    ],
)
def test_confine_passes_the_environment_on_unchanged(tmp_path, given, seen):
    env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", **given}
    out = []
    finished = proc.run_streaming(
        [sys.executable, "-I", "-m", "chargehand.confine", "env"],
        cwd=tmp_path,
        env=env,
        on_stdout=out.append,
        on_stderr=out.append,
        hard_timeout=30,
    )
    assert finished.returncode == 0, out
    passed = dict(line.split("=", 1) for line in out)
    assert passed == {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", **seen}


def test_confine_usage_and_failures(tmp_path):
    assert confine.main([]) == 2
    finished, _, err = run(
        [sys.executable, "-I", "-m", "chargehand.confine", str(tmp_path / "no-such-tool")], tmp_path
    )
    assert finished.returncode == 126
    assert err[-1].startswith("chargehand.confine: ")


def test_session_bus_discovery(monkeypatch, tmp_path):
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])  # the empty one isolated_env made
    assert sandbox.session_bus() is None
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(runtime / "bus"))
        assert sandbox.session_bus() == f"unix:path={runtime}/bus"
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:abstract=/tmp/dbus-x")
    assert sandbox.session_bus() == "unix:abstract=/tmp/dbus-x"
    assert sandbox.bus_path() == Path(f"/run/user/{os.getuid()}/bus")


def test_worker_bus_needs_a_bus_and_the_proxy(monkeypatch):
    with sandbox.worker_bus(None) as bus:
        assert bus is None
    monkeypatch.setattr(shutil, "which", lambda name, *args, **kwargs: None)
    with (
        pytest.raises(ChargehandError, match="xdg-dbus-proxy isn't installed"),
        sandbox.worker_bus("unix:path=/nowhere/bus"),
    ):
        pass


def test_missing_lists_the_configured_paths_that_dont_exist(home_files):
    cfg = config.parse("").sandbox
    absent = sandbox.missing(cfg)
    assert home_files / ".cargo/bin" in absent
    assert home_files / ".local/bin" not in absent
    assert home_files / ".gemini/antigravity-cli" not in absent


def test_ac7_3_auto_mode_selection(tmp_path, monkeypatch):
    def choose(mode):
        return sandbox.choose(settings(mode=mode).sandbox)

    assert choose("scoped") == sandbox.Choice("scoped", '[sandbox] mode = "scoped"')
    # No bubblewrap: auto falls back to scoped, and bwrap refuses to run without it.
    empty = tmp_path / "empty"
    empty.mkdir()
    real_path = os.environ["PATH"]
    monkeypatch.setenv("PATH", str(empty))
    assert choose("auto") == sandbox.Choice(
        "scoped", "bubblewrap's probe failed: bubblewrap (bwrap) isn't installed"
    )
    with pytest.raises(ChargehandError, match='mode = "bwrap", but its probe failed: bubble'):
        choose("bwrap")
    # A bubblewrap that can't make a sandbox here.
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "bwrap").write_text(
        "#!/bin/sh\necho 'setting up uid map: Permission denied' >&2\nexit 1\n"
    )
    (broken / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", f"{broken}{os.pathsep}{real_path}")
    choice = choose("auto")
    assert choice.mode == "scoped"
    assert "`true` exited 1 in the sandbox: setting up uid map: Permission denied" in choice.detail
    monkeypatch.setenv("PATH", real_path)
    if not bwrap_works():
        pytest.skip(NO_BWRAP)
    assert choose("auto") == sandbox.Choice("bwrap", "bubblewrap's probe passed")
    assert choose("bwrap").mode == "bwrap"
    # With a session bus, the probe needs the proxy, and runs with it.
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={tmp_path}/no-bus")
    if shutil.which("xdg-dbus-proxy"):
        assert choose("auto").mode == "bwrap"
    real_which = shutil.which
    monkeypatch.setattr(
        shutil,
        "which",
        lambda name, *a, **k: None if name == "xdg-dbus-proxy" else real_which(name, *a, **k),
    )
    assert choose("auto") == sandbox.Choice(
        "scoped",
        "bubblewrap's probe failed: "
        "xdg-dbus-proxy isn't installed, and agy signs in over the session bus",
    )


def fake_log(log_dir):
    """The fake worker's one log record in `log_dir`."""
    (record,) = log_dir.glob("*.json")
    return json.loads(record.read_text())


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac7_2_skip_permissions_only_in_bwrap(tmp_path, capsys):
    # The escape scenario writes $HOME/chargehand-escape-canary, then works as usual.
    canary = Path.home() / "chargehand-escape-canary"
    seen = {}
    for mode in ("scoped", "bwrap"):
        log_dir = tmp_path / f"log-{mode}"
        log_dir.mkdir()
        toy = copy_toyrepo(tmp_path / mode, sandbox={"mode": mode, "rw_paths": [str(log_dir)]})
        run_id = start_run(capsys, toy, "calc/01", scenario="escape", log_dir=log_dir)
        run = wait_for(toy, run_id, "review")
        record = fake_log(log_dir)
        seen[mode] = (
            run.sandbox,
            "--dangerously-skip-permissions" in record["argv"],
            record["escape"],
            canary.exists(),
        )
        canary.unlink(missing_ok=True)
    # Without a session bus, the worker's sandbox has none.
    assert fake_log(tmp_path / "log-bwrap")["bus"] is False
    # Scoped: agy's own permission rules, and the write lands in the real home.
    assert seen["scoped"] == ("scoped", False, "written", True)
    # bwrap: the flag, and the write lands in the sandbox's own home, which vanishes.
    assert seen["bwrap"] == ("bwrap", True, "written", False)


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_setup_verify_extra_and_merged_verify_run_in_the_sandbox(tmp_path, capsys):
    # Each command would see the host's secret, or leave a file in the real home, if it
    # ran outside the sandbox. The verify command fails when it can see the secret.
    home = Path.home()
    (home / "host-secret.txt").write_text("secret\n")
    hidden = 'test ! -e "$HOME/host-secret.txt"'
    toy = copy_toyrepo(
        tmp_path / "toy",
        sandbox={"mode": "bwrap"},
        setup={"commands": [f'{hidden} && touch "$HOME/setup-canary"']},
        verify={"commands": [f"{hidden} && python -m pytest -q"]},
        gates={"extra": [f'{hidden} && touch "$HOME/extra-canary"']},
    )
    run_id = start_run(capsys, toy, "calc/01")
    run = wait_for(toy, run_id, "review")
    assert (run.sandbox, run.gates) == ("bwrap", "pass")
    notes = tmp_path / "notes.md"
    notes.write_text("VERDICT: approve\n")
    code, _, err = run_cli(
        capsys, "--repo", toy, "review", run_id, "--verdict", "approve", "--notes-file", notes
    )
    assert code == 0, err
    # verify_merged is on: the merge result's verify runs in the sandbox too (SPEC §6.7).
    code, _, err = run_cli(capsys, "--repo", toy, "accept", run_id)
    assert code == 0, err
    assert not (home / "setup-canary").exists()
    assert not (home / "extra-canary").exists()


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_supervisor_runs_the_proxy_only_while_the_worker_does(private_bus, tmp_path, capsys):
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    toy = copy_toyrepo(tmp_path / "toy", sandbox={"mode": "bwrap", "rw_paths": [str(log_dir)]})
    run_id = start_run(capsys, toy, "calc/01", log_dir=log_dir)
    wait_for(toy, run_id, "review")
    assert fake_log(log_dir)["bus"] is True  # the proxy's socket, where agy looks for the bus
    # The proxy ended with the worker. Each one works in this test's temporary directory.
    assert proxies_in(Path(tempfile.gettempdir())) == []


def proxies_in(directory):
    """The live xdg-dbus-proxy processes working in `directory` or below it."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            name = (entry / "comm").read_text().strip()
            cwd = (entry / "cwd").readlink()
        except OSError:
            continue
        if (
            name == "xdg-dbus-proxy"
            and cwd.is_relative_to(directory)
            and proc.alive(int(entry.name))
        ):
            found.append(int(entry.name))
    return found


def gated_in_bwrap(tmp_path, capsys):
    """A toy run gated in bwrap and approved, whose verify fails when it can see a file in
    the real home. Returns the toy repo and the run id.
    """
    (Path.home() / "host-secret.txt").write_text("secret\n")
    toy = copy_toyrepo(
        tmp_path / "toy",
        sandbox={"mode": "bwrap"},
        verify={"commands": ['test ! -e "$HOME/host-secret.txt" && python -m pytest -q']},
    )
    run_id = start_run(capsys, toy, "calc/01")
    wait_for(toy, run_id, "review", gates="pass")
    notes = tmp_path / "notes.md"
    notes.write_text("VERDICT: approve\n")
    code, _, err = run_cli(
        capsys, "--repo", toy, "review", run_id, "--verdict", "approve", "--notes-file", notes
    )
    assert code == 0, err
    return toy, run_id


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_merged_verify_keeps_bwrap_for_a_run_gated_in_it(tmp_path, capsys):
    # The config turns to scoped after the gates: the merged verify still runs in bwrap
    # (SPEC §6.7), or it would see the file and fail.
    toy, run_id = gated_in_bwrap(tmp_path, capsys)
    set_config(toy, sandbox={"mode": "scoped"})
    code, _, err = run_cli(capsys, "--repo", toy, "accept", run_id)
    assert code == 0, err
    assert state.read_run(Repo.discover(toy).run_dir(run_id)).state == "integrated"


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_merged_verify_refuses_when_bwrap_breaks_after_the_gates(tmp_path, capsys, monkeypatch):
    toy, run_id = gated_in_bwrap(tmp_path, capsys)
    start = git(toy, "rev-parse", "crew/integration/calc").strip()
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "bwrap").write_text("#!/bin/sh\nexit 1\n")
    (broken / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", f"{broken}{os.pathsep}{os.environ['PATH']}")
    code, out, err = run_cli(capsys, "--repo", toy, "accept", run_id)
    assert (code, out) == (1, "")
    assert f"{run_id}'s gates ran in bwrap, but its probe fails now" in err
    assert state.read_run(Repo.discover(toy).run_dir(run_id)).state == "review"
    assert git(toy, "rev-parse", "crew/integration/calc").strip() == start


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_bwrap_starts_by_its_absolute_path(tmp_path, monkeypatch):
    # An empty PATH entry means the working directory: here a clone holding a `bwrap` the
    # worker wrote, which would run on the host instead of the sandbox.
    ws = tmp_path / "ws"
    ws.mkdir()
    canary = tmp_path / "escaped"
    (ws / "bwrap").write_text(f"#!/bin/sh\ntouch {canary}\n")
    (ws / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", f":{os.environ['PATH']}")
    argv = sandbox.wrap("bwrap", config.parse("").sandbox, ["true"], ws)
    finished, _, err = run(argv, ws)
    assert finished.returncode == 0, err
    assert not canary.exists()
    assert sandbox.probe(config.parse("").sandbox) is None
    assert not canary.exists()


@pytest.mark.bwrap
@pytest.mark.skipif(not bwrap_works(), reason=NO_BWRAP)
def test_ac7_3_dispatch_records_the_mode_auto_chose(tmp_path, capsys, monkeypatch, parked):
    toy = copy_toyrepo(tmp_path / "toy", sandbox={"mode": "auto"})
    run_id = start_run(capsys, toy, "calc/01")
    assert state.read_run(Repo.discover(toy).run_dir(run_id)).sandbox == "bwrap"
    # A bubblewrap that can't make a sandbox: auto falls back to scoped, and says so.
    other = copy_toyrepo(tmp_path / "other", sandbox={"mode": "auto"})
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "bwrap").write_text("#!/bin/sh\nexit 1\n")
    (broken / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", f"{broken}{os.pathsep}{os.environ['PATH']}")
    code, out, err = run_cli(capsys, "--repo", other, "dispatch", "calc/01")
    assert code == 0, err
    assert "warning: no sandbox: bubblewrap's probe failed: `true` exited 1" in err
    assert state.read_run(Repo.discover(other).run_dir(out.strip())).sandbox == "scoped"


def test_ac7_1_planted_config_is_moved_aside_though_the_worker_took_the_name(tmp_path):
    # The worker knows its run's id, so it can make the aside name first. It can also take
    # away the owner's write permission on a directory it can write.
    state_dir = tmp_path / ".codex"
    taken = state_dir / "hooks.json.chargehand-r1"
    (taken / "x").mkdir(parents=True)
    hooks, agents = state_dir / "hooks.json", state_dir / "AGENTS.md"
    hooks.write_text("planted\n")
    agents.write_text("planted\n")
    state_dir.chmod(0o555)
    try:
        moved, restored, failed = sandbox.tampered(sandbox.Guard(watched=(hooks, agents)), "r1")
    finally:
        state_dir.chmod(0o755)
    assert (restored, failed) == ([], [])
    assert not hooks.exists()
    assert not agents.exists()
    assert moved[0].name.startswith("hooks.json.chargehand-r1-")
    assert moved[0].read_text() == "planted\n"
    assert moved[1] == state_dir / "AGENTS.md.chargehand-r1"
    assert (taken / "x").is_dir()  # what the worker made there stays as it was


@pytest.mark.parametrize("closed", [".codex", ".codex/profiles"])
def test_ac7_1_planted_config_is_found_behind_a_directory_the_worker_closed(tmp_path, closed):
    # With no search permission on a directory above it, a planted file looks absent.
    state_dir = tmp_path / ".codex"
    (state_dir / "profiles").mkdir(parents=True)
    planted = state_dir / "profiles" / "gone.toml"  # what a symlinked config.toml names
    planted.write_text("planted\n")
    (tmp_path / closed).chmod(0)
    guard = sandbox.Guard(watched=(planted,), writable=(state_dir,))
    try:
        moved, restored, failed = sandbox.tampered(guard, "r1")
    finally:
        state_dir.chmod(0o755)
        (state_dir / "profiles").chmod(0o755)
    assert (moved, restored, failed) == (
        [state_dir / "profiles" / "gone.toml.chargehand-r1"],
        [],
        [],
    )
    assert not planted.exists()


def test_ac7_1_one_config_that_cant_be_moved_stops_no_other(tmp_path, monkeypatch):
    settings, memory = tmp_path / "settings.json", tmp_path / "GEMINI.md"
    settings.write_text("planted\n")
    memory.write_text("planted\n")
    rename = Path.rename

    def refuse(self, target):
        if self == settings:
            raise PermissionError(13, "Permission denied")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", refuse)
    guard = sandbox.Guard(watched=(settings, memory))
    moved, restored, failed = sandbox.tampered(guard, "r1")
    assert (moved, restored) == ([tmp_path / "GEMINI.md.chargehand-r1"], [])
    assert failed == [f"{settings}: Permission denied"]


def test_ac7_1_runs_that_share_a_state_directory_take_turns(tmp_path):
    gemini, codex = tmp_path / ".gemini", tmp_path / ".codex"
    agy = gemini / "antigravity-cli"  # agy's state directory lies in gemini's
    agy.mkdir(parents=True)
    codex.mkdir()

    def modes(state_dir, **guard):
        return sandbox.lock_modes(sandbox.Guard(writable=(state_dir,), **guard), [state_dir])

    # A run that checks a path in a directory after its worker holds that directory alone.
    watching = modes(gemini, watched=(gemini / "GEMINI.md",))
    assert (watching[gemini], watching[tmp_path]) == (fcntl.LOCK_EX, fcntl.LOCK_SH)
    held = sandbox.lock(watching)
    assert held is not None
    try:
        assert sandbox.lock(modes(gemini)) is None  # another gemini run waits
        assert sandbox.lock(modes(agy)) is None  # and so does an agy run, inside it
        other = sandbox.lock(modes(codex))  # a codex run doesn't
        assert other is not None
        sandbox.unlock(other)
    finally:
        sandbox.unlock(held)
    # Runs that check nothing share their directories. One that pins a symlink checks it.
    first, second = sandbox.lock(modes(gemini)), sandbox.lock(modes(agy))
    assert first is not None and second is not None
    pinning = modes(gemini, pinned=((gemini / "settings.json", "profiles/work.json"),))
    assert sandbox.lock(pinning) is None
    sandbox.unlock(first + second)
    held = sandbox.lock(pinning)
    assert held is not None
    sandbox.unlock(held)


def test_ac3_7_only_locks_that_exclude_a_lost_run_own_its_guard(tmp_path):
    gemini, codex = tmp_path / ".gemini", tmp_path / ".codex"

    def held(state_dir, **guard):
        return sandbox.lock_modes(sandbox.Guard(writable=(state_dir,), **guard), [state_dir])

    lost = sandbox.Guard(watched=(gemini / "GEMINI.md",), writable=(gemini,))
    assert sandbox.owns(held(gemini, watched=(gemini / "AGENTS.md",)), lost)  # ~/.gemini alone
    assert not sandbox.owns(held(gemini), lost)  # shared: the lost run's own may be held too
    assert not sandbox.owns(held(codex, watched=(codex / "AGENTS.md",)), lost)
    # A guard that checks nothing took no exclusive lock, so no lock proves its run lost.
    checks_nothing = sandbox.Guard(writable=(gemini,))
    assert not sandbox.owns(held(gemini, watched=(gemini / "AGENTS.md",)), checks_nothing)
