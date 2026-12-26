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

### 2026-12-10 — Phase 2: supervisor, watchdog and classification — session 3
- **Done:**
  - Branch `phase-2-supervisor-watchdog-classification`, cut from `phase-1-tickets-state-clones` at the user's request. PRs #1 and #2 were still open, so PR #3 is stacked on #2, with base `phase-1-tickets-state-clones`.
  - Planned commits:
    - `b0612c8` the SPEC decisions;
    - `1c0a558` proc;
    - `6172dee` adapter and the fake agy;
    - `95e0a50` classify;
    - `1455d74` supervise, the commits gate, and dispatch starting the supervisor;
    - `11546df` wait, show, cancel and usage;
    - `010a7c7` cooldown.
  - Review fixes: `577efa8`, `39a53ae`, `5fe54db`, `931895e`, `10e6eec` and `e80e829`.
- **Verification:**
  - `make check`: 487 passed on uv's Python 3.14.10, and 487 on Python 3.12.3 in a separate uv environment.
  - The detach check from this Claude Code session (PLAN, "prove the gotcha"), in a toy copy pointed at the fake, with its state root in the scratchpad:
    - `FAKE_AGY_SCENARIO=slow FAKE_AGY_SECONDS=20 uv run chargehand --repo <toy> dispatch calc/01` printed `calc-01-a1` and returned in about 1 s, and that Bash call ended;
    - `status` 10 s later: `calc-01-a1  calc/01  running  -  -  9s`, `slots_free: 1`;
    - `status` 30 s later: `calc-01-a1  calc/01  review  -  pass  29s`, `slots_free: 2`;
    - `supervisor.log`: the worker exited 0 after 20.2 s, the branch was fetched back, the gates passed;
    - afterwards no `fake_agy` or `_supervise` process was left (checked in `/proc`);
    - a first try missed the 10 s mark through my own delay, so it was rerun in a fresh copy.
  - `uv run pytest -q tests/test_supervise.py -k ac3_3`: passes; the stall test takes 1.4 s.
  - Reviewer subagent:
    - pass 1: three major gaps, all fixed:
      - a stopped supervisor didn't fetch back;
      - git in the clone ran commands named in the worker's `.git/config`;
      - `extra_args` could carry `--dangerously-skip-permissions`.
      Five criteria had no test; they have now.
    - pass 2: two ways around the git-setup fix (a nested repository, and `ws` dressed as a bare repository), and a false failure when a setup command writes git config; all fixed;
    - pass 3: fetch back could be redirected through a `ws/.git/.git` gitfile; fixed;
    - pass 4: "No correctness gaps found."
  - CI on PR #3: green on `e80e829`. The `ci` job ran on Python 3.12.3: 80 files formatted, ruff clean, 487 passed. GitGuardian also passed.
- **Decisions and why:**
  - The ten decisions recorded in `b0612c8`. In SPEC: §6.2 step 5, §6.3, §4.1, §4.2, §4.6 and §9.2. In PLAN: the Phase 2 and Phase 4 notes.
  - **Git on a run clone (SPEC §6.5):** git outside any sandbox would run whatever `core.fsmonitor`, a filter or `log.showSignature` names. So every clone-side git command goes through `gitx.Clone`, pinned with `--git-dir`/`--work-tree`. `status` skips nested repositories. Fetch back uses `upload-pack --strict`. After the worker, the clone's git setup is put back from `clone-config`. A run whose worker changed it fails the commits gate; changes the setup commands made don't count.
  - **Commits gate:** it also requires HEAD on the run's branch, so a run can't pass with commits the fetch back wouldn't see.
  - **Phase 1's dispatch and clean tests:** they get a stand-in supervisor that only sleeps (the `parked` fixture), so their runs stay `preparing`. The AC2.3 test runs real supervisors.
  - **Supervisor start:** a config error when the supervisor starts ends the run `setup_failed`.
  - **Summary:** the worker's own summary is recorded for every outcome, from `structured_output`.
- **Deviations from the spec:**
  - SPEC changed with the review fixes:
    - §4.2: no skip-permissions flag in `extra_args` or `binary`;
    - §4.3 and §6.2: `clone-config`, and the strict fetch;
    - §6.3: fetch back before `supervisor_lost`;
    - §6.5: git on a run clone;
    - §6.6: the commits gate.
  - There are six review-fix commits beyond the planned seven.
  - CI is watched through the desktop app's PR monitor, not `gh pr checks --watch`.
