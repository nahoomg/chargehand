"""The live view: `chargehand ui`, its snapshot and the lead's activity log (F13, ADR 0005)."""

import hashlib
import http.client
import json
import os
import re
import signal
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from support import make_repo, new_run, run_cli

from chargehand import config, lead, notes, paths, state, ui, view
from chargehand.paths import Repo

SECRET = "sk-ant-api03-" + "x" * 30
NOW = datetime(2027, 1, 20, 9, 30, tzinfo=UTC)


@pytest.fixture
def repo(tmp_path):
    root = make_repo(tmp_path / "shop repo")
    issues = root / ".scratch" / "shop" / "issues"
    issues.mkdir(parents=True)
    (issues / "01-cart.md").write_text("# 01: Cart\n")
    (issues / "02-tax.md").write_text("# 02: Tax\n\n**Blocked by:** 01\n")
    found = Repo.discover(root)
    found.state_root.mkdir(parents=True)
    return found


def add_run(repo: Repo, run_id: str = "shop-01-a1", **fields) -> Path:
    with state.locked(repo):
        run_dir = state.create_run(repo, new_run(run_id))
    run = state.read_run(run_dir)
    for key, value in fields.items():
        setattr(run, key, value)
    state.write_json(run_dir / paths.RUN_JSON, run.to_json())
    return run_dir


@pytest.fixture
def server(repo):
    app = ui.App(repo, config.load(repo.root))
    srv = ui.Server(app)
    srv.start()
    yield srv
    srv.stop()


def request(srv, method, path, *, token=True, host=None, headers=None, body=None):
    conn = http.client.HTTPConnection(ui.HOST, srv.port, timeout=5)
    sent = {"Host": host or f"{ui.HOST}:{srv.port}", **(headers or {})}
    if token:
        sent["Authorization"] = f"Bearer {srv.app.token}"
    conn.request(method, path, body=body, headers=sent)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, response.headers, data


def tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        digest.update(str(path.relative_to(root)).encode())
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def test_ac13_1_ui_binds_loopback_and_prints_one_url(repo, capsys):
    # The server exits 0 on SIGTERM (AC13.8) and printed only the URL on stdout.
    timer = threading.Timer(1.0, os.kill, (os.getpid(), signal.SIGTERM))
    timer.start()
    started = time.monotonic()
    code, out, _ = run_cli(capsys, "--repo", repo.root, "ui", "--no-open")
    timer.join()
    assert code == 0
    assert time.monotonic() - started < 4
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+/#t=[0-9a-f]{32}\n", out)
    srv = ui.Server(ui.App(repo, config.load(repo.root)))
    try:
        assert srv.httpd.server_address[0] == "127.0.0.1"
    finally:
        srv.httpd.server_close()
    code, _, err = run_cli(capsys, "--repo", repo.root, "ui", "--host", "0.0.0.0")  # noqa: S104
    assert code == 2 and "--host" in err


def test_ac13_2_ui_refuses_wrong_host_origin_token_method_and_path(server):
    assert request(server, "GET", "/api/snapshot")[0] == 200
    assert request(server, "GET", "/api/snapshot", token=False)[0] == 403
    assert request(server, "GET", "/api/snapshot", host="evil.example:80")[0] == 403
    origin = {"Origin": "http://evil.example"}
    assert request(server, "GET", "/api/snapshot", headers=origin)[0] == 403
    assert request(server, "GET", "/text", token=False)[0] == 403
    assert request(server, "DELETE", "/api/snapshot")[0] == 405
    assert request(server, "POST", "/api/snapshot")[0] == 405
    assert request(server, "GET", "/../pyproject.toml")[0] == 404
    assert request(server, "GET", "/ui.py")[0] == 404
    assert request(server, "GET", "/api/brief/shop-01-a1")[0] == 404  # no --show-prompts
    # The page itself needs no token, and carries the security headers.
    status, headers, body = request(server, "GET", "/", token=False)
    assert status == 200 and b"Chargehand" in body
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"
    # The session route trades the token for a cookie that then reads the snapshot.
    status, headers, _ = request(server, "POST", "/api/session")
    assert status == 204
    cookie = headers["Set-Cookie"].split(";")[0]
    assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
    status, _, _ = request(server, "GET", "/api/snapshot", token=False, headers={"Cookie": cookie})
    assert status == 200
    assert request(server, "POST", "/api/session", token=False)[0] == 403
    bad = {"Cookie": "chargehand_ui=" + "0" * 32}
    assert request(server, "GET", "/api/snapshot", token=False, headers=bad)[0] == 403
    assert request(server, "GET", f"/text?t={server.app.token}", token=False)[0] == 200


