"""The Claude Code plugin: the guard hook (AC9.1) and the manifests (AC9.2, SPEC §10).

`claude plugin validate` is the authoritative check of the manifests. These tests cover
what runs in CI without Claude Code.
"""

import ast
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

import chargehand

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"
GUARD = PLUGIN / "hooks" / "guard.py"


def guard(event, **env):
    """Run the guard on `event` (JSON-encoded unless it's already text or bytes)."""
    data = event if isinstance(event, str | bytes) else json.dumps(event)
    result = subprocess.run(
        [sys.executable, str(GUARD)],
        input=data.encode() if isinstance(data, str) else data,
        capture_output=True,
        timeout=30,
        env={"PATH": os.environ["PATH"], **env},
        check=False,
    )
    return result.returncode, result.stderr.decode()


def bash(command):
    return {"tool_name": "Bash", "tool_input": {"command": command}}


BLOCKED_COMMANDS = [
    # git push, however it's spelled
    "git push",
    "git push -u origin HEAD",
    "git -C /tmp/repo push origin main",
    'git -C "/home/natnex/agent runner" push origin main',
    'git --git-dir="/a b/.git" push',
    "env git push",
    "cd repo && git -c push.default=current push",
    # agy, directly or through a wrapper or a shell
    "agy -p hi",
    "/home/u/.local/bin/agy models",
    '"agy" --version',
    "FOO=1 agy -p hi",
    "env agy -p hi",
    "env -i FOO=1 agy -p hi",
    "nohup agy -p hi > /dev/null &",
    "command agy -p hi",
    "exec agy -p hi",
    "timeout 5m agy -p hi",
    "sudo -u me agy",
    "ls | xargs agy -p",
    "bash -c 'agy -p hi'",
    'env sh -c "nohup agy -p hi"',
    "eval agy -p hi",
    "echo start; agy -p hi",
    "true && agy -p hi",
    "false || agy -p hi",
    "(agy -p hi)",
    "x=$(agy -p hi)",
    "echo `agy -p hi`",
    "if true; then agy -p hi; fi",
    "ls\nagy -p hi",
    "2>/dev/null agy -p hi",
    "cat <<'EOF'\nit's a heredoc\nEOF\nagy -p hi",
    # A `#` doesn't hide what follows it.
    "# start a worker\nagy -p hi",
    "ls  # list first\nagy -p hi",
    "# don't forget\nagy -p hi",
    "echo a#b; agy -p hi",
    "curl -s https://example.com/x#frag && agy -p hi",
    # Command substitution, even inside double quotes.
    'out="$(agy -p hi)"',
    'echo "$(agy -p hi)"',
    'echo "`agy -p hi`"',
    "echo $(cd /tmp && agy -p hi)",
    # Assignments and paths that need more than plain words.
    "PATH=/opt/agy:/usr/bin agy -p hi",
    "PATH=$HOME/.local/bin:$PATH agy -p hi",
    "${HOME}/.local/bin/agy -p hi",
    # A shell's -c, combined with other options.
    "bash -lc 'agy -p hi'",
    "sh -ec 'agy -p hi'",
    # Substitutions with parentheses inside, and process substitution.
    'out="$(agy -p "$(cat brief.md)")"',
    'echo "$(agy -p "fix (draft)")"',
    "cat <(agy -p hi)",
    "tee >(agy -p hi) < notes.txt",
    # Commands that run a string as a shell command, or the words after an option.
    'script -qc "agy -p hi" /dev/null',
    "script --command='agy -p hi' /dev/null",
    "flock /tmp/lock -c 'agy -p hi'",
    "flock /tmp/lock agy -p hi",
    "flock -n /tmp/lock agy -p hi",
    "flock -x /tmp/lock env agy -p hi",
    "find . -name '*.md' -exec agy -p {} ;",
    # the skip-permissions flag, in either spelling
    "chargehand dispatch calc/01 --dangerously-skip-permissions",
    "tool -dangerously-skip-permissions=true",
    # writes to chargehand.toml
    "echo '[worker]' > chargehand.toml",
    "sed -i 's/a/b/' chargehand.toml",
    "rm chargehand.toml",
    "printf x >> ./chargehand.toml",
    "echo x 2>/dev/null >chargehand.toml",
    "cat new.toml | tee chargehand.toml > /dev/null",
    "cp /tmp/new.toml chargehand.toml",
    "mv chargehand.toml /tmp/old.toml",
    "sed -Ei 's/a/b/' chargehand.toml",
    "perl -pi -e 's/a/b/' chargehand.toml",
    "dd if=/tmp/x of=chargehand.toml",
    "bash -c 'echo x > chargehand.toml'",
    "echo $(rm chargehand.toml)",
    "cat > chargehand.toml <<'EOF'\n[worker]\nEOF",
]

