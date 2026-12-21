#!/usr/bin/env python3
"""PreToolUse guard for Chargehand lead sessions (AC9.1).

Blocks `git push`, running `agy` or any agent binary that the repo's chargehand.toml
configures directly (also behind `env`, `nohup`, `command`, `exec` and the like, or inside
`sh -c`), `--dangerously-skip-permissions`, and edits to chargehand.toml. Exit 2 blocks
the tool call and shows the message to Claude; exit 0 allows it. It fails closed: input
that isn't a JSON object with the expected fields blocks the call, and so does any error
in the guard itself, since Claude Code treats a crash's exit 1 as allow. hooks.json's
`"onFailure": "block"` (Claude Code 2.1.295 or later) covers a guard that can't start or
times out. Set CHARGEHAND_ALLOW_CONFIG_EDIT=1 when starting Claude Code to let the
session edit chargehand.toml.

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
from collections.abc import Sequence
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

# Commands that run the words after them as a command: for each, its options that take
# the next word as their value, and how many words it takes before its command, such as
# timeout's duration, flock's lock file, chrt's priority and taskset's mask.
WRAPPER_SYNTAX = {
    "env": ({"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}, 0),
    "nohup": (set(), 0),
    "command": (set(), 0),
    "exec": ({"-a"}, 0),
    "builtin": (set(), 0),
    "time": ({"-f", "--format", "-o", "--output"}, 0),
    "nice": ({"-n", "--adjustment"}, 0),
    "ionice": (
        {"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid", "-u", "--uid"},
        0,
    ),
    "setsid": (set(), 0),
    "stdbuf": ({"-i", "--input", "-o", "--output", "-e", "--error"}, 0),
    "timeout": ({"-s", "--signal", "-k", "--kill-after"}, 1),
    "xargs": (
        {"-a", "--arg-file", "-d", "--delimiter", "-E", "-I", "-L", "--max-lines", "-n",
         "--max-args", "-P", "--max-procs", "-s", "--max-chars", "--process-slot-var"},
        0,
    ),
    "sudo": (
        {"-u", "--user", "-g", "--group", "-C", "--close-from", "-D", "--chdir", "-h", "--host",
         "-p", "--prompt", "-r", "--role", "-t", "--type", "-U", "--other-user", "-T",
         "--command-timeout", "-R", "--chroot"},
        0,
    ),
    "doas": ({"-u", "-C"}, 0),
    "chrt": (set(), 1),
    "taskset": (set(), 1),
    "flock": ({"-w", "--wait", "--timeout", "-E", "--conflict-exit-code"}, 1),
    "unbuffer": (set(), 0),
}  # fmt: skip
WRAPPERS = set(WRAPPER_SYNTAX)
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
AGY = ("agy",)
KIND_PROGRAMS = ("agy", "codex", "claude", "gemini")  # each kind's own program
# Each kind's default binary, all blocked when chargehand.toml can't be read (AC9.1).
DEFAULT_BINARIES = tuple((kind,) for kind in KIND_PROGRAMS)
CONFIG_TABLE = re.compile(r"\s*\[\s*([A-Za-z0-9_.-]+)\s*\]")
CONFIG_KEY = re.compile(r"\s*(binary|kind)\s*=\s*[\"']([^\"']*)[\"']")
CONFIG_ARGS = re.compile(r"\s*args\s*=\s*\[(.*)\]")  # a one-line array, in the line scan
QUOTED = re.compile(r"\"([^\"]*)\"|'([^']*)'")
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")  # a command agent's {prompt_file} and the like
# Programs that run many things: a command agent run by one is told apart by the script,
# module or package it starts, and isn't blocked when it names none.
GENERIC = SHELLS | {
    "python", "python3", "node", "nodejs", "deno", "bun", "npx", "npm", "pnpm", "yarn",
    "uv", "uvx", "pipx", "ruby", "perl", "php", "java",
}  # fmt: skip
# Words by which a launcher such as `uv run` or `npm exec` starts the program after them.
LAUNCH_VERBS = {"run", "exec", "x", "dlx", "tool"}


def fallback(name: str) -> re.Pattern[str]:
    """`name` run as a command, for when the command doesn't split into words, as with a
    heredoc's apostrophe."""
    return re.compile(
        r"(^|[;&|(`\n]|\$\()\s*"
        rf"(({'|'.join(sorted(WRAPPERS | SHELLS))})\b[^;&|\n]*\s)?"
        rf"['\"]?(\S*/)?{re.escape(name)}['\"]?(\s|$)"
    )


