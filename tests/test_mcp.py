"""F14: `chargehand mcp`, driven as a subprocess by a small fake MCP client over pipes."""

import json
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from support import cancel_active, copy_toyrepo, fake_env, make_repo

from chargehand import mcp, proc

PLAN = Path(__file__).parent / "fixtures" / "calc-plan.json"
REPLY = 60.0  # seconds a test waits for a response
LEGACY = "2025-06-18"
MODERN_META = {
    mcp.VERSION_KEY: mcp.MODERN_VERSION,
    mcp.CAPABILITIES_KEY: {},
    "io.modelcontextprotocol/clientInfo": {"name": "fake", "version": "0"},
}


class Client:
    """A fake MCP client: the server's stdin and stdout, one JSON-RPC message per line."""

    def __init__(self, *args: object, cwd: Path) -> None:
        argv = [sys.executable, "-m", "chargehand", "mcp", *map(str, args)]
        self.proc = subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.lines: list[bytes] = []  # every line the server wrote on stdout
        self.inbox: queue.Queue[dict | None] = queue.Queue()
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in iter(self.proc.stdout.readline, b""):
            self.lines.append(line)
            self.inbox.put(json.loads(line))
        self.inbox.put(None)

    def send(self, message: dict | bytes) -> None:
        data = message if isinstance(message, bytes) else json.dumps(message).encode()
        self.proc.stdin.write(data + b"\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict | None = None) -> int:
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        return self.next_id

    def receive(self, timeout: float = REPLY) -> dict | None:
        return self.inbox.get(timeout=timeout)

    def ask(self, method: str, params: dict | None = None, timeout: float = REPLY) -> dict:
        rid = self.request(method, params)
        message = self.receive(timeout)
        assert message is not None and message.get("id") == rid, message
        return message

    def initialize(self, version: str = LEGACY) -> dict:
        params = {
            "protocolVersion": version,
            "capabilities": {},
            "clientInfo": {"name": "fake", "version": "0"},
        }
        result = self.ask("initialize", params)["result"]
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def call(self, name: str, timeout: float = REPLY, **arguments: object) -> dict:
        return self.ask("tools/call", {"name": name, "arguments": arguments}, timeout)["result"]

    def close(self, timeout: float = 30.0) -> int:
        self.proc.stdin.close()
        return self.proc.wait(timeout=timeout)

    def stderr(self) -> str:
        return self.proc.stderr.read().decode()


@pytest.fixture
def client():
    """Start servers with `client(*args, cwd=...)`; each is ended when the test ends."""
    started: list[Client] = []

    def start(*args: object, cwd: Path) -> Client:
        started.append(Client(*args, cwd=cwd))
        return started[-1]

    yield start
    for each in started:
        if each.proc.poll() is None:
            each.proc.stdin.close()
            try:
                each.proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                each.proc.kill()
                each.proc.wait()
        each.proc.stdout.close()
        each.proc.stderr.close()


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy")


def cli_children(server: Client) -> list[int]:
    """The `chargehand ... --json <command>` children the server started and that still run."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        info = proc.info(int(entry.name))
        line = proc.command_line(int(entry.name)) or []
        alive = info is not None and info.state not in ("Z", "X")
        if alive and info.ppid == server.proc.pid and "--json" in line and "mcp" not in line:
            found.append(info.pid)
    return found


def test_ac14_1_speaks_both_protocol_eras_and_only_protocol_on_stdout(toy, client):
    server = client("--repo", toy, cwd=toy)
    result = server.initialize(LEGACY)
    assert result["protocolVersion"] == LEGACY
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "chargehand" and result["instructions"]
    assert server.initialize("1999-01-01")["protocolVersion"] == "2025-11-25"
    assert server.ask("ping")["result"] == {}

    discover = server.ask("server/discover", {"_meta": MODERN_META})["result"]
    assert discover["resultType"] == "complete"
    assert discover["supportedVersions"] == ["2026-07-28"]
    assert "tools" in discover["capabilities"]
    assert discover["_meta"][mcp.SERVER_INFO_KEY]["name"] == "chargehand"
    listed = server.ask("tools/list", {"_meta": MODERN_META})["result"]
    assert listed["resultType"] == "complete" and listed["cacheScope"] in ("public", "private")
    assert isinstance(listed["ttlMs"], int) and listed["tools"]
    wrong = {**MODERN_META, mcp.VERSION_KEY: "1900-01-01"}
    error = server.ask("tools/list", {"_meta": wrong})["error"]
    assert error["code"] == -32022 and error["data"]["requested"] == "1900-01-01"
    assert "2026-07-28" in error["data"]["supported"]
    assert server.ask("server/discover", {})["error"]["code"] == -32602

    server.send(b"{not json")
    assert server.receive()["error"]["code"] == -32700
    server.send({"id": 99, "method": "ping"})  # no "jsonrpc": "2.0"
    assert server.receive()["error"]["code"] == -32600
    assert server.ask("no/such/method")["error"]["code"] == -32601
    assert server.ask("tools/call", {"name": "nope", "arguments": {}})["error"]["code"] == -32602
    # Notifications are never answered: the next message is the ping's response.
    server.send({"jsonrpc": "2.0", "method": "notifications/whatever"})
    server.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}})
    assert server.ask("ping")["result"] == {}

    status = server.call("status")
    assert status["isError"] is False and status["structuredContent"]["slots_free"] == 2
    assert server.close() == 0
    for line in server.lines:  # stdout: JSON-RPC messages, one per line, and nothing else
        assert line.endswith(b"\n") and json.loads(line)["jsonrpc"] == "2.0"


def test_ac14_2_lists_exactly_the_lead_tools_with_closed_schemas(toy, client):
    server = client("--repo", toy, cwd=toy)
    server.initialize()
    tools = server.ask("tools/list")["result"]["tools"]
    names = [tool["name"] for tool in tools]
    assert names == [
        "tickets",
        "frontier",
        "status",
        "show",
        "dispatch",
        "wait",
        "run",
        "review",
        "accept",
        "reject",
        "cancel",
        "doctor",
        "usage",
        "models",
        "pick",
        "ask",
        "answer",
    ]
    for tool in tools:
        schema = tool["inputSchema"]
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert "repo" not in schema["properties"]
        assert tool["description"]
    doctor = next(tool for tool in tools if tool["name"] == "doctor")
    assert doctor["inputSchema"]["properties"] == {}  # no --live
    for forbidden in ("init", "clean", "mark-done", "push", "exec"):
        error = server.ask("tools/call", {"name": forbidden, "arguments": {}})["error"]
        assert error["code"] == -32602
    live = server.call("doctor", live=True)
    assert live["isError"] and live["structuredContent"]["exit_code"] == 2


def test_ac14_3_tools_run_the_cli_and_keep_its_exit_codes(toy, client, isolated_env):
    with fake_env("slow", seconds=60, plan=PLAN):
        server = client("--repo", toy, cwd=toy)
        server.initialize()
        try:
            ready = server.call("frontier", feature="calc")
            assert ready["isError"] is False
            assert [t["ticket"] for t in ready["structuredContent"]["result"]] == ["calc/01"]
            assert json.loads(ready["content"][0]["text"]) == ready["structuredContent"]

            note = "Keep sub() next to add().\nSecond line."
            started = server.call("dispatch", ticket="calc/01", note=note)
            assert started["isError"] is False, started
            run_id = started["structuredContent"]["run"]
            assert run_id == "calc-01-a1"
            brief = server.call("show", run=run_id, view="brief", max_lines=500)
            assert note in brief["structuredContent"]["text"]

            again = server.call("dispatch", ticket="calc/01")
            assert again["isError"] is True
            refused = again["structuredContent"]
            assert refused["exit_code"] == 4 and refused["meaning"] == "refused"
            assert refused["error"]

            missing = server.call("show", run="calc-09-a1")
            assert missing["isError"] and missing["structuredContent"]["exit_code"] == 1

            for bad in ({"run": 5}, {"run": "calc-01-a1", "extra": 1}, {"view": "diff"}):
                result = server.call("show", **bad)
                assert result["isError"] and result["structuredContent"]["exit_code"] == 2

            canceled = server.call("cancel", run=run_id)
            assert canceled["structuredContent"] == {"run": run_id, "state": "canceled"}
        finally:
            cancel_active(toy)
    assert server.close() == 0
    tmp = isolated_env / "tmp"
    assert not list(tmp.glob("chargehand-mcp-*"))  # the note's private file is gone


def test_ac14_4_wait_blocks_with_a_capped_timeout_while_the_server_answers(toy, client):
    assert "3600s" in mcp._wait_argv({"timeout_seconds": 10**6}, None)
    assert "540s" in mcp._wait_argv({}, None)
    run_argv = mcp._run_argv({"feature": "calc", "timeout_seconds": 10**6}, None)
    assert run_argv[run_argv.index("--timeout") + 1] == "3600s"

    with fake_env("slow", seconds=60, plan=PLAN):
        server = client("--repo", toy, cwd=toy)
        server.initialize()
        try:
            run_id = server.call("dispatch", ticket="calc/01")["structuredContent"]["run"]
            waiting = server.request(
                "tools/call", {"name": "wait", "arguments": {"timeout_seconds": 3}}
            )
            begun = time.monotonic()
            pong = server.ask("ping", timeout=2)  # answered while the wait blocks
            assert pong["result"] == {} and time.monotonic() - begun < 2
            message = server.receive()
            assert message["id"] == waiting
            timed_out = message["result"]
            assert timed_out["isError"] is True
            board = timed_out["structuredContent"]
            assert board["exit_code"] == 3 and board["meaning"] == "timeout"
            assert board["active"] == [run_id] and board["finished"] == []
        finally:
            cancel_active(toy)
    assert server.close() == 0


def test_ac14_4_run_returns_at_the_autopilots_decision_point(toy, client):
    with fake_env("ok", plan=PLAN):
        server = client("--repo", toy, cwd=toy)
        server.initialize()
        result = server.call("run", timeout=180, feature="calc", timeout_seconds=120)
        assert result["isError"] is False, result
        outcome = result["structuredContent"]
        assert outcome["stop"] == "review" and outcome["feature"] == "calc"
        assert outcome["review"][0]["run"] == "calc-01-a1"

        # The lead's side, all through the server: reject, run again, approve, accept.
        sent_back = server.call("reject", run="calc-01-a1", feedback="Name it sub, please.")
        assert sent_back["structuredContent"] == {"run": "calc-01-a1", "state": "changes_requested"}
        again = server.call("run", timeout=180, feature="calc", timeout_seconds=120)
        assert again["structuredContent"]["review"][0]["run"] == "calc-01-a2"
        brief = server.call("show", run="calc-01-a2", view="brief", max_lines=500)
        assert "Name it sub, please." in brief["structuredContent"]["text"]
        early = server.call("accept", run="calc-01-a2")
        assert early["isError"] and early["structuredContent"]["meaning"] == "refused"
        verdict = server.call("review", run="calc-01-a2", verdict="approve", notes="Looks right.")
        assert verdict["structuredContent"] == {
            "run": "calc-01-a2",
            "verdict": "approve",
            "reviewer": "claude",
        }
        merged = server.call("accept", run="calc-01-a2")["structuredContent"]
        assert merged["run"] == "calc-01-a2"
        assert merged["integration_branch"] == "crew/integration/calc"
        assert merged["integrated_sha"] and merged["log"]
    assert server.close() == 0


def test_ac14_5_cancel_stops_a_blocking_call_and_sends_no_response(toy, client):
    with fake_env("slow", seconds=60, plan=PLAN):
        server = client("--repo", toy, cwd=toy)
        server.initialize()
        try:
            run_id = server.call("dispatch", ticket="calc/01")["structuredContent"]["run"]
            waiting = server.request(
                "tools/call", {"name": "wait", "arguments": {"timeout_seconds": 600}}
            )
            deadline = time.monotonic() + 10
            while not cli_children(server) and time.monotonic() < deadline:
                time.sleep(0.05)
            children = cli_children(server)
            assert children, "the wait's child never started"
            server.send(
                {
                    "jsonrpc": "2.0",
                    "method": "notifications/cancelled",
                    "params": {"requestId": waiting, "reason": "test"},
                }
            )
            deadline = time.monotonic() + proc.CANCEL_POLL + proc.KILL_GRACE + 5
            while any(proc.alive(pid) for pid in children) and time.monotonic() < deadline:
                time.sleep(0.05)
            assert not any(proc.alive(pid) for pid in children)
            message = server.ask("ping")  # the next message is the ping's: nothing for the wait
            assert message["result"] == {}
            # The run it watched keeps going: only the wait was canceled.
            status = server.call("status")["structuredContent"]
            assert status["active"] == [run_id]
        finally:
            cancel_active(toy)
    assert server.close() == 0


@pytest.mark.parametrize("stop", ["eof", "sigterm"])
def test_ac14_5_closing_stdin_or_a_signal_cancels_calls_in_flight(toy, client, stop):
    with fake_env("slow", seconds=60, plan=PLAN):
        server = client("--repo", toy, cwd=toy)
        server.initialize()
        try:
            server.call("dispatch", ticket="calc/01")
            server.request("tools/call", {"name": "wait", "arguments": {"timeout_seconds": 600}})
            deadline = time.monotonic() + 10
            while not cli_children(server) and time.monotonic() < deadline:
                time.sleep(0.05)
            children = cli_children(server)
            assert children
            started = time.monotonic()
            if stop == "eof":
                assert server.close() == 0
            else:
                server.proc.send_signal(signal.SIGTERM)
                assert server.proc.wait(timeout=30) == 128 + signal.SIGTERM
            assert time.monotonic() - started < proc.CANCEL_POLL + proc.KILL_GRACE + 10
            assert not any(proc.alive(pid) for pid in children)
        finally:
            cancel_active(toy)


def test_ac14_6_serves_one_repository(tmp_path, toy, client):
    plain = tmp_path / "plain"
    plain.mkdir()
    server = client("--repo", plain, cwd=plain)
    assert server.proc.wait(timeout=30) == 1
    assert "chargehand:" in server.stderr()
    assert server.lines == []

    # Without --repo it serves the git top level of its working directory.
    sub = toy / "src"
    sub.mkdir(exist_ok=True)
    nested = client(cwd=sub)
    nested.initialize()
    ready = nested.call("frontier", feature="calc")["structuredContent"]["result"]
    assert ready[0]["path"].startswith("tickets/") or ready[0]["path"]
    other = make_repo(tmp_path / "other")
    for args in ({"feature": "--repo"}, {"feature": str(other)}):
        result = nested.call("frontier", **args)
        assert result["isError"] and result["structuredContent"]["exit_code"] == 2
    assert nested.close() == 0
    for tool in mcp.TOOLS:
        assert "repo" not in tool.properties


def test_ac14_6_no_string_argument_may_start_with_a_dash():
    for tool in mcp.TOOLS:
        for name, schema in tool.properties.items():
            if schema.get("type") == "string":
                with pytest.raises(mcp._BadArguments):
                    mcp._check({name: "-x"}, tool.schema(), "arguments")


def test_ac14_3_models_pick_and_dispatch_to_a_named_agent(toy, client):
    with fake_env("slow", seconds=60, plan=PLAN):
        server = client("--repo", toy, cwd=toy)
        server.initialize()
        try:
            listed = server.call("models")
            assert listed["isError"] is False, listed
            agents = listed["structuredContent"]["agents"]
            name = agents[0]["agent"]
            picked = server.call("pick", agent=name, effort="no-such-level")
            assert picked["isError"] and picked["structuredContent"]["exit_code"] == 2
            cleared = server.call("pick", agent=name, clear=True)
            assert cleared["isError"] is False, cleared
            assert cleared["structuredContent"]["agent"] == name
            nobody = server.call("dispatch", ticket="calc/01", agent="nobody")
            assert nobody["isError"] and nobody["structuredContent"]["exit_code"] != 0
            started = server.call("dispatch", ticket="calc/01", agent=name)
            assert started["isError"] is False, started
            assert started["structuredContent"]["run"] == "calc-01-a1"
        finally:
            cancel_active(toy)
    assert server.close() == 0


def test_ac11_8_ask_and_answer_tools(toy, client, tmp_path):
    (toy / "notes.txt").write_text("hand this over\n")
    with fake_env("ok"):
        server = client("--repo", toy, cwd=toy)
        server.initialize()
        started = server.call("ask", skill="code", task="Read the notes", inputs=["notes.txt"])
        assert started["isError"] is False, started
        ask_id = started["structuredContent"]["ask"]
        done = server.call("answer", ask=ask_id, wait=True, timeout_seconds=60)
        assert done["isError"] is False, done
        found = done["structuredContent"]
        assert (found["state"], found["agent"]) == ("done", "agy")
        assert Path(found["answer"]).read_text() == "Fake answer. Inputs: notes.txt."
        for bad in (
            {"skill": "code", "task": "-x"},
            {"skill": "code", "task": "x", "inputs": ["/home/u/.codex/auth.json"]},
            {"skill": "code", "task": "x", "inputs": ["docs/../../x"]},
            {"skill": "code", "task": "x", "inputs": ["~/.ssh/id_ed25519"]},
            {"ask": "../x"},
        ):
            name = "ask" if "skill" in bad else "answer"
            result = server.call(name, **bad)
            assert result["isError"] and result["structuredContent"]["exit_code"] == 2


def test_ac11_8_dispatch_takes_two_agents(toy, client, monkeypatch):
    assert mcp.TOOLS_BY_NAME["dispatch"].argv(
        {"ticket": "calc/01", "agents": ["agy", "claude"]}, lambda name, text: name
    ) == ["dispatch", "calc/01", "--agents", "agy,claude"]
