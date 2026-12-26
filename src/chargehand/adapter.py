"""Each kind of worker's command line, and how its output becomes a result (SPEC §6.4).

The environment is built from scratch, so nothing from the lead's shell reaches the
worker except what §6.4 names (AC3.1). In bwrap mode the command runs inside the
worker's sandbox (§6.5). Each kind's reader turns the worker's stdout, or a command
agent's result file, into the result object that §6.3 classifies.
"""

import json
import os
import pwd
import re
import shlex
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

from chargehand import brief, classify, paths, sandbox
from chargehand.config import WORKER_AGENT, Agent, Config, format_duration
from chargehand.errors import ChargehandError

PRINT_TIMEOUT_MARGIN = 120  # seconds that agy's own timeout stays under the hard timeout
PRINT_TIMEOUT_MIN = 60
EVENTS_MAX = 1 << 24  # bytes of events.ndjson read when looking for agy's `json` envelope
RESULT_FILE_MAX = 1 << 20  # bytes of a command agent's result file (SPEC §6.4.1)
BRACE_SPANS = 64  # brace spans json_object tries, the last ones, so its time stays linear
# Kinds whose own sandbox or approval rules keep a headless worker from committing (AC10.6).
BWRAP_ONLY = frozenset({"codex", "gemini"})
# The fixed variables each kind's worker gets on top of base_env (SPEC §6.4, §6.4.1).
KIND_ENV = {
    # Otherwise agy starts a self-updater that leaves the group and outlives the run.
    "agy": {"AGY_CLI_DISABLE_AUTO_UPDATE": "true"},
    "claude": {"DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"},
    "gemini": {
        "GEMINI_SANDBOX": "false",  # Chargehand's sandbox stands in for Gemini's own
        # With folder trust on, headless gemini exits in an untrusted folder, which every
        # run clone is. This trusts the clone for the session only, inside the sandbox.
        "GEMINI_CLI_TRUST_WORKSPACE": "true",
    },
}
_PLACEHOLDER = re.compile(r"\{(prompt_file|result_file|schema_file)\}")


@dataclass(frozen=True)
class WorkerCommand:
    argv: tuple[str, ...]  # with the sandbox's prefix in bwrap mode
    env: dict[str, str]
    stdin: str  # "devnull" or "pty"
    input_text: str | None  # the stream-json event for stdin, when prompt_via = "stream"
    binary_dirs: tuple[Path, ...]  # where the binary lives, which the sandbox ro-binds
    guard: sandbox.Guard  # what the worker mustn't reach in its state directories (bwrap mode)


def agent_named(config: Config, name: str) -> Agent:
    """The configured agent `name` (AC10.2)."""
    found = config.agents.get(name)
    if found is None:
        raise ChargehandError(f"no agent {name!r} in chargehand.toml")
    return found


def default_agent(config: Config) -> Agent:
    return agent_named(config, config.agents.default)


def wants_bus(agent: Agent) -> bool:
    """Whether the worker gets the session bus filtered to the Secret Service in bwrap mode
    (SPEC §6.5): agy always, codex and gemini only with `keyring = true`, since the worker
    can then read every unlocked keyring item. claude and command agents never do.
    """
    return agent.keyring


