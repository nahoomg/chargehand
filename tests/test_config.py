"""Loading chargehand.toml: strict keys, durations, `~` expansion and defaults (SPEC §4.2)."""

import json
import re
from pathlib import Path

import pytest
from support import spec_block

from chargehand import config
from chargehand.errors import ConfigError


def test_template_matches_spec():
    assert spec_block("### 4.2", "toml") == config.TEMPLATE


def test_defaults_applied_without_a_file(tmp_path):
    cfg = config.load(tmp_path)
    assert cfg.tickets.root == ".scratch"
    assert cfg.integration == config.Integration("main", "crew", verify_merged=True)
    assert cfg.worker.binary == "agy"
    assert cfg.worker.max_parallel == 2
    assert cfg.worker.hard_timeout == 45 * 60
    assert cfg.worker.stall_timeout == 15 * 60
    assert cfg.worker.quota_patterns[0] == r"(?i)\b429\b"
    assert cfg.verify == config.Verify(commands=(), timeout=20 * 60)
    assert cfg.limits.max_attempts == 2
    assert cfg.limits.forbidden_paths[-1] == ".scratch/**"
    assert cfg.gates == config.Gates("required", extra=())
    assert cfg.pricing == config.Pricing(0.0, 0.0)


def test_defaults_applied_to_keys_a_file_leaves_out(tmp_path):
    (tmp_path / "chargehand.toml").write_text(
        '[verify]\ncommands = ["python -m pytest -q"]\n\n[sandbox]\nmode = "scoped"\n'
    )
    cfg = config.load(tmp_path)
    assert cfg.verify == config.Verify(("python -m pytest -q",), timeout=20 * 60)
    assert cfg.sandbox.mode == "scoped"
    assert cfg.sandbox.env_allow == config.parse("").sandbox.env_allow
    assert cfg.worker == config.parse("").worker


def test_tilde_expands_to_the_home_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    cfg = config.parse('[sandbox]\nro_paths = ["~/bin", "/opt/tools"]\n')
    assert cfg.sandbox.agy_state_dir == tmp_path / "home" / ".gemini" / "antigravity-cli"
    assert cfg.sandbox.ro_paths == (tmp_path / "home" / "bin", Path("/opt/tools"))
    assert cfg.sandbox.rw_paths[0] == tmp_path / "home" / ".cargo" / "registry"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[worker]\nmax_paralel = 3\n", "unknown key 'max_paralel' in [worker]"),
        ("[workers]\nmax_parallel = 3\n", "unknown section [workers]"),
        ("max_parallel = 3\n", "unknown section [max_parallel]"),
        ("verify = 1\n", "[verify] must be a table"),
    ],
)
def test_unknown_keys_rejected(text, message):
    with pytest.raises(ConfigError, match=re.escape(message)):
        config.parse(text)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('[worker]\nmax_parallel = "2"\n', "max_parallel must be a whole number of at least 1"),
        ("[worker]\nmax_parallel = true\n", "max_parallel must be a whole number of at least 1"),
        ("[limits]\nmax_attempts = 0\n", "max_attempts must be a whole number of at least 1"),
        ('[integration]\nverify_merged = "yes"\n', "verify_merged must be true or false"),
        ('[worker]\nextra_args = "--x"\n', "extra_args must be a list of strings"),
        ("[verify]\ncommands = [1]\n", "commands must be a list of strings"),
        ("[verify]\ntimeout = 20\n", "timeout must be a string"),
        ('[sandbox]\nmode = "docker"\n', "mode must be one of: auto, bwrap, scoped"),
        ('[gates]\ngitleaks = "maybe"\n', "gitleaks must be one of: required, optional"),
        ('[sandbox]\nagy_state_dir = "rel/dir"\n', "must be absolute or start with ~"),
        ("[worker]\nquota_patterns = ['(']\n", "'(' is not a valid regex"),
        ('[sandbox]\nenv_allow = ["NOT-A-NAME"]\n', "is not an environment variable name"),
        ('[sandbox]\nenv_allow = [""]\n', "env_allow must not be empty"),
        ('[integration]\nbranch_prefix = "a..b"\n', "is not a branch name prefix"),
        ('[integration]\nbranch_prefix = "crew/"\n', "is not a branch name prefix"),
        ('[integration]\nbranch_prefix = "x.lock"\n', "is not a branch name prefix"),
        ("[pricing]\ninput_per_mtok = -1\n", "input_per_mtok must be a number of at least 0"),
        ('[tickets]\nroot = ""\n', "root must not be empty"),
        ('[worker]\nauth = "api_key"\n', 'auth = "api_key" needs api_key_env'),
        *(
            (f"[worker]\n{setting}\n", "can't pass --dangerously-skip-permissions")
            for setting in (
                'extra_args = ["--dangerously-skip-permissions"]',
                'extra_args = ["--model", "x", "-dangerously-skip-permissions=true"]',
                'binary = "agy --dangerously-skip-permissions"',
            )
        ),
        ('[worker]\nbinary = "agy \'unclosed"\n', "binary doesn't split into words"),
        (
            '[worker]\nprompt_via = "stream"\nstdin_mode = "pty"\n',
            'prompt_via = "stream" writes the brief to stdin, so it needs stdin_mode = "devnull"',
        ),
    ],
)
def test_bad_values_rejected(text, message):
    with pytest.raises(ConfigError, match=re.escape(message)):
        config.parse(text)


