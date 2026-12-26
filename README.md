# Chargehand

Claude Code leads a feature while headless Antigravity CLI (`agy`) workers implement its tickets, each in its own sandboxed clone, behind gates Chargehand runs itself and a fresh-context review before anything merges.

**Status:** v0.1, in development. Linux only. [docs/SPEC.md](docs/SPEC.md) describes the design and [docs/PLAN.md](docs/PLAN.md) the phases.

## How it works
1. You write tickets with Matt Pocock's `/to-spec` and `/to-tickets` skills (local markdown tracker), under `.scratch/<feature>/issues/`.
2. In Claude Code, `/chargehand <feature>` makes Claude the **lead**. It dispatches each ready ticket to an `agy` **worker**, up to two at a time.
3. Each run gets a `git clone --local` outside your repository, a sandbox and a watchdog. The worker commits on the run's own branch.
4. Chargehand classifies how the run ended, fetches its branch back, and runs the gates: commits, scope, tests not weakened, secrets (gitleaks), your verify commands, and any extra commands.
5. A reviewer agent with a fresh context reads the diff against the ticket. On approve, Chargehand merges the run into `crew/integration/<feature>` with git plumbing. On changes, the ticket goes back with feedback for the next attempt.
6. You push the integration branch and open the PR. Chargehand never pushes.

