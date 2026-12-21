"""A run's worker output as terminal lines, for the live view's terminal (UI-PLAN §5.9).

The worker's stdout is recorded in `events.ndjson` and its stderr in `stderr.log`. This
turns them into the lines a terminal would have shown, read from a byte offset so the
view can follow a running worker a little at a time:

- `cmd`: a command it runs, `$ flutter test`
- `file`: a file it reads, writes or edits, relative to its clone
- `tool`: any other tool, with its first argument
- `done`: how a step ended and how long it took
- `say`: the agent's own words, `out`: a command's output, `err`: a line on stderr
- `info`: the session starting and ending

Without `ui --show-output`, `say`, `out` and `err` lines are left out: the view shows the
steps, not what the worker read or wrote. Everything passes through the view's redactor,
and is cut to LINE_MAX characters and OUTPUT_LINES lines per step.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from chargehand import paths
from chargehand.paths import RUN_ID, Repo
from chargehand.view import Redactor

CHUNK = 256 * 1024  # bytes read per request from each file
LINE_MAX = 400  # characters per line
OUTPUT_LINES = 40  # lines of one command's output
MAX_LINES = 2000  # lines per request
PRIVATE = frozenset({"say", "out", "err"})  # shown only with ui --show-output
# ANSI: SGR colour codes become spans; any other escape sequence is dropped.
_SGR = re.compile(r"\x1b\[([0-9;]*)m")
_ESCAPE = re.compile(r"\x1b(\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|[@-Z\\-_])")
_COLOURS = ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white")
_COMMAND_KEYS = ("CommandLine", "command", "cmd")
_PATH_KEYS = ("Path", "AbsolutePath", "TargetFile", "file_path", "path", "filePath")
_FILE_VERBS = {
    "read_file": "read",
    "view_file": "read",
    "write_file": "write",
    "write_to_file": "write",
    "create_file": "write",
    "edit_file": "edit",
    "replace_file_content": "edit",
    "multi_edit": "edit",
    "delete_file": "delete",
}


def _read_from(path: Path, start: int) -> tuple[list[str], int]:
    """Whole lines of `path` from byte `start`, at most CHUNK bytes, and where to go on."""
    try:
        with path.open("rb") as f:
            size = f.seek(0, os.SEEK_END)
            start = min(max(0, start), size)
            f.seek(start)
            raw = f.read(CHUNK)
    except OSError:
        return [], start
    end = raw.rfind(b"\n")
    if end < 0:  # no whole line yet, unless one line is longer than a chunk
        return (
            ([raw.decode("utf-8", "replace")], start + len(raw))
            if len(raw) == CHUNK
            else ([], start)
        )
    raw = raw[: end + 1]
    return raw.decode("utf-8", "replace").splitlines(), start + len(raw)


def _colour(codes: str, current: str) -> str:
    """The colour after an SGR sequence's codes: a name from _COLOURS, "bold", or ""."""
    for code in codes.split(";") if codes else ["0"]:
        n = int(code) if code.isdigit() else -1
        if n in (0, 39):
            current = ""
        elif n == 1 and not current:
            current = "bold"
        elif 30 <= n <= 37 or 90 <= n <= 97:
            current = _COLOURS[n % 10]
    return current


def _spans(line: str) -> list[tuple[str, str]]:
    """`line` as (colour, text) pieces, its escape sequences gone."""
    pieces: list[tuple[str, str]] = []
    colour, at = "", 0
    for match in _SGR.finditer(line):
        if match.start() > at:
            pieces.append((colour, line[at : match.start()]))
        colour, at = _colour(match[1], colour), match.end()
    pieces.append((colour, line[at:]))
    return [(c, _ESCAPE.sub("", t)) for c, t in pieces if _ESCAPE.sub("", t)]


def _first(params: object, keys: tuple[str, ...]) -> str | None:
    if isinstance(params, dict):
        for key in keys:
            if isinstance(params.get(key), str) and params[key].strip():
                return params[key]
    return None


def _cut(line: str) -> str:
    return line if len(line) <= LINE_MAX else line[: LINE_MAX - 1] + "…"