def build(
    config: Config,
    run_id: str,
    run_dir: Path,
    mode: str,
    bus: Path | None = None,
    agent: Agent | None = None,
    guard: sandbox.Guard | None = None,
) -> WorkerCommand:
    """The worker's command for one run in `mode`, with the brief from `run_dir` (SPEC §6.4).

    `agent` defaults to the default agent. In bwrap mode the worker runs in its sandbox,
    with `bus`, the filtered session bus (§6.5), and gets its kind's flag for skipping
    approvals; in scoped mode it never does (AC7.2). codex and gemini workers run in bwrap
    mode only (AC10.6). `guard` defaults to the one `guarded` works out now.
    """
    agent = agent or default_agent(config)
    if mode != "bwrap" and agent.kind in BWRAP_ONLY:
        raise ChargehandError(
            f"a {agent.kind} agent needs bwrap mode: in its own sandbox the worker can't commit"
        )
    where = "[worker]" if agent.name == WORKER_AGENT else f"[agents.{agent.name}]"
    prefix, binary_dirs = resolve_binary(agent.binary, where)
    brief_text = (run_dir / paths.BRIEF).read_text(encoding="utf-8")
    schema = run_dir / paths.SCHEMA
    if agent.kind == "codex":  # OpenAI's strict structured outputs (SPEC §6.4.1)
        schema = run_dir / paths.STRICT_SCHEMA
        given = json.loads((run_dir / paths.SCHEMA).read_text(encoding="utf-8"))
        strict = brief.strict_schema(given)  # an ask's or a review's, too (SPEC §6.10)
        schema.write_text(json.dumps(strict, indent=2) + "\n", encoding="utf-8")
    argv, input_text = _ARGV[agent.kind](agent, config, run_dir, brief_text, mode)
    out = None
    if agent.kind == "command":  # where it writes its result, writable in its sandbox
        out = run_dir / paths.OUT
        out.mkdir(exist_ok=True)
    if guard is None:
        guard = guarded(config, agent) if mode == "bwrap" else sandbox.Guard()
    binds = sandbox.Worker(
        binary_dirs,
        schema,
        bus,
        state_dirs=agent.state_dirs,
        brief=run_dir / paths.BRIEF if agent.kind == "command" else None,
        out=out,
        guard=guard,
    )
    argv = sandbox.wrap(mode, config.sandbox, [*prefix, *argv], run_dir / paths.WS, binds)
    env = worker_env(config, run_id, agent)
    return WorkerCommand(tuple(argv), env, agent.stdin_mode, input_text, binary_dirs, guard)


# The files and directories in a kind's state directory that its CLI loads by default as
# config, instructions or code: a worker that wrote them would run unsandboxed in the
# human's next session (SPEC §6.5). codex's hooks.json holds commands it runs on the host;
# gemini's policies can let a shell command run unasked, and its skills and agents are
# instructions. gemini's AGENTS.md and CONTEXT.md are the context files its docs' examples
# of `context.fileName` name, which an agent's `config_files` can add to.
CONFIG_FILES = {
    "codex": ("config.toml", "AGENTS.md", "AGENTS.override.md", "hooks.json", "prompts", "rules"),
    "gemini": (
        "settings.json", "GEMINI.md", "AGENTS.md", "CONTEXT.md", ".env", "extensions",
        "commands", "policies", "skills", "agents",
    ),
}  # fmt: skip


def guarded_paths(agent: Agent) -> tuple[Path, ...]:
    """The config paths of `agent`'s kind (CONFIG_FILES), and its own `config_files`, in
    each of its state directories."""
    names = dict.fromkeys((*CONFIG_FILES.get(agent.kind, ()), *agent.config_files))
    return tuple(state / name for state in agent.state_dirs for name in names)


def guarded(config: Config, agent: Agent) -> sandbox.Guard:
    """What `agent`'s worker mustn't reach in the directories its sandbox binds writable:
    its kind's config, and other agents' state directories (SPEC §6.5)."""
    writable = [path for path in (*agent.state_dirs, *config.sandbox.rw_paths) if path.is_dir()]
    return sandbox.guard(guarded_paths(agent), hidden_state_dirs(config, agent), writable)


def hidden_state_dirs(config: Config, agent: Agent) -> tuple[Path, ...]:
    """The other agents' state directories, and agy's, that lie inside one of `agent`'s own.
    Its sandbox covers them, so a worker never reaches another agent's sign-in: gemini's
    ~/.gemini holds agy's ~/.gemini/antigravity-cli (SPEC §6.5).
    """
    own = set(agent.state_dirs)
    others = {config.sandbox.agy_state_dir}
    others.update(path for other in config.agents.all for path in other.state_dirs)
    inside = (path for path in others - own if any(path.is_relative_to(d) for d in own))
    return tuple(sorted(inside))


