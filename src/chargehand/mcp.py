"""The MCP server: any MCP client can lead Chargehand through it (SPEC §4.9, ADR 0006).

It speaks JSON-RPC 2.0 over stdio, one message per line, in MCP 2026-07-28 and in the
earlier versions that open with `initialize`. Each tool runs one CLI command as a child
`python -m chargehand --repo <repo> --json <command>` through `proc`, so the commands'
logic, refusals and exit codes stay in one place. Calls run on their own threads, so the
server keeps answering while `wait` or `run` blocks, and `notifications/cancelled` stops
a call's whole process group. The server writes only to the stream `cli` hands it.
"""

import contextlib
import json
import os
import queue
import re
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from chargehand import __version__, autopilot, proc, review, runs
from chargehand.errors import ChargehandError
from chargehand.paths import Repo

MODERN_VERSION = "2026-07-28"  # server/discover, the version in each request's _meta
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")  # initialize, newest first
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
SERVER_INFO_KEY = "io.modelcontextprotocol/serverInfo"
SERVER_INFO = {"name": "chargehand", "title": "Chargehand", "version": __version__}
LIST_TTL_MS = 3_600_000  # the tool list never changes while the server runs

MAX_BLOCK = 3600  # seconds: the cap on `wait` and `run` timeouts (AC14.4)
WAIT_DEFAULT = 9 * 60
RUN_DEFAULT = 30 * 60
ASK_DEFAULT = 30 * 60  # answer --wait (AC11.5)
CALL_TIMEOUT = 15 * 60.0  # seconds a quick command's child may take
ACCEPT_TIMEOUT = 3600.0  # accept may run the verify commands on the merge (AC5.5)
MARGIN = 60.0  # seconds a blocking command gets beyond its own timeout
MAX_TEXT = 1 << 20  # characters in a note, review notes or feedback
WARNING = "chargehand: warning: "
ERROR = "chargehand: "
MEANINGS = {1: "error", 2: "usage", 3: "timeout", 4: "refused", 5: "conflict"}

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
UNSUPPORTED_VERSION = -32022

INSTRUCTIONS = (
    "Chargehand runs a feature's tickets through sandboxed coding workers in throwaway "
    "clones, behind deterministic gates, and merges accepted runs into an integration "
    "branch with git plumbing. You lead: `frontier` lists ready tickets, `run` dispatches "
    "and retries until a run needs review or a human (or `dispatch` and `wait` one ticket "
    "at a time), `show` reads a run (start with view `gates` and `diff`), then `review` "
    "records your verdict and `accept` merges it, or `reject` sends it back with feedback. "
    "Nothing here pushes: the human pushes the integration branch."
)

# Patterns for string arguments. None of them lets a value start with "-" (AC14.6).
FEATURE = "^[a-z0-9][a-z0-9-]*$"
TICKET = "^(?:[a-z0-9][a-z0-9-]*/)?[0-9]{1,3}$"
RUN_ID = "^[a-z0-9][a-z0-9-]*-[0-9]{2,3}-a[1-9][0-9]*(?:-b)?$"
DAY = "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
NOT_AN_OPTION = "^[^-]"
INPUT_PATH = "^(?![-/~])(?!(?:.*/)?[.][.](?:/|$))"  # relative, no "..", for ask (AC11.4)
NAME = "^[A-Za-z0-9][A-Za-z0-9 ._@-]{0,63}$"
AGENT = "^[a-z][a-z0-9-]*$"  # an agent's name in chargehand.toml
MODEL = "^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,79}$"  # models.MODEL
EFFORT = "^[a-z][a-z0-9-]{0,15}$"


