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
built at run time, such as `$(echo agy)`, gets through. It runs under whatever `python3` is
on PATH, which may be older than Chargehand's own 3.12, so its annotations stay strings.
"""

from __future__ import annotations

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
# Redirections that write no file: a duplicated descriptor such as 2>&1, or /dev/null.
NO_FILE_REDIRECT = re.compile(r"\d*(>&\s*(\d+|-)|&?>>?\s*/dev/null)")
# Commands that write or remove every file they name, and those that write only the last.
WRITE_ANY = {"tee", "mv", "rm", "truncate", "shred", "unlink"}
WRITE_LAST = {"cp", "install", "ln", "rsync"}
IN_PLACE = {"sed": re.compile(r"-[A-Za-z]*i.*|--in-place.*"), "perl": re.compile(r"-[A-Za-z]*i.*")}
EDIT_TOOLS = ("Edit", "Write", "NotebookEdit")

# Commands that run the words after them as a command.
WRAPPERS = {
    "env", "nohup", "command", "exec", "builtin", "time", "nice", "ionice", "setsid",
    "stdbuf", "timeout", "xargs", "sudo", "doas", "chrt", "taskset", "flock", "unbuffer",
}  # fmt: skip
SHELLS = {"sh", "bash", "dash", "zsh", "ksh"}
# Commands that run a string as a shell command: `-c` and combined forms like -lc, or
# `script --command`. `script -qc "agy ..." /dev/null` is a common way to give a pty.
COMMAND_STRING = SHELLS | {"script", "flock", "su", "runuser"}
SHELL_COMMAND = re.compile(r"-[A-Za-z]*c[A-Za-z]*|--command")
FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}  # find runs the words after them
KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}"}
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# git's options before the subcommand that take the next word as their value.
GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
# Command and process substitution: the shell runs them even inside double quotes.
SUBSTITUTION_START = re.compile(r"[$<>]\(")
BACKQUOTED = re.compile(r"`([^`]*)`")
MAX_DEPTH = 5  # nesting levels before the guard gives up and blocks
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
    """`command` split into words, with separators and redirections as words of their own.

    A word runs to whitespace or a separator, so `PATH=$HOME/bin:$PATH` stays one. A `#`
    stays literal: dropping a comment could hide a command after it.
    """
    lexer = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def check(command: str, depth: int = 0) -> str | None:
    """What `command` would run that the lead mustn't: "agy", "push", or None."""
    if depth > MAX_DEPTH:
        return "agy"
    for inner in substitutions(command):
        if found := check(inner, depth + 1):
            return found
    try:
        found_words = words(command)
    except ValueError:
        if AGY.search(command):
            return "agy"
        return "push" if PUSH.search(" ".join(command.split())) else None
    simple: list[str] = []
    for word in [*found_words, ";"]:
        if word and set(word) <= set(";&|()"):
            if found := check_simple(simple, depth):
                return found
            simple = []
        else:
            simple.append(word)
    return None


def check_simple(simple: list[str], depth: int) -> str | None:
    """What the simple command `simple` runs, itself or through a wrapper or a shell."""
    i = 0
    while i < len(simple):
        word = simple[i]
        if word in KEYWORDS or ASSIGNMENT.match(word):
            i += 1
        elif set(word) <= set("<>&"):
            i += 2  # a redirection and its target
        elif word.isdigit() and simple[i + 1 : i + 2] and set(simple[i + 1]) <= set("<>&"):
            i += 3  # the same, with a file descriptor
        else:
            break
    if i >= len(simple):
        return None
    head = Path(simple[i]).name
    rest = simple[i + 1 :]
    if head == "agy":
        return "agy"
    if head == "git":
        return "push" if git_subcommand(rest) == "push" else None
    if head in COMMAND_STRING:
        for j, word in enumerate(rest):
            if word.startswith("--command="):
                given = word.partition("=")[2]
            elif SHELL_COMMAND.fullmatch(word) and j + 1 < len(rest):
                given = rest[j + 1]
            else:
                continue
            if found := check(given, depth + 1):
                return found
        if head not in WRAPPERS:  # flock also runs the words after its lock file
            return None
    if head == "find":
        for j, word in enumerate(rest):
            if word in FIND_EXEC and (found := check_simple(rest[j + 1 :], depth)):
                return found
        return None
    if head == "eval":
        return check(" ".join(rest), depth + 1)
    if head == "command" and rest[:1] in (["-v"], ["-V"]):
        return None  # a lookup, not a run
    if head in WRAPPERS:  # whatever follows may be the command: check each place it could start
        for j in range(len(rest)):
            if found := check_simple(rest[j:], depth):
                return found
    return None