def test_ac13_2_serves_every_module_the_page_imports():
    # The page is split into ES modules; one missing from STATIC would 404 and blank the view.
    static = Path(ui.__file__).parent / "ui_static"
    wanted = {"app.js"}
    for script in static.glob("*.js"):
        wanted |= set(re.findall(r'^import .* from "\./([\w.-]+)";$', script.read_text(), re.M))
    assert wanted <= set(ui.STATIC)
    assert {p.name for p in static.iterdir()} == set(ui.STATIC)


def test_ac13_15_no_style_animates_without_end():
    # One endless animation, however small, repaints the page at the screen's full rate.
    css = (Path(ui.__file__).parent / "ui_static" / "style.css").read_text()
    endless = re.findall(r"animation[\w-]*:[^;}]*infinite[^;}]*", css)
    assert [rule for rule in endless if "steps(" not in rule] == []


def test_ac13_3_ui_writes_nothing_and_marks_no_run_lost(repo):
    # An active run with no supervisor: `status` would mark it lost, the view must not.
    run_dir = add_run(repo, state="running", started_at="2027-01-20T09:12:05Z")
    (run_dir / paths.EVENTS).write_text('{"event": "step_update"}\n')
    before = tree_hash(repo.state_root)
    srv = ui.Server(ui.App(repo, config.load(repo.root), show_prompts=True, show_output=True))
    srv.start()
    try:
        for path in (
            "/",
            "/app.js",
            "/scene.js",
            "/icons.js",
            "/style.css",
            "/favicon.svg",
            "/api/snapshot",
            "/text",
            "/api/brief/shop-01-a1",
        ):
            assert request(srv, "GET", path)[0] in (200, 404)
        assert request(srv, "POST", "/api/session")[0] == 204
        _, _, body = request(srv, "GET", "/api/snapshot")
    finally:
        srv.stop()
    assert tree_hash(repo.state_root) == before
    snap = json.loads(body)
    assert snap["runs"][0]["state"] == "running"
    assert snap["runs"][0]["supervisor"] == "gone"
    assert state.read_run(run_dir).state == "running"


def test_ac13_4_snapshot_holds_no_prompts_logs_paths_or_pids(repo):
    run_dir = add_run(
        repo,
        state="running",
        supervisor_pid=424242,
        worker_pgid=434343,
        detail=f"failed in {repo.state_root}/runs/x",
    )
    for name in (paths.BRIEF, paths.NOTE, paths.FEEDBACK, paths.REVIEW_NOTES, paths.STDERR):
        (run_dir / name).write_text(f"PRIVATE-{name} {SECRET}\n")
    event = {"event": "step_update", "step_update": {"tool_name": "edit", "text": "PRIVATE-out"}}
    (run_dir / paths.EVENTS).write_text(json.dumps(event) + "\n")
    text = json.dumps(view.snapshot(repo, config.load(repo.root), now=NOW))
    assert "PRIVATE" not in text
    assert SECRET not in text
    assert str(repo.state_root) not in text
    assert str(repo.root) not in text
    assert str(Path.home()) not in text
    assert "424242" not in text and "434343" not in text
    snap = json.loads(text)
    assert snap["runs"][0]["last_line"] == {"kind": "step_update", "step": "edit", "text": None}
    assert snap["runs"][0]["detail"] == "failed in <state>/runs/x"
    assert snap["repo"] == "shop repo"