class _RpcError(Exception):
    """A JSON-RPC error response."""

    def __init__(self, code: int, message: str, data: object = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


class _BadArguments(Exception):
    """A tool's arguments don't fit its schema: a tool error with exit code 2."""


def _string(description: str, pattern: str | None = None, **more: object) -> dict:
    schema: dict[str, object] = {"type": "string", "description": description}
    if pattern is not None:
        schema["pattern"] = pattern
    return schema | more


def _seconds(description: str) -> dict:
    return {"type": "integer", "minimum": 1, "description": description}


RUN_ARG = _string("a run id, like calc-01-a1", RUN_ID)
AGENT_ARG = _string("an agent's name, as [agents] in chargehand.toml names it", AGENT)
FEATURE_ARG = _string("a feature: the directory name under the tickets root", FEATURE)


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    properties: Mapping[str, dict] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    read_only: bool = False
    # False for the short commands that a signal could stop half done: a cancel lets them
    # finish and only drops the response (AC14.5).
    interruptible: bool = True
    # argv after `chargehand --repo R --json`, from the checked arguments. The second
    # argument writes a text argument to a private file and returns its path.
    argv: Callable[[dict, Callable[[str, str], str]], list[str]] = lambda a, f: []
    timeout: Callable[[dict], float] = lambda a: CALL_TIMEOUT

    def schema(self) -> dict:
        schema: dict[str, object] = {
            "type": "object",
            "properties": dict(self.properties),
            "additionalProperties": False,
        }
        if self.required:
            schema["required"] = list(self.required)
        return schema

    def describe(self) -> dict:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.schema(),
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.read_only,
                "destructiveHint": False,
                "openWorldHint": False,
            },
        }


def _optional(args: dict, key: str, flag: str) -> list[str]:
    return [flag, str(args[key])] if key in args else []


def _timeout(args: dict, key: str, default: int) -> int:
    return min(int(args.get(key, default)), MAX_BLOCK)


def _wait_argv(args: dict, _file: Callable[[str, str], str]) -> list[str]:
    seconds = _timeout(args, "timeout_seconds", WAIT_DEFAULT)
    which = "--all" if args.get("all") else "--any"
    return ["wait", which, "--timeout", f"{seconds}s", *args.get("runs", [])]


def _run_argv(args: dict, _file: Callable[[str, str], str]) -> list[str]:
    argv = ["run", "--feature", args["feature"]]
    argv += ["--timeout", f"{_timeout(args, 'timeout_seconds', RUN_DEFAULT)}s"]
    cooldown = _timeout(args, "max_cooldown_seconds", autopilot.MAX_COOLDOWN)
    argv += ["--max-cooldown", f"{cooldown}s", *_optional(args, "notes_dir", "--notes-dir")]
    for ticket in args.get("retry", []):
        argv += ["--retry", ticket]
    if "max_runs" in args:
        argv += ["--max-runs", str(args["max_runs"])]
    return [*argv, "--dry-run"] if args.get("dry_run") else argv


def _show_argv(args: dict, _file: Callable[[str, str], str]) -> list[str]:
    view = args.get("view", "result")
    return ["show", args["run"], f"--{view}", "--max-lines", str(args.get("max_lines", 200))]


def _dispatch_argv(args: dict, file: Callable[[str, str], str]) -> list[str]:
    argv = ["dispatch", args["ticket"], *_optional(args, "feature", "--feature")]
    argv += _optional(args, "agent", "--agent")
    if "agents" in args:
        argv += ["--agents", ",".join(args["agents"])]
    if "note" in args:
        argv += ["--note-file", file("note.md", args["note"])]
    return argv


def _ask_argv(args: dict, _file: Callable[[str, str], str]) -> list[str]:
    argv = ["ask", args["skill"], args["task"], *_optional(args, "agent", "--agent")]
    for path in args.get("inputs", []):
        argv += ["--input", path]
    return argv


def _answer_argv(args: dict, _file: Callable[[str, str], str]) -> list[str]:
    argv = ["answer", args["ask"]]
    if args.get("wait"):
        argv += ["--wait", "--timeout", f"{_timeout(args, 'timeout_seconds', ASK_DEFAULT)}s"]
    return argv


def _review_argv(args: dict, file: Callable[[str, str], str]) -> list[str]:
    argv = ["review", args["run"], "--verdict", args["verdict"]]
    argv += ["--notes-file", file("notes.md", args["notes"])]
    return argv + _optional(args, "reviewer", "--reviewer")


def _pick_argv(args: dict, _file: Callable[[str, str], str]) -> list[str]:
    argv = ["pick", args["agent"], *_optional(args, "model", "--model")]
    argv += _optional(args, "effort", "--effort")
    return [*argv, "--clear"] if args.get("clear") else argv


def _reject_argv(args: dict, file: Callable[[str, str], str]) -> list[str]:
    return ["reject", args["run"], "--feedback-file", file("feedback.md", args["feedback"])]


