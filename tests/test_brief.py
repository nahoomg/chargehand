"""The worker brief and result schema (SPEC §4.7)."""

import json
from pathlib import Path

from support import spec_block

from chargehand import brief

FULL = {
    "ws": Path("/state/runs/calc-01-a1/ws"),
    "ticket": "calc/01",
    "title": "Add sub",
    "ticket_body": "# 01: Add sub\n\n**What to build:** `sub(a, b)`.\n",
    "seams": "- `calc.sub(a, b)`\n",
    "note": "Keep it small.\n",
    "feedback": "The scope gate failed: 30 files changed.\n",
    "verify_commands": ["python -m pytest -q", "ruff check ."],
    "run_id": "calc-01-a1",
    "forbidden_paths": [".github/**", "chargehand.toml"],
    "max_lines": 600,
}


def test_template_and_schema_match_spec():
    assert spec_block("### 4.7", "text") == brief.TEMPLATE
    assert json.loads(spec_block("`schema.json` (passed", "json")) == brief.SCHEMA


def test_brief_fills_every_field():
    text = brief.render(**FULL)
    assert text.startswith(
        "You are an implementer working alone on one ticket in this repository checkout: "
        "/state/runs/calc-01-a1/ws\n"
    )
    assert (
        "## Ticket calc/01: Add sub\n# 01: Add sub\n\n**What to build:** `sub(a, b)`.\n\n" in text
    )
    assert "## Agreed test seams\n- `calc.sub(a, b)`\nThese seams are agreed." in text
    assert "## Notes from the lead\nKeep it small.\n\n" in text
    assert (
        "## Feedback from the previous attempt\nThe scope gate failed: 30 files changed.\n" in text
    )
    assert (
        "3. Run these checks and make them pass before you finish: "
        "`python -m pytest -q`, `ruff check .`\n"
        "4. Commit on the current branch with Conventional Commit messages. "
        "End each message with the line: Chargehand-Run: calc-01-a1\n"
    ) in text
    assert "Don't touch: `.github/**`, `chargehand.toml`\n" in text
    assert "Keep the change under 600 changed lines." in text
    assert "{" not in text.replace("`sub(a, b)`", "")


def test_empty_sections_are_left_out():
    text = brief.render(**{**FULL, "seams": "", "note": " \n", "feedback": ""})
    for heading in ("Agreed test seams", "Notes from the lead", "Feedback from the previous"):
        assert heading not in text
    assert "These seams are agreed" not in text
    assert (
        "## Ticket calc/01: Add sub\n# 01: Add sub\n\n**What to build:** `sub(a, b)`.\n\n## How"
        in (text)
    )


def test_without_verify_commands_step_3_goes_and_steps_renumber():
    text = brief.render(**{**FULL, "verify_commands": []})
    steps = text.split("## How to work\n", 1)[1].split("\n\n", 1)[0].splitlines()
    assert [line[:3] for line in steps] == ["1. ", "2. ", "3. "]
    assert steps[2].startswith("3. Commit on the current branch")
    assert "Run these checks" not in text


def test_ticket_text_is_never_treated_as_a_template():
    body = "Use {run_id} and {ws} literally, and {unknown}.\n"
    text = brief.render(**{**FULL, "ticket_body": body, "note": "{feedback}"})
    assert "Use {run_id} and {ws} literally, and {unknown}." in text
    assert "## Notes from the lead\n{feedback}\n" in text


def test_write_puts_brief_and_schema_in_the_run_dir(tmp_path):
    brief.write(tmp_path, "the brief\n")
    assert (tmp_path / "brief.md").read_text() == "the brief\n"
    assert json.loads((tmp_path / "schema.json").read_text()) == brief.SCHEMA