def find_config(event: dict) -> Path | None:
    """The repo's chargehand.toml, from the hook's cwd or CLAUDE_PROJECT_DIR upwards to the
    repository's top."""
    for start in (event.get("cwd"), os.environ.get("CLAUDE_PROJECT_DIR")):
        if not isinstance(start, str) or not start:
            continue
        for folder in (Path(start), *Path(start).parents):
            if (folder / "chargehand.toml").is_file():
                return folder / "chargehand.toml"
            if (folder / ".git").exists():
                break
    return None


def agent_binaries(text: str) -> list[tuple[str, str, list[str]]]:
    """Each agent's `binary`, kind and `args` in chargehand.toml: [worker]'s, and each
    [agents.<name>] table's, its binary being its kind when it names none. tomllib reads
    the file where Python has it (3.11 and later), and a line scan, which takes `args`
    only as a one-line array, where it doesn't. Bad TOML raises ValueError."""
    try:
        import tomllib  # absent before Python 3.11
    except ImportError:
        tables: dict[str, dict[str, object]] = {}
        current = None
        for line in text.splitlines():
            if match := CONFIG_TABLE.match(line):
                worker_or_agent = match[1] == "worker" or match[1].startswith("agents.")
                current = match[1] if worker_or_agent else None
                tables.setdefault(current or "", {})
            elif current and (match := CONFIG_KEY.match(line)):
                tables[current][match[1]] = match[2]
            elif current and (match := CONFIG_ARGS.match(line)):
                tables[current]["args"] = [a or b for a, b in QUOTED.findall(match[1])]
        tables.pop("", None)
    else:
        data = tomllib.loads(text)
        agents = data.get("agents") if isinstance(data.get("agents"), dict) else {}
        tables = {f"agents.{name}": table for name, table in agents.items()}
        if isinstance(data.get("worker"), dict):
            tables["worker"] = data["worker"]
    found = []
    for name, table in tables.items():
        if isinstance(table, dict):
            kind = "agy" if name == "worker" else str(table.get("kind", ""))
            args = table.get("args")
            args = [str(arg) for arg in args] if isinstance(args, list) else []
            found.append((str(table.get("binary") or kind), kind, args))
    return [(binary, kind, args) for binary, kind, args in found if binary]


