#!/usr/bin/env python3
"""PreToolUse guard for Chargehand lead sessions.

Blocks `git push`, direct `agy` runs, `--dangerously-skip-permissions`, and
edits to chargehand.toml. Exit 2 blocks the tool call and shows the message to
Claude; exit 0 allows it. If the hook input can't be parsed, the call is
blocked (fail closed). Set CHARGEHAND_ALLOW_CONFIG_EDIT=1 when starting Claude
Code to let the session edit chargehand.toml.
"""

import json
import os
import re
import sys
from pathlib import Path

PUSH = re.compile(r"\bgit(\s+(-C\s+\S+|-c\s+\S+|--[\w-]+(=\S+)?))*\s+push\b")
AGY = re.compile(r"(^|[;&|(`]\s*)(\S*/)?agy(\s|$)")
SKIP = re.compile(r"--dangerously-skip-permissions")
CONFIG = re.compile(r"chargehand\.toml")
WRITES = re.compile(
    r"(>|\btee\b|\bsed\b[^;&|]*\s-i|\bperl\b[^;&|]*\s-i|\bmv\b|\bcp\b|\brm\b|\btruncate\b)"
)


def block(message: str) -> None:
    print(f"Blocked by the Chargehand guard: {message}", file=sys.stderr)
    sys.exit(2)


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        block("the hook input could not be parsed.")
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input") or {}
    allow_config = os.environ.get("CHARGEHAND_ALLOW_CONFIG_EDIT") == "1"

    if tool == "Bash":
        command = " ".join(str(tool_input.get("command", "")).split())
        if PUSH.search(command):
            block("the lead never pushes. Leave pushing to the human.")
        if SKIP.search(command):
            block("--dangerously-skip-permissions is only for workers inside the sandbox.")
        if AGY.search(command):
            block("start workers with `chargehand dispatch`, not by running agy directly.")
        if not allow_config and CONFIG.search(command) and WRITES.search(command):
            block("only the human edits chargehand.toml.")
    elif tool in ("Edit", "Write"):
        path = str(tool_input.get("file_path", ""))
        if not allow_config and Path(path).name == "chargehand.toml":
            block("only the human edits chargehand.toml.")
    sys.exit(0)


if __name__ == "__main__":
    main()