TOOLS = (
    Tool(
        "tickets",
        "List tickets",
        "Every ticket with its derived state (ready, blocked, active, review, done, "
        "exhausted), its blockers and the attempts used.",
        {"feature": FEATURE_ARG},
        read_only=True,
        argv=lambda a, f: ["tickets", *_optional(a, "feature", "--feature")],
    ),
    Tool(
        "frontier",
        "Ready tickets",
        "The tickets ready to dispatch, in id order.",
        {"feature": FEATURE_ARG},
        read_only=True,
        argv=lambda a, f: ["frontier", *_optional(a, "feature", "--feature")],
    ),
    Tool(
        "status",
        "Runs and slots",
        "The newest 50 runs, the active ones, the free worker slots and the quota cooldown.",
        read_only=True,
        argv=lambda a, f: ["status"],
    ),
    Tool(
        "show",
        "Show a run",
        "One view of a run, cut to max_lines: result (the worker's summary), gates, diff, "
        "brief, events, stderr or review.",
        {
            "run": RUN_ARG,
            "view": _string("which view (default result)", enum=list(runs.VIEWS)),
            "max_lines": {"type": "integer", "minimum": 1, "maximum": 5000},
        },
        ("run",),
        read_only=True,
        argv=_show_argv,
    ),
    Tool(
        "dispatch",
        "Dispatch a ticket",
        "Start one run of a ready ticket in a sandboxed clone and return its run id. "
        "Refused (exit 4) when the ticket isn't ready, the slots are full or a cooldown runs.",
        {
            "ticket": _string("feature/NN, or NN with feature", TICKET),
            "feature": FEATURE_ARG,
            "note": _string("a note for the worker's brief", maxLength=MAX_TEXT),
            "agent": _string(
                "the agent to run it (default: the ticket's, or the one routing picks by the "
                "ticket's Needs: skill and free slots)",
                AGENT,
            ),
            "agents": {
                "type": "array",
                "items": AGENT_ARG,
                "description": "two agents to run it on at once (best of two); accepting one "
                "run drops the other",
            },
        },
        ("ticket",),
        interruptible=False,
        argv=_dispatch_argv,
    ),
    Tool(
        "wait",
        "Wait for runs",
        "Block until one watched run (or, with all, every one) leaves the active states, "
        "then return the runs that finished. Without runs it watches every active run. "
        f"Exit 3 when timeout_seconds (default {WAIT_DEFAULT}, at most {MAX_BLOCK}) passes.",
        {
            "runs": {"type": "array", "items": RUN_ARG, "description": "the runs to watch"},
            "all": {"type": "boolean", "description": "wait for every watched run"},
            "timeout_seconds": _seconds(f"default {WAIT_DEFAULT}, capped at {MAX_BLOCK}"),
        },
        argv=_wait_argv,
        timeout=lambda a: _timeout(a, "timeout_seconds", WAIT_DEFAULT) + MARGIN,
    ),
    Tool(
        "run",
        "Run a feature (autopilot)",
        "Dispatch the feature's ready tickets, wait, and retry failed runs, returning only "
        "at a decision point: runs to review, a worker's question, a run that needs a human, "
        "a long cooldown, done, stuck, or timeout (exit 3). It leaves reviews to you, "
        "unless the human set [review] decides. "
        f"timeout_seconds defaults to {RUN_DEFAULT} and is capped at {MAX_BLOCK}.",
        {
            "feature": FEATURE_ARG,
            "retry": {
                "type": "array",
                "items": _string("a held ticket to dispatch once more", TICKET),
            },
            "notes_dir": _string(
                "a directory of <feature>-<NN>.md notes, relative to the repository",
                NOT_AN_OPTION,
            ),
            "max_runs": {
                "type": "integer",
                "minimum": 1,
                "description": "start at most this many runs, then return",
            },
            "dry_run": {
                "type": "boolean",
                "description": "only say what it would dispatch first",
            },
            "max_cooldown_seconds": _seconds("wait out a cooldown up to this (default 1800)"),
            "timeout_seconds": _seconds(f"default {RUN_DEFAULT}, capped at {MAX_BLOCK}"),
        },
        ("feature",),
        argv=_run_argv,
        timeout=lambda a: _timeout(a, "timeout_seconds", RUN_DEFAULT) + MARGIN,
    ),
    Tool(
        "review",
        "Record a review",
        "Record your verdict on a run in review: approve or changes, with your notes.",
        {
            "run": RUN_ARG,
            "verdict": _string("approve or changes", enum=list(review.VERDICTS)),
            "notes": _string("the review notes", maxLength=MAX_TEXT),
            "reviewer": _string(f"who reviewed it (default {review.DEFAULT_REVIEWER})", NAME),
        },
        ("run", "verdict", "notes"),
        interruptible=False,
        argv=_review_argv,
    ),
    Tool(
        "accept",
        "Accept a run",
        "Merge an approved run with passing gates into its integration branch, without "
        "touching any checkout. A conflict returns exit 5 with the conflicting paths.",
        {"run": RUN_ARG},
        ("run",),
        argv=lambda a, f: ["accept", a["run"]],
        timeout=lambda a: ACCEPT_TIMEOUT,
    ),
    Tool(
        "reject",
        "Reject a run",
        "Send a run in review back with feedback for the ticket's next attempt.",
        {"run": RUN_ARG, "feedback": _string("feedback for the worker", maxLength=MAX_TEXT)},
        ("run", "feedback"),
        interruptible=False,
        argv=_reject_argv,
    ),
    Tool(
        "cancel",
        "Cancel a run",
        "Stop an active run and its whole process group.",
        {"run": RUN_ARG},
        ("run",),
        interruptible=False,
        argv=lambda a, f: ["cancel", a["run"]],
    ),
    Tool(
        "doctor",
        "Check the setup",
        "Check git, Python, the worker binary, chargehand.toml, the sandbox and the "
        "tickets. It never sends the worker a prompt.",
        read_only=True,
        argv=lambda a, f: ["doctor"],
    ),
    Tool(
        "usage",
        "Token usage",
        "Token totals per UTC day and agent, and the cost when [pricing] is set.",
        {"since": _string("leave out days before this one (YYYY-MM-DD)", DAY)},
        read_only=True,
        argv=lambda a, f: ["usage", *_optional(a, "since", "--since")],
    ),
    Tool(
        "models",
        "List models",
        "Each agent's configured model and effort, the human's pick if any, and the models "
        "it offers, from the list last cached. It never runs an agent: refreshing the list "
        "is `chargehand models --refresh`, for the human.",
        {"agent": AGENT_ARG},
        read_only=True,
        argv=lambda a, f: ["models", *_optional(a, "agent", "--agent")],
    ),
    Tool(
        "pick",
        "Pick a model",
        "Use a model and thinking effort for an agent's next runs, or clear the pick to go "
        "back to chargehand.toml's. It writes only the state root, never chargehand.toml. "
        "Refused (exit 2) for a model the agent doesn't list or an effort it doesn't take.",
        {
            "agent": AGENT_ARG,
            "model": _string("a model the agent offers (see models)", MODEL),
            "effort": _string("a thinking level the agent's kind takes", EFFORT),
            "clear": {"type": "boolean", "description": "drop the pick"},
        },
        ("agent",),
        interruptible=False,
        argv=_pick_argv,
    ),
    Tool(
        "ask",
        "Ask an agent",
        "Run one task on an agent with a skill (image, research, review, code, or a custom "
        "one), in a scratch clone in the sandbox, with no gates or merge. It returns at once "
        "with the ask's id; `answer` gives its answer and the files it wrote under out/.",
        {
            "skill": _string("the skill the task needs", AGENT),
            "task": _string("what to do", NOT_AN_OPTION, maxLength=MAX_TEXT),
            "inputs": {
                "type": "array",
                "items": _string("a file to hand over, relative to the repository", INPUT_PATH),
            },
            "agent": _string("the agent to ask (default: routed by skill)", AGENT),
        },
        ("skill", "task"),
        interruptible=False,
        argv=_ask_argv,
    ),
    Tool(
        "answer",
        "An ask's answer",
        "An ask's state, the path of its answer and of each file it wrote. With wait, block "
        f"until it ends: exit 3 when timeout_seconds (default {ASK_DEFAULT}, at most "
        f"{MAX_BLOCK}) passes.",
        {
            "ask": _string("an ask's id", "^[0-9]{8}T[0-9]{6}-[0-9a-f]{6}$"),
            "wait": {"type": "boolean", "description": "wait until it ends"},
            "timeout_seconds": _seconds(f"default {ASK_DEFAULT}, capped at {MAX_BLOCK}"),
        },
        ("ask",),
        read_only=True,
        argv=_answer_argv,
        timeout=lambda a: (
            _timeout(a, "timeout_seconds", ASK_DEFAULT) + MARGIN if a.get("wait") else CALL_TIMEOUT
        ),
    ),
)
TOOLS_BY_NAME = {tool.name: tool for tool in TOOLS}


