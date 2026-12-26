"""Load and check `chargehand.toml` (SPEC §4.2): strict keys, durations, `~` expansion.

The defaults are the template that `chargehand init` writes, so the two can't drift apart.
"""

import re
import shlex
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from chargehand.errors import ConfigError

FILENAME = "chargehand.toml"

TEMPLATE = r"""[tickets]
root = ".scratch"

[integration]
base = "main"
branch_prefix = "crew"
verify_merged = true

[worker]
binary = "agy"
model = ""
effort = ""
auth = "account"
api_key_env = ""
max_parallel = 2
hard_timeout = "45m"
stall_timeout = "15m"
stdin_mode = "devnull"
prompt_via = "argv"
extra_args = []
soft_deny_patterns = ['(?i)soft[- ]?denied', '(?i)requires approval']
quota_patterns = ['(?i)\b429\b', '(?i)resource_exhausted', '(?i)quota', '(?i)rate limit']
auth_patterns = ['(?i)authentication required', '(?i)please sign in']

[sandbox]
mode = "auto"
agy_state_dir = "~/.gemini/antigravity-cli"
ro_paths = ["~/.cargo/bin", "~/.rustup", "~/.local/bin", "~/.local/share/uv"]
rw_paths = ["~/.cargo/registry", "~/.cargo/git", "~/.cache/uv"]
env_allow = ["PATH", "LANG", "LC_ALL", "CARGO_HOME", "RUSTUP_HOME", "UV_CACHE_DIR"]

[setup]
commands = []

[verify]
commands = []
timeout = "20m"

[limits]
max_attempts = 2
max_files = 25
max_lines = 600
lockfiles = ["Cargo.lock", "uv.lock", "package-lock.json", "pnpm-lock.yaml", "poetry.lock"]
forbidden_paths = [".github/**", ".claude/**", ".agents/**", "CLAUDE.md", "AGENTS.md", "chargehand.toml", ".scratch/**"]
test_paths = ["tests/**", "test/**", "**/test_*.py", "**/*_test.*", "**/*.test.*", "**/*.spec.*"]
test_patterns = ['^\s*(async\s+)?def test_', '^\s*#\[(tokio::)?test\]', '^\s*(it|test|describe)\(']

[gates]
gitleaks = "required"
extra = []

[review]
agent = ""
decides = false

[pricing]
input_per_mtok = 0.0
output_per_mtok = 0.0
"""  # noqa: E501 (the template is SPEC §4.2's text, verbatim)


@dataclass(frozen=True)
class Tickets:
    root: str


@dataclass(frozen=True)
class Integration:
    base: str
    branch_prefix: str
    verify_merged: bool


@dataclass(frozen=True)
class Worker:
    binary: str
    model: str
    effort: str
    auth: str
    api_key_env: str
    max_parallel: int
    hard_timeout: int  # seconds
    stall_timeout: int  # seconds
    stdin_mode: str
    prompt_via: str
    extra_args: tuple[str, ...]
    soft_deny_patterns: tuple[str, ...]
    quota_patterns: tuple[str, ...]
    auth_patterns: tuple[str, ...]


@dataclass(frozen=True)
class Sandbox:
    mode: str
    agy_state_dir: Path
    ro_paths: tuple[Path, ...]
    rw_paths: tuple[Path, ...]
    env_allow: tuple[str, ...]


@dataclass(frozen=True)
class Setup:
    commands: tuple[str, ...]


@dataclass(frozen=True)
class Verify:
    commands: tuple[str, ...]
    timeout: int  # seconds


@dataclass(frozen=True)
class Limits:
    max_attempts: int
    max_files: int
    max_lines: int
    lockfiles: tuple[str, ...]
    forbidden_paths: tuple[str, ...]
    test_paths: tuple[str, ...]
    test_patterns: tuple[str, ...]


@dataclass(frozen=True)
class Gates:
    gitleaks: str
    extra: tuple[str, ...]