def test_ac13_4_snapshot_names_each_agents_product_not_its_program(repo):
    (repo.root / "chargehand.toml").write_text(
        "[agents.cursor]\n"
        'kind = "command"\n'
        'binary = "/opt/tools/cursor-agent"\n'
        'args = ["-p", "{prompt_file}"]\n'
        "\n[agents.mine]\n"
        'kind = "command"\n'
        'binary = "/opt/tools/my-runner"\n'
        'args = ["{prompt_file}"]\n'
        "\n[agents.codex]\n"
        'kind = "codex"\n'
    )
    text = json.dumps(view.snapshot(repo, config.load(repo.root), now=NOW))
    products = {a["name"]: a["product"] for a in json.loads(text)["agents"]}
    assert products == {"cursor": "cursor", "mine": "command", "codex": "codex"}
    assert "/opt/tools" not in text


def test_ac13_5_redactor_masks_secrets_and_paths(repo):
    redact = view.Redactor.for_repo(repo)
    samples = [
        SECRET,
        "AIza" + "B" * 35,
        "ghp_" + "c" * 36,
        "github_pat_" + "d" * 30,
        "xoxb-1234567890-abc",
        "AKIA" + "E" * 16,
    ]
    for secret in samples:
        assert secret not in redact(f"token {secret} here")
    assert redact("OPENAI_API_KEY=abc123 rest") == "OPENAI_API_KEY=[redacted] rest"
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----"
    assert "MIIE" not in redact(pem, one_line=False)
    assert redact(f"{repo.root}/src/a.py") == "<repo>/src/a.py"
    assert redact(f"{Path.home()}/x") == "~/x"
    assert redact("/home/someone/y") == "~/y"
    assert redact("bell\x07 and\nnewline") == "bell and newline"
    # With show_output, the worker's text arrives, redacted.
    run_dir = add_run(repo, state="running")
    line = {"type": "item.completed", "item": {"type": "agent_message", "text": f"key {SECRET}"}}
    (run_dir / paths.EVENTS).write_text(json.dumps(line) + "\n")
    snap = view.snapshot(repo, config.load(repo.root), show_output=True, now=NOW)
    shown = snap["runs"][0]["last_line"]
    assert shown == {"kind": "item.completed", "step": "agent_message", "text": "key [redacted]"}
    (run_dir / paths.BRIEF).write_text(f"brief from {repo.root} with {SECRET}\n")
    brief = view.brief(repo, "shop-01-a1")
    assert "<repo>" in brief and SECRET not in brief
    assert view.brief(repo, "shop-09-a1") is None


def test_ac13_6_stream_sends_a_snapshot_after_a_state_change(repo, server):
    conn = http.client.HTTPConnection(ui.HOST, server.port, timeout=5)
    conn.request(
        "GET",
        "/api/stream",
        headers={"Host": f"{ui.HOST}:{server.port}", "Authorization": f"Bearer {server.app.token}"},
    )
    response = conn.getresponse()
    assert response.status == 200
    assert response.headers["Content-Type"] == "text/event-stream"

    def next_snapshot() -> dict:
        while True:
            line = response.fp.readline().decode()
            if line.startswith("data: "):
                return json.loads(line[6:])

    assert next_snapshot()["runs"] == []
    started = time.monotonic()
    add_run(repo)
    while True:
        snap = next_snapshot()
        if snap["runs"]:
            break
    assert time.monotonic() - started < 1.5
    assert snap["runs"][0]["run"] == "shop-01-a1"
    conn.close()


def entry(cmd: str, seconds_ago: float, **fields) -> dict:
    at = (NOW - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"at": at, "lead": "claude", "cmd": cmd, **fields}