ALLOWED_COMMANDS = [
    "ls -la",
    "chargehand dispatch calc/01 --note-file /tmp/chargehand-notes/calc-01.md",
    "chargehand status --json",
    "chargehand wait --any --timeout 9m",
    "chargehand wait --any --timeout 3h",
    "chargehand run --feature calc --notes-dir /tmp/chargehand-notes",
    "git status",
    "git log --oneline crew/integration/calc",
    "grep -rn agy src/",
    "echo agy",
    "which agy",
    "command -v agy",
    "cat chargehand.toml",
    # Naming the config is no write: these redirect output elsewhere or to no file.
    "cat chargehand.toml 2>&1 | head",
    "grep -n verify chargehand.toml 2>/dev/null",
    "git diff -- chargehand.toml > /tmp/config.diff",
    "cp chargehand.toml /tmp/backup.toml",
    "sed -n 1,5p chargehand.toml",
    "cat > /tmp/notes.md <<'EOF'\nSee chargehand.toml for the verify commands\nEOF",
    "bash -lc 'grep -c x chargehand.toml' 2>&1",
    "uv run pytest -q",
    "ls # agy comes later",
    'git -C "/home/natnex/agent runner" status',
    "bash -lc 'uv run pytest -q'",
    "git commit -m \"$(cat <<'EOF'\nIt's done\nEOF\n)\"",
]


@pytest.mark.parametrize(
    ("event", "allowed"),
    [
        *((bash(command), False) for command in BLOCKED_COMMANDS),
        *((bash(command), True) for command in ALLOWED_COMMANDS),
        ({"tool_name": "Edit", "tool_input": {"file_path": "/repo/chargehand.toml"}}, False),
        ({"tool_name": "Write", "tool_input": {"file_path": "chargehand.toml"}}, False),
        (
            {"tool_name": "NotebookEdit", "tool_input": {"notebook_path": "/r/chargehand.toml/"}},
            False,
        ),
        ({"tool_name": "Edit", "tool_input": {"file_path": "/repo/src/calc.py"}}, True),
        ({"tool_name": "Read", "tool_input": {"file_path": "/repo/chargehand.toml"}}, True),
        # Input that isn't a JSON object with the expected fields fails closed.
        ("", False),
        ("not json", False),
        (b"\xff\xfe", False),
        ("[]", False),
        ("null", False),
        ("42", False),
        ({"tool_name": "Bash"}, False),
        ({"tool_input": {"command": "ls"}}, False),
        ({"tool_name": 7, "tool_input": {"command": "ls"}}, False),
        ({"tool_name": "Bash", "tool_input": ["ls"]}, False),
        ({"tool_name": "Bash", "tool_input": {"command": 5}}, False),
        ({"tool_name": "Bash", "tool_input": {}}, False),
        ({"tool_name": "Edit", "tool_input": {}}, False),
        ({"tool_name": "Write", "tool_input": {"file_path": None}}, False),
    ],
    ids=lambda value: repr(value)[:60] if not isinstance(value, bool) else str(value),
)
def test_ac9_1_guard_hook(event, allowed):
    code, err = guard(event)
    if allowed:
        assert (code, err) == (0, "")
    else:
        assert code == 2
        assert err.startswith("Blocked by the Chargehand guard: ")


def test_guard_lets_the_human_allow_config_edits():
    edit = {"tool_name": "Edit", "tool_input": {"file_path": "/repo/chargehand.toml"}}
    assert guard(edit, CHARGEHAND_ALLOW_CONFIG_EDIT="1") == (0, "")
    assert guard(bash("sed -i s/a/b/ chargehand.toml"), CHARGEHAND_ALLOW_CONFIG_EDIT="1") == (0, "")
    # The switch never lets agy or a push through.
    assert guard(bash("env agy -p hi"), CHARGEHAND_ALLOW_CONFIG_EDIT="1")[0] == 2