@dataclass(frozen=True)
class Review:
    agent: str  # the agent that gives advice once a run's gates pass (AC11.6); "" for none
    decides: bool  # `run` accepts and rejects by that advice, with no lead (AC12.8)


@dataclass(frozen=True)
class Pricing:
    input_per_mtok: float
    output_per_mtok: float


KINDS = ("agy", "codex", "claude", "gemini", "command")
WORKER_AGENT = "agy"  # the agent that [worker] configures (SPEC §4.2.1)
PLACEHOLDERS = ("prompt_file", "result_file", "schema_file")  # in a command agent's args
# Provider credential variables, which [sandbox] env_allow may not name (AC3.1, ADR 0004).
CREDENTIAL_VARIABLES = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "OPENAI_API_KEY",
        "CODEX_API_KEY",
        "CODEX_ACCESS_TOKEN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
    }
)


@dataclass(frozen=True)
class Agent:
    """One worker CLI and its settings (SPEC §4.2.1). `[worker]` is the agent named agy."""

    name: str
    kind: str  # agy, codex, claude, gemini or command
    binary: str
    args: tuple[str, ...]  # a command agent's argv template (AC10.7)
    model: str
    effort: str
    auth: str
    api_key_env: str
    max_parallel: int
    hard_timeout: int  # seconds
    stall_timeout: int  # seconds
    stdin_mode: str
    prompt_via: str
    extra_args: tuple[str, ...]
    skills: tuple[str, ...]
    state_dirs: tuple[Path, ...]  # bound writable for its worker in bwrap mode (SPEC §6.5)
    keyring: bool  # its worker gets the session bus filtered to the Secret Service (§6.5)
    soft_deny_patterns: tuple[str, ...]
    quota_patterns: tuple[str, ...]
    auth_patterns: tuple[str, ...]
    # More names in state_dirs that its CLI loads as config, guarded like its kind's (§6.5).
    config_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class Agents:
    default: str  # the default agent's name (AC10.1)
    max_parallel: int  # active runs across all agents; 0 means no overall cap (AC10.3)
    all: tuple[Agent, ...]  # in config order

    def get(self, name: str) -> Agent | None:
        return next((agent for agent in self.all if agent.name == name), None)


@dataclass(frozen=True)
class Config:
    tickets: Tickets
    integration: Integration
    worker: Worker
    sandbox: Sandbox
    setup: Setup
    verify: Verify
    limits: Limits
    gates: Gates
    review: Review
    pricing: Pricing
    agents: Agents


_DURATION = re.compile(r"([0-9]+)([smh])")
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600}


def parse_duration(text: str) -> int:
    """Seconds in a duration written `90s`, `15m` or `1h`. Raises ValueError otherwise."""
    match = _DURATION.fullmatch(text)
    if not match or int(match[1]) == 0:
        raise ValueError(f"{text!r} is not a duration like 90s, 15m or 1h")
    return int(match[1]) * _UNIT_SECONDS[match[2]]


def format_duration(seconds: int) -> str:
    """`seconds` written the way parse_duration reads it, in the largest whole unit."""
    for unit, size in (("h", 3600), ("m", 60)):
        if seconds and seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


# Each converter checks one value and returns it in its final form. `where` names the key.
Converter = Callable[[str, object], object]


def _text(where: str, value: object) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{where} must be a string")
    return value


def _word(where: str, value: object) -> str:
    if not _text(where, value).strip():
        raise ConfigError(f"{where} must not be empty")
    return str(value)


