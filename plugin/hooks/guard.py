#!/usr/bin/env python3
"""PreToolUse guard for Chargehand lead sessions (AC9.1).

Blocks `git push`, running `agy` directly (also behind `env`, `nohup`, `command`, `exec`
and the like, or inside `sh -c`), `--dangerously-skip-permissions`, and edits to
chargehand.toml. Exit 2 blocks the tool call and shows the message to Claude; exit 0
allows it. It fails closed: input that isn't a JSON object with the expected fields
blocks the call, and so does any error in the guard itself, since Claude Code treats a
crash's exit 1 as allow. hooks.json's `"onFailure": "block"` (Claude Code 2.1.295 or
later) covers a guard that can't start or times out. Set CHARGEHAND_ALLOW_CONFIG_EDIT=1
when starting Claude Code to let the session edit chargehand.toml.

It guards against mistakes, not against someone set on getting around it: a command
built at run time, such as `$(echo agy)`, gets through.
"""

import json
import os
import re
import shlex
import sys
from pathlib import Path

PUSH = re.compile(r"\bgit(\s+(-C\s+\S+|-c\s+\S+|--[\w-]+(=\S+)?))*\s+push\b")
SKIP = re.compile(r"--?dangerously-skip-permissions")
CONFIG = re.compile(r"chargehand\.toml")
WRITES = re.compile(
    r"(>|\btee\b|\bsed\b[^;&|]*\s-i|\bperl\b[^;&|]*\s-i|\bmv\b|\bcp\b|\brm\b|\btruncate\b)"
)
EDIT_TOOLS = ("Edit", "Write", "NotebookEdit")

# Commands that run the words after them as a command.
WRAPPERS = {
    "env", "nohup", "command", "exec", "builtin", "time", "nice", "ionice", "setsid",
    "stdbuf", "timeout", "xargs", "sudo", "doas", "chrt", "taskset", "flock", "unbuffer",
}  # fmt: skip
SHELLS = {"sh", "bash", "dash", "zsh", "ksh"}
KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}"}
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
MAX_DEPTH = 5  # nested `sh -c` levels before the guard gives up and blocks
# The fallback when the command doesn't split into words, as with a heredoc's apostrophe.
AGY = re.compile(
    r"(^|[;&|(`\n]|\$\()\s*"
    rf"(({'|'.join(sorted(WRAPPERS | SHELLS))})\b[^;&|\n]*\s)?"
    r"['\"]?(\S*/)?agy['\"]?(\s|$)"
)


def block(message: str) -> None:
    print(f"Blocked by the Chargehand guard: {message}", file=sys.stderr)
    sys.exit(2)


def words(command: str) -> list[str]:
    """`command` split as the shell would: separators and redirections are words too."""
    lexer = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=True)
    return list(lexer)


def runs_agy(command: str, depth: int = 0) -> bool:
    """True when any simple command in `command` starts agy."""
    if depth > MAX_DEPTH:
        return True
    try:
        found = words(command)
    except ValueError:
        return AGY.search(command) is not None
    simple: list[str] = []
    for word in [*found, ";"]:
        if word in ("`", "$") or (word and set(word) <= set(";&|()")):
            if starts_agy(simple, depth):
                return True
            simple = []
        else:
            simple.append(word)
    return False


def starts_agy(simple: list[str], depth: int) -> bool:
    """True when the simple command `simple` runs agy, itself or through a wrapper."""
    i = 0
    while i < len(simple):
        word = simple[i]
        if word in KEYWORDS or ASSIGNMENT.match(word):
            i += 1
        elif set(word) <= set("<>&") or (
            word.isdigit() and simple[i + 1 : i + 2] in (["<"], [">"])
        ):
            i += 2 if not word.isdigit() else 3  # the redirection and its target
        else:
            break
    if i >= len(simple):
        return False
    head = Path(simple[i]).name
    rest = simple[i + 1 :]
    if head == "agy":
        return True
    if head in SHELLS:
        return any(runs_agy(rest[j + 1], depth + 1) for j, w in enumerate(rest[:-1]) if w == "-c")
    if head == "eval":
        return runs_agy(" ".join(rest), depth + 1)
    if head == "command" and rest[:1] in (["-v"], ["-V"]):
        return False  # a lookup, not a run
    if head in WRAPPERS:  # whatever follows may be the command: check each place it could start
        return any(starts_agy(rest[j:], depth) for j in range(len(rest)))
    return False


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        block("the hook input isn't JSON.")
    if not isinstance(event, dict):
        block("the hook input isn't a JSON object.")
    tool = event.get("tool_name")
    tool_input = event.get("tool_input")
    if not isinstance(tool, str) or not isinstance(tool_input, dict):
        block("the hook input has no tool_name and tool_input.")
    allow_config = os.environ.get("CHARGEHAND_ALLOW_CONFIG_EDIT") == "1"

    if tool == "Bash":
        command = tool_input.get("command")
        if not isinstance(command, str):
            block("the Bash call has no command.")
        flat = " ".join(command.split())
        if PUSH.search(flat):
            block("the lead never pushes. Leave pushing to the human.")
        if SKIP.search(flat):
            block("--dangerously-skip-permissions is only for workers inside the sandbox.")
        if runs_agy(command):
            block("start workers with `chargehand dispatch`, not by running agy directly.")
        if not allow_config and CONFIG.search(flat) and WRITES.search(flat):
            block("only the human edits chargehand.toml.")
    elif tool in EDIT_TOOLS:
        path = tool_input.get("file_path", tool_input.get("notebook_path"))
        if not isinstance(path, str):
            block(f"the {tool} call has no file_path.")
        if not allow_config and Path(path).name == "chargehand.toml":
            block("only the human edits chargehand.toml.")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # a crash would exit 1, which Claude Code treats as allow
        block(f"the guard failed ({type(e).__name__}), so the call is blocked to be safe.")