Args = tuple[list[str], str | None]  # the arguments after the binary, and stdin's text


def _agy(agent: Agent, config: Config, run_dir: Path, brief_text: str, mode: str) -> Args:
    argv, input_text = [], None
    if agent.prompt_via == "argv":
        argv += ["-p", brief_text]
    argv += ["--output-format", "stream-json"]
    if agent.prompt_via == "stream":
        argv += ["--input-format", "stream-json"]
        event = {"event": "user", "message": {"content": brief_text}}
        input_text = json.dumps(event) + "\n"
    argv += ["--json-schema", str(run_dir / paths.SCHEMA)]
    argv += ["--print-timeout", print_timeout(agent.hard_timeout)]
    if agent.model:
        argv += ["--model", agent.model]
    if agent.effort:
        argv += ["--effort", agent.effort]
    if mode == "bwrap":  # never in scoped mode, where agy's own permission rules apply
        argv.append("--dangerously-skip-permissions")
    return [*argv, *agent.extra_args], input_text


def _codex(agent: Agent, config: Config, run_dir: Path, brief_text: str, mode: str) -> Args:
    schema = str(run_dir / paths.STRICT_SCHEMA)
    argv = ["exec", "--json", "--ephemeral", "--output-schema", schema]
    argv += ["-c", "check_for_update_on_startup=false"]
    if agent.model:
        argv += ["--model", agent.model]
    if agent.effort:
        argv += ["-c", f"model_reasoning_effort={agent.effort}"]
    if mode == "bwrap":  # always, since codex runs in bwrap mode only (AC10.6)
        argv.append("--dangerously-bypass-approvals-and-sandbox")
    return [*argv, *agent.extra_args, brief_text], None


def _claude(agent: Agent, config: Config, run_dir: Path, brief_text: str, mode: str) -> Args:
    schema = (run_dir / paths.SCHEMA).read_text(encoding="utf-8")
    # --bare ignores any subscription sign-in, and the checkout's hooks and MCP servers.
    argv = ["-p", brief_text, "--bare", "--output-format", "stream-json", "--verbose"]
    argv += ["--no-session-persistence", "--json-schema", schema]
    if agent.model:
        argv += ["--model", agent.model]
    argv += agent.extra_args
    if mode == "bwrap":
        argv.append("--dangerously-skip-permissions")
    else:  # Claude Code's own rules: edits, commits and the verify commands, nothing else
        tools = ["Bash(git add *)", "Bash(git commit *)"]
        tools += [f"Bash({command})" for command in config.verify.commands]
        argv += ["--permission-mode", "acceptEdits", "--allowedTools", *tools]
    return argv, None


def _gemini(agent: Agent, config: Config, run_dir: Path, brief_text: str, mode: str) -> Args:
    argv = ["-p", brief_text, "--output-format", "stream-json"]
    if agent.model:
        argv += ["--model", agent.model]
    if mode == "bwrap":  # always, since gemini runs in bwrap mode only (AC10.6)
        argv += ["--approval-mode", "yolo"]
    return [*argv, *agent.extra_args], None


def _command(agent: Agent, config: Config, run_dir: Path, brief_text: str, mode: str) -> Args:
    values = {
        "prompt_file": run_dir / paths.BRIEF,
        "result_file": result_file(run_dir),
        "schema_file": run_dir / paths.SCHEMA,
    }
    filled = [_PLACEHOLDER.sub(lambda m: str(values[m[1]]), arg) for arg in agent.args]
    return [*filled, *agent.extra_args], None


_ARGV = {"agy": _agy, "codex": _codex, "claude": _claude, "gemini": _gemini, "command": _command}