@pytest.mark.parametrize(
    ("entries", "runs", "ready", "expected"),
    [
        ([entry("dispatch", 3, ticket="shop/01")], {}, 1, ("dispatching", False)),
        ([entry("dispatch", 30)], {}, 0, ("idle", False)),
        ([entry("wait", 120)], {"shop-01-a1": "running"}, 0, ("waiting", False)),
        ([entry("wait", 9), entry("wait-end", 2)], {"a": "running"}, 0, ("waiting", True)),
        (
            [entry("show", 20, run="shop-01-a1", view="diff")],
            {"shop-01-a1": "review"},
            0,
            ("reviewing", False),
        ),
        ([entry("accept", 2, run="shop-01-a1")], {}, 0, ("accepting", False)),
        ([entry("reject", 2, run="shop-01-a1")], {}, 0, ("rejecting", False)),
        ([entry("frontier", 5)], {}, 2, ("planning", False)),
        ([], {}, 2, ("planning", True)),
        ([], {"shop-01-a1": "review"}, 0, ("reviewing", True)),
        ([], {}, 0, ("idle", False)),
    ],
)
def test_ac13_7_lead_state_follows_the_rules(entries, runs, ready, expected):
    found = lead.derive(entries, runs, ready, NOW)
    assert (found["state"], found["inferred"]) == expected


def test_ac13_7_cli_logs_lead_commands(repo, capsys, monkeypatch):
    monkeypatch.setenv("CHARGEHAND_LEAD", "claude")
    assert run_cli(capsys, "--repo", repo.root, "tickets")[0] == 0
    assert run_cli(capsys, "--repo", repo.root, "show", "shop-01-a1", "--diff")[0] != 0
    assert run_cli(capsys, "--repo", repo.root, "wait", "--timeout", "1s")[0] == 0
    entries = lead.read_tail(repo.state_root)
    assert [e["cmd"] for e in entries] == ["tickets", "show", "wait", "wait-end"]
    assert entries[1] == {**entries[1], "run": "shop-01-a1", "view": "diff", "ok": False}
    assert {e["lead"] for e in entries} == {"claude"}
    monkeypatch.setenv("CHARGEHAND_LEAD", "Bad Name!")
    assert lead.name() == "other"


def test_ac13_7_lead_log_needs_a_state_root(tmp_path, capsys):
    root = make_repo(tmp_path / "fresh")
    assert run_cli(capsys, "--repo", root, "tickets")[0] == 0
    assert not Repo.discover(root).state_root.exists()


def test_ac13_9_text_page_lists_the_runs(repo, server):
    add_run(repo, state="running", worker_summary="<b>bold</b>")
    server.app.hub.refresh()
    status, headers, body = request(server, "GET", "/text")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    page = body.decode()
    assert "shop-01-a1" in page and "running" in page
    assert "<b>bold</b>" not in page and "&lt;b&gt;bold&lt;/b&gt;" in page
    assert "<script" not in page


def post_note(srv, body, **kw):
    headers = {"Content-Type": "application/json", **kw.pop("headers", {})}
    return request(srv, "POST", "/api/notes", body=body, headers=headers, **kw)


def test_ac13_10_notes_route_stores_a_note_and_refuses_the_rest(repo, server):
    status, _, data = post_note(server, json.dumps({"text": f"  Please do 02 next {SECRET} "}))
    assert status == 201
    note_id = json.loads(data)["id"]
    stored = json.loads((repo.state_root / "notes" / f"{note_id}.json").read_text())
    assert (stored["text"], stored["status"]) == (f"Please do 02 next {SECRET}", "waiting")
    snap = json.loads(request(server, "GET", "/api/snapshot")[2])
    assert snap["notes"][0]["id"] == note_id and SECRET not in json.dumps(snap)
    # No token, another site, a form body, bad JSON, an empty or a huge note: refused.
    assert post_note(server, '{"text": "x"}', token=False)[0] == 403
    evil = {"Origin": "http://evil.example"}
    assert post_note(server, '{"text": "x"}', headers=evil)[0] == 403
    form = {"Content-Type": "application/x-www-form-urlencoded"}
    assert request(server, "POST", "/api/notes", body="text=x", headers=form)[0] == 415
    assert post_note(server, "{nope")[0] == 400
    assert post_note(server, '{"text": "   "}')[0] == 422
    assert post_note(server, json.dumps({"text": "x" * 20000}))[0] == 413
    assert len(list((repo.state_root / "notes").iterdir())) == 1