def _check(value: object, schema: Mapping[str, object], where: str) -> None:
    """Raise _BadArguments unless `value` fits `schema`, in the subset TOOLS uses."""
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            raise _BadArguments(f"{where} must be an object")
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                raise _BadArguments(f"{where} needs {key!r}")
        for key, item in value.items():
            if key not in properties:
                raise _BadArguments(f"{where} has no argument {key!r}")
            _check(item, properties[key], key)
    elif kind == "array":
        if not isinstance(value, list):
            raise _BadArguments(f"{where} must be an array")
        for item in value:
            _check(item, schema["items"], where)
    elif kind == "string":
        if not isinstance(value, str):
            raise _BadArguments(f"{where} must be a string")
        if value.startswith("-"):
            raise _BadArguments(f"{where} may not start with '-'")
        if "enum" in schema and value not in schema["enum"]:
            raise _BadArguments(f"{where} must be one of {', '.join(schema['enum'])}")
        if "pattern" in schema and not _matches(schema["pattern"], value):
            raise _BadArguments(f"{where} {value!r} doesn't match {schema['pattern']}")
        if len(value) > schema.get("maxLength", MAX_TEXT) or "\0" in value:
            raise _BadArguments(f"{where} is too long or holds a NUL")
    elif kind == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            raise _BadArguments(f"{where} must be a whole number")
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            raise _BadArguments(f"{where} is out of range")
    elif kind == "boolean" and not isinstance(value, bool):
        raise _BadArguments(f"{where} must be true or false")


