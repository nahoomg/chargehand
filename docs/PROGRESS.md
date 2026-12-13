# Progress log

Append one entry per session, newest at the bottom. Keep each entry short and factual.

## Template

### YYYY-MM-DD — Phase N: title — session K
- **Done:** what was completed, with commit hashes.
- **Verification:** commands run, and whether they passed.
- **Decisions and why:** anything decided that isn't already in SPEC or an ADR.
- **Deviations from the spec:** what differs, and why.
- **Open issues:** bugs, risks or questions for the human.
- **Quota:** agy prompts used in this session, and whether the session ended because of Claude plan limits.
- **Exact next step:** the first thing the next session should do.

## Log

### 2026-12-03 — Phase 0: repo, scaffold, CI, and the agy spike — session 1
- **Done:**
  - On main, `bc424e2 docs: resolve open decisions` recorded the SPEC §11 answers and the fixes for the contradictions found, and set the plugin owner name to "nahom".
  - Created `nahoomg/chargehand`: public, merge commits only, branches deleted on merge.
  - Opened PR #1 from `phase-0-scaffold`:
    - `f3b70ca` docs files;
    - `89e61c5` build;
    - `991a07c` ci;
    - `86cd636` feat(cli);
    - `6e4f5f4` spike harness and findings;
    - `6c39a22` align spec;
    - review fixes `5a8e3a8`, `83ef52f`, `dbcf352`, `f60a79f` and `06035a8`.
  - Main now requires the `ci` check: strict, with admins included.
- **Verification:**
  - `make check`: 8 passed.
  - `uv run chargehand --version`: `chargehand 0.1.0`.
  - `chargehand nosuch` and bare `chargehand`: usage on stderr, exit 2.
  - `head -3 docs/SPIKE.md`: the GO line with agy 1.5.17.
  - `gh repo view` and the protection query: as above.
  - CI on PR #1: green.
  - Reviewer: two harness gaps, fixed with regression tests. The re-review found no correctness gaps.
- **Versions:**
  - git 2.43.0 and Python 3.12.3.
  - uv 0.13.9, which runs the dev env on its managed CPython 3.14.10; CI uses the runner's 3.12.
  - agy 1.5.17 (1.5.22 is out), bwrap 0.9.0, gh 2.106.0 (signed in as nahoomg).
  - ruff 0.17.6 and pytest 9.2.0.
  - gitleaks and the `claude` CLI: not installed.
- **Decisions and why:**
  - Every first-session answer took the recommended option (SPEC §11, commit `bc424e2`).
  - During the spike, the human approved each agy command, plus:
    - `AGY_CLI_DISABLE_AUTO_UPDATE=true` for P2–P6;
    - the added probe P5b;
    - three SPEC changes beyond PLAN's list: §6.4 updater variable, §6.5 D-Bus gap note, §6.8 cooldown until agy's reset time.
- **Deviations from the spec:**
  - The docs commit came first (hatchling needs README.md).
  - `guard.py` got lint-only changes; it now also blocks a path ending in `chargehand.toml/`.
  - Extra tests: `test_version_matches_pyproject`, `test_cli_no_command_exits_2`, and the harness tests in `tests/test_spike_harness.py`.
  - P6 is partly answered and P7 not run, because the quota ran out. P8 was answered from `agy --help` and the docs, and P9 was skipped by decision.
  - CI was watched through the desktop app's PR monitor, not `gh pr checks --watch`.
  - SPEC changes from the spike:
    - §4.1: agy 1.5.17 or later;
    - §4.2: `auth_patterns` gains "please sign in", plus notes on API-key mode and the defaults;
    - §6.3: agy's output shapes;
    - §6.4: stream input and the updater variable;
    - §6.5: the known gap;
    - §6.8 and AC6.1: the cooldown;
    - §9.2: the fake worker's shapes.
- **Open issues:**
  - **Sandbox (Phase 4):** the SPEC §6.5 sandbox can reach the session D-Bus, `systemd --user`, and the SSH and gpg agent sockets. agy needs the bus to sign in, so the fix must be targeted (docs/SPIKE.md P5b).
  - **Quota:** this account's weekly agy quota ran out during the spike. The Antigravity app shares it, and it resets around 2026-12-10.
    - A one-word prompt costs about 10.6k tokens.
    - Phase 4's live smoke test will skip on quota before the reset.
    - Consider AI Pro or an API key before Phase 5.
  - **Updater lock:** P1 killed agy's background updater. If agy later reports a stale update lock, agy's troubleshooting page says to delete `~/.gemini/antigravity-cli/updater/update.lock`. That's the human's call.
  - **Before Phase 3:** gitleaks is missing locally, so gitleaks tests skip here. CI installs apt's 8.16.
  - **Before Phase 4:** the `claude` CLI isn't on PATH.
  - **Phase 4 (already in PLAN):** the guard hook fails open on JSON that isn't an object, and misses `env`/`nohup`/`command`/`exec agy`.
- **Quota:**
  - agy prompts: 5 sent (P2–P6), 4 answered, 53,211 tokens.
  - Prompt-free agy commands: 4 (P1 ×3 and P5b).
  - Claude plan limits didn't end the session.
- **Exact next step:** the human merges PR #1 with a merge commit and makes the real `/to-tickets` sample (PLAN Phase 1, first task). Then a fresh session runs `/ship-phase` for Phase 1.

