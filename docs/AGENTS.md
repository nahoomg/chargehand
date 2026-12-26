# Setting up agents and skills

Chargehand runs each ticket on an agent: an official agent CLI, or a command you configure (ADR 0004). This page shows how to set up each kind, give agents skills, and use routing, `ask`, cross-review and best of two (SPEC F10, F11).

Every agent runs in its run clone, inside the sandbox, under the watchdog and the gates. Only you edit `chargehand.toml`, and the lead can't change it.

> The codex, claude and gemini adapters, and the image setup below, come from those tools' docs. No real run has checked them yet (docs/SPIKE.md, Phase 6). Run `chargehand doctor --live` once you've set one up.

## The rules every agent follows
- **One account per provider.** Two agents of one kind must sign in the same way: the same `auth`, and in `api_key` mode the same `api_key_env`. A quota cooldown pauses every agent on that account.
- **No credentials pass through Chargehand.** In `account` mode the CLI uses its own sign-in, kept in its state directory, which the sandbox binds in place. In `api_key` mode the worker gets only the one variable that `api_key_env` names.
- **codex and gemini need bwrap mode.** In their own sandboxes a headless worker can't commit, so Chargehand refuses them in scoped mode.
- **claude uses an API key only,** and always runs with `--bare`, so your Claude subscription sign-in is never used.

## Each kind

### agy (Antigravity CLI)
`[worker]` configures it, as the agent named `agy`.
1. Install `agy`, and sign in once in a terminal: run `agy`. It keeps its sign-in in the OS keyring.
2. `chargehand doctor` checks the version (1.5.17 or later) and the sign-in.

`[worker]` always has the skill `code`. To give agy other skills, replace `[worker]` with an `[agents.agy]` table (`kind = "agy"`).

### codex (Codex CLI)
```toml
[agents.codex]
kind = "codex"
max_parallel = 1
skills = ["code", "review"]
```
Install Codex CLI and run `codex login` once. To use an API key instead, set `auth = "api_key"` and export `CODEX_API_KEY`. If your sign-in lives in the OS keyring, add `keyring = true`: the worker then gets the session bus, filtered to the Secret Service, and can read every unlocked keyring item (ADR 0003).

### claude (Claude Code, API key only)
```toml
[agents.claude]
kind = "claude"
auth = "api_key"          # the only allowed value
model = "sonnet"
skills = ["code", "review"]
```
Export `ANTHROPIC_API_KEY` in the shell that runs `chargehand`. `dispatch` refuses the agent, and `doctor` reports an error, when it isn't set.

### gemini (Gemini CLI)
```toml
[agents.gemini]
kind = "gemini"
skills = ["code", "research"]
```
Install Gemini CLI and sign in once by running `gemini`. Its docs say Antigravity CLI replaced it for unpaid and Google One users, so it may work only with an API key: set `auth = "api_key"` and export `GEMINI_API_KEY`.

### command (your own program)
```toml
[agents.mine]
kind = "command"
binary = "python3"
args = ["my_agent.py", "--prompt-file", "{prompt_file}", "--result", "{result_file}"]
skills = ["code"]
```
Chargehand fills in `{prompt_file}` (the brief), `{result_file}` and `{schema_file}`. Your program writes one JSON object to `{result_file}`, with the fields the brief lists. Its quota cooldown is its own.

## An image agent: Gemini CLI with Nano Banana
Nano Banana is a Gemini CLI extension that generates and edits images. It needs a Gemini API key.

1. Install the extension in your own Gemini CLI, outside Chargehand:
   ```bash
   gemini extensions install https://github.com/gemini-cli-extensions/nanobanana
   ```
   It lands in `~/.gemini/extensions/`, inside the gemini agent's state directory, so workers see it.
2. Configure an agent with the `image` skill, in `api_key` mode:
   ```toml
   [agents.image]
   kind = "gemini"
   auth = "api_key"
   api_key_env = "GEMINI_API_KEY"
   max_parallel = 1
   skills = ["image"]
   ```
   Any other gemini agent must then use `api_key` mode with the same variable too (one account per provider).
3. Export `GEMINI_API_KEY`. Check the extension's README for the variable it reads: if it wants another name, such as `NANOBANANA_GEMINI_API_KEY`, the worker won't get it, since a worker gets only `api_key_env`.
4. The extension runs a Node.js server. Add Node's directory to `[sandbox] ro_paths` if it isn't under `/usr`.
5. Try it:
   ```bash
   chargehand ask image "A flat, two-colour logo for a calculator app, 512x512 PNG" --wait
   ```
   The brief tells the agent to save files under `out/`. The extension saves to `nanobanana-output/` by default, so ask for `out/` in the task if a run returns no file.

## Skills and routing
An agent's `skills` lists what it's good at: `code`, `review`, `image`, `research`, or names of your own. The default is `["code"]`.

A ticket names the skill it needs with a label line, like `Agent:`:
```markdown
**Needs:** image
```
A ticket without one needs `code`.

`dispatch` without `--agent`, for a ticket with no `Agent:` label, picks the agent by sorting, with no model involved:
1. agents that have the skill;
2. one with a free slot first;
3. then one whose account has no cooldown running;
4. then the default agent (`[agents] default`);
5. then config order.

If the best one has no free slot or is cooling down, every agent with the skill is busy, so `dispatch` refuses and the ticket waits. `chargehand run` routes each ticket the same way. `chargehand status` shows each agent's skills, free slots and cooldown.

## One-off tasks: `ask`
```bash
chargehand ask research "Which of our dependencies have a newer major version?" --input pyproject.toml --wait
```
- It runs one agent with the skill, chosen the same way, or the one `--agent` names, in a scratch clone of `[integration] base`. It runs in the sandbox with the watchdog, but no gates or merge.
- Inputs are copied to `in/`. The answer goes to `<state root>/asks/<id>/answer.md`, and the files the agent wrote under `out/` to `<state root>/asks/<id>/out/`. The command prints their paths.
- Without `--wait` it prints the id at once; `chargehand answer <id> --wait` waits for it.
- Running asks take their agent's slots. Nothing is written to your checkout.

## Cross-review: `[review] agent`
```toml
[review]
agent = "codex"
```
Once a run's gates pass, that agent reviews the run's diff once, on a throwaway clone, before the run moves to `review`. Its verdict, `approve` or `changes` (or `none` if it couldn't review), is advice. `show --review` and `run`'s review entries show it. On its own it never accepts or rejects anything: the lead, or you, still decides. A run of the review agent itself gets no advice.

With `decides = true` as well, `chargehand run` accepts and rejects by that verdict, with no lead ([docs/LEADS.md](LEADS.md), "With no lead at all"). Only you can set it.

## Best of two: `dispatch --agents a,b`
```bash
chargehand dispatch calc/03 --agents codex,claude
```
This starts `calc-03-a1` on codex and `calc-03-a1-b` on claude. Review both and accept the better one. The other is dropped: canceled if it's still running, or marked `changes_requested` if it's waiting in review. The pair counts as one attempt.