def test_nested_paths_and_good_values_accepted():
    cfg = config.parse(
        '[integration]\nbranch_prefix = "team/crew"\n'
        '[worker]\nauth = "api_key"\napi_key_env = "GEMINI_API_KEY"\n'
        "[pricing]\ninput_per_mtok = 1\n"
    )
    assert cfg.integration.branch_prefix == "team/crew"
    assert cfg.worker.api_key_env == "GEMINI_API_KEY"
    assert cfg.pricing.input_per_mtok == 1.0


@pytest.mark.parametrize(("text", "seconds"), [("90s", 90), ("15m", 900), ("1h", 3600)])
def test_durations_parsed(text, seconds):
    assert config.parse_duration(text) == seconds
    assert config.parse(f'[verify]\ntimeout = "{text}"\n').verify.timeout == seconds
    assert config.format_duration(seconds) == text


@pytest.mark.parametrize(
    ("seconds", "text"), [(120, "2m"), (7200, "2h"), (3601, "3601s"), (0, "0s")]
)
def test_durations_formatted_in_the_largest_whole_unit(seconds, text):
    assert config.format_duration(seconds) == text


@pytest.mark.parametrize("text", ["15", "1d", "-5m", "0s", "1h30m", "", " 15m", "15 m", "1.5h"])
def test_bad_durations_rejected(text):
    with pytest.raises(ValueError, match="not a duration"):
        config.parse_duration(text)
    with pytest.raises(ConfigError, match="not a duration"):
        config.parse(f'[verify]\ntimeout = "{text}"\n')


def test_invalid_toml_names_the_file(tmp_path):
    (tmp_path / "chargehand.toml").write_text("[worker\n")
    with pytest.raises(ConfigError, match=re.escape(str(tmp_path / "chargehand.toml"))):
        config.load(tmp_path)


def test_undecodable_file_is_a_config_error(tmp_path):
    (tmp_path / "chargehand.toml").write_bytes(b"[tickets]\nroot = '\xff'\n")
    with pytest.raises(ConfigError, match="can't read"):
        config.load(tmp_path)


def test_write_template_never_overwrites(tmp_path):
    target = tmp_path / "chargehand.toml"
    assert config.write_template(tmp_path) is True
    assert target.read_text() == config.TEMPLATE
    target.write_text("[verify]\n")
    assert config.write_template(tmp_path) is False
    assert target.read_text() == "[verify]\n"


def test_write_template_leaves_a_dangling_link_alone(tmp_path):
    (tmp_path / "chargehand.toml").symlink_to(tmp_path / "elsewhere.toml")
    assert config.write_template(tmp_path) is False
    assert not (tmp_path / "elsewhere.toml").exists()