def test_ac13_11_notes_take_hands_over_waiting_notes_once(repo, capsys, monkeypatch):
    monkeypatch.setenv("CHARGEHAND_LEAD", "claude")
    notes.add(repo, "Ship the cart first")
    code, out, _ = run_cli(capsys, "--repo", repo.root, "notes", "--take", "--json")
    assert code == 0
    (taken,) = json.loads(out)["notes"]
    assert (taken["text"], taken["status"]) == ("Ship the cart first", "read")
    assert json.loads(run_cli(capsys, "--repo", repo.root, "notes", "--take", "--json")[1]) == {
        "notes": []
    }
    code, out, _ = run_cli(capsys, "--repo", repo.root, "notes")
    assert code == 0 and "read" in out
    entries = lead.read_tail(repo.state_root)
    assert entries[0]["view"] == "take"
    now = datetime.now(UTC)
    assert lead.derive(entries[:1], {}, 0, now)["state"] == "reading"


def hook_event(hook: str, tool: str | None = None, **given) -> dict:
    event: dict = {"hook_event_name": hook}
    if tool is not None:
        event |= {"tool_name": tool, "tool_input": given}
    return event


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (hook_event("UserPromptSubmit", prompt="my secret plan"), "Thinking…"),
        (hook_event("Stop"), "Waiting for you"),
        (
            hook_event(
                "PostToolUse",
                "TodoWrite",
                todos=[
                    {"content": "Plan", "activeForm": "Planning", "status": "completed"},
                    {
                        "content": "Build",
                        "activeForm": "Building the parser",
                        "status": "in_progress",
                    },
                ],
            ),
            "Building the parser",
        ),
        (hook_event("PostToolUse", "TodoWrite", todos=[{"status": "completed"}]), None),
        (hook_event("PostToolUse", "Bash", command="ls"), None),  # output is never read
        (hook_event("PreToolUse", "TodoWrite", todos=[]), None),
        (
            hook_event("PreToolUse", "Edit", file_path="/home/me/app/src/scene.js"),
            "Editing scene.js",
        ),
        (hook_event("PreToolUse", "Write", file_path="docs/SPEC.md"), "Writing SPEC.md"),
        (hook_event("PreToolUse", "Read", file_path="/etc/x/SPEC.md"), "Reading SPEC.md"),
        (hook_event("PreToolUse", "Grep", pattern="password"), "Searching the code"),
        (
            hook_event("PreToolUse", "Bash", command="make check 2>&1 | tail -3"),
            "Running make check",
        ),
        (
            hook_event("PreToolUse", "Bash", command="cd /repo && uv run pytest -q"),
            "Running uv run",
        ),
        (
            hook_event("PreToolUse", "Bash", command="TOKEN=abc curl -H x https://e/"),
            "Running curl",
        ),
        (hook_event("PreToolUse", "Bash", command="'$(evil)' --flag"), "Running a command"),
        (hook_event("PreToolUse", "mcp__github__create_issue"), "Using create issue"),
        (hook_event("Notification"), None),
        ("not an event", None),
    ],
)
def test_ac13_12_activity_phrase_from_hook_events(event, expected):
    assert lead.phrase(event) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Building the parser", "Building the parser"),
        ("Using sk-ant-api03-abcdefGHIJ123456 now", "Using ••• now"),
        ("Fixing ghp_0123456789abcdefABCDEF", "Fixing •••"),
        ("Setting API_KEY=hunter2 and moving on", "Setting ••• and moving on"),
        ("Hash 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08", "Hash •••"),
        ("Testing test_ac13_7_lead_state_follows_the_rules", None),  # a long name isn't a key
        ("a\nb\tc\x1b[31m", "a b c [31m"),
        ("x" * 80, "x" * 59 + "…"),
    ],
)
def test_ac13_12_activity_text_is_short_and_redacted(text, expected):
    assert lead.clean(text) == (text if expected is None else expected)


