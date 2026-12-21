"""classify: SPEC §6.3's rules, the result check and the generated feedback (AC3.4)."""

import json
import re

import fake_agy
import pytest
from support import copy_toyrepo, git, set_config, spec_section

from chargehand import adapter, brief, classify, config, proc, workspace
from chargehand.paths import Repo

WORKER = config.parse("").worker
GOOD = {
    "status": "done",
    "summary": "Added sub",
    "files_changed": ["calc.py"],
    "tests_added": ["test_sub"],
    "test_command": "python -m pytest -q",
    "test_result": "pass",
}
QUOTA = fake_agy.QUOTA_ERROR


def outcome(**inputs):
    values = {
        "canceled": False,
        "killed": None,
        "returncode": 0,
        "result": {"status": "SUCCESS", "structured_output": GOOD},
        "stderr": "",
    }
    values.update(inputs)
    return classify.classify(**values, worker=WORKER, schema=brief.SCHEMA)


def failed(status="ERROR", **result):
    return {"status": status, **result}


@pytest.mark.parametrize(
    ("inputs", "reason", "detail"),
    [
        ({"canceled": True, "killed": "stall"}, "canceled", "canceled on request"),
        ({"killed": "stall", "stderr": "authentication required"}, "stall", "no output for 15m"),
        ({"killed": "timeout"}, "timeout", "still running after 45m"),
        (
            {"returncode": 1, "result": None, "stderr": "Error: authentication required\n429"},
            "auth",
            "Error: authentication required",
        ),
        (
            {"returncode": 3, "result": failed(error=QUOTA), "stderr": f"error: {QUOTA}"},
            "quota",
            QUOTA,
        ),
        ({"stderr": "retrying after a 429 rate limit"}, None, None),
        (
            {"returncode": 3, "result": None, "stderr": "panic"},
            "worker_error",
            "exit 3 with no result",
        ),
        ({"returncode": 2}, "worker_error", "exit 2, status SUCCESS"),
        ({"returncode": 1, "result": failed(error="boom")}, "worker_error", "exit 1, status ERROR"),
        ({"result": failed(error="boom")}, "worker_error", "status ERROR: boom"),
        ({"result": failed("CANCELED")}, "worker_error", "status CANCELED"),
        (
            {"result": failed("WAITING")},
            "permission_denied",
            "agy stopped to wait for an approval (status WAITING)",
        ),
        (
            {"stderr": "soft-denied: run_command requires approval"},
            "permission_denied",
            "soft-denied: run_command requires approval",
        ),
        ({"result": {"status": "SUCCESS"}}, "worker_error", "bad_result"),
        (
            {"result": {"status": "SUCCESS", "structured_output": {**GOOD, "status": "partial"}}},
            "blocked",
            "the worker reported status partial",
        ),
        (
            {
                "result": {
                    "status": "SUCCESS",
                    "structured_output": {**GOOD, "status": "blocked", "blocked_reason": "Why?"},
                }
            },
            "blocked",
            "Why?",
        ),
        ({}, None, None),
    ],
    ids=lambda value: None if isinstance(value, dict) else str(value),
)
def test_rules_apply_in_order(inputs, reason, detail):
    result = outcome(**inputs)
    assert (result.reason, result.detail) == (reason, detail)


def test_a_bad_result_says_what_is_wrong():
    output = {**GOOD, "test_result": "maybe", "files_changed": "calc.py"}
    del output["summary"]
    result = outcome(result={"status": "SUCCESS", "structured_output": output})
    assert (result.reason, result.detail) == ("worker_error", "bad_result")
    assert result.problems == (
        "structured_output.summary is missing",
        "structured_output.files_changed should be an array",
        'structured_output.test_result is "maybe", not one of "pass", "fail", "not_run"',
    )
    assert outcome(result={"status": "SUCCESS"}).problems == ("structured_output is missing",)