def test_guard_annotations_stay_strings():
    # hooks.json runs the guard under any python3 on PATH. Evaluated `str | None`
    # annotations would crash it on Python 3.9 at import, and exit 1 means allow.
    tree = ast.parse(GUARD.read_text())
    first = next(node for node in tree.body if isinstance(node, ast.ImportFrom | ast.Import))
    assert isinstance(first, ast.ImportFrom)
    assert (first.module, [alias.name for alias in first.names]) == ("__future__", ["annotations"])


def test_guard_blocks_when_it_crashes(tmp_path):
    # A guard that raises must still exit 2: Claude Code treats exit 1 as allow.
    broken = tmp_path / "guard.py"
    broken.write_text(
        GUARD.read_text().replace(
            "def main() -> None:\n", "def main() -> None:\n    raise RuntimeError('boom')\n"
        )
    )
    result = subprocess.run(
        [sys.executable, str(broken)],
        input=json.dumps(bash("ls")).encode(),
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 2
    assert b"the guard failed (RuntimeError)" in result.stderr


def frontmatter(path):
    """The `key: value` lines between a markdown file's opening `---` lines."""
    match = re.match(r"---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.S)
    assert match, f"{path} has no frontmatter"
    values = {}
    for line in match[1].splitlines():
        key, _, value = line.partition(":")
        assert key.strip() and _, f"{path}: bad frontmatter line {line!r}"
        values[key.strip()] = value.strip().strip('"')
    return values


def test_ac9_2_plugin_manifest_valid():
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == "chargehand"
    assert manifest["version"] == chargehand.__version__
    assert manifest["description"] and manifest["author"]["name"]
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    assert market["name"] and market["owner"]["name"]
    for entry in market["plugins"]:
        source = ROOT / entry["source"]
        listed = json.loads((source / ".claude-plugin" / "plugin.json").read_text())
        assert listed["name"] == entry["name"]
    # Every hook runs a file of the plugin through python3, so the file's mode doesn't
    # matter. The guard blocks the call when it can't run at all (Claude Code 2.1.295 or
    # later); the notes hook only adds context, so a failure there must block nothing.
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    entries = [h for groups in hooks.values() for g in groups for h in g["hooks"]]
    assert entries
    for entry in entries:
        assert (entry["type"], entry["command"]) == ("command", "python3")
        guard = entry["args"] == ["${CLAUDE_PLUGIN_ROOT}/hooks/guard.py"]
        assert entry.get("onFailure") == ("block" if guard else None)
        (script,) = entry["args"]
        assert script.startswith("${CLAUDE_PLUGIN_ROOT}/")
        assert (PLUGIN / script.removeprefix("${CLAUDE_PLUGIN_ROOT}/")).is_file()
    matchers = {g["matcher"] for g in hooks["PreToolUse"]}
    tools = {tool for m in matchers for tool in m.split("|")}
    assert {"Bash", "Edit", "Write", "NotebookEdit"} <= tools
    # The skill and the agent have the frontmatter Claude Code reads.
    skills = sorted((PLUGIN / "skills").glob("*/SKILL.md"))
    agents = sorted((PLUGIN / "agents").glob("*.md"))
    assert [s.parent.name for s in skills] == ["chargehand"]
    assert [a.stem for a in agents] == ["chargehand-reviewer"]
    for skill in skills:
        values = frontmatter(skill)
        assert values["name"] == skill.parent.name
        assert values["description"]
    for agent in agents:
        values = frontmatter(agent)
        assert values["name"] == agent.stem
        assert values["description"]
        assert set(values["tools"].replace(" ", "").split(",")) <= {"Bash", "Read", "Grep", "Glob"}


AGENTS_TOML = """\
[worker]
binary = "/opt/agy/bin/agy"

[agents.codex]
kind = "codex"

[agents.claude]
kind = "claude"
binary = "npx @anthropic-ai/claude-code"

[agents.mine]
kind = "command"
binary = "my-agent --fast"
args = ["{prompt_file}"]
"""


@pytest.fixture
def agents_repo(tmp_path):
    """A repository whose chargehand.toml configures codex, claude and a command agent."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "sub").mkdir()
    (repo / "chargehand.toml").write_text(AGENTS_TOML)
    return repo


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        ("codex exec hi", "codex"),
        ("nohup codex exec hi &", "codex"),
        ("env X=1 /usr/local/bin/codex exec hi", "codex"),
        ("sh -c 'codex exec hi'", "codex"),
        ("npx @anthropic-ai/claude-code -p hi", "npx @anthropic-ai/claude-code"),
        ("my-agent --fast --prompt x", "my-agent"),
        ("my-agent --slow", "my-agent"),  # the program, whatever its flags
        ("agy -p hi", "agy"),
        ("claude plugin validate .", "claude"),  # a claude agent's own program, as any kind's
        ("cat <<'EOF' | codex exec -\nit's\nEOF", "codex"),  # doesn't split into words
    ],
)
def test_ac9_1_guard_blocks_every_configured_agent(agents_repo, command, shown):
    message = f"start workers with `chargehand dispatch`, not by running {shown} directly."
    for cwd in (agents_repo, agents_repo / "sub"):
        code, err = guard({**bash(command), "cwd": str(cwd)})
        assert (code, err) == (2, f"Blocked by the Chargehand guard: {message}\n")
    assert guard(bash(command), CLAUDE_PROJECT_DIR=str(agents_repo))[0] == 2


@pytest.mark.parametrize(
    "command",
    ["npx prettier --check .", "codex-helper", "my-agents --fast"],
)
def test_ac9_1_guard_allows_what_no_agent_runs(agents_repo, command):
    assert guard({**bash(command), "cwd": str(agents_repo)}) == (0, "")


def test_ac9_1_guard_without_a_readable_config(tmp_path):
    plain = tmp_path / "plain"
    (plain / ".git").mkdir(parents=True)
    # No chargehand.toml: only agy is a worker binary.
    assert guard({**bash("codex exec hi"), "cwd": str(plain)}) == (0, "")
    assert guard({**bash("agy -p hi"), "cwd": str(plain)})[0] == 2
    # One that doesn't parse: every kind's default binary is blocked.
    (plain / "chargehand.toml").write_text("[agents\n")
    for command in ("claude -p hi", "gemini -p hi", "codex exec hi", "agy -p hi"):
        assert guard({**bash(command), "cwd": str(plain)})[0] == 2, command


@pytest.fixture
def kinds_repo(tmp_path):
    """A repository with codex, claude and gemini agents, gemini's binary with a flag."""
    repo = tmp_path / "kinds"
    (repo / ".git").mkdir(parents=True)
    (repo / "chargehand.toml").write_text(
        '[agents.codex]\nkind = "codex"\n\n[agents.claude]\nkind = "claude"\n\n'
        '[agents.gem]\nkind = "gemini"\nbinary = "/opt/gemini/bin/gemini --sandbox=false"\n'
    )
    return repo


@pytest.mark.parametrize(
    "command",
    [
        "env NO_COLOR=1 chargehand dispatch calc/01 --agent codex",
        "timeout 60 chargehand dispatch calc/01 --agent claude",
        "nohup chargehand dispatch calc/01 --agent codex &",
        "time grep -rn claude plugin/",
        "env LC_ALL=C grep -c claude README.md",
        "sudo -u bob env FOO=1 chargehand status",
        "xargs -n 1 echo codex",
    ],
)
def test_ac9_1_guard_allows_chargehand_and_tools_behind_wrappers(kinds_repo, command):
    assert guard({**bash(command), "cwd": str(kinds_repo)}) == (0, "")


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        ("env FOO=1 codex exec hi", "codex"),
        ("timeout 5 claude -p hi", "claude"),
        ("timeout -s KILL 5s claude -p hi", "claude"),
        ("nohup gemini -p hi", "gemini"),
        ("gemini -p hi", "gemini"),
        ("env -S 'codex exec hi'", "codex"),
        ("flock -n /tmp/lock codex exec hi", "codex"),
        ("taskset -c 0-3 nice -n 5 claude -p hi", "claude"),
        ("stdbuf -oL xargs -I{} gemini -p {}", "gemini"),
        ("sudo -iu bob codex exec hi", "codex"),  # clustered options, the last taking a value
        ("sudo -Eu bob codex exec hi", "codex"),
        ("env -iu FOO codex exec hi", "codex"),
        ("timeout -vk 5 10 codex exec hi", "codex"),
        ("env -iS 'codex exec hi'", "codex"),
    ],
)
def test_ac9_1_guard_blocks_agents_behind_wrappers(kinds_repo, command, shown):
    message = f"start workers with `chargehand dispatch`, not by running {shown} directly."
    code, err = guard({**bash(command), "cwd": str(kinds_repo)})
    assert (code, err) == (2, f"Blocked by the Chargehand guard: {message}\n")


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        ("env - agy -p hi", "agy"),  # a lone - is env's -i
        ("env - PATH=/usr/bin codex exec hi", "codex"),
        ("env - -u FOO codex exec hi", "codex"),
    ],
)
def test_ac9_1_guard_blocks_agents_behind_env_dash(kinds_repo, command, shown):
    message = f"start workers with `chargehand dispatch`, not by running {shown} directly."
    code, err = guard({**bash(command), "cwd": str(kinds_repo)})
    assert (code, err) == (2, f"Blocked by the Chargehand guard: {message}\n")


