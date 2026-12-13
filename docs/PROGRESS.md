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