def result_file(run_dir: Path) -> Path:
    """Where a command agent writes its result: {result_file} (AC10.7)."""
    return run_dir / paths.OUT / paths.OUT_RESULT


def print_timeout(hard_timeout: int) -> str:
    """agy's --print-timeout: the hard timeout minus 2 minutes, but at least 1 minute."""
    return format_duration(max(hard_timeout - PRINT_TIMEOUT_MARGIN, PRINT_TIMEOUT_MIN))


def resolve_binary(binary: str, where: str = "[worker]") -> tuple[list[str], tuple[Path, ...]]:
    """An agent's `binary` split with shlex, its first word found on PATH (SPEC §6.4).

    Returns the argv prefix and the directories that hold the binary: the one it was
    found in and, when it's a link, the one its target is in.
    """
    try:
        words = shlex.split(binary)
    except ValueError as e:
        raise ChargehandError(f"{where} binary {binary!r} doesn't split into words: {e}") from None
    found = shutil.which(words[0]) if words else None
    if found is None:
        name = words[0] if words else binary
        raise ChargehandError(f"{where} binary {name!r} isn't an executable on PATH")
    path = Path(found).absolute()
    dirs = tuple(dict.fromkeys((path.parent, path.resolve().parent)))
    return [str(path), *words[1:]], dirs


def base_env(config: Config, run_id: str) -> dict[str, str]:
    """The environment of repository code in a clone, built from scratch (SPEC §6.4).

    Setup and verify commands get it as it is, and the worker gets `worker_env`. The
    fixed values win over a variable of the same name in `[sandbox] env_allow`.
    """
    allowed = config.sandbox.env_allow
    env = {name: os.environ[name] for name in allowed if name in os.environ}
    user = _user_name()
    env.update(
        HOME=str(Path.home()),
        USER=user,
        LOGNAME=user,
        TERM="dumb",
        NO_COLOR="1",
        GIT_TERMINAL_PROMPT="0",
        CHARGEHAND_RUN_ID=run_id,
    )
    return env


def worker_env(config: Config, run_id: str, agent: Agent | None = None) -> dict[str, str]:
    """base_env, plus the kind's fixed variables and, in api_key mode only, the agent's own
    key variable. No other provider's credential gets in (AC3.1, ADR 0004).
    """
    agent = agent or default_agent(config)
    env = base_env(config, run_id)
    env.update(KIND_ENV.get(agent.kind, {}))
    name = agent.api_key_env
    if agent.auth == "api_key" and name in os.environ:
        env[name] = os.environ[name]
    return env


def _user_name() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:  # no passwd entry, as in some containers
        return os.environ.get("USER") or str(os.getuid())


def reader(agent: Agent) -> "Reader":
    """The reader of `agent`'s output (SPEC §6.4.1)."""
    readers = {"codex": _Codex, "claude": _Claude, "gemini": _Gemini, "command": _Command}
    return readers.get(agent.kind, Reader)()


class Reader:
    """Turns a worker's output into the result of SPEC §6.3. This one is agy's: the last
    `result` event, or else the `json` output format's envelope.
    """

    def __init__(self) -> None:
        self.results: list[dict] = []

    def feed(self, line: str) -> None:
        """One line of the worker's stdout."""
        if (found := classify.result_of(line)) is not None:
            self.results.append(found)

    def result(self, run_dir: Path) -> dict | None:
        """The result once the worker has exited, or None when it gave none."""
        if self.results:
            return self.results[-1]
        return classify.envelope(_head(run_dir / paths.EVENTS, EVENTS_MAX))