@pytest.fixture
def launcher_repo(tmp_path):
    """A repository whose agents start through launchers: npx, python3 -m and uv run."""
    repo = tmp_path / "launchers"
    (repo / ".git").mkdir(parents=True)
    (repo / "chargehand.toml").write_text(
        '[agents.codex]\nkind = "codex"\nbinary = "npx -y @openai/codex"\n\n'
        '[agents.py]\nkind = "command"\nbinary = "python3 -m my_agent"\n'
        'args = ["{prompt_file}"]\n\n'
        '[agents.uv]\nkind = "command"\nbinary = "uv --quiet run my-agent"\n'
        'args = ["{prompt_file}"]\n'
    )
    return repo


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        ("npx prettier --check .", None),
        ("python3 -m pytest -q", None),
        ("uv run chargehand status", None),
        ("npx -y @openai/codex exec hi", "npx @openai/codex"),
        ("codex exec hi", "codex"),  # the codex agent's own program
        ("python3 -m my_agent --task x", "python3 my_agent"),
        ("uv run my-agent", "uv run my-agent"),
    ],
)
def test_ac9_1_guard_matches_launchers_by_their_words(launcher_repo, command, shown):
    code, err = guard({**bash(command), "cwd": str(launcher_repo)})
    if shown is None:
        assert (code, err) == (0, "")
    else:
        message = f"start workers with `chargehand dispatch`, not by running {shown} directly."
        assert (code, err) == (2, f"Blocked by the Chargehand guard: {message}\n")