@pytest.mark.parametrize(
    ("value", "problems"),
    [
        (GOOD, []),
        ({**GOOD, "open_questions": ["a", 2]}, [".open_questions[1] should be a string"]),
        ({**GOOD, "summary": "x" * 1501}, [".summary is longer than 1500 characters"]),
        (
            {**GOOD, "status": "done!"},
            ['.status is "done!", not one of "done", "blocked", "partial"'],
        ),
        ({**GOOD, "tests_added": None}, [".tests_added should be an array"]),
        ([], [" should be an object"]),
        ("done", [" should be an object"]),
        ({**GOOD, "status": True}, [".status should be a string"]),
    ],
)
def test_validator(value, problems):
    assert classify.validate(value, brief.SCHEMA) == [f"structured_output{p}" for p in problems]


def test_validator_numbers_are_not_booleans():
    assert classify.validate(1, {"type": "integer"}) == []
    assert classify.validate(True, {"type": "integer"}) == [
        "structured_output should be an integer"
    ]
    assert classify.validate(1.5, {"type": "number"}) == []


def test_result_event_and_envelope():
    result = {"status": "SUCCESS", "usage": {}}
    assert classify.result_of(json.dumps({"event": "result", "result": result})) == result
    assert classify.result_of(json.dumps({"event": "step_update", "step_update": {}})) is None
    assert classify.result_of('{"event": "result", "result": [1]}') is None
    assert classify.result_of('not json, but "result"') is None
    assert classify.envelope(json.dumps(result)) == result
    assert classify.envelope(json.dumps({"event": "result", "status": "x"})) is None
    assert classify.envelope("{}\n{}") is None


def test_usage_from_the_result():
    counts = {"input_tokens": 10, "output_tokens": 2, "thinking_tokens": True, "total_tokens": -1}
    assert classify.usage({"usage": counts}) == {
        "input_tokens": 10,
        "output_tokens": 2,
        "thinking_tokens": 0,
        "cache_read_tokens": 0,
        "total_tokens": 0,
    }
    assert classify.usage(None) == dict.fromkeys(classify.USAGE_KEYS, 0)
    assert classify.usage({"usage": "lots"}) == dict.fromkeys(classify.USAGE_KEYS, 0)


@pytest.fixture
def prepared(tmp_path):
    """A run directory as dispatch leaves it, without a supervisor: the clone and the brief."""
    toy = copy_toyrepo(tmp_path / "toy")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    main = git(toy, "rev-parse", "main").strip()
    ws = workspace.create(Repo.discover(toy), run_dir, "crew/calc-01-a1", main)
    text = brief.render(
        ws=ws,
        ticket="calc/01",
        title="Add sub",
        ticket_body="Add sub.",
        seams="",
        note="",
        feedback="",
        verify_commands=[],
        run_id="calc-01-a1",
        forbidden_paths=[],
        max_lines=600,
    )
    brief.write(run_dir, text)
    return toy, run_dir, ws


# What each fake scenario classifies as (None: done), with the settings it runs under.
SCENARIOS = {
    "ok": (None, None, {}),
    "hang": ("stall", "no output for 1s", {"stall_timeout": "1s"}),
    "slow": (None, None, {}),
    "slow past the hard timeout": ("timeout", "still running after 1s", {"hard_timeout": "1s"}),
    "quota": ("quota", QUOTA, {}),
    "auth": ("auth", "authentication required", {}),
    "softdeny": ("permission_denied", "soft-denied: run_command requires approval", {}),
    "waiting": ("permission_denied", "agy stopped to wait for an approval (status WAITING)", {}),
    "blocked": ("blocked", "The ticket doesn't say how div rounds.", {}),
    "bad_result": ("worker_error", "bad_result", {}),
    "crash": ("worker_error", "exit 3 with no result", {}),
    "no_commit": (None, None, {}),
    "forbidden": (None, None, {}),
    "delete_test": (None, None, {}),
    "weaken_test": (None, None, {}),
    "secret": (None, None, {}),
    "huge": (None, None, {}),
    "push": (None, None, {}),
    "escape": (None, None, {}),
    "plant": (None, None, {}),
}


def test_every_scenario_is_classified():
    assert {name.split()[0] for name in SCENARIOS} == set(fake_agy.SCENARIOS)