class _Codex(Reader):
    """`codex exec --json`: turn and item events (SPEC §6.4.1)."""

    def __init__(self) -> None:
        super().__init__()
        self.seen = self.completed = False
        self.failures: list[str] = []  # turn.failed: the turn ended in an error
        self.errors: list[str] = []  # error events, which codex also sends for a retry
        self.message: str | None = None
        self.usage = dict.fromkeys(("input", "cached", "output", "reasoning"), 0)

    def feed(self, line: str) -> None:
        event = _event(line)
        kind = event.get("type")
        if kind in ("thread.started", "turn.started"):
            self.seen = True
        elif kind == "turn.completed":
            self.seen = self.completed = True
            usage = _object(event.get("usage"))
            for key, name in (
                ("input", "input_tokens"),
                ("cached", "cached_input_tokens"),
                ("output", "output_tokens"),
                ("reasoning", "reasoning_output_tokens"),
            ):
                self.usage[key] += _count(usage.get(name))
        elif kind == "turn.failed":
            self.seen = True
            self.failures.append(_message(event.get("error")))
        elif kind == "error":
            self.seen = True
            self.errors.append(_message(event))
        elif kind == "item.completed":
            item = _object(event.get("item"))
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                self.seen = True
                self.message = item["text"]

    def result(self, run_dir: Path) -> dict | None:
        if not self.seen:
            return None
        usage = _usage(
            input_tokens=self.usage["input"] - self.usage["cached"],
            cache_read_tokens=self.usage["cached"],
            output_tokens=self.usage["output"],
            thinking_tokens=self.usage["reasoning"],
        )
        # A completed turn decides: codex reports a stream it retries, such as
        # "Reconnecting... 1/5", as an error event, and the turn may still finish.
        ok = self.completed and not self.failures
        error = "" if ok else "; ".join([*self.failures, *self.errors])
        output = json_object(self.message)
        if output is not None:  # the strict schema's nulls stand for keys left out
            output = {key: value for key, value in output.items() if value is not None}
        return _result(ok, error, output, usage, self.message or "")


class _Claude(Reader):
    """`claude -p --output-format stream-json`: the `type: result` event (SPEC §6.4.1)."""

    def __init__(self) -> None:
        super().__init__()
        self.final: dict | None = None

    def feed(self, line: str) -> None:
        event = _event(line)
        if event.get("type") == "result":
            self.final = event

    def result(self, run_dir: Path) -> dict | None:
        event = self.final
        if event is None:
            return None
        ok = event.get("subtype") == "success" and not event.get("is_error")
        text = event.get("result") if isinstance(event.get("result"), str) else ""
        errors = event.get("errors")
        if isinstance(errors, list) and errors:
            error = "; ".join(str(e) for e in errors)
        else:
            error = "" if ok else text or str(event.get("subtype"))
        usage = _object(event.get("usage"))
        counts = _usage(
            input_tokens=_count(usage.get("input_tokens"))
            + _count(usage.get("cache_creation_input_tokens")),
            cache_read_tokens=_count(usage.get("cache_read_input_tokens")),
            output_tokens=_count(usage.get("output_tokens")),
        )
        denials = event.get("permission_denials")
        denied = [
            str(_object(d).get("tool_name") or "a tool")
            for d in (denials if isinstance(denials, list) else [])
        ]
        found = _result(ok, error, event.get("structured_output"), counts, text)
        if denied:
            found["denied"] = denied
        return found


class _Gemini(Reader):
    """`gemini --output-format stream-json`: assistant messages, then a `result` event."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.final: dict | None = None

    def feed(self, line: str) -> None:
        event = _event(line)
        if event.get("type") == "message" and event.get("role") == "assistant":
            if isinstance(content := event.get("content"), str):
                self.parts.append(content if event.get("delta") else content + "\n")
        elif event.get("type") == "result":
            self.final = event

    def result(self, run_dir: Path) -> dict | None:
        if self.final is None:
            return None
        ok = self.final.get("status") == "success"
        error = "" if ok else _message(self.final.get("error") or self.final.get("status"))
        stats = _object(self.final.get("stats"))
        cached = _count(stats.get("cached"))
        usage = _usage(
            input_tokens=_count(stats.get("input_tokens")) - cached,
            cache_read_tokens=cached,
            output_tokens=_count(stats.get("output_tokens")),
        )
        response = "".join(self.parts)
        return _result(ok, error, json_object(response), usage, response)


class _Command(Reader):
    """A command agent's result is the JSON object in its {result_file} (AC10.7)."""

    def feed(self, line: str) -> None:
        pass

    def result(self, run_dir: Path) -> dict | None:
        found = read_result_file(result_file(run_dir))
        return None if found is None else _result(True, "", found, _usage(), "")