def configured_binaries(event: dict) -> list[tuple[str, ...]]:
    """agy, and the words of each agent binary the repo's chargehand.toml configures. A file
    that can't be read blocks every kind's default binary."""
    path = find_config(event)
    if path is None:
        return [AGY]
    try:
        binaries = agent_binaries(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return list(DEFAULT_BINARIES)
    found = [AGY]
    for binary, kind, args in binaries:
        try:
            words = shlex.split(binary)
        except ValueError:
            words = binary.split()
        program = Path(words[0]).name if words else ""
        entries = []
        if kind == "command" and program in GENERIC:  # an interpreter or a launcher
            if started := identity([*words[1:], *args]):
                entries.append((program, *started))
        elif program:  # its program, then its other words that aren't flags, like npx's package
            entries.append((program, *(word for word in words[1:] if not word.startswith("-"))))
        if kind in KIND_PROGRAMS:  # the kind's own program too, whatever its binary says
            entries.append((kind,))
        found += [entry for entry in entries if entry not in found]
    return found


def identity(words: list[str]) -> list[str]:
    """What tells apart a command agent that an interpreter or launcher runs, from the words
    after the program in its binary and then its args: any launcher verbs such as uv's
    `run`, then the first word that's no verb, option or placeholder, the script, module
    or package. Nothing when there's no such word, since the interpreter alone runs many
    things. The words after that, like an option's value, can change from call to call."""
    found = []
    for word in words:
        if word.startswith("-") or PLACEHOLDER.search(word):
            continue
        found.append(word)
        if word not in LAUNCH_VERBS:
            return found
    return []


def runs_binary(head: str, rest: list[str], binary: tuple[str, ...]) -> bool:
    """Whether a command of program `head` and words `rest` runs `binary`: the same program,
    with the binary's other words somewhere after it, in their order."""
    words = iter(rest)
    return head == binary[0] and all(any(word == wanted for word in words) for wanted in binary[1:])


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


def check(command: str, depth: int = 0, binaries: Sequence[tuple[str, ...]] = (AGY,)) -> str | None:
    """What `command` would run that the lead mustn't: "push", the agent binary it runs
    (of `binaries`, each a list of words), or None."""
    if depth > MAX_DEPTH:
        return "agy"
    for inner in substitutions(command):
        if found := check(inner, depth + 1, binaries):
            return found
    try:
        found_words = words(command)
    except ValueError:
        for binary in binaries:
            if fallback(binary[0]).search(command) and all(w in command for w in binary[1:]):
                return " ".join(binary)
        return "push" if PUSH.search(" ".join(command.split())) else None
    simple: list[str] = []
    for word in [*found_words, ";"]:
        if word and set(word) <= set(";&|()"):
            if found := check_simple(simple, depth, binaries):
                return found
            simple = []
        else:
            simple.append(word)
    return None


def check_simple(
    simple: list[str], depth: int, binaries: Sequence[tuple[str, ...]] = (AGY,)
) -> str | None:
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
    for binary in binaries:
        if runs_binary(head, rest, binary):
            return " ".join(binary)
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
            if found := check(given, depth + 1, binaries):
                return found
        if head not in WRAPPERS:  # flock also runs the words after its lock file
            return None
    if head == "find":
        for j, word in enumerate(rest):
            if word in FIND_EXEC and (found := check_simple(rest[j + 1 :], depth, binaries)):
                return found
        return None
    if head == "eval":
        return check(" ".join(rest), depth + 1, binaries)
    if head == "command" and rest[:1] in (["-v"], ["-V"]):
        return None  # a lookup, not a run
    if head in WRAPPERS:  # its own command starts after its options and arguments
        start, split = command_start(head, rest)
        if split is not None and (found := check(split, depth + 1, binaries)):
            return found
        return check_simple(rest[start:], depth, binaries)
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


def command_start(head: str, rest: list[str]) -> tuple[int, str | None]:
    """Where the command that the wrapper `head` runs starts in `rest`, the words after it,
    and the string `env -S` splits into a command, if any. A lone `-` is env's `-i`."""
    takes_value, fixed = WRAPPER_SYNTAX[head]
    i, split = 0, None
    while i < len(rest) and rest[i].startswith("-") and (rest[i] != "-" or head == "env"):
        word = rest[i]
        i += 1
        if word == "--":
            break
        name, has_value, value = word.partition("=")
        if word.startswith("--"):
            if name in takes_value and not has_value:
                value, i = (rest[i] if i < len(rest) else ""), i + 1
        else:  # short options, alone or clustered like -iu USER: the first that takes a value
            for j in range(1, len(word)):
                if "-" + word[j] in takes_value:  # its value is the rest of the word, or the next
                    name = "-" + word[j]
                    if j + 1 < len(word):
                        value = word[j + 1 :]
                    else:
                        value, i = (rest[i] if i < len(rest) else ""), i + 1
                    break
        if head == "env" and name in ("-S", "--split-string"):
            split = value
    if head in ("env", "sudo"):
        while i < len(rest) and ASSIGNMENT.match(rest[i]):
            i += 1
    return i + fixed, split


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
        found = check(command, binaries=configured_binaries(event))
        if found == "push" or PUSH.search(flat):
            block("the lead never pushes. Leave pushing to the human.")
        if SKIP.search(flat):
            block("--dangerously-skip-permissions is only for workers inside the sandbox.")
        if found is not None:
            block(f"start workers with `chargehand dispatch`, not by running {found} directly.")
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