def _cut_spans(spans: list[tuple[str, str]]) -> list[list[str]]:
    kept, room = [], LINE_MAX
    for colour, text in spans:
        if room <= 0:
            break
        kept.append([colour, text[:room]])
        room -= len(text)
    return kept


class _Lines:
    def __init__(self, redact: Redactor, ws: Path, show_output: bool) -> None:
        self.redact = redact
        self.ws = (str(ws) + "/", os.path.realpath(ws) + "/")
        self.show_output = show_output
        self.out: list[dict] = []
        self.streaming = False  # the last line is the agent's words, still coming

    def stream(self, delta: str) -> None:
        """A piece of the agent's words, which agy sends a few at a time: it continues the
        last `say` line, and each newline in it starts a new one. A piece that starts a
        reply continues the previous request's last line, marked `join`."""
        if not self.show_output:
            return
        for prefix in self.ws:
            delta = delta.replace(prefix, "")
        delta = _ESCAPE.sub("", _SGR.sub("", delta))
        delta = self.redact(delta, one_line=False, limit=LINE_MAX * OUTPUT_LINES)
        first, *rest = delta.split("\n")
        last = self.out[-1] if self.out else None
        if last is not None and last["kind"] == "say" and self.streaming:
            last["text"] = (last["text"] + first)[:LINE_MAX]
        elif first:
            self.out.append({"kind": "say", "text": first[:LINE_MAX], "join": not self.out})
        for line in rest:
            self.out.append({"kind": "say", "text": line[:LINE_MAX]})
        self.streaming = True

    def add(self, kind: str, text: str, *, one_line: bool = True) -> None:
        self.streaming = False
        if kind in PRIVATE and not self.show_output:
            return
        for prefix in self.ws:
            text = text.replace(prefix, "")
        raw = text.splitlines() or [""]
        if one_line:
            raw = [" ".join(raw)]
        if len(raw) > OUTPUT_LINES:
            raw = [*raw[:OUTPUT_LINES], f"… {len(raw) - OUTPUT_LINES} more lines"]
        for line in raw:
            self.out.append(self._line(kind, line))

    def _line(self, kind: str, line: str) -> dict:
        """One terminal line, redacted. ANSI colours become `spans`, kept only when the
        redactor masks the same text in the pieces as in the whole line, so a secret that
        a colour code splits is still masked."""
        spans = _spans(line)
        plain = self.redact("".join(t for _, t in spans), one_line=False, limit=LINE_MAX * 4)
        found: dict = {"kind": kind, "text": _cut(plain)}
        if any(c for c, _ in spans):
            masked = [(c, self.redact(t, one_line=False, limit=LINE_MAX * 4)) for c, t in spans]
            if "".join(t for _, t in masked) == plain:
                found["spans"] = _cut_spans(masked)
        return found

    def tool(self, name: str, params: object, output: object, state: str, seconds: object) -> None:
        command = _first(params, _COMMAND_KEYS)
        path = _first(params, _PATH_KEYS)
        if state == "ACTIVE" or state == "":
            if command is not None:
                self.add("cmd", f"$ {command}")
            elif name in _FILE_VERBS and path is not None:
                self.add("file", f"{_FILE_VERBS[name]} {path}")
            else:
                arg = command or path or _first(params, ("query", "url", "pattern"))
                self.add("tool", f"{name} {arg}" if arg else name)
        if state in ("DONE", "") and (output is not None or seconds is not None):
            if isinstance(output, str) and output.strip() and command is not None:
                self.add("out", output.replace("\r", ""), one_line=False)
            took = f"{float(seconds):.1f}s" if isinstance(seconds, (int, float)) else ""
            said = output if isinstance(output, str) and command is None else ""
            summary = " · ".join(x for x in (" ".join(said.split())[:80], took) if x)
            if summary:
                self.add("done", f"✓ {name} {summary}")

    def event(self, line: str) -> None:
        line = line.strip()
        if not line:
            return
        try:
            event = json.loads(line)
        except ValueError:
            self.add("say", line)  # a command agent's plain output
            return
        if not isinstance(event, dict):
            return
        kind = event.get("event") or event.get("type")
        if kind == "init":
            self.add("info", "● session started")
        elif kind == "step_update":
            self._agy_step(event.get("step_update"))
        elif kind == "result":
            self._result(event.get("result") if isinstance(event.get("result"), dict) else event)
        elif kind in ("item.started", "item.completed"):
            self._codex_item(event.get("item"), "ACTIVE" if kind == "item.started" else "DONE")
        elif kind == "assistant":  # never "user": its text is the brief
            self._claude_message(event.get("message"))
        elif kind == "message" and event.get("role") == "assistant":
            content = event.get("content")
            if isinstance(content, str):
                self.add("say", content, one_line=False)
        elif kind in ("tool_use", "tool_call"):
            name = str(event.get("tool_name") or event.get("name") or "tool")
            self.tool(name, event.get("parameters") or event.get("args"), None, "ACTIVE", None)
        elif kind in ("turn.failed", "error"):
            error = event.get("error") if isinstance(event.get("error"), dict) else event
            self.add("info", f"✗ {error.get('message', 'error')}")

    def _agy_step(self, step: object) -> None:
        if not isinstance(step, dict):
            return
        state = str(step.get("state", ""))
        if step.get("step_type") in ("user_input", "system_message"):
            return  # the brief and agy's own instructions, never shown
        if step.get("step_type") == "tool":
            info = step.get("tool_info") if isinstance(step.get("tool_info"), dict) else {}
            name = str(step.get("tool_name") or info.get("name") or "tool")
            self.tool(
                name,
                info.get("parameters"),
                info.get("output"),
                state,
                step.get("duration_seconds"),
            )
        elif isinstance(step.get("text_delta"), str) and step["text_delta"].strip():
            self.stream(step["text_delta"])
        elif step.get("step_type") == "finish" and state == "DONE":
            self.add("info", "● finished")

    def _codex_item(self, item: object, state: str) -> None:
        if not isinstance(item, dict):
            return
        kind = item.get("type")
        if kind == "command_execution":
            params = {"command": item.get("command")}
            self.tool(
                "shell",
                params,
                item.get("aggregated_output") if state == "DONE" else None,
                state,
                None,
            )
        elif kind == "file_change" and state == "DONE":
            for change in item.get("changes") or ():
                if isinstance(change, dict) and isinstance(change.get("path"), str):
                    self.add("file", f"{change.get('kind', 'edit')} {change['path']}")
        elif (
            kind in ("agent_message", "reasoning")
            and state == "DONE"
            and isinstance(item.get("text"), str)
        ):
            self.add("say", item["text"], one_line=False)

    def _claude_message(self, message: object) -> None:
        content = message.get("content") if isinstance(message, dict) else None
        for part in content if isinstance(content, list) else ():
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text" and isinstance(part.get("text"), str):
                self.add("say", part["text"], one_line=False)
            elif part.get("type") == "tool_use":
                name = str(part.get("name") or "tool")
                params = part.get("input")
                if name in ("Edit", "Write", "Read", "MultiEdit"):
                    path = _first(params, _PATH_KEYS)
                    self.add("file", f"{name.lower()} {path}" if path else name)
                else:
                    self.tool(name, params, None, "ACTIVE", None)

    def _result(self, result: object) -> None:
        if not isinstance(result, dict):
            return
        status = result.get("status") or result.get("subtype") or "done"
        self.add("info", f"● result: {status}")


def lines(
    repo: Repo,
    run_id: str,
    events_from: int = 0,
    stderr_from: int = 0,
    show_output: bool = False,
) -> dict[str, object] | None:
    """New terminal lines of `run_id` after the given byte offsets, and the offsets to ask
    from next. None for a run that doesn't exist."""
    if not RUN_ID.fullmatch(run_id):
        return None
    run_dir = repo.runs_dir / run_id
    if not repo.is_run_dir(run_dir, run_id):
        return None
    found = _Lines(Redactor.for_repo(repo), run_dir / paths.WS, show_output)
    events, events_next = _read_from(run_dir / paths.EVENTS, events_from)
    for line in events:
        found.event(line)
    stderr_next = stderr_from
    if show_output:
        errors, stderr_next = _read_from(run_dir / paths.STDERR, stderr_from)
        for line in errors:
            if line.strip():
                found.add("err", line)
    return {
        "lines": found.out[:MAX_LINES],
        "events_next": events_next,
        "stderr_next": stderr_next,
        "show_output": show_output,
    }
