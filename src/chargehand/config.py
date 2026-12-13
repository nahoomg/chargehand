"""Load and check `chargehand.toml` (SPEC §4.2): strict keys, durations, `~` expansion.

The defaults are the template that `chargehand init` writes, so the two can't drift apart.
"""

import re
import shlex
import tomllib
from collections.abc import Callable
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
class Pricing:
    input_per_mtok: float
    output_per_mtok: float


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
    pricing: Pricing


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
    config = Config(**sections)
    if config.worker.auth == "api_key" and not config.worker.api_key_env:
        raise ConfigError(f'{source}: [worker] auth = "api_key" needs api_key_env')
    try:
        binary_words = shlex.split(config.worker.binary)
    except ValueError as e:
        raise ConfigError(f"{source}: [worker] binary doesn't split into words: {e}") from None
    if any(_SKIP_PERMISSIONS.fullmatch(w) for w in (*binary_words, *config.worker.extra_args)):
        raise ConfigError(
            f"{source}: [worker] binary and extra_args can't pass "
            "--dangerously-skip-permissions; Chargehand adds it in bwrap mode only"
        )
    if config.worker.prompt_via == "stream" and config.worker.stdin_mode == "pty":
        raise ConfigError(
            f'{source}: [worker] prompt_via = "stream" writes the brief to stdin, '
            'so it needs stdin_mode = "devnull"'
        )
    return config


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
