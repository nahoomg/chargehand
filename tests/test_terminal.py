"""A run's worker output as terminal lines (AC13.14, docs/UI-PLAN.md §5.9)."""

import json

import pytest
from support import make_repo, new_run
from test_ui import request

from chargehand import config, paths, state, terminal, ui
from chargehand.paths import Repo

SECRET = "sk-ant-api03-" + "a" * 40


@pytest.fixture
def repo(tmp_path):
    found = Repo.discover(make_repo(tmp_path / "shop repo"))
    found.state_root.mkdir(parents=True)
    return found


def add_run(repo: Repo, events: list[object], stderr: str = "", run_id="shop-01-a1"):
    with state.locked(repo):
        run_dir = state.create_run(repo, new_run(run_id))
    ws = run_dir / paths.WS
    text = "".join((e if isinstance(e, str) else json.dumps(e)) + "\n" for e in events)
    text = text.replace("{ws}", str(ws))
    (run_dir / paths.EVENTS).write_text(text)
    (run_dir / paths.STDERR).write_text(stderr)
    return run_dir


def agy_tool(name, state_, params, output=None, seconds=None):
    info = {"parameters": params, **({"output": output} if output is not None else {})}
    step = {"step_type": "tool", "state": state_, "tool_name": name, "tool_info": info}
    if seconds is not None:
        step["duration_seconds"] = seconds
    return {"event": "step_update", "step_update": step}


def say(text):
    return {
        "event": "step_update",
        "step_update": {"step_type": "agent_response", "text_delta": text},
    }


AGY = [
    {"event": "init"},
    agy_tool("run_command", "ACTIVE", {"CommandLine": "flutter test"}),
    agy_tool("run_command", "DONE", {"CommandLine": "flutter test"}, f"All passed {SECRET}", 3.2),
    agy_tool("read_file", "ACTIVE", {"Path": "{ws}/lib/main.dart"}),
    agy_tool("read_file", "DONE", {"Path": "{ws}/lib/main.dart"}, "11 lines", 0.2),
    say("Tests pass"),
    say("es now.\nNext I"),
    say(" commit."),
    {"event": "step_update", "step_update": {"step_type": "finish", "state": "DONE"}},
    {"event": "result", "result": {"status": "SUCCESS"}},
]


def kinds_and_text(found):
    return [(line["kind"], line["text"]) for line in found["lines"]]


def test_ac13_14_agy_events_become_terminal_lines(repo):
    add_run(repo, AGY, stderr=f"warning: slow {SECRET}\n")
    found = terminal.lines(repo, "shop-01-a1", show_output=True)
    shown = kinds_and_text(found)
    assert shown[:3] == [
        ("info", "● session started"),
        ("cmd", "$ flutter test"),
        ("out", shown[2][1]),
    ]
    assert shown[2][1].startswith("All passed") and SECRET not in json.dumps(found)
    assert ("done", "✓ run_command 3.2s") in shown
    assert ("file", "read lib/main.dart") in shown  # the clone's path is left out
    assert ("done", "✓ read_file 11 lines · 0.2s") in shown
    # The agent's words arrive a few at a time and read as whole lines.
    assert ("say", "Tests passes now.") in shown and ("say", "Next I commit.") in shown
    assert shown[-1][0] == "err" and shown[-1][1].startswith("warning: slow")
    assert ("info", "● result: SUCCESS") in shown


def test_ac13_14_without_show_output_only_steps_show(repo):
    add_run(repo, AGY, stderr="warning\n")
    found = terminal.lines(repo, "shop-01-a1")
    kinds = {line["kind"] for line in found["lines"]}
    assert kinds <= {"info", "cmd", "file", "tool", "done"}
    assert found["show_output"] is False and found["stderr_next"] == 0


def test_ac13_14_offsets_follow_a_running_worker(repo):
    run_dir = add_run(repo, AGY[:2])
    first = terminal.lines(repo, "shop-01-a1")
    assert len(first["lines"]) == 2
    with (run_dir / paths.EVENTS).open("a") as f:
        f.write(json.dumps(AGY[3]).replace("{ws}", str(run_dir / paths.WS)) + "\n")
        f.write('{"event": "init"')  # a line still being written
    after = terminal.lines(repo, "shop-01-a1", first["events_next"])
    assert kinds_and_text(after) == [("file", "read lib/main.dart")]
    again = terminal.lines(repo, "shop-01-a1", after["events_next"])
    assert again["lines"] == [] and again["events_next"] == after["events_next"]