def test_ac10_1_worker_is_the_agy_agent():
    cfg = config.parse("")
    (agy,) = cfg.agents.all
    assert (cfg.agents.default, cfg.agents.max_parallel) == ("agy", 0)
    assert (agy.name, agy.kind, agy.binary, agy.auth, agy.args) == (
        "agy",
        "agy",
        "agy",
        "account",
        (),
    )
    assert (agy.max_parallel, agy.hard_timeout) == (
        cfg.worker.max_parallel,
        cfg.worker.hard_timeout,
    )
    assert agy.quota_patterns == cfg.worker.quota_patterns
    assert agy.state_dirs == (cfg.sandbox.agy_state_dir,)
    assert agy.skills == ("code",)


def test_ac10_1_agent_tables_take_their_kinds_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = config.parse(
        '[worker]\nhard_timeout = "1h"\n\n[agents]\nmax_parallel = 3\n\n'
        '[agents.codex]\nkind = "codex"\nmax_parallel = 1\n\n'
        '[agents.claude]\nkind = "claude"\nmodel = "sonnet"\n\n'
        '[agents.gem]\nkind = "gemini"\n\n'
        '[agents.mine]\nkind = "command"\nbinary = "my-agent"\n'
        'args = ["--in", "{prompt_file}", "--out", "{result_file}"]\n'
    )
    assert [agent.name for agent in cfg.agents.all] == ["agy", "codex", "claude", "gem", "mine"]
    assert (cfg.agents.default, cfg.agents.max_parallel) == ("agy", 3)
    codex, claude, gem, mine = cfg.agents.all[1:]
    assert (codex.binary, codex.auth, codex.api_key_env) == ("codex", "account", "CODEX_API_KEY")
    assert (codex.max_parallel, codex.hard_timeout) == (1, 3600)
    assert codex.state_dirs == (tmp_path / ".codex",)
    assert (claude.auth, claude.api_key_env, claude.model) == (
        "api_key",
        "ANTHROPIC_API_KEY",
        "sonnet",
    )
    assert claude.state_dirs == ()
    assert r"(?i)oauth_org_not_allowed" in claude.auth_patterns
    assert (gem.binary, gem.api_key_env) == ("gemini", "GEMINI_API_KEY")
    assert gem.state_dirs == (tmp_path / ".gemini",)
    assert (mine.binary, mine.args[1], mine.auth, mine.state_dirs) == (
        "my-agent",
        "{prompt_file}",
        "account",
        (),
    )
    assert mine.quota_patterns == config.parse("").worker.quota_patterns


def test_ac10_1_worker_counts_only_when_the_file_has_it():
    cfg = config.parse('[agents.codex]\nkind = "codex"\n')
    assert ([agent.name for agent in cfg.agents.all], cfg.agents.default) == (["codex"], "codex")
    cfg = config.parse(
        '[agents]\ndefault = "claude"\n\n[agents.codex]\nkind = "codex"\n\n'
        '[agents.claude]\nkind = "claude"\n'
    )
    assert cfg.agents.default == "claude"
    cfg = config.parse('[agents.agy]\nkind = "agy"\nmodel = "m"\n')
    assert [(agent.name, agent.model) for agent in cfg.agents.all] == [("agy", "m")]