def _matches(pattern: str, value: str) -> bool:
    return re.search(pattern, value) is not None and "\n" not in value


@dataclass
class _Call:
    """One tools/call in flight."""

    canceled: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None


class Server:
    """The protocol state of one connection: the output stream and the calls in flight."""

    def __init__(self, repo: Repo, out: BinaryIO) -> None:
        self.repo = repo
        self.out = out
        self.lock = threading.Lock()
        self.calls: dict[str | int, _Call] = {}

    # Output.
    def send(self, message: dict) -> None:
        data = json.dumps(message, separators=(",", ":")).encode() + b"\n"
        with self.lock, contextlib.suppress(BrokenPipeError, ValueError):  # the client left
            self.out.write(data)
            self.out.flush()

    def reply(self, rid: object, result: dict) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "result": result})

    def fail(self, rid: object, error: _RpcError) -> None:
        body: dict[str, object] = {"code": error.code, "message": str(error)}
        if error.data is not None:
            body["data"] = error.data
        self.send({"jsonrpc": "2.0", "id": rid, "error": body})

    # Input.
    def handle_line(self, line: bytes) -> None:
        if not line.strip():
            return
        try:
            message = json.loads(line)
        except ValueError:  # bad UTF-8 is a ValueError too
            self.fail(None, _RpcError(PARSE_ERROR, "Parse error"))
            return
        rid = message.get("id") if isinstance(message, dict) else None
        valid_id = isinstance(rid, str | int) and not isinstance(rid, bool)
        try:
            self.handle(message, rid if valid_id else None)
        except _RpcError as e:
            if not isinstance(message, dict) or "id" in message:
                self.fail(rid if valid_id else None, e)

    def handle(self, message: object, rid: str | int | None) -> None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise _RpcError(INVALID_REQUEST, "Invalid Request")
        method = message.get("method")
        if not isinstance(method, str):
            if "result" in message or "error" in message:
                return  # a response: this server sends no requests, so nothing to match
            raise _RpcError(INVALID_REQUEST, "Invalid Request")
        params = message.get("params", {})
        if "id" not in message:  # a notification: never answered
            if method == "notifications/cancelled" and isinstance(params, dict):
                self.cancel(params.get("requestId"))
            return
        if rid is None:
            raise _RpcError(INVALID_REQUEST, "Invalid Request: the id must be a string or number")
        if not isinstance(params, dict):
            raise _RpcError(INVALID_PARAMS, "params must be an object")
        modern = self.version(method, params)
        if method == "initialize":
            self.reply(rid, self.initialize(params))
        elif method == "ping":
            self.reply(rid, self.complete({}, modern))
        elif method == "server/discover":
            self.reply(rid, self.discover())
        elif method == "tools/list":
            result = {"tools": [tool.describe() for tool in TOOLS]}
            if modern:
                result |= {"ttlMs": LIST_TTL_MS, "cacheScope": "public"}
            self.reply(rid, self.complete(result, modern))
        elif method == "tools/call":
            self.start_call(rid, params, modern)
        else:
            raise _RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")

    def version(self, method: str, params: dict) -> bool:
        """Check a 2026-07-28 request's _meta. True when the request is one (AC14.1)."""
        meta = params.get("_meta")
        if not isinstance(meta, dict) or VERSION_KEY not in meta:
            if method == "server/discover":
                raise _RpcError(INVALID_PARAMS, f"_meta needs {VERSION_KEY}")
            return False
        requested = meta[VERSION_KEY]
        if requested != MODERN_VERSION:
            supported = [MODERN_VERSION, *LEGACY_VERSIONS]
            data = {"supported": supported, "requested": requested}
            raise _RpcError(UNSUPPORTED_VERSION, "Unsupported protocol version", data)
        if not isinstance(meta.get(CAPABILITIES_KEY), dict):
            raise _RpcError(INVALID_PARAMS, f"_meta needs {CAPABILITIES_KEY}")
        return True

    @staticmethod
    def complete(result: dict, modern: bool) -> dict:
        if modern:
            return {"resultType": "complete", **result, "_meta": {SERVER_INFO_KEY: SERVER_INFO}}
        return result

    def initialize(self, params: dict) -> dict:
        requested = params.get("protocolVersion")
        version = requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        }

    def discover(self) -> dict:
        return {
            "resultType": "complete",
            "supportedVersions": [MODERN_VERSION],
            "capabilities": {"tools": {}},
            "instructions": INSTRUCTIONS,
            "ttlMs": LIST_TTL_MS,
            "cacheScope": "public",
            "_meta": {SERVER_INFO_KEY: SERVER_INFO},
        }

    # Calls.
    def start_call(self, rid: str | int, params: dict, modern: bool) -> None:
        name = params.get("name")
        tool = TOOLS_BY_NAME.get(name) if isinstance(name, str) else None
        if tool is None:
            raise _RpcError(INVALID_PARAMS, f"Unknown tool: {name}")
        arguments = params.get("arguments", {})
        call = _Call()
        with self.lock:
            if rid in self.calls:
                raise _RpcError(INVALID_REQUEST, f"request {rid!r} is already in flight")
            self.calls[rid] = call
        call.thread = threading.Thread(
            target=self.finish_call, args=(rid, call, tool, arguments, modern), daemon=True
        )
        call.thread.start()

    def finish_call(self, rid: str | int, call: _Call, tool: Tool, arguments: object, modern):
        try:
            result = self.call(tool, arguments, call.canceled)
        finally:
            with self.lock:
                self.calls.pop(rid, None)
        if not call.canceled.is_set():  # no response for a canceled call (AC14.5)
            self.reply(rid, self.complete(result, modern))

    def cancel(self, rid: object) -> None:
        with self.lock:
            call = self.calls.get(rid) if isinstance(rid, str | int) else None
        if call is not None:
            call.canceled.set()

    def shutdown(self) -> None:
        """Cancel every call in flight and wait for its process group to go (AC14.5)."""
        with self.lock:
            calls = list(self.calls.values())
        for call in calls:
            call.canceled.set()
        for call in calls:
            if call.thread is not None:
                call.thread.join()

    def call(self, tool: Tool, arguments: object, canceled: threading.Event) -> dict:
        """Run the tool's command and turn its exit code and output into a result."""
        try:
            _check(arguments, tool.schema(), "arguments")
        except _BadArguments as e:
            return _result({"exit_code": 2, "meaning": "usage", "error": str(e)}, error=True)
        if not isinstance(arguments, dict):  # _check makes sure; this tells the type checker
            return _result({"exit_code": 2, "meaning": "usage", "error": "no arguments"})
        with tempfile.TemporaryDirectory(prefix="chargehand-mcp-") as scratch:

            def file(name: str, text: str) -> str:
                path = Path(scratch) / name
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(text)
                return str(path)

            argv = tool.argv(arguments, file)
            try:
                stop = canceled if tool.interruptible else threading.Event()
                code, out, err = self.run_cli(argv, tool.timeout(arguments), stop)
            except ChargehandError as e:  # the child couldn't start, or its group won't die
                return _result({"exit_code": e.exit_code, "meaning": "error", "error": str(e)})
        return _outcome(code, out, err)

    def run_cli(
        self, argv: list[str], timeout: float, canceled: threading.Event
    ) -> tuple[int, list[str], list[str]]:
        command = [sys.executable, "-m", "chargehand", "--repo", str(self.repo.root), "--json"]
        out: list[str] = []
        err: list[str] = []
        finished = proc.run_streaming(
            [*command, *argv],
            cwd=self.repo.root,
            env=os.environ,
            on_stdout=out.append,
            on_stderr=err.append,
            hard_timeout=timeout,
            canceled=canceled.is_set,
        )
        if finished.killed == "timeout":
            err.append(f"{ERROR}the command ran past its {timeout:g}s limit and was stopped")
            return 3, out, err
        code = finished.returncode
        return (128 - code if code < 0 else code), out, err


