"""How a run ended (SPEC §6.3): the classification rules, the result check, and the
feedback that the ticket's next brief carries (AC5.6).
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from chargehand.config import Agent, Worker, format_duration

# Reasons whose run writes feedback.md for the next attempt (SPEC §6.3).
FEEDBACK_REASONS = frozenset(
    {
        "blocked",
        "stall",
        "timeout",
        "worker_error",
        "permission_denied",
        "gate_failed",
        "setup_failed",
    }
)
FEEDBACK_LINES = 60
USAGE_KEYS = (
    "input_tokens",
    "output_tokens",
    "thinking_tokens",
    "cache_read_tokens",
    "total_tokens",
)
_DETAIL_CHARS = 300
JSON_DEPTH = 100  # the deepest nesting of a worker's JSON that Chargehand reads (SPEC §6.3)


@dataclass(frozen=True)
class Outcome:
    """How one run ended, before the gates."""

    reason: str | None  # None: done, on to the gates; else "canceled" or a failed reason
    detail: str | None = None  # one line for run.json
    output: dict | None = None  # structured_output, when it's a JSON object
    problems: tuple[str, ...] = ()  # why structured_output failed the check


def classify(
    *,
    canceled: bool,
    killed: str | None,
    returncode: int,
    result: dict | None,
    stderr: str,
    worker: Agent | Worker,
    schema: dict,
) -> Outcome:
    """Apply SPEC §6.3's rules in order. The first rule that matches decides.

    `killed` is "stall" or "timeout" when the watchdog stopped the worker, and `result`
    is the final `result` event's object or the `json` envelope.
    """
    if canceled:
        return Outcome("canceled", "canceled on request")
    if killed == "stall":
        return Outcome("stall", f"no output for {format_duration(worker.stall_timeout)}")
    if killed == "timeout":
        return Outcome("timeout", f"still running after {format_duration(worker.hard_timeout)}")
    status = result.get("status") if result is not None else None
    error = str(result.get("error") or "") if result is not None else ""
    if result is None or status != "SUCCESS" or returncode != 0:
        # Only a run that didn't succeed: a successful one may well mention a 429.
        for reason, patterns in (("auth", worker.auth_patterns), ("quota", worker.quota_patterns)):
            if line := first_match(patterns, error, stderr):
                return Outcome(reason, line)
    if result is None:
        return Outcome("worker_error", f"exit {returncode} with no result")
    if returncode != 0:
        return Outcome("worker_error", f"exit {returncode}, status {status}")
    if status == "WAITING":
        return Outcome("permission_denied", "agy stopped to wait for an approval (status WAITING)")
    if status != "SUCCESS":
        return Outcome(
            "worker_error", one_line(f"status {status}" + (f": {error}" if error else ""))
        )
    if line := first_match(worker.soft_deny_patterns, stderr):
        return Outcome("permission_denied", line)
    if isinstance(denied := result.get("denied"), list) and denied:  # claude's denied calls
        return Outcome(
            "permission_denied", one_line(f"calls denied: {', '.join(map(str, denied))}")
        )
    output = result.get("structured_output")
    problems = validate(output, schema) if output is not None else ["structured_output is missing"]
    if problems:
        kept = output if isinstance(output, dict) else None
        return Outcome("worker_error", "bad_result", kept, tuple(problems))
    if output["status"] in ("blocked", "partial"):
        why = output.get("blocked_reason") or f"the worker reported status {output['status']}"
        return Outcome("blocked", one_line(why), output)
    return Outcome(None, None, output)


def first_match(patterns: Sequence[str], *texts: str) -> str | None:
    """The first line of `texts` that one of `patterns` finds something in, trimmed."""
    compiled = [re.compile(p) for p in patterns]
    for text in texts:
        for line in text.splitlines():
            if any(p.search(line) for p in compiled):
                return one_line(line)
    return None


def one_line(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= _DETAIL_CHARS else line[: _DETAIL_CHARS - 3] + "..."


def result_of(line: str) -> dict | None:
    """The result object when `line` is the stream's `result` event (SPEC §6.3)."""
    if '"result"' not in line:
        return None
    try:
        event = loads(line)
    except ValueError:
        return None
    if isinstance(event, dict) and event.get("event") == "result":
        found = event.get("result")
        return found if isinstance(found, dict) else None
    return None


def envelope(text: str) -> dict | None:
    """The `json` output format's envelope, when all of stdout is one object with a status."""
    try:
        data = loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) and "status" in data and "event" not in data else None