def test_ac13_12_activity_shows_while_fresh_and_keeps_the_state(repo):
    entries = [
        entry("wait", 300, run=None),
        entry("activity", 30, text="Running make check"),
    ]
    found = lead.derive(entries, {"shop-01-a1": "running"}, 0, NOW)
    assert (found["state"], found["inferred"]) == ("waiting", False)  # activity lines don't count
    assert found["activity"] == "Running make check"
    stale = [entry("activity", lead.ACTIVITY_FOR + 1, text="Running make check")]
    assert "activity" not in lead.derive(stale, {}, 2, NOW)


def test_ac13_12_activity_command_logs_and_never_fails(repo, capsys, monkeypatch):
    def send(stdin: str, *args) -> tuple[int, str]:
        monkeypatch.setattr("sys.stdin", __import__("io").StringIO(stdin))
        code, out, err = run_cli(capsys, *args, "activity")
        assert (out, err) == ("", "")
        return code

    event = hook_event("PreToolUse", "Bash", command="make check")
    assert send(json.dumps({**event, "cwd": str(repo.root)})) == 0
    assert send("not json") == 0
    assert send(json.dumps(hook_event("Stop")), "--repo", repo.root) == 0
    assert send(json.dumps({**event, "cwd": "/nonexistent/dir"})) == 0
    texts = [e.get("text") for e in lead.read_tail(repo.state_root) if e["cmd"] == "activity"]
    assert texts == ["Running make check", "Waiting for you"]


def test_ac13_12_snapshot_and_text_page_show_the_activity(repo, server):
    lead.log(repo, "activity", text="Building the parser")  # now: the server uses the clock
    snap = view.snapshot(repo, config.load(repo.root))
    assert snap["lead"]["activity"] == "Building the parser"
    server.app.hub.refresh()
    assert "Building the parser" in request(server, "GET", "/text")[2].decode()


def test_ac13_12_activity_follows_the_apps_task_list(repo, capsys, monkeypatch):
    """The Claude app's task list (`update_plan`) is the text beside its spinner."""

    def send(tool_input: dict, tool: str = lead.PLAN_TOOL) -> None:
        event = {"hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": tool_input}
        monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps(event)))
        assert run_cli(capsys, "--repo", repo.root, "activity")[0] == 0

    send({"items": [
        {"content": "Accept ticket 01 and dispatch the next", "status": "in_progress"},
        {"content": "Review run alarms-02-a1", "status": "pending"},
    ]})  # fmt: skip
    send({"advance": True})
    send({"start": 1})
    send({"done": [1]})  # nothing in progress: nothing new to show
    send(
        {"taskId": "3", "status": "in_progress", "activeForm": "Building the parser"}, "TaskUpdate"
    )
    texts = [e.get("text") for e in lead.read_tail(repo.state_root) if e["cmd"] == "activity"]
    assert texts == [
        "Accept ticket 01 and dispatch the next",
        "Review run alarms-02-a1",
        "Accept ticket 01 and dispatch the next",
        "Building the parser",
    ]
    pre = {"hook_event_name": "PreToolUse", "tool_name": lead.PLAN_TOOL, "tool_input": {}}
    assert lead.phrase(pre) is None