def test_ac13_14_codex_and_claude_events(repo):
    codex = [
        {"type": "item.started", "item": {"type": "command_execution", "command": "pytest -q"}},
        {
            "type": "item.completed",
            "item": {"type": "file_change", "changes": [{"kind": "add", "path": "a.py"}]},
        },
    ]
    claude = [
        {
            "type": "assistant",
            "message": {
                "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]
            },
        },
        {
            "type": "assistant",
            "message": {
                "content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": "b.py"}}]
            },
        },
        "not json at all",
    ]
    add_run(repo, codex, run_id="shop-01-a1")
    add_run(repo, claude, run_id="shop-02-a1")
    assert kinds_and_text(terminal.lines(repo, "shop-01-a1")) == [
        ("cmd", "$ pytest -q"),
        ("file", "add a.py"),
    ]
    assert kinds_and_text(terminal.lines(repo, "shop-02-a1")) == [
        ("cmd", "$ ls"),
        ("file", "edit b.py"),
    ]


def test_ac13_14_long_output_is_cut(repo):
    output = "\n".join(f"line {n}" for n in range(100))
    add_run(repo, [agy_tool("run_command", "DONE", {"CommandLine": "x"}, output, 1)])
    outs = [
        t
        for k, t in kinds_and_text(terminal.lines(repo, "shop-01-a1", show_output=True))
        if k == "out"
    ]
    assert len(outs) == terminal.OUTPUT_LINES + 1 and outs[-1] == "… 60 more lines"


def test_ac13_14_terminal_route(repo):
    add_run(repo, AGY)
    srv = ui.Server(ui.App(repo, config.load(repo.root)))
    srv.start()
    try:
        status, _, data = request(srv, "GET", "/api/terminal/shop-01-a1?events=0&stderr=0")
        assert status == 200
        got = json.loads(data)
        assert got["show_output"] is False and got["lines"][0]["kind"] == "info"
        assert request(srv, "GET", "/api/terminal/shop-01-a1", token=False)[0] == 403
        assert request(srv, "GET", "/api/terminal/shop-09-a1")[0] == 404
        # A bad offset reads from the start.
        status, _, data = request(srv, "GET", "/api/terminal/shop-01-a1?events=x")
        assert status == 200 and json.loads(data)["lines"] == got["lines"]
    finally:
        srv.stop()


def test_ac13_14_ansi_colours_become_spans_and_secrets_stay_masked(repo):
    coloured = "\x1b[32m+3\x1b[0m: All tests passed!\x1b]0;title\x07  \x1b[1mdone\x1b[0m"
    split_key = f"key \x1b[31m{SECRET[:20]}\x1b[0m{SECRET[20:]}"
    add_run(
        repo,
        [
            agy_tool("run_command", "DONE", {"CommandLine": "t"}, f"{coloured}\n    indented", 1),
            agy_tool("run_command", "DONE", {"CommandLine": "t"}, split_key, 1),
        ],
    )
    outs = [
        line
        for line in terminal.lines(repo, "shop-01-a1", show_output=True)["lines"]
        if line["kind"] == "out"
    ]
    assert outs[0]["text"] == "+3: All tests passed!  done"
    assert outs[0]["spans"] == [["green", "+3"], ["", ": All tests passed!  "], ["bold", "done"]]
    assert outs[1] == {"kind": "out", "text": "    indented"}  # indentation kept
    # A key that a colour code splits is masked in the text, and its spans are dropped.
    assert SECRET not in json.dumps(outs[2]) and "spans" not in outs[2]
    assert "\x1b" not in json.dumps(outs)


def test_ac13_13_snapshot_shows_the_model_and_effort_each_run_used(repo):
    from chargehand import view

    run_dir = add_run(repo, [])
    run = state.read_run(run_dir)
    run.model, run.effort = "gemini-4-hydrogen-high", "low"
    state.write_json(run_dir / paths.RUN_JSON, run.to_json())
    snap = view.snapshot(repo, config.load(repo.root))
    (shown,) = snap["runs"]
    assert (shown["model"], shown["effort"]) == ("gemini-4-hydrogen-high", "low")


def test_ac13_14_the_brief_never_shows(repo):
    brief = "## Ticket shop/01: the brief text"
    add_run(
        repo,
        [
            {
                "event": "step_update",
                "step_update": {"step_type": "user_input", "text_delta": brief},
            },
            {
                "event": "step_update",
                "step_update": {"step_type": "system_message", "text_delta": brief},
            },
            {"type": "user", "message": {"content": [{"type": "text", "text": brief}]}},
            {"type": "message", "role": "user", "content": brief},
        ],
    )
    found = terminal.lines(repo, "shop-01-a1", show_output=True)
    assert "brief text" not in json.dumps(found)