def test_ac13_11_notes_hook_hands_notes_to_claude(tmp_path):
    hook = PLUGIN / "hooks" / "notes.py"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "chargehand"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "$@" >> "$0.calls"\n'
        'echo \'{"notes": [{"at": "2027-01-20T09:30:00Z", "text": "Do 02 next"}]}\'\n'
    )
    fake.chmod(0o755)

    def run(event, path):
        done = subprocess.run(
            [sys.executable, str(hook)],
            input=json.dumps({**event, "cwd": str(tmp_path)}).encode(),
            capture_output=True,
            timeout=30,
            env={"PATH": path},
            check=False,
        )
        assert done.returncode == 0
        return json.loads(done.stdout) if done.stdout.strip() else None

    path = f"{bin_dir}:{os.environ['PATH']}"
    stop = run({"hook_event_name": "Stop"}, path)
    assert stop["decision"] == "block" and "Do 02 next" in stop["reason"]
    prompt = run({"hook_event_name": "UserPromptSubmit"}, path)
    assert "Do 02 next" in prompt["hookSpecificOutput"]["additionalContext"]
    # After a Bash call that didn't run chargehand, it doesn't even look.
    calls = (bin_dir / "chargehand.calls").read_text().count("--take")
    assert run({"hook_event_name": "PostToolUse", **bash("ls")}, path) is None
    assert (bin_dir / "chargehand.calls").read_text().count("--take") == calls
    used = run({"hook_event_name": "PostToolUse", **bash("chargehand wait")}, path)
    assert used["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    # Without chargehand on PATH, or with input it can't read, it stays out of the way.
    assert run({"hook_event_name": "Stop"}, os.environ["PATH"].replace(str(bin_dir), "")) is None


def test_ac13_12_activity_hook_is_fast_and_never_fails(tmp_path):
    hook = PLUGIN / "hooks" / "activity.py"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "chargehand"
    fake.write_text('#!/bin/sh\nsleep 2\ncat > "$0.in"\n')  # slow: the hook mustn't wait
    fake.chmod(0o755)

    def run(stdin: bytes, path: str) -> float:
        started = time.monotonic()
        done = subprocess.run(
            [sys.executable, str(hook)],
            input=stdin,
            capture_output=True,
            timeout=30,
            env={"PATH": path},
            check=False,
        )
        assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
        return time.monotonic() - started

    event = json.dumps({"hook_event_name": "Stop", "cwd": str(tmp_path)}).encode()
    assert run(event, f"{bin_dir}:/usr/bin:/bin") < 1.0
    deadline = time.monotonic() + 10
    got = bin_dir / "chargehand.in"  # the shell creates it a moment before cat fills it
    while not (got.exists() and got.read_bytes() == event) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert got.read_bytes() == event  # the event got through
    assert run(event, "/nonexistent") < 1.0  # no chargehand: nothing to do
    assert run(b"\xff not json", f"{bin_dir}:/usr/bin:/bin") < 1.0


def test_ac13_12_hooks_report_activity_without_blocking():
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    for event in ("PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop"):
        found = [
            (group.get("matcher"), hook)
            for group in hooks[event]
            for hook in group["hooks"]
            if hook.get("args") == ["${CLAUDE_PLUGIN_ROOT}/hooks/activity.py"]
        ]
        assert len(found) == 1, event
        matcher, hook = found[0]
        assert "onFailure" not in hook and hook["timeout"] <= 5
        assert matcher == {
            "PreToolUse": "*",
            "PostToolUse": "TodoWrite|TaskUpdate|mcp__ccd_turn__update_plan",
        }.get(event)


FIXED_ARGS_TOML = """\
[agents.mine]
kind = "command"
binary = "my-agent"
args = ["run", "--model", "sonnet", "{prompt_file}"]

[agents.script]
kind = "command"
binary = "python3"
args = ["my_agent.py", "--model", "sonnet", "{prompt_file}"]

[agents.uv]
kind = "command"
binary = "uv"
args = ["run", "--quiet", "uv-agent", "{prompt_file}"]
"""


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        # A command agent is its program: its args change from call to call.
        ("my-agent --task x", "my-agent"),
        ("my-agent run x", "my-agent"),
        ("my-agent exec --model opus x", "my-agent"),
        # One run by an interpreter or a launcher is the script, module or package it runs.
        ("python3 my_agent.py x", "python3 my_agent.py"),
        ("python3 my_agent.py --model opus x", "python3 my_agent.py"),
        ("uv run uv-agent x", "uv run uv-agent"),
        ("uv run chargehand status", None),
        ("python3 other.py --model sonnet", None),
    ],
)
def test_ac9_1_guard_ignores_a_command_agents_changing_args(tmp_path, command, shown):
    repo = tmp_path / "fixed"
    (repo / ".git").mkdir(parents=True)
    (repo / "chargehand.toml").write_text(FIXED_ARGS_TOML)
    code, err = guard({**bash(command), "cwd": str(repo)})
    if shown is None:
        assert (code, err) == (0, "")
    else:
        message = f"start workers with `chargehand dispatch`, not by running {shown} directly."
        assert (code, err) == (2, f"Blocked by the Chargehand guard: {message}\n")