- **Open issues:**
  - **Phase 3:**
    - The diff gates and gitleaks run git in the clone. They must use `gitx.Clone` after `workspace.secure`, as the supervisor already orders it, with `--no-ext-diff --no-textconv --ignore-submodules=all`.
    - gitleaks itself runs `git log -p` in the clone, so check which repository and config it uses.
  - **Phase 4:**
    - The live run should confirm that real agy leaves the clone's `.git/config` alone, since the commits gate fails runs that change it.
    - Git on a clone still runs with the supervisor's full environment. With the config put back it runs nothing of the worker's, but a scrubbed environment would add a second wall.
  - **Brief:** a ticket's own `## Test seams` section appears twice in the brief: in the ticket body, and under "Agreed test seams" (SPEC §4.7 as written).
  - **Suite time:** about 75 s, up from 10 s, because many tests run real supervisors and fake workers.
  - **Real sample:** the real `/to-tickets` sample (Phase 1's last task) is still missing.
- **Quota:**
  - agy prompts: 0.
  - Claude plan limits stopped the session once, mid-review (session limit, reset after a few hours). The weekly limit was at 83% near the end.
- **Exact next step:**
  1. The human merges PR #1, then #2, then #3, each with a merge commit. `main` requires up-to-date branches, so each PR needs **Update branch** (the merge option) after the one below it merges, then green CI.
  2. A fresh session runs `/ship-phase 3`. If the real `/to-tickets` sample exists by then, add it first, on its own branch from `main`.

### 2026-12-10 — Phase 3: gates, review and integration — session 4 (stopped for the weekly limit)
- **Done:**
  - Branch `phase-3-gates-review-integration`, cut from `phase-2-supervisor-watchdog-classification` at the user's request: PRs #1–#3 were still open, so Phase 3 is stacked on #3. No PR yet.
  - The user approved the plan and chose to run the real-gitleaks test in CI only. The real `/to-tickets` sample was skipped again: the human said it exists but couldn't point to it on this machine.
  - Commits: `55fd3d1` SPEC decisions; `bec7b43` commits, scope and test-weakening gates; `79646d5` secrets, verify and extra gates; `48ee765` review.
  - Not done: planned commits 4–6 (`integrate.py` with `accept`, `reject` and the AC5.2–AC5.7 tests; the fake plan and `tests/test_e2e.py`), the extra `scripts/demo.sh` commit, verification, the reviewer passes and the PR.
- **Verification:**
  - `make check` before each commit, on uv's Python 3.14.10: 561 passed and 1 skipped at `48ee765`.
  - The skip is `test_ac4_4_secrets_gate` (marker `gitleaks`): gitleaks isn't installed here, so it has never run. It first runs in the PR's CI (apt's gitleaks 8.16).
  - A scratch experiment showed that `--ignore-submodules=all`, or no flag with a `.gitmodules` that says `ignore = all`, hides a gitlink from a diff between two commits. `=none` shows it, and `--submodule=short` stops a user's `diff.submodule = log` from opening the nested repository. `test_tree_diffs_show_a_gitlink_that_gitmodules_hides` covers it.
- **Decisions and why:**
  - The SPEC decisions in `55fd3d1` (§4.1, §6.6, §6.7, AC4.4, AC5.1):
    - secrets scans the run ref in the main repo, because gitleaks reads `.gitleaks.toml` and `.gitleaksignore` from the directory it scans, and the worker writes the clone. This answers Phase 2's open question about gitleaks;
    - diffs between two commits pass `--ignore-submodules=none --submodule=short` (Phase 2's note suggested `=all`, which hides gitlinks);
    - `accept` releases the lock while `verify_merged` runs, then checks AC5.2 again before the compare-and-swap;
    - tests_not_weakened fails on a type change;
    - lockfile names match at any depth;
    - a later review replaces the earlier one.
  - gitleaks: `gitleaks version` picks the `git` form (8.19 and later) or `detect`. A version that doesn't parse, as from a distribution build that doesn't stamp one, uses `detect`, which every 8.x has. gitleaks runs in `<run>/gates`, with `gitx.tool_env()` (SAFE_CONFIG as `GIT_CONFIG_*` variables) and `[verify] timeout`. `tests/fake_gitleaks.py` tests the logic.
  - Every gate uses the commit HEAD names when the gates start. A HEAD that names no commit fails `commits` and skips the two diff gates.
  - `verify` and `extra` skip when they have no commands. Each command runs even after one fails, unless the run is canceled.
- **Deviations from the spec:**
  - All are in SPEC, through `55fd3d1`.
  - Test changes inside the feat commits: the view tests' huge run sets `max_lines = 2000` now that `scope` checks it. `wait_for` in `tests/support.py` now fails at once on a final state it isn't waiting for; before, a failing test waited the full 60 s.
- **Open issues:**
  - The real-gitleaks test hasn't run yet (see Verification).
  - Suite time is now about 105 s, because `verify` runs pytest in every gated run.
- **Quota:**
  - agy prompts: 0.
  - Claude weekly usage went from 85% to 98% (the reset is 2026-12-12 at about 23:00 EAT).
  - The session's `make check` was killed mid-run once (exit 137) at about 22:29 EAT on 2026-12-10. It passed on the rerun on 2026-12-11.
  - The session then stopped here, at a green commit, per CLAUDE.md's low-usage rule.
- **Exact next step:**
  1. After the weekly reset, a fresh session runs `/ship-phase 3`. The branch exists, so it switches to `phase-3-gates-review-integration` and resumes.
  2. Planned commit 4, `feat(integrate): merge accepted runs with merge-tree and CAS`:
     - `integrate.py` and `chargehand accept`, following SPEC §6.7 as amended;
     - a new `ConflictError` with exit 5, whose paths go to stdout;
     - `gitx` gains `commit_tree` and a detached checkout for `<run>/merged`;
     - tests `test_ac5_2`–`test_ac5_5` in `tests/test_integrate.py`.
  3. Then commit 5 (`reject`, plus the `test_ac5_6` and `test_ac5_7` tests).
  4. Then commit 6: a fake plan fixture and `tests/test_e2e.py`. Each ticket's test goes in its own file, so only `calc.py` conflicts (SPEC §12.1).
  5. Then `scripts/demo.sh`, the verification, the reviewer passes, the push, and the PR against `phase-2-supervisor-watchdog-classification`.

### 2026-12-11 — Phase 3: gates, review and integration — session 5
- **Done:**
  - Resumed `phase-3-gates-review-integration` at `1770470` and finished planned commits 4–6:
    - `f2625e5` `accept`: merge-tree, commit-tree, compare-and-swap, `verify_merged`, and `ConflictError` with exit 5;
    - `ed31319` `reject` and the attempt cap;
    - `bd81ed9` the end-to-end test, with the fake plan in `tests/fixtures/calc-plan.json`.
  - Extra commit `519b29f`: `scripts/demo.sh`.
  - Three reviewer passes. The first found three gaps. The second found two regressions caused by those fixes. The third found "No correctness gaps found". The fixes:
    - `8a95af1`: the diff gates run in a bare view of the clone's objects, so the worker's `.gitattributes` and `.git/info/attributes` can't turn off `max_lines` or the test-weakening warning;
    - `2539f42` and `945b213`: a signal to `accept` cancels the merged verify's process group and is obeyed only at safe points;
    - `effc688`: `accept` refuses bwrap before the merged verify, until Phase 4;
    - `e91ec7d`: the view takes the clone's object format, for SHA-256 repositories.
  - Opened PR #4 against `phase-2-supervisor-watchdog-classification`, stacked on #3, because #1–#3 are still open.
- **Verification:**
  - `make check` at `945b213`: 586 passed, 1 skipped. The skip is `test_ac4_4_secrets_gate` (marker `gitleaks`), because gitleaks isn't installed here. No `bwrap` tests exist yet.
  - `bash scripts/demo.sh`: three merges on `crew/integration/calc`, and `5 passed` on its head.
  - PR #4's CI was still running when this entry was written. The real-gitleaks test runs there for the first time, with apt's gitleaks 8.16.0.
- **Decisions and why:**
  - Merge commits use `commit-tree --no-gpg-sign`: a signing key could ask for a passphrase in a headless run.
  - The diff gates use a bare view rather than `attr.tree` alone. `attr.tree` needs git 2.42 while SPEC allows 2.38, and git reads `info/attributes` regardless.
  - `accept` obeys stop signals only before step 2, before step 6 and after the merged verify's cleanup, and exits 128 plus the signal number. Once the branch has moved, it finishes. A signal inherited as ignored stays ignored, so `nohup` works.
  - `accept` prints `<run>: integrated into <branch> at <sha>`, then the log. On a conflict, the paths go to stdout and the message to stderr.
  - `reject` stores the feedback file as it is.
- **Deviations from the spec:**
  - The review fixes are written into SPEC §6.5, §6.6, §6.7 and §4.8.
  - `scripts/demo.sh` is an extra commit, and it builds the toy repo with `tests/support.copy_toyrepo`.
- **Open issues:**
  - The real-gitleaks test hasn't run until PR #4's CI.
  - A Phase 4 session started in its own worktree, cut from `519b29f`. The hand-over note in the shared notes folder (`phase-3-for-phase-4.md`) covers what changes for Phase 4:
    - the merged verify must run in the sandbox;
    - `accept`'s bwrap refusal and its test go;
    - `doctor --live` should use `proc.stop_on_signals()`.
  - The suite now takes about 2 minutes. Another session's pytest overlapped with this one's a few times, and no run died.
- **Quota:**
  - agy prompts: 0.
  - Claude weekly usage read 99% at the start, with the reset due 2026-12-12 at 23:00 EAT. The user chose to start anyway. The reading then dropped to 0%, with the same reset time, and was 13% near the end.
  - The 5-hour window reached 95%, so the session ended here at a green commit.
- **Exact next step:**
  1. Read PR #4's CI. Check that it's green and that `test_ac4_4_secrets_gate` ran, not skipped, in the `pytest -q -rs` summary. If gitleaks 8.16.0 breaks the test, fix the gate or the test in a `fix:` or `test:` commit.
  2. The human merges #1, #2, #3, then #4, each with a merge commit, clicking **Update branch** on each PR after the one below it merges.
  3. Phase 4 is already running in its own worktree session. It merges this branch.

### 2026-12-11/12 — Phase 4: sandbox, real worker, doctor and plugin — session 5
- **Done:**
  - Branch `phase-4-sandbox-worker-doctor-plugin`, started in its own worktree at the user's request while Phase 3 was in review. It was cut from `phase-3-gates-review-integration` at `519b29f`, and Phase 3's head `4f1ea4e` was merged in (`464c66f`) once PR #4 was open. PR #5 is stacked on #4, with base `phase-3-gates-review-integration`.
  - Planned work:
    - `7bab553` the SPEC decisions and ADR 0003;
    - `74b3dae` the sandbox, the `confine` launcher and `proc.helper`;
    - `0c20cf5` doctor;
    - `e29396f` the sandbox wired into dispatch, the supervisor, the gates and accept;
    - `6634781` the plugin;
    - `6abe316` the live smoke test;
    - `febec38` the README;
    - `c037507` the hook, aligned with the current docs;
    - `c8af76e` the brief's result fields (SPIKE P6b);
    - `2135efd` the spike reruns.
  - Review fixes:
    - first pass: `ce66015`, `aaf942a`, `4fd1f05`, `a66e457`, `43ccf42`;
    - second pass: `2941abc`, `0a10470`, `cab7e12`, `c6f0b80`, `6d9a178`, `b24cfaa`;
    - third pass: `883559c` and `49394d5`.
  - CI and other fixes: `b7452fa`, `4333d77`, `73e4ffb` (doctor under `stop_on_signals`, from Phase 3's hand-over note) and `2dca9de` (the toy repo's `.gitignore`, from the first live run).
- **Verification:**
  - `make check` at `49394d5`: 725 passed, 1 skipped, 1 deselected, on uv's Python 3.14.10.
    - The skip is `test_ac4_4_secrets_gate` (marker `gitleaks`): gitleaks isn't installed here, and CI installs it.
    - The deselected one is the live test.
    - Every `bwrap`, Landlock (ABI 8 here) and private-bus test ran. CI skips the Landlock ones if its kernel lacks ABI 6.
  - `claude plugin validate ./plugin --strict` and `claude plugin validate .claude-plugin/marketplace.json --strict`, with the desktop app's bundled Claude Code 2.1.309: `✔ Validation passed`. The only warning is a missing listing icon.
  - The user's plugin install check (2026-12-11): after `/plugin marketplace add <worktree>` and `/plugin install chargehand@chargehand`, `/chargehand` and the reviewer agent both appear.
  - `uv run chargehand doctor --live`, in a toy copy set to the real agy with `mode = "auto"`:
    - exit 0, and `sandbox: bwrap`;
    - `live: agy answered 'ok' in bwrap mode (10669 tokens)`;
    - warnings only for the missing `~/.cargo` paths, gitleaks being optional, and no TDD skill.
  - **Live smoke test** (`CHARGEHAND_LIVE=1 uv run pytest -q -m live -rs`, SPEC §12.2):
    - First run: the real worker did `calc/01` test-first, committed `feat(calc): add sub function`, reported `done`, and passed verify. The commits gate failed on the `__pycache__/` its own pytest left untracked: 33 s, 32,707 tokens. Fixed in the toy repo (`2dca9de`).
    - Rerun: **passed**. `calc-01-a1`, sandbox `bwrap`, state `review`, gates `pass`, 35 s, 32,677 tokens (31,098 input, 1,579 output, 84,904 read from cache).
  - The escape canary: `test_ac7_2_skip_permissions_only_in_bwrap` shows the `escape` scenario's file reaching the real home in scoped mode only.
  - Spike reruns, each approved by the user (docs/SPIKE.md, "Phase 4 reruns"):
    - P1b: the updater switch held;
    - P5c: sign-in works through the filtered proxy;
    - P6b: `structured_output` is valid, but the model never sees the schema;
    - P7: workspace skills are found.
  - Reviewer subagent:
    - pass 1: 1 blocker (hardlinked run clones let sandboxed code rewrite the main repo's objects) and 5 majors, all fixed with tests;
    - pass 2: 4 majors, all fixed: bwrap and git started from relative PATH entries, an old python3 crashing the guard, more guard forms, LC_CTYPE;
    - pass 3: two regressions from those fixes, both fixed with tests: `flock … agy` was allowed again, and a stop signal during doctor's probe was dropped;
    - pass 4: "No correctness gaps found." It also reran its repro scripts: doctor now exits 143 on a SIGTERM during the probe, 59 ms after the signal.
  - CI on PR #5: green on `49394d5` (`ci` and GitGuardian).
- **Decisions and why:**
  - **The user's choices** (ADR 0003): the worker reaches the session bus only through `xdg-dbus-proxy --filter --talk=org.freedesktop.secrets`; Landlock scopes close the X11 escape where the kernel allows; and the write-paths risk is recorded, with a follow-up.
  - **My calls, within the approved approach** (recorded in ADR 0003 and SPEC):
    - bwrap mode hides all of `/run`, because `/run/docker.sock` meant root for this `docker`-group user;
    - run clones copy their objects (`--no-hardlinks`);
    - git, bwrap and the proxy start only from PATH's absolute entries;
    - `--unshare-ipc`.
  - **Mode and probe.** dispatch chooses the sandbox mode before it makes anything, refuses a bwrap whose probe fails, and records the mode in `run.json`. The merged verify keeps bwrap for a run gated in it. The probe needs xdg-dbus-proxy when there's a session bus.
  - **The brief names the result's fields:** agy enforces `structured_output`'s shape, but the model never sees the schema (P6b).
  - **Guard.** hooks.json uses exec form (`python3` with the script as its argument) and `onFailure: block` (Claude Code 2.1.295 or later). The guard splits commands with shlex, keeps `#` literal, and counts parentheses in substitutions.
  - **Tests.**
    - `tests/fake_dbus.py` stands in for D-Bus services and clients, since xdg-dbus-proxy 0.1.5 drops sd-bus clients such as busctl.
    - `isolated_env` hides the real session bus and points `TMPDIR` under the test's own temporary directory, so `no_orphans` sees helper processes.
- **Deviations from the spec:**
  - SPEC changed:
    - §3.1, §4.1, §4.7, §5, §6.2, §6.3, §6.4, §6.5, §6.7, §7;
    - §8.1, §8.5, §10 and §12.1;
    - AC7.1.
  - ADR 0002's hardlink consequence now points to ADR 0003.
  - The planned `feat(adapter): apply spike findings for stdin and prompt modes` became `c8af76e`, a brief change. Phase 2's adapter already had pty and stream input.
  - Commits beyond PLAN's six: docs, the wiring, the merge, the hook docs fixes, the spike docs, and the review and CI fixes.
  - The Phase 2 and 3 "bwrap arrives in Phase 4" refusal tests now test the refusal of a bwrap whose probe fails. `test_ac4_4_missing_gitleaks` hides only gitleaks (`2941abc`).
  - The PR opened before the first review pass finished, so CI could run in parallel.
- **Open issues:**
  - **Follow-up the user chose:** test agy with its state directory bound read-only, and decide whether the `rw_paths` defaults should be empty (ADR 0003's write-paths risk).
  - **Accepted risks** (ADR 0003): unlocked keyring items, localhost TCP, sockets outside `/run`, `/tmp` and `$HOME`, and abstract sockets without Landlock. gh's token, with `repo` and `workflow` scopes, is in this machine's keyring.
  - **Not yet seen in a real Claude Code session:** the guard blocking a call through exec form. One blocked `agy --version` in the human's scratch-repo session would settle it.
  - **Soft-deny patterns:** still guesses (no soft-deny observed).
- **Quota:**
  - agy:
    - 2026-12-11: 2 prompts (P6b, P7), 44,364 tokens, plus prompt-free `agy models` ×2 and `agy --version`;
    - 2026-12-12: `doctor --live` (10,669 tokens) and two live smoke runs (32,707 and 32,677).
  - Claude: the 5-hour limit stopped the session twice (2026-12-11 around 12:50, and 18:45 to 2026-12-12).
- **Exact next step:**
  1. The human merges #1, #2, #3, #4, then #5, each with a merge commit, clicking **Update branch** on each PR after the one below it merges.
  2. Then Phase 5 (dogfood and decide), after a week of real use. The read-only agy state directory follow-up can go first.

### 2026-12-13 — Phase 5: doctor's TDD-skill check, a trial fix — session 6
- **Done:** `62d8f82 fix(doctor): look for the TDD skill where workers start`, on `phase-5-doctor-tdd-skill`.
  - doctor used to look for `.agents/skills/tdd/SKILL.md` in the working tree. It now looks it up in git, at `[integration] base` and at each ticketed feature's existing integration branch, which are the commits workers get. Its warning names every place that lacks the skill. It says so separately when the working tree has a copy that workers won't get.
  - SPEC §4.1's doctor row says where the check looks.
  - This fixes finding 2 of the vetkit trial (`.scratch/chargehand-trial.md` in vetkit). There, the check was wrong both ways: an untracked copy passed, and the skill committed on `main` was reported missing.
- **Verification:**
  - `make check`: 727 passed, 1 deselected.
  - `test_ac8_4_doctor_looks_for_the_tdd_skill_where_workers_start` covers both trial cases, an integration branch older than the skill, and a base that names no commit.
- **Decisions and why:**
  - doctor takes no feature, so it checks every start dispatch can use (§6.2): the base, and each ticketed feature's integration branch.
  - It skips integration branches whose feature has no tickets, since nothing can be dispatched there.
  - A base that names no commit is a warning from this check, not a new error check, since dispatch already refuses it.
- **Deviations from the spec:**
  - SPEC §4.1 changed, as above.
  - This is a second PR for Phase 5, opened while the trial is paused, before Phase 5's own PR.
- **Open issues:**
  - The trial's other findings wait for the Phase 5 write-up:
    - the guard blocked a read-only command that named `chargehand.toml`, because the command also had a `2>&1`;
    - there's no way to end a cooldown early.
  - agy's quota ran out five minutes into the trial's first run. Phase 4's live checks on 2026-12-12 (about 76k tokens, entry above) probably fell in the same quota window. If so, the run's 228k tokens weren't the whole quota.
  - vetkit's installed Chargehand is still `e647dbf`. Reinstall it after the merge if the trial should use this fix, and note the commit in the trial log.
- **Quota:** no agy prompts. No Claude plan limit was hit.
- **Exact next step:**
  1. The human merges this PR.
  2. After agy's quota resets (2026-12-18 18:09 EAT), resume the vetkit trial with `/chargehand bundles`.
  3. Then write Phase 5's PROGRESS entry and its decision.

### 2026-12-13 — Phase 5: plan for several agents — session 7
- **Done:**
  - Researched how to orchestrate several agent CLIs, each provider's rules, A2A, ACP and existing tools. The findings are in RESEARCH ("Several agents").
  - ADR 0004 records the decision: several official agent CLIs as workers, each used by its provider's rules. Claude workers use an API key only.
  - SPEC §3.3's non-goals now point at the phases that add more agents, a live terminal view and macOS.
  - PLAN has Phases 6–9: several worker agents; skills, routing and delegation; the autopilot and live status; ready for other developers.
- **Verification:** `make check`, on the final tree.
- **Decisions and why:** the human answered three questions.
  - **Timing:** after the bundles trial, so Phase 5's evidence stays clean. Phases 6–7 before 5 Jan 2027, and 8–9 after 13 Jan.
  - **Agents:** Codex, Claude with an API key, Gemini CLI, and a generic CLI.
  - **Leads:** the autopilot and a live terminal view. There's no MCP server and no web dashboard. Other AI leads drive the CLI.
- **Deviations from the spec:** SPEC §3.3 only. The full spec for each new phase comes in that phase's first commit.
- **Open issues:**
  - Bernstein covers much of the same ground. Chargehand's case rests on its sandbox, gates, plumbing-only merges, provider rules and small size.
  - Claude workers cost API money.
  - Nano Banana's headless use and Antigravity's image generation are unverified.
- **Quota:** this work used no agy prompts. Earlier today, `doctor --live` on the new paid agy account used 10,720 tokens (see the doctor-fix entry's branch, and the vetkit trial log).
- **Exact next step:**
  1. The human merges this PR and PR #6.
  2. The vetkit trial runs `bundles` to the end on the paid agy account.
  3. Then write Phase 5's PROGRESS entry and decision, and start Phase 6 with `/ship-phase 6`.

### 2026-12-13 — Phase 6: several worker agents — session 8 (stopped for the 5-hour limit)
- **Done:**
  - Branch `phase-6-several-agents`, cut from `phase-5-multi-agent-plan` at `debb265`. The user asked to start Phase 6 before Phase 5's trial ends; that overrides "never start the phase after it", for Phase 6 only. PR #7 isn't merged, so the PR will target `phase-5-multi-agent-plan`.
  - The user approved the plan below.
  - `978a750`: docs/SPIKE.md records the codex, claude and gemini CLIs from their docs, and PLAN notes that the spike task is still open.
  - No code yet, and no PR.
- **Verification:**
  - `make check` passed on this tree.
  - No spike could run: `codex`, `claude` and `gemini` aren't installed. `agy` is 1.5.30.
  - `agy --version` ran once while I checked versions, before I asked. It sends no prompt, and it left no updater; the one agy process running was the user's own.
- **Decisions and why:** the approved plan, so the next session doesn't work it out again. SPIKE's "Decisions for SPEC (Phase 6)" has the adapter details.
  - **Config:**
    - `[agents.<name>]` tables have `kind`, `binary` (default: the kind's name), `model`, `effort` (agy and codex only) and `auth`.
    - `api_key_env` has a default per kind: `CODEX_API_KEY`, `ANTHROPIC_API_KEY` or `GEMINI_API_KEY`.
    - Also `max_parallel`, `skills` (default `["code"]`), `extra_args`, the two timeouts and `stdin_mode`.
    - The three pattern lists and `state_dirs` have defaults per kind.
    - `command` adds `args`, an argv template with `{prompt_file}`, `{result_file}` and `{schema_file}`.
    - Names match `[a-z][a-z0-9-]*`.
  - **`[worker]`** is the agent named `agy`. A file without `[agents.*]` tables means what it means today. Once it has some, `[worker]` counts only if the file has it.
  - **Default agent:** `[agents] default` names it. Otherwise it's the first agent: agy, then `[agents.*]` in file order.
  - **Overall cap:** `[agents] max_parallel`. The default, 0, means no cap beyond each agent's own, so existing configs keep their slots.
  - **claude:**
    - `auth` must be `api_key`; otherwise it's a config error.
    - Workers run with `--bare`, so only the API key can work.
    - `dispatch` refuses (exit 4), and `doctor` reports an error, when the key's variable isn't set.
  - **codex and gemini need bwrap.** `dispatch` refuses them in scoped mode, and `doctor` reports it. In their own sandboxes a worker can't commit (SPIKE).
  - **Environment (AC3.1):** `[sandbox] env_allow` may not name a provider credential variable. The list: `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`, `OPENAI_API_KEY`, `CODEX_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_APPLICATION_CREDENTIALS`, and every agent's `api_key_env`. A worker gets its own agent's variable only in `api_key` mode.
  - **Tickets:**
    - A ticket names its agent with an `Agent: <name>` label line, in the same label form as `Blocked by:`. `dispatch --agent` overrides it.
    - An unknown agent named by a ticket is refused (exit 4); one named with `--agent` is a usage error (exit 2).
    - `run.json` gets `agent`; when it's missing, the run is agy's.
  - **Cooldowns:**
    - `cooldown.json` becomes `{"<agent>": {"until", "step"}}`. The old shape reads as agy's.
    - A run that reaches review clears its own agent's cooldown.
    - `status` and `wait` keep `slots_free` (overall) and `cooldown_until` (the default agent's). Showing each agent's slots and cooldown is Phase 7's task.
  - **Usage:** `usage` groups by day and by agent.
  - **Results:** each adapter turns its CLI's output into one result shape (SPIKE decision 1), so `classify` stays as it is. Its `permission_denials` count as a soft deny.
  - **doctor:**
    - For each agent: the binary, `--version`, and the auth mode. `--live` prompts each agent once through its adapter.
    - `_tdd_skill` stays untouched (PR #6).
  - **Guard:**
    - It reads `chargehand.toml` from `CLAUDE_PROJECT_DIR`, or the hook's `cwd`, walking upwards.
    - It blocks each agent's `binary` words at the start of a simple command, matching the first word by basename, and blocks `agy` always.
    - Without tomllib, it falls back to a regex.
  - **Fakes:** `tests/fake_agent.py <kind>` covers each kind's output, quota and auth shapes. `tests/fake_agy.py` stays as its agy version. Scenario variables keep their `FAKE_AGY_*` names.
- **Deviations from the spec:** planned commit 1 is `docs: record the codex, claude and gemini CLIs from their docs`, since no spike could run. The other planned commits stand. Two are added:
  - `feat(runs): choose each run's agent and cap slots per agent`, after the adapter commit;
  - `docs: update CLAUDE.md for several agents`, at the end.
- **Open issues:**
  - **Gemini CLI:** its docs say it was replaced by Antigravity CLI for unpaid-tier and Google One users on 2026-06-18. Ask the human whether to keep the `gemini` kind. It costs little to keep, and Phase 7's Nano Banana image skill needs it, with an API key.
  - **Spikes and live runs** need the human to:
    - install codex, gemini and claude;
    - sign in to codex and gemini;
    - export an API key for claude, in the environment only.
  - **Budget:** the three docs reads cost about 20% of the 5-hour window. Read only what's needed next time.
- **Quota:**
  - agy prompts: 0.
  - Claude: the 5-hour window went from about 58% to about 90%. The session stopped at a green commit, per CLAUDE.md.
- **Exact next step:** resume on `phase-6-several-agents`. Write SPEC F10 from the decisions above and SPIKE's "Decisions for SPEC (Phase 6)". It covers:
  - §3.2: the F10 criteria, and the updated AC3.1, AC6.1, AC7.2, AC8.4 and AC9.1;
  - §4.1, §4.2, §4.3, §4.5 and §4.6;
  - §6.1's `Agent:` label;
  - §6.3, §6.4, §6.5, §6.8, §9.2 and §10.

  Commit it as `docs(spec): add agent tables and per-agent rules`. Then do planned commits 3 to 9 in order.

### 2026-12-15 — Phase 6: several worker agents — session 9 (stopped for the 5-hour limit)
- **Done:** on `phase-6-several-agents`, pushed:
  - `a023cea`: the comparison with Orkestra and Bernstein (RESEARCH). The human chose to keep Phase 6 and rethink Phases 7–8 (PLAN notes it).
  - Planned commits 2–9:
    - `e967566`: SPEC F10;
    - `1e696ec`: config;
    - `44fa6ce`: adapters, fakes and the supervisor;
    - `b442741`: the agent choice and slots in dispatch;
    - `18a500f`: cooldowns and usage per agent;
    - `a30b958`: doctor;
    - `ded5455`: the guard;
    - `a1688c1`: CLAUDE.md.
  - The Phase 6 PR, against `phase-5-multi-agent-plan`.
- **Verification:**
  - `make check`: 846 passed, 1 deselected (the live test), on uv's Python 3.14.
  - The bwrap tests ran, among them codex and gemini runs end to end with their fakes, and `doctor --live` for both in bwrap.
  - No real codex, claude or gemini call: none is installed, and no one could approve one tonight.
  - Not done yet: the reviewer pass, and CI's result.
- **Decisions and why:** as in session 8's entry. Also:
  - **`status` and `wait`:** the JSON keeps its shape. `slots_free` adds up each agent's free slots, capped by `[agents] max_parallel`. `cooldown_until` is the default agent's. The table gains an AGENT column.
  - **`usage`:** rows are per day and agent. `[pricing]` prices the agy agent's rows only.
  - **`cooldown.json`:** it keys a record by agent. The old one-record file is agy's.
  - **Ticket labels:** an `Agent:` line holds the label and one name, and nothing more, so prose such as "Agent: codex handles it" isn't read as a label.
  - **Command agents:** the result file is read without following links, and only as a regular file of at most 1 MiB. Its directory `<run>/out` is the one writable bind besides the clone and the state directories.
  - **doctor:** agy's checks keep their names (`agy`, `live`). The other agents' checks are named `<name>`, `<name> mode` and `live <name>`.
- **Deviations from the spec:**
  - The spike task stays open (session 8).
  - Tests changed to match the new behaviour, not weakened:
    - the slot refusal names its agent;
    - the status table has the AGENT column;
    - the usage table has its AGENT column;
    - the cooldown file is keyed by agent.
  - Extra commits: the research one, `feat(runs)`, and the CLAUDE.md docs.
- **Open issues:**
  - **Unverified against the real CLIs** (docs/SPIKE.md, "Spikes still to run"):
    - each adapter's flags and output shapes;
    - codex's strict-schema rule;
    - Gemini's stream-json fields;
    - claude's `--allowedTools` patterns in scoped mode.
  - **Gemini CLI** was replaced by Antigravity CLI for unpaid and Google One users. Ask the human whether to keep the kind.
  - **Phase 5's guard finding**, a `2>&1` next to `chargehand.toml` being blocked, is untouched here.
- **Quota:**
  - agy prompts: 0.
  - Claude: the 5-hour window reached 92%, and weekly usage went from 74% to 84%.
- **Exact next step:**
  1. Run the reviewer subagent on Phase 6 (`git diff debb265..HEAD`). Fix each finding in a `fix:` or `test:` commit, and repeat until it finds no correctness gaps.
  2. Read the PR's CI.
  3. Ask the human to install codex, gemini and claude, sign in to codex and gemini, and export a claude API key. Then run the spikes and one live run each, asking before every call, and record them in SPIKE and PROGRESS.

### 2026-12-15 — Phase 6: review fixes — session 10 (stopped for the weekly limit)
- **Done:** `88ca552` fix(adapter): a worker's deeply nested JSON no longer crashes the supervisor (review finding 1, with a test). The lead session forwarded eight findings from PR #8's review; this is the first.
- **Verification:** `make check`: 847 passed, 1 deselected in 188.64s (0:03:08)
- **Quota:** weekly usage was 99% at the start, so the session stopped at a green commit.
- **Exact next step:** on `phase-6-several-agents`, fix the other findings. Make one commit each, run `make check` before each, and never call a real agent CLI.
  1. **Other providers' credentials:**
     - In bwrap, put a `--tmpfs` over any other agent's state directory, and `[sandbox] agy_state_dir`, that lies inside this agent's binds. For example, agy's `~/.gemini/antigravity-cli` lies inside gemini's `~/.gemini`. Test it with real bwrap: a gemini worker can't see agy's directory, and an agy worker can.
     - Turn the Secret Service bus off by default for codex and gemini (`adapter.wants_bus`). Add an opt-in key for each agent, documented with its risk, and have doctor's live sign-in failure suggest it.
     - Update SPEC §4.2.1, §6.4.1 and §6.5.
  2. **One account per provider:**
     - Make it a config error when two agents of one kind (agy, codex, claude or gemini, with `[worker]` counting as agy) differ in `auth` or `api_key_env`.
     - Key cooldowns by account: the kind, or the agent's name for a `command` agent. Usage stays per agent.
     - Update AC6.1 and its tests.
  3. **The guard:**
     - After a wrapper, skip its options, its NAME=VALUE pairs and its fixed arguments: timeout's duration, flock's lock file, chrt's priority, taskset's mask. Then check only the word where its command starts. This allows `env NO_COLOR=1 chargehand dispatch …`, `timeout 60 chargehand …`, `nohup chargehand …`, `time grep -rn claude plugin/` and `env LC_ALL=C grep -c claude README.md`, and keeps `env FOO=1 codex …`, `timeout 5 claude …` and `nohup gemini …` blocked.
     - Match a binary by its leading words that aren't flags, so that `binary = "/opt/gemini/bin/gemini --sandbox=false"` blocks `gemini …`. `my-agent --slow` is then blocked too, so update that test.
     - Leave the `cat chargehand.toml 2>&1` bug for a later PR.
  4. **cooldown.py `_read`:** take the old one-record shape only when `data["until"]` is a string. Test it with an agent named `until`.
  5. **config:** `[agents.agy]` must have `kind = "agy"`. Add a test.
  6. **codex:**
     - Pass it a strict copy of the schema: every property required, the optional ones nullable, no `maxLength`, and `additionalProperties: false`.
     - Have the codex reader drop optional keys that are null.
     - Note in SPIKE that the live run must confirm it.
  7. **Tests:**
     - AC7.1: a real bwrap run of an agent other than agy, with its `state_dirs`;
     - AC10.7: a command agent in bwrap, where `brief.md` is read-only and `out/` writable;
     - a `test_ac10_6_*` for gemini's refusal outside bwrap.

  Then push, run the reviewer again, and update this entry.

### 2026-12-16 — Live 2.5D view (out of order, at the human's request) — session 11
- **Done:**
  - Design plan (docs/UI-PLAN.md) and ADR 0005, accepted: a read-only live view as a local web page, beside Phase 8's terminal view.
  - `chargehand ui`: serves the board on 127.0.0.1 with a token, Host and Origin checks, a strict CSP and a Server-Sent Events stream (`ui.py`).
  - `view.py`: one read-only snapshot of runs, gates, reviews, agents, cooldowns, usage, tickets and the integration branch, with a redactor for paths and secret shapes.
  - `lead.py`: `cli` logs each lead command to `lead.ndjson`, and the view derives what the lead is doing from it.
  - `ui_static/`: an isometric SVG board with no build step. It has the lead's desk with a speech bubble and a review beam, a bay per agent with a station per run, the backlog shelf and the integration tower. Stations show rings for elapsed and idle time, gate lights, a ticker and a verdict badge. Dispatch, review, merge, rejection, failure and cooldown each animate. There's also an event feed, tooltips, a side panel with the lead's next commands, a text view, `/text` with no JavaScript, pan, zoom, rotation, and reduced motion.
  - `scripts/ui_demo.py`: a simulated feature on four agents, for watching the board without spending quota.
- **Verification:** `ruff format --check`, `ruff check` and the whole pytest suite; `tests/test_ui.py` has 20 tests for AC13.1 to AC13.9. The demo was checked by hand in the browser pane at 1440×900: live updates, flights, the review beam, the tower, the panel, the text view and a reload through the cookie, with no console errors.
- **Decisions and why:** the open questions took UI-PLAN's recommended answers. The page went in now, ahead of Phase 8, because the human asked for it. It's stacked on Phase 6 so it can show every agent kind.
- **Deviations from the spec:** see UI-PLAN's status list.
- **Open issues:**
  - The lead's "planning" state is a guess between commands.
  - The JavaScript has no tests of its own. It was checked by hand only.
  - The page hasn't watched a real agy run yet.
- **Quota:** no agy prompts.
- **Exact next step:** the human merges PR #8 (Phase 6), then this branch's PR. Then run `chargehand ui` during the next real feature.

### 2026-12-17 — Lead waits in the background (token use)
- **Done:** the `/chargehand` skill now runs `chargehand wait --any --timeout 3h` as a background Bash task and ends the lead's turn, so Claude Code wakes the lead once per finished run.
- **Why:** the old loop woke the lead every 9 minutes per wait. Each wake re-reads the lead's whole context, and a gap over 5 minutes misses the prompt cache, so a 25-minute worker run cost about three full context reads for nothing. Waiting on a background task's completion notice costs nothing while idle.
- **Reviewer:** it now runs on Sonnet, writes its full report and the worker's feedback to `/tmp/chargehand-notes/`, and hands the lead only the verdict, the file paths and a one-line summary. The lead used to receive the whole report and then write it out again itself, paying for it twice.
- **Kept:** the 9-minute foreground wait, only where background commands aren't available (`claude -p`).
- **Exact next step:** measure lead tokens per ticket on the next real feature and compare with the vetkit trial.

### 2026-12-17 — Autopilot for the lead (`chargehand run`), ahead of Phase 8
- **Done:** `chargehand run --feature F` (SPEC F12, AC12.1–AC12.7, §4.6.1, §6.9), on top of PR #11's branch `lead-waits-in-background`.
  - It dispatches the ready tickets up to the free slots and waits. It dispatches again after `gate_failed`, `worker_error`, `setup_failed`, `stall`, `timeout` and `quota` while attempts remain, adding a "smaller steps" note after `stall` and `timeout`. It re-dispatches `conflict` and `changes_requested` tickets, waits out a cooldown up to `--max-cooldown` (30m), and puts `--notes-dir`'s `<feature>-<NN>.md` into each note.
  - It returns only at a decision point, with one line of JSON: runs in `review`, a newly `blocked` run with the worker's question, a new `auth` or `permission_denied`, a long cooldown, `done`, `stuck`, or `timeout` (exit 3, default 3h).
  - Held tickets (`blocked`, `auth`, `permission_denied`, `supervisor_lost`, `canceled`) are reported once (`autopilot-<feature>.json`), then wait for `--retry <ticket>`.
  - One `run` per feature (a flock, exit 4). SIGTERM, SIGHUP and SIGINT stop it between dispatches; its runs keep going.
  - The `/chargehand` skill now starts `run` as one background task and handles only what it returns. Reviews stay with the `chargehand-reviewer` subagent, then `review`, `accept` or `reject`.
  - `tests/fake_agy.py` takes `FAKE_AGY_SCRIPT`, a scenario per ticket attempt, so one test can mix outcomes.
- **Verification:** `make check`: 740 passed. `tests/test_autopilot.py` drives the toy feature to `done` with fakes, waking the "lead" only for reviews: calc/03's conflict went back out as `calc-03-a2` without it.
- **Lead wakes per ticket (estimate):**
  - **Before** (PR #11): one wake per finished run, so 1 + failed attempts per ticket. vetkit's `bundles/01` took 4 wakes (quota, scope gate, two reviews). Each wake also ran `frontier`, `dispatch` and sometimes `status`.
  - **After:** one wake per review, plus one per question or human stop. Gate, worker, setup, stall and timeout failures, conflicts' re-dispatch and short cooldowns wake nobody, and reviews that land together share a wake. `bundles/01` would take 3 (the long cooldown, two reviews). With about one failed run in three, that's roughly 1.5–2 wakes per ticket before and 1–1.3 after, each with 2–4 fewer tool calls.
- **Decisions and why:**
  - It numbers its ACs F12, the number PLAN gives Phase 8, so they don't clash with Phases 6 and 7.
  - It never reviews: running `claude` itself would use the user's subscription from a product (ADR 0004). An unattended mode could run the reviewer with an API key (`ANTHROPIC_API_KEY` passed only to a `claude -p` review child, like Phase 6's `claude` worker). I'd propose it for Phase 8's no-lead autopilot; it isn't built.
  - `--retry <ticket>` instead of a blanket retry, so answering one blocked ticket doesn't release another the user hasn't answered.
  - A blocked run makes `run` return after it fills the free slots, so workers stay busy while the lead decides.
- **Deviations:** Phase 8's other parts are untouched: the no-lead reviewer step, `--max-runs`, `--dry-run`, `status --watch`, and the lead procedure for other agents.
- **Open issues:** not yet run from a real Claude Code session; the background-task wake is the same mechanism as PR #11's.
- **Exact next step:** merge PR #11, then this PR, then measure lead tokens per ticket on the next real feature.

### 2026-12-17 — MCP server for any lead (`chargehand mcp`), ahead of Phase 8
- **Done:** `chargehand mcp [--repo P]`, a stdio MCP server, so Codex, Gemini CLI, Cursor and Claude Desktop can lead as well as Claude Code (SPEC F14, AC14.1–AC14.6, §4.9; ADR 0006). It's stacked on PR #12, the autopilot.
  - **Protocol:** JSON-RPC 2.0, one message per line, standard library only.
    - Earlier clients get `initialize`, `notifications/initialized` and `ping` (2025-11-25, 2025-06-18, 2025-03-26).
    - 2026-07-28 clients get `server/discover` and the version in each request's `_meta`. A wrong version gets -32022.
    - stdout carries protocol messages only: `cli` points `sys.stdout` at stderr before serving.
  - **Tools:** `tickets`, `frontier`, `status`, `show`, `dispatch`, `wait`, `run`, `review`, `accept`, `reject`, `cancel`, `doctor` and `usage`.
    - Each runs `python -m chargehand --repo R --json <command>` as a child through `proc.run_streaming`, with its own process group, a time limit and kill-on-end.
    - Results are compact JSON with the CLI's exit codes, given as `isError` with `exit_code` and `meaning`.
    - There's no `init`, `clean`, `mark-done` or `doctor --live`, nothing that pushes, and nothing that runs a named command or agent.
  - **CLI change:** `dispatch`, `review`, `accept` (including its conflict paths), `reject` and `cancel` print JSON with `--json`.
  - **Waiting:**
    - `wait` and `run` block on their own threads, defaulting to 9m and 30m, capped at 1h. Meanwhile the server answers `ping` and other calls.
    - `notifications/cancelled`, end of stdin, SIGTERM, SIGHUP or SIGINT stop a call's group: SIGTERM, then SIGKILL after 5s.
    - A canceled `dispatch`, `review`, `reject` or `cancel` finishes, and its response is dropped.
  - **Docs:** the README shows how to add the server to Claude Code, Codex and Gemini CLI, including their tool timeouts. ADR 0004's "no MCP server" now points to ADR 0006.
- **Verification:** `make check` exited 0 (750 passed). `tests/test_mcp.py` (10 tests) drives the server as a subprocess through a fake client over pipes, with `tests/fake_agy.py` as the worker: both protocol eras, errors, the toy feature through `run`, then reject, run, review and accept, wait timeouts, cancellation, EOF and SIGTERM.
- **Decisions and why:**
  - **A child per call, not in-process calls:**
    - `run`, `accept` and `doctor` stop safely on signals, which Python allows only in the main thread.
    - Killing a child's group is a clean cancel.
    - The CLI stays the one source of logic and exit codes.
  - **ADR number:** 0006, because `ui-live-view` (PR #9) holds a proposed 0005.
  - **Both protocol eras:** the current spec is 2026-07-28 (stateless, no `initialize` or `ping`), but today's clients still open with `initialize`.
  - **The stdin reader uses `os.read` on the descriptor:** a daemon thread blocked in a buffered read made Python abort at exit after SIGTERM.
- **Deviations:** `models` and `pick` aren't on this base (they're in PR #9), so there are no tools for them.
- **Open issues:**
  - Not yet tried from a real Codex, Gemini CLI or Claude Code session.
  - The Gemini CLI `timeout` key (milliseconds) is from its docs and wasn't checked against an installed CLI.
- **Quota:** no agy prompts.
- **Exact next step:** merge PR #11, then #12, then this PR. Then add the server to Codex with the README's snippet, and lead the toy feature from there.

### 2026-12-21 — MCP server: merged with main after PRs #6–#12 and #14
- **Done:** merged `origin/main` into `claude/mcp-server-7460d6`.
  - The live view took F13 and its ACs, so the server's spec is now **F14** (AC14.1–AC14.6), and its tests are `test_ac14_*`. ADR 0006 was still free.
  - The tools follow the new CLI:
    - `dispatch` takes `agent`;
    - `usage` is per agent;
    - `run`'s per-agent `cooldowns` pass through untouched.
  - New tools: `models` (never `--refresh`, which runs the agent's CLI) and `pick` (writes only the state root, and isn't interrupted by a cancel).
- **Verification:** `make check` exited 0 (1077 passed). `tests/test_mcp.py` has 11 tests.
- **Exact next step:** have the human review and merge PR #13, then lead a real feature from Codex through the server.

### 2026-12-22 — Phase 6 follow-up: the third review's open findings
- **Done:** on `fix-phase-6-minor-findings`, cut from `origin/main` at cb06667:
  - 9da9a8d: gemini workers get `GEMINI_CLI_TRUST_WORKSPACE=true`. Otherwise, with folder trust on, headless gemini exits in every run clone.
  - 82b4861: a supervisor that's stopped, by a signal or an error, checks what its worker left before giving up. Config the worker left fails the run with `worker_error`.
  - 8ddb5ac: the supervisor records its guard in `guard.json`. For a lost supervisor, `reap_lost` and `cancel` run the check late, once no other run's worker can write there. A late check moves files aside and warns, and never changes the run's state or reason.
  - e369fa5: `doctor --live` takes a run's locks and checks after its prompt. While a run holds the locks, it warns instead of sending the prompt.
  - 19b12cb and b45559d: gemini also guards `AGENTS.md` and `CONTEXT.md`. A new agent key, `config_files`, names other files, by file name only.
  - 8a9c5b1 and bcba5f5:
    - agy's `--settings`, `--mode` and `--add-dir`, and codex's `--trust`, are refused in `binary` and `extra_args`.
    - bcba5f5 fixes a test that used `--add-dir` as a sample.
  - 8e4f810 and 7a6abc2, SPEC:
    - codex's result line;
    - a §6.5 note that a file the human makes at a guarded path during a run is moved aside too;
    - agy's state directory, per ADR 0003;
    - §4.2's stale `--settings` note.
- **Verification:**
  - `make check` exited 0 at the tip.
  - Each new test failed on the code before its fix.
  - 8a9c5b1 and 8e4f810 each fail `test_argv_with_model_effort_and_extra_args`, which bcba5f5 fixes. Folding that fix in needed a history rewrite, which auto mode blocked.
- **Decisions and why:**
  - **A late check leaves the run's state alone:** it can't tell the worker's files from any made since.
  - **`config_files` takes file names only:** the worker can make a subdirectory a symlink, which would send the check outside the sandbox.
  - **`--settings` is refused:** it was the untested way to give agy an API key, so the human sets `modelProvider` in agy's own settings.
  - **`--add-dir` is refused for agy too,** as it already was for claude.
- **Deviations from the spec:** none.
- **Open issues:**
  - **agy's state directory has no guarded list.** ADR 0003's follow-up needs a live agy run.
  - **A gap in the late check,** closed on 2026-12-24 by 8bfe179 (next entry). A run waiting for a lost run's locks took them before any `reap_lost`, so its worker saw what the lost worker left as existing config.
  - **gemini's docs disagree** on whether folder trust is on by default. The variable covers both.
- **Quota:** no agy prompts. No real agent CLI ran.
- **Exact next step:** have the human review and merge this PR.

### 2026-12-24 — Phase 6 follow-up: CI's flake and the late-check gap
- **Done:** on `fix-phase-6-minor-findings`:
  - 601ab37: cherry-picked Phase 7's d9b1705. CI failed on e1207b1 in `test_ac12_1_drives_the_toy_feature_waking_only_for_reviews`, which assumed calc/02 reaches review before calc/03.
  - 8bfe179: a supervisor whose locks include all of a lost run's, exclusive ones as exclusive, runs that run's config check before it works out its own guard. What the check found replaces the lost run's `guard.json`, and `reap_lost` reports it with that run.
- **Verification:**
  - `make check` exited 0 before each commit, and at the tip (1107 passed).
  - The new regression test failed on the code before 8bfe179: the waiting run's worker saw the `AGENTS.md` and `config.toml` that the lost worker planted.
- **Decisions and why:** a run checks a lost run's paths only when its locks own that run's guard (`sandbox.owns`). Holding them shared can't show that no other worker writes there.
- **Deviations from the spec:** none.
- **Open issues:**
  - `doctor --live` doesn't run a lost run's check before its prompt.
  - A run whose locks don't own a lost run's guard leaves that check to `reap_lost`, as before.
- **Quota:** no agy prompts. No real agent CLI ran.
- **Exact next step:** have the human review and merge PR #15.

### 2026-12-24/26 — Phase 7: skills, routing and delegation — session 12
- **Done:**
  - Routing by agent, skill and capacity; `chargehand ask` and `answer`; advisory cross-review; best of two (`dispatch --agents a,b`); MCP tools for them; `docs/AGENTS.md`.
  - `fix(delegate): close the gaps phase 7's review found`: six findings.
  - Merged main. Its late config checks for lost supervisors (PR #15) and this phase's shared worker path changed the same code, so the checks moved to `delegate.py`, where asks and cross-reviews get them too.
- **Verification:** `make check` passes on the merge. New test: `test_ac11_5_a_lost_asks_config_check_runs_late`.
- **Decisions and why:** a running ask takes its agent's slot, since it spends the same quota and the same state directory as a run.
- **Deviations from the spec:** none.
- **Open issues:**
  - The live checks are owed: `ask image` returning a file, one ticket routed by skill, and one cross-review. They spend quota, so they wait for the human.
  - Phase 6's spike on the real codex, claude and gemini CLIs is owed too: none is installed here.
- **Quota:** no agent prompts.
- **Exact next step:** the rest of Phase 8: `run --max-runs` and `--dry-run`, review without a lead, a lead procedure for other CLIs, and `status --watch`.

### 2026-12-26 — Phase 8: autopilot without a lead, and live status
- **Done:** on `phase-8-autopilot-status`, stacked on Phase 7 (PR #16), whose cross-review it uses:
  - `[review] decides`: `run` accepts and rejects by the review agent's verdict, so a feature can reach its integration branch with no lead (AC12.8);
  - `run --max-runs N` and `run --dry-run` (AC12.9, AC12.10), also in the MCP `run` tool;
  - `status --watch`, in the new `watch.py` (AC12.11);
  - `docs/LEADS.md`: leading from Codex, Gemini CLI, `agy` or a script.
- **Verification:** `make check` exited 0. The toy feature goes from tickets to three merges with fakes and no lead. `status --watch` was also tried on a pseudo-terminal.
- **Decisions and why:**
  - **A config key, not a flag, lets the review agent decide.** Only the human edits `chargehand.toml`, so a lead can't hand off its own reviews.
  - **A conflict sends the ticket back** instead of stopping `run`, as the plan first said: AC12.1 already does that, and `max_attempts` bounds it.
  - **Ctrl-C leaves the runs going** (AC12.6), also unlike the first plan.
- **Deviations from the spec:** none.
- **Open issues:** owed, since they spend quota: one live autopilot run with two agents, and a real Codex, Gemini CLI or `agy` session as lead.
- **Quota:** no agent prompts.
- **Exact next step:** the human merges PR #16, then this one. Then Phase 9.