def loads(text: str) -> object:
    """json.loads for JSON a worker wrote. Nesting deeper than JSON_DEPTH is an error like
    any other bad JSON (ValueError): Python parses far deeper than json.dump can write back
    to result.json, and a crash there would cost the run no attempt.
    """
    try:
        value = json.loads(text)
    except RecursionError:
        raise ValueError("JSON nested too deeply") from None
    if too_deep(value):
        raise ValueError("JSON nested too deeply")
    return value


def too_deep(value: object, limit: int = JSON_DEPTH) -> bool:
    """True when `value` nests objects or arrays more than `limit` levels deep."""
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, dict | list):
            if depth > limit:
                return True
            children = item.values() if isinstance(item, dict) else item
            stack.extend((child, depth + 1) for child in children)
    return False


def usage(result: dict | None) -> dict[str, int]:
    """The result's token counts (SPEC §4.5). Missing or malformed counts are 0."""
    return counts(result.get("usage") if result is not None else None)


def counts(found: object) -> dict[str, int]:
    """A usage object's token counts, each key of USAGE_KEYS, with 0 for a bad value."""
    given = found if isinstance(found, dict) else {}
    return {key: _count(given.get(key)) for key in USAGE_KEYS}


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


_TYPES: dict[str, type | tuple[type, ...]] = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "integer": int,
    "number": (int, float),
    "null": type(None),
}
_ARTICLE = {"object": "an object", "array": "an array", "integer": "an integer"}


def validate(value: object, schema: dict, where: str = "structured_output") -> list[str]:
    """What's wrong with `value` under `schema`, or [] when nothing is.

    It checks type, required, enum, array item type and maxLength, which is all of JSON
    Schema that schema.json uses (SPEC §4.7, §6.3 rule 8).
    """
    kind = schema.get("type")
    if kind is not None and not _has_type(value, kind):
        return [f"{where} should be {_ARTICLE.get(kind, 'a ' + kind)}"]
    problems = []
    if "enum" in schema and value not in schema["enum"]:
        allowed = ", ".join(json.dumps(option) for option in schema["enum"])
        problems.append(f"{where} is {json.dumps(value)}, not one of {allowed}")
    if isinstance(value, str) and len(value) > schema.get("maxLength", len(value)):
        problems.append(f"{where} is longer than {schema['maxLength']} characters")
    if isinstance(value, dict):
        problems += [
            f"{where}.{key} is missing" for key in schema.get("required", ()) if key not in value
        ]
        for key, sub_schema in schema.get("properties", {}).items():
            if key in value:
                problems += validate(value[key], sub_schema, f"{where}.{key}")
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            problems += validate(item, schema["items"], f"{where}[{index}]")
    return problems


def _has_type(value: object, kind: str) -> bool:
    if kind in ("integer", "number") and isinstance(value, bool):
        return False
    return isinstance(value, _TYPES.get(kind, object))


@dataclass(frozen=True)
class Evidence:
    """A failure to quote in the feedback: a failing gate, or the setup command that failed."""

    title: str
    lines: Sequence[str]


def feedback(
    *,
    run_id: str,
    reason: str,
    detail: str | None,
    output: dict | None = None,
    problems: Sequence[str] = (),
    evidence: Sequence[Evidence] = (),
) -> str:
    """The generated feedback.md for a run that ended `reason`, in FEEDBACK_LINES lines or fewer.

    It holds the reason and detail, the worker's blocked_reason and open questions, what was
    wrong with its result, and the end of each piece of evidence (SPEC §6.3).
    """
    lines = [f"Attempt {run_id} ended `{reason}`" + (f": {detail}" if detail else ".")]
    if output is not None:
        if isinstance(why := output.get("blocked_reason"), str) and why.strip():
            lines.append(f"The worker's reason: {one_line(why)}")
        questions = output.get("open_questions")
        asked = [q for q in questions if isinstance(q, str)] if isinstance(questions, list) else []
        if asked:
            lines += ["Its open questions:", *(f"- {one_line(q)}" for q in asked)]
    if problems:
        lines += ["Its final answer didn't match the result schema:", *(f"- {p}" for p in problems)]
    for index, piece in enumerate(evidence):
        # Each piece gets an equal share of what's left: a blank line, its title, its tail.
        share = (FEEDBACK_LINES - len(lines)) // (len(evidence) - index) - 2
        tail = list(piece.lines)[-share:] if share > 0 else []
        lines += ["", piece.title, *(f"    {line}" for line in tail)]
    return "\n".join(lines[:FEEDBACK_LINES]) + "\n"