SCRIPT_AGENT_TOML = """\
[agents.mine]
kind = "command"
binary = "python3"
args = ["my_agent.py", "--fast", "{prompt_file}"]

[agents.bare]
kind = "command"
binary = "node"
args = ["{prompt_file}"]
"""


@pytest.mark.parametrize("tomllib", [True, False])
@pytest.mark.parametrize(
    ("command", "blocked"),
    [
        ("python3 my_agent.py x", True),
        ("/usr/bin/python3 my_agent.py --fast x", True),
        ("python3 -c 'print(1)'", False),
        ("python3 -m pytest -q", False),
        ("node build.js", False),  # node alone identifies no agent
        ("node --version", False),
    ],
)
def test_ac9_1_guard_knows_command_agents_by_their_args(tmp_path, tomllib, command, blocked):
    repo = tmp_path / "scripts"
    (repo / ".git").mkdir(parents=True)
    (repo / "chargehand.toml").write_text(SCRIPT_AGENT_TOML)
    env = {}
    if not tomllib:  # the line scan that stands in for tomllib before Python 3.11
        shadow = tmp_path / "shadow"
        shadow.mkdir()
        (shadow / "tomllib.py").write_text("raise ImportError('no tomllib')\n")
        env["PYTHONPATH"] = str(shadow)
    code, err = guard({**bash(command), "cwd": str(repo)}, **env)
    if blocked:
        message = "start workers with `chargehand dispatch`, not by running python3 my_agent.py"
        assert (code, err) == (2, f"Blocked by the Chargehand guard: {message} directly.\n")
    else:
        assert (code, err) == (0, "")
