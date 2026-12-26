"""The worker's brief (`brief.md`) and result schema (`schema.json`), SPEC §4.7."""

import json
import re
from collections.abc import Sequence
from pathlib import Path

from chargehand import paths

TEMPLATE = """\
You are an implementer working alone on one ticket in this repository checkout: {ws}
Nobody can answer questions during this run. If something blocks you, stop and report status "blocked" with the reason.

## Ticket {ticket}: {title}
{ticket_body}

## Agreed test seams
{seams}
These seams are agreed. Don't ask for confirmation.

## Notes from the lead
{note}

## Feedback from the previous attempt
{feedback}

## How to work
1. Read the ticket and the files it names. Read CLAUDE.md or AGENTS.md if present and follow their rules.
2. Work test-first at the agreed seams: a failing test, then the code that makes it pass, then a refactor. If .agents/skills/tdd/SKILL.md exists, follow it, but skip its confirmation step.
3. Run these checks and make them pass before you finish: {verify_commands}
4. Commit on the current branch with Conventional Commit messages. End each message with the line: Chargehand-Run: {run_id}

## Hard rules
- Change files only inside this checkout. Don't touch: {forbidden_paths}
- Never run git push, git stash, git rebase, git reset --hard, or change git config or remotes.
- Never delete, skip or weaken an existing test. If a test looks wrong, stop and report "blocked".
- Never add secrets, tokens, keys or .env files.
- Don't add dependencies unless the ticket says so.
- Keep the change under {max_lines} changed lines. If the ticket needs more, stop and report "blocked: ticket too big".
- Don't run code review or open pull requests. The lead reviews your work.

## Final answer
{final_answer}
- status: "done" when the ticket is finished and the checks pass, "blocked" when something stops you, or "partial" when you stop part way
- summary: what you did, in at most 1500 characters
- files_changed: the paths you changed
- tests_added: the tests you added
- test_command: the command that runs the tests
- test_result: "pass", "fail" or "not_run"
- blocked_reason and open_questions: only when you stop
"""  # noqa: E501 (the template is SPEC §4.7's text, verbatim)

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "status",
        "summary",
        "files_changed",
        "tests_added",
        "test_command",
        "test_result",
    ],
    "properties": {
        "status": {"type": "string", "enum": ["done", "blocked", "partial"]},
        "summary": {"type": "string", "maxLength": 1500},
        "files_changed": {"type": "array", "items": {"type": "string"}},
        "tests_added": {"type": "array", "items": {"type": "string"}},
        "test_command": {"type": "string"},
        "test_result": {"type": "string", "enum": ["pass", "fail", "not_run"]},
        "open_questions": {"type": "array", "items": {"type": "string"}},
        "blocked_reason": {"type": "string"},
    },
}

# Sections left out when their value is empty (SPEC §4.7).
_OPTIONAL = {
    "## Agreed test seams": "seams",
    "## Notes from the lead": "note",
    "## Feedback from the previous attempt": "feedback",
}
_VERIFY_STEP = "3. Run these checks"


STRUCTURED = "Your final answer is collected as structured output, with exactly these fields:"


def strict_schema(schema: dict | None = None) -> dict:
    """SCHEMA as OpenAI's strict structured outputs take it, for codex (SPEC §6.4.1): every
    property required, the optional ones nullable, and no maxLength. The classifier still
    checks the answer against SCHEMA, lengths included.
    """
    schema = SCHEMA if schema is None else schema
    properties = {}
    for key, rules in schema["properties"].items():
        rules = {name: rule for name, rule in rules.items() if name != "maxLength"}
        if key not in schema["required"]:
            rules["type"] = [rules["type"], "null"]
        properties[key] = rules
    return {**schema, "required": list(schema["properties"]), "properties": properties}


def final_answer(kind: str, result_file: Path) -> str:
    """How the brief asks a `kind` worker for its result (SPEC §4.7): gemini and command
    agents have no schema flag, so they give the JSON object themselves.
    """
    fields = "with exactly these fields:"
    if kind == "gemini":
        return f"End your final answer with one JSON object in a ```json block, {fields}"
    if kind == "command":
        return f"Write your final answer to {result_file} as one JSON object, {fields}"
    return STRUCTURED


def render(
    *,
    ws: Path,
    ticket: str,
    title: str,
    ticket_body: str,
    seams: str,
    note: str,
    feedback: str,
    verify_commands: Sequence[str],
    run_id: str,
    forbidden_paths: Sequence[str],
    max_lines: int,
    final_answer: str = STRUCTURED,
) -> str:
    """Fill the template. Values are inserted once, so braces in a ticket stay as written."""
    values = {
        "ws": str(ws),
        "ticket": ticket,
        "title": title,
        "ticket_body": ticket_body.rstrip(),
        "seams": seams.strip(),
        "note": note.strip(),
        "feedback": feedback.strip(),
        "verify_commands": ", ".join(f"`{command}`" for command in verify_commands),
        "run_id": run_id,
        "forbidden_paths": ", ".join(f"`{path}`" for path in forbidden_paths),
        "max_lines": str(max_lines),
        "final_answer": final_answer,
    }
    kept = []
    for section in re.split(r"(?m)^(?=## )", TEMPLATE):
        heading = section.split("\n", 1)[0]
        if heading in _OPTIONAL and not values[_OPTIONAL[heading]]:
            continue
        if heading == "## How to work" and not verify_commands:
            section = _without_verify_step(section)
        kept.append(section)
    return re.sub(r"\{(\w+)\}", lambda m: values[m[1]], "".join(kept))


def _without_verify_step(section: str) -> str:
    """Drop step 3 and renumber the steps after it."""
    lines, number = [], 0
    for line in section.splitlines(keepends=True):
        if line.startswith(_VERIFY_STEP):
            continue
        if match := re.match(r"\d+\. ", line):
            number += 1
            line = f"{number}. {line[match.end() :]}"
        lines.append(line)
    return "".join(lines)


def write(run_dir: Path, brief_text: str) -> None:
    """Write `brief.md` and `schema.json` into the run directory."""
    (run_dir / paths.BRIEF).write_text(brief_text, encoding="utf-8")
    (run_dir / paths.SCHEMA).write_text(json.dumps(SCHEMA, indent=2) + "\n", encoding="utf-8")