COMMAND = '[agents.mine]\nkind = "command"\nbinary = "x"\n'


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('[agents.a]\nkind = "codx"\n', "[agents.a] kind must be one of: agy, codex, claude"),
        ('[agents.Codex]\nkind = "codex"\n', "an agent's name must match"),
        ('[agents.a]\nkind = "codex"\nprompt_via = "argv"\n', "'prompt_via' for a codex agent"),
        ('[agents.a]\nkind = "claude"\neffort = "high"\n', "'effort' for a claude agent"),
        (COMMAND + 'args = ["{prompt_file}"]\nmodel = "m"\n', "'model' for a command agent"),
        (
            '[agents.a]\nkind = "command"\nargs = ["{prompt_file}"]\n',
            "a command agent needs binary",
        ),
        (COMMAND, "a command agent needs args"),
        (COMMAND + 'args = ["{result_file}"]\n', "args must pass {prompt_file}"),
        (COMMAND + 'args = ["{prompt_file}", "{model}"]\n', "{model} isn't one of {prompt_file}"),
        ('[agents.a]\nkind = "claude"\nauth = "account"\n', "a claude agent uses an API key only"),
        (COMMAND + 'args = ["{prompt_file}"]\nauth = "api_key"\n', "needs api_key_env"),
        ("[agents]\nmax_parallel = -1\n", "[agents] max_parallel must be a whole number of at"),
        ('[agents]\ndefault = "codex"\n', "[agents] default names 'codex', which isn't an agent"),
        ("[agents]\nslots = 2\n", "unknown key 'slots' in [agents]"),
        ("agents = 2\n", "[agents] must be a table"),
        ('[worker]\n\n[agents.agy]\nkind = "agy"\n', "[worker] and [agents.agy] both configure"),
        ('[agents.agy]\nkind = "codex"\n', 'the agent named agy must have kind = "agy"'),
        ('[agents.a]\nkind = "codex"\nskills = ["Code"]\n', "'Code' isn't a skill name like code"),
        (
            '[agents.a]\nkind = "agy"\nprompt_via = "stream"\nstdin_mode = "pty"\n',
            "needs stdin_mode",
        ),
    ],
)
def test_ac10_1_bad_agent_tables_rejected(text, message):
    with pytest.raises(ConfigError, match=re.escape(message)):
        config.parse(text)


# Nor a file in a subdirectory: the worker could make that directory a symlink to
# anywhere, and the check after it would move the file there aside.
@pytest.mark.parametrize(
    "name", ["notes/me.md", "/etc/x", "../x", "~/.bashrc", "", ".", "..", "a\\u0000b"]
)
def test_ac10_1_config_files_are_file_names(name):
    text = f'[agents.g]\nkind = "gemini"\nconfig_files = ["{name}"]\n'
    with pytest.raises(ConfigError, match="must be a file name, without /"):
        config.parse(text)
    ok = '[agents.g]\nkind = "gemini"\nconfig_files = ["AGENTS.md", "INSTRUCTIONS.md"]\n'
    assert config.parse(ok).agents.get("g").config_files == ("AGENTS.md", "INSTRUCTIONS.md")
    assert config.parse('[agents.g]\nkind = "gemini"\n').agents.get("g").config_files == ()


@pytest.mark.parametrize(
    ("kind", "flag"),
    [
        ("agy", "-dangerously-skip-permissions"),
        ("codex", "--dangerously-bypass-approvals-and-sandbox"),
        ("codex", "--yolo"),
        ("codex", "--sandbox=danger-full-access"),
        ("codex", "-s"),
        ("claude", "--dangerously-skip-permissions"),
        ("claude", "--allow-dangerously-skip-permissions"),
        ("claude", "--permission-mode=bypassPermissions"),
        ("gemini", "--yolo"),
        ("gemini", "-y"),
        ("gemini", "--approval-mode=yolo"),
        # Flags that widen what a worker may do without asking.
        ("codex", "--full-auto"),
        ("codex", "--ask-for-approval=never"),
        ("codex", "-a"),
        ("claude", "--allowedTools"),
        ("claude", "--allowed-tools=Bash"),
        ("claude", "--disallowedTools"),
        ("claude", "--settings"),
        ("claude", "--permission-prompt-tool"),
        ("claude", "--add-dir=/"),
        ("claude", "--mcp-config"),
        ("gemini", "--allowed-tools=run_shell_command"),
        # agy's own (Go's flag package takes one dash or two): its session's permissions,
        # and what it may reach.
        ("agy", "--settings"),
        ("agy", "-settings=mine.json"),
        ("agy", "--mode=auto"),
        ("agy", "-mode"),
        ("agy", "--add-dir=/"),
        # Saves the project's trust in the human's config.toml.
        ("codex", "--trust"),
    ],
)
def test_ac7_2_agents_cant_pass_their_approval_flags(kind, flag):
    for given in (f'extra_args = ["{flag}"]', f'binary = "{kind} {flag}"'):
        with pytest.raises(ConfigError, match="Chargehand sets the"):
            config.parse(f'[agents.a]\nkind = "{kind}"\n{given}\n')
    assert config.parse(COMMAND + f'args = ["{{prompt_file}}", "{flag}"]\n').agents.all