### 2026-12-06 — Phase 1: tickets, run state and run clones — session 2
- **Done:**
  - Branch `phase-1-tickets-state-clones`, cut from `phase-0-scaffold` at the user's request: PR #1 was still open, so PR #2 is stacked on it, with base `phase-0-scaffold`.
  - Planned commits:
    - `0d474de` SPEC: the `/to-tickets` label form;
    - `15c5d99` errors, paths and config;
    - `51a2039` gitx;
    - `140e486` tickets;
    - `0bdf7e7` state;
    - `c28c4d6` workspace and brief;
    - `19d3e8a` the CLI and `runs.py`.
  - Review fixes: `ea4c4d4`, `d2a3da8`, `2ff11fc`, `6183f5d`, `2416667`, `cac2dd4`, `9a168f9` and `9f373b1`.
- **Verification:**
  - `make check`: 293 passed on uv's Python 3.14.10, and 293 on Python 3.12.3 in a separate uv environment.
  - In a fresh copy of `tests/fixtures/toyrepo`:
    - `chargehand frontier`: `calc/01`;
    - `dispatch calc/01`: `calc-01-a1`;
    - `status`: one run, `preparing`;
    - `git status --porcelain=v2`: unchanged. The only new ref is `refs/heads/crew/integration/calc`.
  - Reviewer subagent:
    - pass 1: six gaps, plus two AC1.4 items no test proved; all fixed;
    - pass 2: one gap the purge fix caused (it deleted `feedback.md`); fixed;
    - pass 3: "No correctness gaps found."
  - CI on PR #2: green on `9f373b1`. The `ci` job ran on Python 3.12.3: 65 files formatted, ruff clean, 293 passed. GitGuardian also passed.
- **Decisions and why:**
  - **Ticket format:** the published `/to-tickets` local template writes `**Blocked by:** 01, 02` and `# 01: Title`. So SPEC §6.1, AC1.1 and AC1.2 were updated before any code, and the parser accepts both the label form and the heading form. Ticket numbers match by value, so `calc/1` is `calc/01`. Files that share a number are skipped with a warning.
  - **New module `runs.py`:** `dispatch` and `clean` run under the state-root lock (SPEC §5 and CLAUDE.md updated).
  - **gitx:**
    - it drops inherited repository-locating variables (`git rev-parse --local-env-vars`, plus `GIT_NAMESPACE`);
    - it passes `core.hooksPath=/dev/null`, `gc.auto=0` and `maintenance.auto=false` on every command, which also stops the reference-transaction hook;
    - it never recurses into submodules;
    - it writes refs only under `refs/chargehand/*` and to integration branches.
  - **Dispatch:**
    - a dispatch that fails after creating the run directory discards it, so no attempt is spent;
    - run directories are written in a staging directory and renamed into place.
  - **`clean`:**
    - with no option it means `--finished`;
    - `--purge` keeps the marker, `run.json` and `feedback.md`, because ticket states, attempt counts and the next brief come from them.
  - **Cycles:** every ticket that can reach itself appears in a reported cycle. The DFS of §6.1 step 4 is followed by the shortest cycle through any member the DFS missed.
  - **Errors:** an `OSError` prints one line and exits 1.
  - **Test guard:** a session-wide fixture fails the test run if any test writes to the developer's real state root.
- **Deviations from the spec:**
  - SPEC updated: AC1.1, AC1.2, §6.1 (label form, title prefix, cycle reports), §5 (`runs.py`), §6.2 and AC8.3 (`--no-recurse-submodules`, what purge keeps), and §4.1's `clean` row.
  - `tests/fixtures/toyrepo/` came in Phase 1, not Phase 3, because Phase 1's verification needs it.
  - There's one extra docs commit (0) and eight review-fix commits.
  - CI was watched through the desktop app's PR monitor, not `gh pr checks --watch`.
- **Open issues:**
  - **Real sample:** the real `/to-tickets` sample is still missing; the human doesn't have it yet. `tests/fixtures/tickets/real/` and `test_real_sample_parses` come with it. Real output may name a blocker by title or by a one-digit number, which §6.1 doesn't match. If it does, update §6.1 first.
  - **Phase 2, stuck runs:** dispatch leaves runs `preparing` with no supervisor PID. AC3.7's lost-supervisor check must treat them as lost. Until then they hold a slot and can't be canceled.
  - **Phase 2, other:**
    - AC2.2's cooldown refusal and `status`'s `cooldown_until`;
    - fetch-back isn't run by any Phase 1 command, so give its supervisor tests the `checkout_snapshot` fixture.
  - **Leaked state roots:** an early version of `test_dispatch_failure_leaves_no_run` wrote seven state roots into `~/.local/state/chargehand`. They're removed, and the new guard catches this.
- **Quota:**
  - agy prompts: 0.
  - Claude plan limits paused the session once (2026-12-03 to 12-05), but didn't end it.
- **Exact next step:**
  1. The human merges PR #1, then PR #2, both with a merge commit. Merging #1 deletes `phase-0-scaffold`, and GitHub retargets #2 to `main`.
  2. A fresh session runs `/ship-phase 2`. If the real `/to-tickets` sample exists by then, add it first, on its own branch from `main`.