## Requirements
- Linux, Python 3.12 or later, git 2.38 or later, and [uv](https://docs.astral.sh/uv/).
- `agy` 1.5.17 or later, signed in.
- For the sandbox: [bubblewrap](https://github.com/containers/bubblewrap), and [xdg-dbus-proxy](https://github.com/flatpak/xdg-dbus-proxy) on a desktop with a session bus. Closing the abstract-socket gap needs Linux 6.12 or later.
- [gitleaks](https://github.com/gitleaks/gitleaks) 8.16 or later, which the secrets gate requires by default.
- Claude Code, for the plugin. Version 2.1.295 or later also blocks a tool call when the guard hook can't run at all.

## Install
The CLI:

```bash
uv tool install git+https://github.com/nahoomg/chargehand
```

The Claude Code plugin (Claude Code 2.1.275 or later):

```text
/plugin install chargehand --marketplace nahoomg/chargehand
```

Or from a local checkout: `/plugin marketplace add /absolute/path/to/chargehand`, then `/plugin install chargehand@chargehand`. The plugin brings the `/chargehand` skill, the `chargehand-reviewer` agent and a guard hook.

## Quick start without agy
`scripts/demo.sh` runs the whole flow on a temporary copy of the toy repo with a fake worker: three tickets, one merge conflict, a second attempt, then the integration branch's graph and its tests. It changes nothing outside its temporary directory and never calls the real `agy`.

```bash
git clone https://github.com/nahoomg/chargehand && cd chargehand
uv sync
bash scripts/demo.sh
```

## Use it on a repository
1. `chargehand init` writes `chargehand.toml`. Set `[verify] commands`, the checks every run must pass, such as `["uv run pytest -q"]`.
2. Run `chargehand doctor`. It checks the tools, the config, the sandbox and the tickets, and names the sandbox mode it chose. `chargehand doctor --live` also sends `agy` one tiny prompt.
3. Make the tickets with `/to-spec` and `/to-tickets`.
4. In Claude Code, run `/chargehand <feature>`.
5. When the lead reports the feature integrated, push `crew/integration/<feature>` and open the PR.

`chargehand status`, `wait`, `show`, `review`, `accept`, `reject`, `cancel`, `usage` and `clean` are the lead's interface. `chargehand --help` lists them, and SPEC §4.1 describes each. `chargehand status --watch` keeps a live view in the terminal. To lead from Codex, Gemini CLI, `agy` or a script, see [docs/LEADS.md](docs/LEADS.md).

## Watch it live
`chargehand ui` opens a live 2.5D view of the repository in your browser: an office where the lead works at its desk and each agent's workers sit at laptops in their pod. You see each run's ticket, state, elapsed time, last step, gate lights and review verdict, plus the backlog, what has shipped, cooldowns and today's tokens. Workers type while they run and take coffee breaks while their gates run; an agent on a quota cooldown recharges in the lounge; the lead walks over to review a run. Click a desk, an agent, the backlog or the shipped pallet for details. Your own office is in the corner: leave the lead a note there (`N`), and the lead walks over to fetch it at its next step. Press `T` for a text view, `R` to turn the board and `M` to turn animations off.

```bash
chargehand ui            # serves on 127.0.0.1 and opens the browser
uv run python scripts/ui_demo.py   # a simulated feature on four agents; calls no agent
```

The page never dispatches, accepts or cancels. Its one write is a note for the lead, which lands in its own file. It listens on 127.0.0.1 only, and the printed URL carries a token that every data request needs. By default it shows no prompts, logs or worker output text; `--show-output` and `--show-prompts` add them, redacted. See [docs/UI-PLAN.md](docs/UI-PLAN.md) and [ADR 0005](docs/adr/0005-live-view-as-a-local-web-page.md).

## Lead from any MCP client
`chargehand mcp` serves one repository's lead tools over stdio: `tickets`, `frontier`, `status`, `show`, `dispatch`, `wait`, `run` (the autopilot), `review`, `accept`, `reject`, `cancel`, `doctor`, `usage`, `models` and `pick` (SPEC §4.9). Nothing in it pushes, edits `chargehand.toml` or runs a command you name.

`wait` and `run` block until something needs you, for up to an hour per call. Raise the client's tool timeout to match, or ask for shorter calls with `timeout_seconds`.

Claude Code (`MCP_TOOL_TIMEOUT` is in milliseconds):

```bash
claude mcp add chargehand -- chargehand mcp --repo /absolute/path/to/repo
```

Codex, in `~/.codex/config.toml` or a trusted project's `.codex/config.toml`:

```toml
[mcp_servers.chargehand]
command = "chargehand"
args = ["mcp", "--repo", "/absolute/path/to/repo"]
tool_timeout_sec = 3700  # the default, 60, is too short for wait and run
```

Or `codex mcp add chargehand -- chargehand mcp --repo /absolute/path/to/repo`, then add `tool_timeout_sec` to the table it writes.

Gemini CLI, in `~/.gemini/settings.json` or the project's `.gemini/settings.json`:

```json
{
  "mcpServers": {
    "chargehand": {
      "command": "chargehand",
      "args": ["mcp", "--repo", "/absolute/path/to/repo"],
      "timeout": 3700000
    }
  }
}
```

Cursor and Claude Desktop take the same `command` and `args` in their MCP settings.

## Configuration
`chargehand.toml` is committed in your repository, and only you edit it: the guard hook stops the lead from changing it. The defaults are in SPEC §4.2. The settings you're most likely to change:
- `[worker]`: `max_parallel` (default 2), `hard_timeout` and `stall_timeout`, and `model` and `effort`.
- `[sandbox]`: `mode` is `auto`, `bwrap` or `scoped`. `ro_paths` and `rw_paths` are the toolchain directories the sandbox binds back into the empty home. `env_allow` is the variables workers may see.
- `[setup]` and `[verify]`: commands run in each clone, inside the sandbox.
- `[limits]`: attempts per ticket, the size of a change, forbidden paths, and what counts as a test.
- `[gates]`: `gitleaks = "required"` or `"optional"`, and extra gate commands.
- `[agents.<name>]`: more agents (codex, claude with an API key, gemini, or your own command), each with `skills` that tickets' `Needs:` labels are routed by. `[review] agent` adds an advisory cross-review. See [docs/AGENTS.md](docs/AGENTS.md) for each agent's setup, an image agent, `chargehand ask`, and best of two (`dispatch --agents a,b`).

## Safety model
- **Sandbox.** In `bwrap` mode, the default wherever bubblewrap's probe passes, the worker and every command from the repository (setup, verify, extra and the merged verify) run with:
  - the filesystem read-only;
  - an empty home except the configured paths;
  - an empty `/tmp`;
  - `/run` hidden, which takes the Docker socket, the system bus and the user's agents with it;
  - only the run's clone writable.

  The worker can reach the session bus only through a proxy that allows the Secret Service, which agy signs in through. Where the kernel has Landlock scopes, nothing in the sandbox can reach an abstract socket such as the X server's. The worker gets `--dangerously-skip-permissions` only in this mode. In `scoped` mode there's no sandbox: agy's own permission rules apply, and setup and verify commands run as you.
- **What the sandbox leaves open** ([ADR 0003](docs/adr/0003-sandbox-hides-run-filters-the-bus.md)):
  - the worker can read anything in your unlocked keyring, such as a GitHub token gh keeps there;
  - it can reach services on localhost;
  - sockets outside `/run`, `/tmp` and your home directory stay reachable;
  - on kernels before 6.12, so do abstract sockets;
  - the worker can write the paths in `rw_paths` (the cargo and uv caches by default) and agy's state directory, which tools outside the sandbox use later. Set `rw_paths = []` to keep the caches out of its reach.
- **Watchdog.** A run that prints nothing for `stall_timeout`, or reaches `hard_timeout`, loses its whole process group.
- **Gates.** Chargehand runs the gates itself and trusts nothing the worker says about its own tests.
- **Review.** Nothing merges without passing gates and an `approve` verdict from the reviewer agent, which reads the diff in a fresh context.
- **Your checkout.** Integration uses `merge-tree`, `commit-tree` and a compare-and-swap `update-ref`. Your working tree, index, stash, hooks and config never change, and refs are written only under `refs/chargehand/` and the integration branch.
- **No push.** Chargehand has no push code path, run clones have the push URL `DISABLED`, and the guard hook blocks `git push` in the lead's session.

## Compliance
- Workers run only the unmodified `agy` binary, in its documented headless mode. Chargehand never reads, copies or passes on agy's credentials or state, and never calls Google's endpoints ([ADR 0001](docs/adr/0001-official-agy-binary-one-account.md)).
- One agy login per machine user. There's no account switching or rotation, and there never will be.
- [docs/RESEARCH.md](docs/RESEARCH.md) summarizes what Antigravity's FAQ and forum replies say about orchestrating `agy`. The wording has changed before, so re-read the FAQ before relying on it. The low default concurrency keeps one account well under per-minute limits.

## Limitations
- Linux only, local markdown tickets only, and `agy` as the only worker.
- Every run spends agy quota. A one-word prompt already costs about 10,600 input tokens.
- bwrap mode needs unprivileged user namespaces. On Ubuntu 24.04, AppArmor must allow bubblewrap to use them. Tools installed under `/run`, such as NixOS's, aren't visible in the sandbox.
- agy's soft-deny notice hasn't been observed yet, so the patterns that detect it are guesses.
- Whether this saves Claude usage on real work is measured in Phase 5, not assumed.

## Credits
- [Matt Pocock's skills](https://github.com/mattpocock/skills) (MIT): the ticket format comes from `/to-spec` and `/to-tickets`, and the reviewer's two-axis rubric (spec, then standards) is adapted from `/code-review`.
- [gitleaks](https://github.com/gitleaks/gitleaks) for the secrets gate, and [bubblewrap](https://github.com/containers/bubblewrap) and [xdg-dbus-proxy](https://github.com/flatpak/xdg-dbus-proxy) for the sandbox.

Licensed under the [MIT License](LICENSE).