def writes_config(command: str, depth: int = 0) -> bool:
    """Whether `command` writes, moves or removes chargehand.toml: a redirection into it, or
    a command that writes the files it names. Merely naming the file, as `grep x
    chargehand.toml 2>/dev/null` or a heredoc that mentions it does, is no write."""
    if depth > MAX_DEPTH:
        return True
    if not CONFIG.search(command):
        return False
    if any(writes_config(inner, depth + 1) for inner in substitutions(command)):
        return True
    try:
        found_words = words(command)
    except ValueError:  # no words to go by: any write in a command that names the file
        return bool(WRITES.search(NO_FILE_REDIRECT.sub(" ", " ".join(command.split()))))
    simple: list[str] = []
    for word in [*found_words, ";"]:
        if word and set(word) <= set(";&|()"):
            if simple_writes_config(simple, depth):
                return True
            simple = []
        else:
            simple.append(word)
    return False


def simple_writes_config(simple: list[str], depth: int) -> bool:
    """Whether the simple command `simple` writes chargehand.toml."""
    for i in range(len(simple) - 1):  # a redirection into the file
        if ">" in simple[i] and set(simple[i]) <= set("<>&|") and CONFIG.search(simple[i + 1]):
            return True
    names = [word for word in simple if not (word and set(word) <= set("<>&|"))]
    for i, word in enumerate(names):
        head, rest = Path(word).name, names[i + 1 :]
        if head in WRITE_ANY and any(CONFIG.search(arg) for arg in rest):
            return True
        if head in WRITE_LAST and rest and CONFIG.search(rest[-1]):
            return True
        in_place = head in IN_PLACE and any(IN_PLACE[head].fullmatch(arg) for arg in rest)
        if in_place and any(CONFIG.search(arg) for arg in rest):
            return True
        if head == "dd" and any(arg.startswith("of=") and CONFIG.search(arg) for arg in rest):
            return True
        if head in COMMAND_STRING:
            for j, arg in enumerate(rest):
                given = None
                if arg.startswith("--command="):
                    given = arg.partition("=")[2]
                elif SHELL_COMMAND.fullmatch(arg) and j + 1 < len(rest):
                    given = rest[j + 1]
                if given is not None and writes_config(given, depth + 1):
                    return True
    return False


def substitutions(command: str) -> list[str]:
    """The text inside each `$(...)`, `<(...)`, `>(...)` and backquoted part of `command`.

    Parentheses are counted, so `"$(agy -p "$(cat brief.md)")"` gives the outer command
    whole. An unbalanced one runs to the end of the command.
    """
    found = [match[1] for match in BACKQUOTED.finditer(command)]
    for match in SUBSTITUTION_START.finditer(command):
        depth, i = 1, match.end()
        while i < len(command) and depth:
            depth += {"(": 1, ")": -1}.get(command[i], 0)
            i += 1
        found.append(command[match.end() : i - 1 if depth == 0 else i])
    return found


def git_subcommand(rest: list[str]) -> str | None:
    """The subcommand after git's own options, such as `-C <path>`."""
    i = 0
    while i < len(rest) and rest[i].startswith("-"):
        i += 2 if rest[i] in GIT_VALUE_OPTIONS else 1
    return rest[i] if i < len(rest) else None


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
        found = check(command)
        if found == "push" or PUSH.search(flat):
            block("the lead never pushes. Leave pushing to the human.")
        if SKIP.search(flat):
            block("--dangerously-skip-permissions is only for workers inside the sandbox.")
        if found == "agy":
            block("start workers with `chargehand dispatch`, not by running agy directly.")
        if not allow_config and writes_config(command):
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