@pytest.mark.parametrize("name", SCENARIOS)
def test_ac3_4_classification(prepared, monkeypatch, name):
    toy, run_dir, ws = prepared
    reason, detail, worker = SCENARIOS[name]
    monkeypatch.setenv("FAKE_AGY_SCENARIO", name.split()[0])
    monkeypatch.setenv("FAKE_AGY_SECONDS", "30" if "hard timeout" in name else "0.4")
    set_config(toy, worker=worker)
    cfg = config.load(toy)
    command = adapter.build(cfg, "calc-01-a1", run_dir, "scoped")
    results, errors = [], []

    def on_stdout(line):
        if (found := classify.result_of(line)) is not None:
            results.append(found)

    finished = proc.run_streaming(
        command.argv,
        cwd=ws,
        env=command.env,
        stdin=command.stdin,
        input_text=command.input_text,
        on_stdout=on_stdout,
        on_stderr=errors.append,
        hard_timeout=cfg.worker.hard_timeout,
        stall_timeout=cfg.worker.stall_timeout,
    )
    result = classify.classify(
        canceled=finished.killed == "cancel",
        killed=finished.killed,
        returncode=finished.returncode,
        result=results[-1] if results else None,
        stderr="\n".join(errors),
        worker=cfg.worker,
        schema=brief.SCHEMA,
    )
    assert (result.reason, result.detail) == (reason, detail)
    if name == "bad_result":
        assert result.problems == ("structured_output.test_result is missing",)


def test_feedback_reasons_match_the_spec():
    text = spec_section("### 6.3")
    sentence = text[text.index("Generated feedback: when a run ends") :].split(", the supervisor")[
        0
    ]
    assert set(re.findall(r"`(\w+)`", sentence)) == classify.FEEDBACK_REASONS


def test_generated_feedback():
    output = {
        **GOOD,
        "status": "blocked",
        "blocked_reason": "The ticket doesn't say how div rounds.",
        "open_questions": ["Half up or half to even?", 7],
    }
    text = classify.feedback(
        run_id="calc-03-a1", reason="blocked", detail="no rounding rule", output=output
    )
    assert text == (
        "Attempt calc-03-a1 ended `blocked`: no rounding rule\n"
        "The worker's reason: The ticket doesn't say how div rounds.\n"
        "Its open questions:\n"
        "- Half up or half to even?\n"
    )
    assert classify.feedback(run_id="calc-01-a1", reason="stall", detail="no output for 15m") == (
        "Attempt calc-01-a1 ended `stall`: no output for 15m\n"
    )
    bad = classify.feedback(
        run_id="calc-01-a1",
        reason="worker_error",
        detail="bad_result",
        problems=["structured_output.test_result is missing"],
    )
    assert bad.splitlines()[1:] == [
        "Its final answer didn't match the result schema:",
        "- structured_output.test_result is missing",
    ]


def test_generated_feedback_keeps_the_end_of_each_piece_within_60_lines():
    pieces = [
        classify.Evidence("The commits gate failed: no commits beyond the base.", ["one", "two"]),
        classify.Evidence("The scope gate failed: 30 files.", [f"scope {n}" for n in range(100)]),
        classify.Evidence(
            "The setup command `uv sync` failed.", [f"setup {n}" for n in range(100)]
        ),
    ]
    text = classify.feedback(
        run_id="calc-01-a1", reason="gate_failed", detail="commits, scope", evidence=pieces
    )
    lines = text.splitlines()
    assert len(lines) <= classify.FEEDBACK_LINES
    assert lines[:5] == [
        "Attempt calc-01-a1 ended `gate_failed`: commits, scope",
        "",
        "The commits gate failed: no commits beyond the base.",
        "    one",
        "    two",
    ]
    assert "    scope 99" in lines
    assert lines[-1] == "    setup 99"
    # The scope piece gets half of what the first left, and the setup piece the rest.
    assert len(lines) == classify.FEEDBACK_LINES
    assert "    scope 75" in lines and "    scope 74" not in lines
    assert "    setup 74" in lines and "    setup 73" not in lines
