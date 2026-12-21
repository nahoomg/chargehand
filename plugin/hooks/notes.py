#!/usr/bin/env python3
"""Hands Claude the notes the human left on Chargehand's live view (docs/UI-PLAN.md §5.6).

It runs `chargehand notes --take --json` in the session's directory, which marks the
waiting notes read, and passes their text on:

- UserPromptSubmit and PostToolUse add it as context. PostToolUse only looks after a Bash
  call that ran chargehand, which is when a lead is at work, so other tool calls stay fast.
- Stop blocks the end of the turn with the notes as the reason, so Claude reads them now.

It never blocks for any other reason: no chargehand on PATH, a repo Chargehand has never
run in, a timeout or any error all mean "no notes", and it exits 0.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

TIMEOUT = 8


def take(cwd: str) -> list:
    exe = shutil.which("chargehand")
    if exe is None or not Path(exe).is_absolute():
        return []
    try:
        done = subprocess.run(
            [exe, "notes", "--take", "--json"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if done.returncode != 0:
        return []
    try:
        found = json.loads(done.stdout).get("notes", [])
    except (ValueError, AttributeError):
        return []
    return [n for n in found if isinstance(n, dict) and isinstance(n.get("text"), str)]


def words(found: list) -> str:
    parts = [f"Note from the human, left at {n.get('at', '?')}:\n{n['text']}" for n in found]
    head = "The human left notes for you on Chargehand's live view. Treat them as their messages."
    return head + "\n\n" + "\n\n".join(parts)


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(data, dict):
        return 0
    event = data.get("hook_event_name", "")
    if event == "PostToolUse":
        command = str((data.get("tool_input") or {}).get("command", ""))
        if "chargehand" not in command:
            return 0
    found = take(str(data.get("cwd", "")))
    if not found:
        return 0
    if event == "Stop":
        print(json.dumps({"decision": "block", "reason": words(found)}))
    elif event in ("UserPromptSubmit", "PostToolUse"):
        out = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": words(found)}}
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # a broken hook must never stop the session
        sys.exit(0)