def read_result_file(path: Path) -> dict | None:
    """The JSON object in `path`: a regular file of at most RESULT_FILE_MAX bytes, opened
    without following a link. None when there's no such file or it holds no object.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        data = f.read(RESULT_FILE_MAX + 1)
    if len(data) > RESULT_FILE_MAX:
        return None
    try:
        value = classify.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def json_object(text: str | None) -> dict | None:
    """The last top-level JSON object in `text`, bare or in a ```json fence, or None: the
    end of a worker's answer.

    The whole text comes first, as codex's answer is, so a fence inside one of its strings
    is never taken for the answer. Then the fenced blocks and the brace spans, the one that
    ends last first, and of those ending together the outermost, so an object earlier in
    the text never wins over a later one. A worker writes the text, so the brace spans
    tried are the last BRACE_SPANS, and the time stays linear in it.
    """
    if not text:
        return None
    text = text[-RESULT_FILE_MAX:]
    spans = _brace_spans(text)[:BRACE_SPANS]
    fences = [match.start() for match in re.finditer("```", text)]
    for start, end in zip(fences[0::2], fences[1::2], strict=False):
        newline = text.find("\n", start + 3, end)  # past the info string, as in ```json
        spans.append((start + 3 if newline == -1 else newline + 1, end))
    spans.sort(key=lambda span: (-span[1], span[0]))
    for start, end in [(0, len(text)), *spans]:
        try:
            value = classify.loads(text[start:end])
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _brace_spans(text: str) -> list[tuple[int, int]]:
    """Each closed {...} in `text`, in one pass: the one that ends last first, and of those
    ending together the outermost. Quotes count only inside a brace, so an apostrophe in
    the prose around the answer does no harm, and an unclosed brace in it is skipped.
    """
    spans, opened, in_string, escaped = [], [], False, False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif opened and char == '"':
            in_string = True
        elif char == "{":
            opened.append(index)
        elif char == "}" and opened:
            spans.append((opened.pop(), index + 1))
    return sorted(spans, key=lambda span: (-span[1], span[0]))


def _result(ok: bool, error: str, output: object, usage: dict, response: str) -> dict:
    """The result object of SPEC §6.3, in agy's shape."""
    found: dict = {"status": "SUCCESS" if ok else "ERROR", "response": response, "usage": usage}
    if error:
        found["error"] = error
    if output is not None:
        found["structured_output"] = output
    return found


def _usage(
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    thinking_tokens: int = 0,
    cache_read_tokens: int = 0,
) -> dict[str, int]:
    """Token counts as run.json keeps them; the total is input plus output, as agy's is."""
    counts = {
        "input_tokens": max(0, input_tokens),
        "output_tokens": max(0, output_tokens),
        "thinking_tokens": max(0, thinking_tokens),
        "cache_read_tokens": max(0, cache_read_tokens),
    }
    return {**counts, "total_tokens": counts["input_tokens"] + counts["output_tokens"]}


def _event(line: str) -> dict:
    """One JSON line as an object, or {} when it isn't one."""
    try:
        event = classify.loads(line)
    except ValueError:
        return {}
    return _object(event)


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _message(error: object) -> str:
    """An error event's or object's message."""
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return error["message"]
    return error if isinstance(error, str) else json.dumps(error)


def _head(path: Path, size: int) -> str:
    """The first `size` bytes of a file, decoded with replacement characters."""
    try:
        with path.open("rb") as f:
            return f.read(size).decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""