@pytest.mark.parametrize("flag", ["--settings", "-mode=auto", "--add-dir"])
def test_ac7_2_worker_cant_pass_agys_widening_flags(flag):
    for given in (f'extra_args = ["{flag}"]', f'binary = "agy {flag}"'):
        with pytest.raises(ConfigError, match=f"can't pass '{flag}'; Chargehand sets the agy"):
            config.parse(f"[worker]\n{given}\n")
    for allowed in (["--model", "mode"], ["--model=x"]):  # a value, or a longer flag
        assert config.parse(f"[worker]\nextra_args = {json.dumps(allowed)}\n").worker.extra_args


@pytest.mark.parametrize(
    "words",
    [
        ["-c", "approval_policy=never"],
        ["--config", "sandbox_mode=danger-full-access"],
        ["-c=approval_policy=never"],
        ["--config=sandbox_workspace_write.network_access=true"],
        ["-capproval_policy=never"],
        ["-c", " sandbox_mode = 'danger-full-access'"],
    ],
)
def test_ac7_2_codex_config_cant_set_approvals_or_the_sandbox(words):
    with pytest.raises(ConfigError, match="Chargehand sets the codex approval flags"):
        config.parse(f'[agents.a]\nkind = "codex"\nextra_args = {json.dumps(words)}\n')


@pytest.mark.parametrize(
    "words", [["-c", "model_reasoning_effort=high"], ["--config=model=o4"], ["-c"]]
)
def test_ac7_2_codex_config_may_set_other_keys(words):
    text = f'[agents.a]\nkind = "codex"\nextra_args = {json.dumps(words)}\n'
    assert config.parse(text).agents.get("a").extra_args == tuple(words)


@pytest.mark.parametrize(
    "name", ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GEMINI_API_KEY", "MY_AGENT_KEY"]
)
def test_ac3_1_env_allow_cant_pass_credentials(name):
    text = (
        f'[sandbox]\nenv_allow = ["PATH", "{name}"]\n\n'
        + COMMAND
        + 'args = ["{prompt_file}"]\nauth = "api_key"\napi_key_env = "MY_AGENT_KEY"\n'
    )
    with pytest.raises(ConfigError, match=f"env_allow can't pass {name}"):
        config.parse(text)


def test_ac10_4_only_agy_gets_the_keyring_unless_asked():
    cfg = config.parse(
        '[worker]\n\n[agents.codex]\nkind = "codex"\n\n[agents.gem]\nkind = "gemini"\n'
        "keyring = true\n"
    )
    assert [(agent.name, agent.keyring) for agent in cfg.agents.all] == [
        ("agy", True),
        ("codex", False),
        ("gem", True),
    ]
    with pytest.raises(ConfigError, match="unknown key 'keyring' for a claude agent"):
        config.parse('[agents.a]\nkind = "claude"\nkeyring = true\n')


@pytest.mark.parametrize(
    "text",
    [
        '[agents.a]\nkind = "claude"\n\n[agents.b]\nkind = "claude"\napi_key_env = "OTHER_KEY"\n',
        '[worker]\n\n[agents.b]\nkind = "agy"\nauth = "api_key"\napi_key_env = "GEMINI_API_KEY"\n',
        '[agents.a]\nkind = "codex"\n\n[agents.b]\nkind = "codex"\nauth = "api_key"\n',
    ],
)
def test_ac10_1_one_account_per_provider(text):
    with pytest.raises(ConfigError, match="sign in differently; there's one account per provider"):
        config.parse(text)


def test_ac6_1_agents_of_one_kind_share_an_account():
    cfg = config.parse(
        '[agents.a]\nkind = "claude"\nmodel = "sonnet"\n\n[agents.b]\nkind = "claude"\n'
        'model = "opus"\n\n' + COMMAND.replace("mine", "mine") + 'args = ["{prompt_file}"]\n'
    )
    assert [config.account_of(agent) for agent in cfg.agents.all] == [
        "claude",
        "claude",
        "command:mine",
    ]
