# Chargehand

Chargehand is a Python CLI and a Claude Code plugin. Claude Code (the lead) uses it to run a feature's tickets through headless agent workers: Antigravity CLI (`agy`), Codex, Claude Code (with an API key only), Gemini CLI, or a command the human configures (ADR 0004). Each run gets its own local clone outside the repo, with a sandbox, a watchdog and deterministic gates. Claude reviews each result, and accepted runs merge into an integration branch without touching the user's checkout.

Docs, read by path (don't @-import them): spec `docs/SPEC.md`, phases `docs/PLAN.md`, session log `docs/PROGRESS.md`, decisions `docs/adr/`, background `docs/RESEARCH.md`, spike findings `docs/SPIKE.md` (from Phase 0).

## Session protocol (every session)
1. Read `docs/PLAN.md` and `docs/PROGRESS.md` first, then the `docs/SPEC.md` sections the current phase cites.
2. Work only on the next unchecked phase. Never start the phase after it.
3. Before ending: tick finished tasks in `docs/PLAN.md`, append a `docs/PROGRESS.md` entry from its template, and commit both.
4. The `ship-phase` skill (`/ship-phase`) runs the whole loop for one phase.

## Commands
- Set up: `uv sync`
- Run: `uv run chargehand <command>` (see SPEC §4.1)
- Before every commit: `make check` (ruff format check, ruff lint, all non-live tests)
- All tests: `uv run pytest -q`
- One test: `uv run pytest -q -k ac3_3`
- Live tests against the real `agy` (spend quota; never in CI): `CHARGEHAND_LIVE=1 uv run pytest -q -m live`
- Format: `make fmt`

## Architecture boundaries (what may import what)
- `cli` parses arguments, prints, and maps errors to exit codes. It's the only module that writes to stdout or calls `sys.exit`.
- `gitx` runs every git process, with the safe environment of SPEC §6.2. No other module calls git.
- `proc` spawns every child process (workers, verify commands, probes) in its own process group, with timeouts and kill-on-cancel. No other module uses `subprocess` directly, except `gitx`.
- `adapter` builds each kind of agent's command line and environment, and reads its output into the result that `classify` takes. It starts no process.
- `sandbox` builds the command prefix for an isolation mode and chooses the mode. It starts no process itself: its probe and the worker's D-Bus proxy run through `proc`. `confine` runs as its own program before bwrap; it imports only the standard library.
- `workspace` creates, fetches from and removes run clones. It imports `gitx`, `paths` and `proc`, and it never writes to the user's checkout.
- `tickets` parses the tickets directory and derives ticket states from data it is handed (run summaries, done marks). It reads no other files, and imports nothing from Chargehand except `paths` and `errors`.
- `runs` performs `dispatch` (SPEC §6.2) and `clean` (AC8.3) under the state-root lock, from the refusal checks to starting the supervisor. It also handles `cancel`, `wait`, `show` and lost supervisors (AC3.7).
- `autopilot` drives `run` (SPEC §6.9): it starts runs only through `runs.dispatch`, never reviews, accepts or rejects, and calls no model.
- `supervise` drives one run: adapter → classify → fetch back → gates → state. `gates`, `classify`, `integrate`, `review`, `cooldown` and `usage` never import `cli`.
- `mcp` serves the lead's commands over stdio (SPEC §4.9). Each tool call runs `python -m chargehand --json <command>` as a child through `proc`, so the logic stays in the CLI. It writes only to the stream `cli` hands it.
- `state` owns `run.json` reads, writes and transitions. Every state change goes through `state.transition`.
- `view` and `ui` (the live view, ADR 0005) only read: no writes, no lock, no reaping lost runs, no processes. `ui` serves on 127.0.0.1 only and never imports `cli`. `lead` appends the lead's commands to `lead.ndjson`; `cli` calls it.

## Rules that differ from defaults
- Runtime code uses the Python standard library only. Dev tools are `pytest` and `ruff`. Ask the human before adding any dependency.
- Never touch the user's working tree, index, stash, hooks or config. Refs may only be written under `refs/chargehand/` and the integration branch (`refs/heads/<prefix>/integration/*`), and only with compare-and-swap `update-ref` (ADR 0002).
- Workers run only unmodified official agent CLIs (`agy`, `codex`, `claude`, `gemini`) or a `command` the human configured (ADR 0001, ADR 0004). Chargehand never reads, copies or passes on any provider's credentials or files from its state directory. It only bind-mounts an agent's own state directories in place for the sandbox. It never calls a provider's endpoints itself.
- A `claude` worker signs in with an API key only, and runs with `--bare`, so the human's subscription sign-in is never used (ADR 0004). A worker gets no other provider's credential variable.
- No account switching or rotation, in code, config or docs. One account per provider and machine user.
- Chargehand never pushes: it has no push code path, and the plugin's guard hook blocks `git push` for the lead session. Pushes while developing Chargehand follow the Git rules below.
- Every worker process, verify command and probe gets a process group, a timeout and cleanup. Killing the leader alone isn't enough.
- stdout carries the command's result (text, or JSON with `--json`) and nothing else. Diagnostics go to stderr.
- Errors are typed (`ChargehandError` subclasses, each carrying an exit code). No bare `except:`. Never crash on bad ticket content: a ticket that doesn't parse gets a warning.

## Testing rules
- Every acceptance criterion in `docs/SPEC.md` has at least one test named after it (`test_ac3_3_stall_kills_whole_group`).
- Tests use `tests/fake_agy.py` as the worker binary through `[worker] binary`, and `tests/fake_agent.py <kind>` for the other kinds (`support.fake_agent`). Its behaviour is chosen by `FAKE_AGY_SCENARIO` (SPEC §9.2). Tests never call a real agent CLI unless they're marked `live`.
- Tests build temporary repos in `tmp_path` with `tests/support.py`. They never touch the developer's own repos or `~/.gemini`.
- Every test that starts a supervisor or worker must leave no process behind. The `no_orphans` fixture checks this.
- Never weaken, skip or delete a test to make it pass. If a test is wrong, fix it in its own `test:` commit that explains why.

## Git rules
- One branch per phase, `phase-<N>-<slug>`, cut from an up-to-date main: `git switch main && git pull --ff-only`.
- Conventional Commits, one logical change per commit, subject at most 72 characters. Use the planned messages in `docs/PLAN.md`.
- From the first code commit on, every commit passes `make check`.
- Never commit secrets, `.env` files, or `.claude/state/`.
- Never force-push and never push to main. The only push to main is Phase 0's initial `gh repo create --push`.
- One PR per phase, opened with `gh pr create`. The human merges it with a merge commit.

## Known gotchas
- `agy -p` has hung in non-TTY subprocesses (antigravity-cli issue #318, closed but reported again up to 1.4.x). Phase 0 saw no hang on 1.5.17 (docs/SPIKE.md P2, P3), but agy updates often, so the adapter's `stdin_mode` setting and the watchdog stay.
- agy signs in through the OS keyring over the session D-Bus, which it finds at `/run/user/<uid>/bus` even in a scrubbed environment. The worker gets that bus only through `xdg-dbus-proxy`, filtered to the Secret Service (SPEC §6.5, ADR 0003).
- A read-only bind doesn't stop `connect()` on a socket, so bwrap mode hides all of `/run`. Abstract sockets, such as the X server's, need Landlock scopes (Linux 6.12).
- Programs that start on the host in a run clone, such as git, bwrap and xdg-dbus-proxy, are found only in PATH's absolute entries (`proc.which`). An empty or relative entry would run a copy the worker left in the clone.
- xdg-dbus-proxy 0.1.5 drops sd-bus clients such as `busctl` ("Invalid message header read"). Tests use `tests/fake_dbus.py` as the client.
- agy's self-updater starts a detached `agy --bg-updater` that leaves the worker's process group. Workers run with `AGY_CLI_DISABLE_AUTO_UPDATE=true` (SPEC §6.4).
- The codex, claude and gemini adapters are built from those CLIs' docs. No real run has checked them yet (docs/SPIKE.md, Phase 6). Ask the human before any command that calls one.
- Codex's own `workspace-write` sandbox keeps `.git` read-only, so a worker in it can't commit. codex and gemini agents run in bwrap mode only (AC10.6).
- `claude -p` without `--bare` runs the checkout's hooks and `.mcp.json` servers with no trust dialog. Claude workers always get `--bare`.
- Gemini CLI's docs say it was replaced by Antigravity CLI for unpaid and Google One users on 2026-06-18. The `gemini` kind may work only with an API key.
- ruff 0.17's formatter also checks Python code blocks inside Markdown, so `make check` covers the docs too.
- In headless mode, `agy` soft-denies an action it can't get approval for: the run continues, exits 0, and prints a notice on stderr. Exit 0 doesn't mean the work happened. That's why the classifier reads stderr (SPEC §6.3).
- Run clones use `git clone --local --no-hardlinks`. A hardlinked object file shares its inode with the main repo's, so code that writes the clone, even in the sandbox, could rewrite the main repo's objects (ADR 0003). Copies cost disk and time on a large repository, but a clone stays valid even if the main repo later runs `git gc`. Never use `--shared`, which would make clones depend on the main repo's objects.
- `git merge-tree --write-tree` exits 1 on conflicts and prints the tree OID followed by the conflicted paths (with `--name-only`). Any other non-zero exit is an error.
- bubblewrap: later mounts cover earlier ones. Bind `--tmpfs $HOME` before re-binding the paths workers may see. Run with `--die-with-parent --unshare-pid --new-session`.
- The supervisor must outlive the Claude Code Bash call that started it, so spawn it with `start_new_session=True`. Phase 2 verifies this from a real Claude Code session.
- The Stop hook blocks the end of a turn while ruff or the tests fail, and gives up after 3 tries. Only the human may create `.claude/state/allow-red` to pause it.
- Pro plan limits: one phase per session. If usage runs low, stop at a green commit, write PROGRESS with the exact next step, and end the session.