def _flag(where: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{where} must be true or false")
    return value


def _count(where: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConfigError(f"{where} must be a whole number of at least 1")
    return value


def _price(where: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        raise ConfigError(f"{where} must be a number of at least 0")
    return float(value)


def _duration(where: str, value: object) -> int:
    try:
        return parse_duration(_text(where, value))
    except ValueError as e:
        raise ConfigError(f"{where}: {e}") from None


def _texts(where: str, value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{where} must be a list of strings")
    return tuple(value)


def _patterns(where: str, value: object) -> tuple[str, ...]:
    patterns = _texts(where, value)
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as e:
            raise ConfigError(f"{where}: {pattern!r} is not a valid regex: {e}") from None
    return patterns


def _path(where: str, value: object) -> Path:
    path = Path(_word(where, value)).expanduser()
    if not path.is_absolute():
        raise ConfigError(f"{where}: {value!r} must be absolute or start with ~")
    return path


def _paths(where: str, value: object) -> tuple[Path, ...]:
    return tuple(_path(where, item) for item in _texts(where, value))


_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _env_name(where: str, value: object) -> str:
    name = _text(where, value)
    if name and not _ENV_NAME.fullmatch(name):
        raise ConfigError(f"{where}: {name!r} is not an environment variable name")
    return name


def _env_names(where: str, value: object) -> tuple[str, ...]:
    return tuple(_env_name(where, item) or _word(where, item) for item in _texts(where, value))


# Go's flag package takes one dash or two, and a value after "=".
_SKIP_PERMISSIONS = re.compile(r"--?dangerously-skip-permissions(=.*)?")

_PREFIX_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


def _branch_prefix(where: str, value: object) -> str:
    prefix = _word(where, value)
    for segment in prefix.split("/"):
        if (
            not _PREFIX_SEGMENT.fullmatch(segment)
            or ".." in segment
            or segment.endswith((".", ".lock"))
        ):
            raise ConfigError(f"{where}: {prefix!r} is not a branch name prefix like crew")
    return prefix


def _choice(*options: str) -> Converter:
    def convert(where: str, value: object) -> str:
        if value not in options:
            raise ConfigError(f"{where} must be one of: {', '.join(options)}")
        return str(value)

    return convert


_SECTIONS: dict[str, tuple[type, dict[str, Converter]]] = {
    "tickets": (Tickets, {"root": _word}),
    "integration": (
        Integration,
        {"base": _word, "branch_prefix": _branch_prefix, "verify_merged": _flag},
    ),
    "worker": (
        Worker,
        {
            "binary": _word,
            "model": _text,
            "effort": _text,
            "auth": _choice("account", "api_key"),
            "api_key_env": _env_name,
            "max_parallel": _count,
            "hard_timeout": _duration,
            "stall_timeout": _duration,
            "stdin_mode": _choice("devnull", "pty"),
            "prompt_via": _choice("argv", "stream"),
            "extra_args": _texts,
            "soft_deny_patterns": _patterns,
            "quota_patterns": _patterns,
            "auth_patterns": _patterns,
        },
    ),
    "sandbox": (
        Sandbox,
        {
            "mode": _choice("auto", "bwrap", "scoped"),
            "agy_state_dir": _path,
            "ro_paths": _paths,
            "rw_paths": _paths,
            "env_allow": _env_names,
        },
    ),
    "setup": (Setup, {"commands": _texts}),
    "verify": (Verify, {"commands": _texts, "timeout": _duration}),
    "limits": (
        Limits,
        {
            "max_attempts": _count,
            "max_files": _count,
            "max_lines": _count,
            "lockfiles": _texts,
            "forbidden_paths": _texts,
            "test_paths": _texts,
            "test_patterns": _patterns,
        },
    ),
    "gates": (Gates, {"gitleaks": _choice("required", "optional"), "extra": _texts}),
    "review": (Review, {"agent": _text, "decides": _flag}),
    "pricing": (Pricing, {"input_per_mtok": _price, "output_per_mtok": _price}),
}


def parse(text: str, source: str = FILENAME) -> Config:
    """Check `text` and merge it over the defaults. Unknown sections and keys are errors."""
    try:
        given = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{source}: {e}") from None
    raw = tomllib.loads(TEMPLATE)
    for section, values in given.items():
        if section == "agents":
            continue  # its agent tables are read once [worker] and [sandbox] are known
        if section not in _SECTIONS:
            raise ConfigError(f"{source}: unknown section [{section}]")
        if not isinstance(values, dict):
            raise ConfigError(f"{source}: [{section}] must be a table")
        for key, value in values.items():
            if key not in _SECTIONS[section][1]:
                raise ConfigError(f"{source}: unknown key {key!r} in [{section}]")
            raw[section][key] = value
    sections = {}
    for section, (cls, converters) in _SECTIONS.items():
        values = {
            key: convert(f"{source}: [{section}] {key}", raw[section][key])
            for key, convert in converters.items()
        }
        sections[section] = cls(**values)
    config = Config(**sections, agents=_agents(given, raw, sections, source))
    if config.review.agent and config.agents.get(config.review.agent) is None:
        raise ConfigError(
            f"{source}: [review] agent names {config.review.agent!r}, which isn't an agent"
        )
    if config.review.decides and not config.review.agent:
        raise ConfigError(f"{source}: [review] decides needs [review] agent")
    if config.worker.auth == "api_key" and not config.worker.api_key_env:
        raise ConfigError(f'{source}: [worker] auth = "api_key" needs api_key_env')
    try:
        binary_words = shlex.split(config.worker.binary)
    except ValueError as e:
        raise ConfigError(f"{source}: [worker] binary doesn't split into words: {e}") from None
    words = (*binary_words, *config.worker.extra_args)
    if any(_SKIP_PERMISSIONS.fullmatch(w) for w in words):
        raise ConfigError(
            f"{source}: [worker] binary and extra_args can't pass "
            "--dangerously-skip-permissions; Chargehand adds it in bwrap mode only"
        )
    if (word := _kind_flag("agy", words)) is not None:
        raise ConfigError(
            f"{source}: [worker] binary and extra_args can't pass {word!r}; Chargehand sets "
            "the agy approval flags itself, in bwrap mode only (AC7.2)"
        )
    if config.worker.prompt_via == "stream" and config.worker.stdin_mode == "pty":
        raise ConfigError(
            f'{source}: [worker] prompt_via = "stream" writes the brief to stdin, '
            'so it needs stdin_mode = "devnull"'
        )
    keys = (CREDENTIAL_VARIABLES | {agent.api_key_env for agent in config.agents.all}) - {""}
    for name in config.sandbox.env_allow:
        if name in keys:
            raise ConfigError(
                f"{source}: [sandbox] env_allow can't pass {name}, a provider's credential "
                "variable; an agent gets its own key in api_key mode only (AC3.1)"
            )
    return config


_AGENT_NAME = re.compile(r"[a-z][a-z0-9-]*")
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
_COMMON_KEYS = frozenset(
    {
        "kind",
        "binary",
        "model",
        "auth",
        "api_key_env",
        "max_parallel",
        "hard_timeout",
        "stall_timeout",
        "stdin_mode",
        "extra_args",
        "skills",
        "state_dirs",
        "config_files",
        "soft_deny_patterns",
        "quota_patterns",
        "auth_patterns",
    }
)
_KIND_KEYS = {
    "agy": _COMMON_KEYS | {"effort", "prompt_via"},
    "codex": _COMMON_KEYS | {"effort", "keyring"},
    "claude": _COMMON_KEYS,
    "gemini": _COMMON_KEYS | {"keyring"},
    "command": (_COMMON_KEYS - {"model"}) | {"args"},
}
_429 = r"(?i)\b429\b"
# What each kind's table defaults to, beyond the common defaults (SPEC §4.2.1, §6.4.1).
_KIND_DEFAULTS: dict[str, dict[str, object]] = {
    "codex": {
        "api_key_env": "CODEX_API_KEY",
        "state_dirs": ["~/.codex"],
        "soft_deny_patterns": [],
        "quota_patterns": [_429, r"(?i)rate.?limit", r"(?i)quota", r"(?i)usage limit"],
        "auth_patterns": [r"(?i)\b401\b", r"(?i)unauthorized", r"(?i)not logged in"],
    },
    "claude": {
        "auth": "api_key",
        "api_key_env": "ANTHROPIC_API_KEY",
        "soft_deny_patterns": [],
        "quota_patterns": [
            _429,
            r"(?i)rate.?limit",
            r"(?i)credit balance",
            r"(?i)spend limit",
            r"(?i)usage limit",
        ],
        "auth_patterns": [
            r"(?i)invalid api key",
            r"(?i)not logged in",
            r"(?i)could not resolve authentication",
            r"(?i)authentication_failed",
            r"(?i)\b401\b",
            r"(?i)oauth_org_not_allowed",
        ],
    },
    "gemini": {
        "api_key_env": "GEMINI_API_KEY",
        "state_dirs": ["~/.gemini"],
        "soft_deny_patterns": [],
        "quota_patterns": [_429, r"(?i)resource_exhausted", r"(?i)quota", r"(?i)rate limit"],
        "auth_patterns": [
            r"(?i)failed to sign in",
            r"(?i)auth method",
            r"(?i)api key not valid",
            r"(?i)\b401\b",
        ],
    },
}
# The approval and sandbox flags Chargehand sets itself, and the ones that widen what a
# worker may do without asking, which no config may pass (AC7.2). agy's --settings and
# --mode can change its permissions for the session, and --add-dir what it may reach.
# codex's --trust saves the project's trust in the human's config.toml, for later sessions.
_KIND_FLAGS = {
    "agy": re.compile(r"--?(dangerously-skip-permissions|settings|mode|add-dir)(=.*)?"),
    "codex": re.compile(
        r"--(dangerously-bypass-approvals-and-sandbox|yolo|sandbox|full-auto|ask-for-approval"
        r"|trust)(=.*)?|-[sa].*"
    ),
    "claude": re.compile(
        r"--((allow-)?dangerously-skip-permissions|permission-mode|allowedTools|allowed-tools"
        r"|disallowedTools|disallowed-tools|settings|permission-prompt-tool|add-dir|mcp-config)"
        r"(=.*)?"
    ),
    "gemini": re.compile(r"--(yolo|approval-mode|allowed-tools)(=.*)?|-y"),
}
# codex's -c/--config: a `key=value` override, the value as the next word or joined to it.
_CODEX_CONFIG = re.compile(r"(-c|--config)(=?(?P<value>.+))?")
_CODEX_CONFIG_KEY = re.compile(r"\s*(approval_policy|sandbox_mode|sandbox_workspace_write)\b")


def _kind_flag(kind: str, words: Sequence[str]) -> str | None:
    """The first of `words` that passes one of `kind`'s approval flags (_KIND_FLAGS), or a
    codex config override of its approval or sandbox settings."""
    flags = _KIND_FLAGS.get(kind)
    for i, word in enumerate(words):
        if flags is not None and flags.fullmatch(word):
            return word
        if kind == "codex" and (match := _CODEX_CONFIG.fullmatch(word)):
            value = match["value"] or (words[i + 1] if i + 1 < len(words) else "")
            if _CODEX_CONFIG_KEY.match(value):
                return f"{word} {value}" if match["value"] is None else word
    return None


def _cap(where: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(f"{where} must be a whole number of at least 0")
    return value


def _skills(where: str, value: object) -> tuple[str, ...]:
    names = _texts(where, value)
    for name in names:
        if not _AGENT_NAME.fullmatch(name):
            raise ConfigError(f"{where}: {name!r} isn't a skill name like code")
    return names


def _config_files(where: str, value: object) -> tuple[str, ...]:
    """File names only, as in adapter.CONFIG_FILES. Each guarded path's directory is then a
    state directory itself, which the worker can't swap for a symlink that sends the check
    after it to a file outside its sandbox (SPEC §6.5)."""
    names = _texts(where, value)
    for name in names:
        if name in ("", ".", "..") or "/" in name or "\0" in name:
            raise ConfigError(f"{where}: {name!r} must be a file name, without /")
    return names


_AGENT_KEYS: dict[str, Converter] = {
    "binary": _word,
    "args": _texts,
    "model": _text,
    "effort": _text,
    "auth": _choice("account", "api_key"),
    "api_key_env": _env_name,
    "max_parallel": _count,
    "hard_timeout": _duration,
    "stall_timeout": _duration,
    "stdin_mode": _choice("devnull", "pty"),
    "prompt_via": _choice("argv", "stream"),
    "extra_args": _texts,
    "skills": _skills,
    "state_dirs": _paths,
    "config_files": _config_files,
    "keyring": _flag,
    "soft_deny_patterns": _patterns,
    "quota_patterns": _patterns,
    "auth_patterns": _patterns,
}


def _agents(given: dict, raw: dict, sections: dict, source: str) -> Agents:
    """The agents of SPEC §4.2.1: `[worker]` as agy, then the `[agents.<name>]` tables.

    A file without agent tables has the agy agent only, as before Phase 6. Once it has
    some, `[worker]` counts only when the file has it (AC10.1).
    """
    table = given.get("agents", {})
    if not isinstance(table, dict):
        raise ConfigError(f"{source}: [agents] must be a table")
    default, overall, found = "", 0, []
    for key, value in table.items():
        if isinstance(value, dict):
            found.append(_agent(key, value, raw, source))
        elif key == "default":
            default = _text(f"{source}: [agents] default", value)
        elif key == "max_parallel":
            overall = _cap(f"{source}: [agents] max_parallel", value)
        else:
            raise ConfigError(f"{source}: unknown key {key!r} in [agents]")
    agents = []
    if not found or "worker" in given:
        if any(agent.name == WORKER_AGENT for agent in found):
            raise ConfigError(f"{source}: [worker] and [agents.agy] both configure the agent agy")
        agents.append(_worker_agent(sections["worker"], sections["sandbox"]))
    agents += found
    for index, agent in enumerate(agents):  # one account per provider (ADR 0004)
        for other in agents[:index]:
            if agent.kind == other.kind != "command" and _sign_in(agent) != _sign_in(other):
                raise ConfigError(
                    f"{source}: agents {other.name} and {agent.name} are {agent.kind} agents "
                    "that sign in differently; there's one account per provider (ADR 0004)"
                )
    names = [agent.name for agent in agents]
    if default and default not in names:
        raise ConfigError(f"{source}: [agents] default names {default!r}, which isn't an agent")
    return Agents(default or names[0], overall, tuple(agents))


def account_of(agent: Agent) -> str:
    """The account an agent signs in with, which its quota cooldown belongs to (AC6.1): its
    kind, since there's one account per provider (ADR 0004), or a command agent's name.
    """
    return f"command:{agent.name}" if agent.kind == "command" else agent.kind


def _sign_in(agent: Agent) -> tuple[str, str]:
    return agent.auth, agent.api_key_env if agent.auth == "api_key" else ""


def _worker_agent(worker: Worker, sandbox: Sandbox) -> Agent:
    """`[worker]` as the agent named agy, with agy's state directory (SPEC §4.2.1)."""
    return Agent(
        name=WORKER_AGENT,
        kind="agy",
        binary=worker.binary,
        args=(),
        model=worker.model,
        effort=worker.effort,
        auth=worker.auth,
        api_key_env=worker.api_key_env,
        max_parallel=worker.max_parallel,
        hard_timeout=worker.hard_timeout,
        stall_timeout=worker.stall_timeout,
        stdin_mode=worker.stdin_mode,
        prompt_via=worker.prompt_via,
        extra_args=worker.extra_args,
        skills=("code",),
        state_dirs=(sandbox.agy_state_dir,),
        keyring=True,  # agy signs in through the keyring (docs/SPIKE.md P5b)
        soft_deny_patterns=worker.soft_deny_patterns,
        quota_patterns=worker.quota_patterns,
        auth_patterns=worker.auth_patterns,
    )


def _agent(name: str, values: dict, raw: dict, source: str) -> Agent:
    """One `[agents.<name>]` table, checked against its kind's keys and rules."""
    where = f"{source}: [agents.{name}]"
    if not _AGENT_NAME.fullmatch(name):
        raise ConfigError(f"{where}: an agent's name must match [a-z][a-z0-9-]*")
    kind = values.get("kind")
    if kind not in KINDS:
        raise ConfigError(f"{where} kind must be one of: {', '.join(KINDS)}")
    if name == WORKER_AGENT and kind != "agy":  # run records without an agent are agy's
        raise ConfigError(f'{where}: the agent named agy must have kind = "agy"')
    for key in values:
        if key not in _KIND_KEYS[kind]:
            raise ConfigError(f"{where}: unknown key {key!r} for a {kind} agent")
    if kind == "command":
        for key in ("binary", "args"):
            if key not in values:
                raise ConfigError(f"{where}: a command agent needs {key}")
    worker = raw["worker"]
    merged = {
        "binary": kind,
        "args": [],
        "model": "",
        "effort": "",
        "auth": "account",
        "api_key_env": "",
        "max_parallel": 2,
        "hard_timeout": worker["hard_timeout"],
        "stall_timeout": worker["stall_timeout"],
        "stdin_mode": "devnull",
        "prompt_via": "argv",
        "extra_args": [],
        "skills": ["code"],
        "state_dirs": [raw["sandbox"]["agy_state_dir"]] if kind == "agy" else [],
        "config_files": [],
        "keyring": kind == "agy",  # codex and gemini only on request, for its risk
        **{key: _TEMPLATE_WORKER[key] for key in _PATTERN_KEYS},
        **_KIND_DEFAULTS.get(kind, {}),
        **{key: value for key, value in values.items() if key != "kind"},
    }
    agent = Agent(
        name=name,
        kind=kind,
        **{key: convert(f"{where} {key}", merged[key]) for key, convert in _AGENT_KEYS.items()},
    )
    if kind == "claude" and agent.auth != "api_key":
        raise ConfigError(
            f'{where}: a claude agent uses an API key only (ADR 0004): auth = "api_key"'
        )
    if agent.auth == "api_key" and not agent.api_key_env:
        raise ConfigError(f'{where} auth = "api_key" needs api_key_env')
    try:
        words = shlex.split(agent.binary)
    except ValueError as e:
        raise ConfigError(f"{where} binary doesn't split into words: {e}") from None
    if (word := _kind_flag(kind, (*words, *agent.extra_args))) is not None:
        raise ConfigError(
            f"{where} binary and extra_args can't pass {word!r}; Chargehand sets the "
            f"{kind} approval flags itself, in bwrap mode only (AC7.2)"
        )
    if agent.prompt_via == "stream" and agent.stdin_mode == "pty":
        raise ConfigError(f'{where} prompt_via = "stream" needs stdin_mode = "devnull"')
    if kind == "command":
        used = {found for arg in agent.args for found in _PLACEHOLDER.findall(arg)}
        if unknown := sorted(used - set(PLACEHOLDERS)):
            raise ConfigError(
                f"{where} args: {{{unknown[0]}}} isn't one of "
                + ", ".join(f"{{{name}}}" for name in PLACEHOLDERS)
            )
        if "prompt_file" not in used:
            raise ConfigError(f"{where} args must pass {{prompt_file}}, the brief's path")
    return agent


_PATTERN_KEYS = ("soft_deny_patterns", "quota_patterns", "auth_patterns")
_TEMPLATE_WORKER = tomllib.loads(TEMPLATE)["worker"]


def load(repo_root: Path) -> Config:
    """The repo's `chargehand.toml`, or the defaults when there's no such file."""
    path = repo_root / FILENAME
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        text = ""
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"can't read {path}: {e}") from None
    return parse(text, source=str(path))


def write_template(repo_root: Path) -> bool:
    """Write the template to the repo's `chargehand.toml` unless something is there already.

    Returns True when it wrote the file. It never overwrites, even a dangling link.
    """
    path = repo_root / FILENAME
    try:
        with path.open("x", encoding="utf-8") as f:
            f.write(TEMPLATE)
    except FileExistsError:
        return False
    except OSError as e:
        raise ConfigError(f"can't write {path}: {e}") from None
    return True