def _outcome(code: int, out: list[str], err: list[str]) -> dict:
    warnings = [line.removeprefix(WARNING) for line in err if line.startswith(WARNING)]
    errors = [
        line.removeprefix(ERROR)
        for line in err
        if line.startswith(ERROR) and not line.startswith(WARNING)
    ]
    text = "\n".join(out)
    try:
        value = json.loads(text) if text.strip() else {}
    except ValueError:
        value = {"text": text + "\n" if out else ""}
    if not isinstance(value, dict):
        value = {"result": value}
    if warnings:
        value.setdefault("warnings", warnings)
    if code == 0:
        return _result(value)
    meaning = "stopped" if code > 128 else MEANINGS.get(code, "error")
    detail = errors[-1] if errors else (err[-1] if err else f"exit {code}")
    return _result({**value, "exit_code": code, "meaning": meaning, "error": detail}, error=True)


def _result(structured: dict, *, error: bool | None = None) -> dict:
    is_error = "exit_code" in structured if error is None else error
    text = json.dumps(structured, separators=(",", ":"))
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": structured,
        "isError": is_error,
    }


def _read_lines(fd: int, lines: "queue.Queue[bytes | None]") -> None:
    """Put each line read from `fd` on `lines`, then None at the end.

    It reads the descriptor itself, not a buffered file: a daemon thread blocked inside a
    buffered read holds that file's lock, and Python aborts if it finds the lock held when
    it shuts down.
    """
    pending = b""
    try:
        while chunk := os.read(fd, 1 << 16):
            *complete, pending = (pending + chunk).split(b"\n")
            for line in complete:
                lines.put(line)
        if pending:
            lines.put(pending)
    except OSError:
        pass
    finally:
        lines.put(None)


def serve(repo: Repo, instream: BinaryIO, out: BinaryIO) -> int:
    """Serve `repo` until `instream` closes or a stop signal comes (AC14.1, AC14.5).

    Lines are read on a thread, so this one, the main thread, can take stop signals.
    However it ends, every call still in flight is canceled and its group reaped first.
    """
    server = Server(repo, out)
    lines: queue.Queue[bytes | None] = queue.Queue()
    threading.Thread(target=_read_lines, args=(instream.fileno(), lines), daemon=True).start()
    with proc.stop_on_signals() as stop:
        try:
            while not stop():
                try:
                    line = lines.get(timeout=0.2)
                except queue.Empty:
                    continue
                if line is None:
                    break
                server.handle_line(line)
        finally:
            server.shutdown()
        stop.check()
    return 0
