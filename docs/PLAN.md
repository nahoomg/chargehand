# Chargehand: phase plan

Each phase fits in one fresh Claude Code session. Run `/ship-phase <N>`.

**Order:** 0 → 1 → 2 → 3 → 4, then 5 after a week of real use. Each phase builds on the one before, so none run in parallel.

**Every phase ends the same way:**
1. `make check` passes.
2. The phase's verification commands have run, and their output is in the PR.
3. The reviewer subagent finds no correctness gaps.
4. A PR is open.
5. PLAN and PROGRESS are updated.

Each `feat` commit includes the tests for what it adds.

---

## Phase 0: repo, scaffold, CI, and the `agy` spike
**Goal:** a public repo that lints and tests green in CI, plus evidence that `agy` can run as a headless worker on this machine, and a recorded go or no-go.

**Tasks**
- [x] Record the SPEC §11 decisions on main as `docs: resolve open decisions` (first-session prompt), before creating the repo. Replace `<owner-name>` in `plugin/.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json` with the name from `gh api user --jq '.name // .login'`.
- [x] Check prerequisites and record the versions in PROGRESS:
  - `git --version` (2.38 or later), `python3 --version` (3.12 or later), `uv --version`
  - `agy --version`, `bwrap --version`, `gitleaks version`
  - `gh auth status`
- [x] Create the repo: `gh repo create chargehand --public --source . --remote origin --push` (or the name and visibility confirmed in the first session).
- [x] Allow merge commits only: `gh repo edit --enable-merge-commit --enable-squash-merge=false --enable-rebase-merge=false --delete-branch-on-merge`.
- [x] `git switch -c phase-0-scaffold`
- [x] `pyproject.toml` exactly as SPEC §8.3, `Makefile` as §8.4, `.github/workflows/ci.yml` as §8.5. Run `uv lock` and commit `uv.lock`. So that every commit passes `make check`:
  - the docs commit comes first, because hatchling won't build without README.md;
  - the build commit also adds `src/chargehand/__init__.py` and `tests/test_package.py`, because pytest exits 5 when it collects no tests;
  - the build commit makes `plugin/hooks/guard.py` pass ruff without changing what it blocks: wrap the long `WRITES` line and use `Path(path).name`.
- [x] `src/chargehand/__init__.py` (`__version__ = "0.1.0"`), `__main__.py`, and `cli.py`:
  - argparse with a `--version` flag that prints `chargehand 0.1.0`;
  - subcommands are registered as later phases add them;
  - an unknown subcommand exits 2 with argparse's usage error;
  - with no subcommand, it prints usage to stderr and exits 2.
- [x] Docs and repo files:
  - LICENSE: MIT, 2026, with the name from `gh api user`
  - README stub: a one-sentence pitch and status "in development"
  - CONTRIBUTING.md
  - CHANGELOG.md: Keep a Changelog, with an `Unreleased` section
  - `.editorconfig`
- [x] **Spike.** Write `spike/run.py`, a small harness that:
  - runs a command with a watchdog;
  - sets stdin to `/dev/null` or to a pty;
  - optionally wraps the command in the SPEC §6.5 bwrap prefix;
  - records the exit code, duration, stdout and stderr into `spike/out/<probe>/`.
  Every probe runs in a throwaway git repo under `/tmp`, never in this repo. Ask the human before each probe that calls `agy`; together they use about ten tiny prompts. P2–P7 run in the worker environment of SPEC §6.4 (built from scratch, with the default `env_allow`). If P2 fails on sign-in, rerun it once in the full environment to find the cause. Record answers, with evidence (exact commands, output excerpts and versions), in `docs/SPIKE.md`:
  - P1: `agy --version`, `agy --help`, `agy models`, and `readlink -f "$(command -v agy)"`. Which install directories must the sandbox ro-bind?
  - P2: `agy -p "Reply with the single word ok" --output-format json --print-timeout 2m`, run through the harness with stdin `/dev/null` and a 180 s watchdog. Does it finish? What are the envelope keys?
  - P3: P2 with stdin on a pty.
  - P4: In a temp repo, without `--dangerously-skip-permissions`, use `--output-format stream-json` and the task "Create hello.txt containing hi, then git add it and commit with message 'test: hello'". Was it committed? What is the exact stderr text of any soft-deny, and which event types appeared?
  - P5: P4 with `--dangerously-skip-permissions`, inside the SPEC §6.5 bwrap prefix with the agy state dir bound. Does sign-in work in the sandbox? Does it reach the network? Was it committed?
  - P6: P4 or P5 with `--json-schema` pointing at SPEC §4.7's schema, kept at `<run>/schema.json` outside the repo as Chargehand will keep it (in bwrap, ro-bound as in SPEC §6.5). Is `structured_output` present and valid?
  - P7: A temp repo with `.agents/skills/secret-word/SKILL.md` (description: "Use when asked for the secret word. The secret word is kumquat."). Prompt: "What is the secret word? Check your skills." Was the skill found in headless mode?
  - P8: From `agy --help` and the headless docs, what is the exact stdin event shape for `--input-format stream-json`? Try it once only if P2 and P3 both hang.
  - P9 (skipped by decision on 2026-12-02: the spike uses no API key; record what `agy --help` and the docs say about key mode): how does `agy` select API-key mode, and which variable does it read?
- [x] Update SPEC from the spike:
  - §4.2 defaults: `stdin_mode`, `prompt_via`, `soft_deny_patterns`, the `api_key_env` note, and `ro_paths` for agy's install directories;
  - §4.1 `doctor`: the minimum agy version;
  - §9.2: the `softdeny` text;
  - any other name or shape the spike contradicts: result and event types and status values (§6.3, §9.2), envelope and usage keys (§4.5, §6.3), and flags (§6.4).
  Record each change in PROGRESS.
- [x] **Go or no-go** on the first line of `docs/SPIKE.md`. GO needs both:
  - P2 or P3 finishes inside the watchdog;
  - P4 or P5 produces a commit.
  On NO-GO: finish the PR, then tell the human, recommend a manual workflow with an existing plugin (`docs/RESEARCH.md`), and stop.
- [x] Push, open the PR, and wait for CI to pass.
- [x] Protect main once CI has passed once:
  ```bash
  gh api -X PUT "repos/{owner}/{repo}/branches/main/protection" --input - <<'EOF'
  {"required_status_checks":{"strict":true,"contexts":["ci"]},"enforce_admins":true,"required_pull_request_reviews":null,"restrictions":null,"allow_force_pushes":false,"allow_deletions":false}
  EOF
  ```

**Acceptance criteria**
- `make check` exits 0 locally, and CI is green on the PR.
- `uv run chargehand --version` prints `chargehand 0.1.0`.
- An unknown subcommand prints usage to stderr and exits 2.
- Bare `chargehand` prints usage to stderr and exits 2.
- `docs/SPIKE.md` answers P1–P8 with evidence and starts with `GO` or `NO-GO`.
- main requires the `ci` check, and the repo allows merge commits only.

**Tests to add:** `test_cli_version`, `test_cli_unknown_command_exits_2` and `test_cli_no_command_exits_2` in `tests/test_cli.py`; `test_version_matches_pyproject` in `tests/test_package.py`.

**Verification (expected output)**
- `make check`: exits 0.
- `uv run chargehand --version`: `chargehand 0.1.0`.
- `uv run chargehand nosuch` and `uv run chargehand`: usage on stderr, exit 2.
- `head -3 docs/SPIKE.md`: the GO or NO-GO line and the agy version.

**Planned commits**
1. `docs: add license, readme stub and contributing guide` (first, because hatchling needs README.md)
2. `build: add pyproject, lockfile, ruff and Makefile`
3. `ci: add lint and test workflow`
4. `feat(cli): add version flag and usage errors`
5. `docs: add agy spike harness and findings`
6. `docs: align spec defaults with spike findings`

---

## Phase 1: tickets, run state and run clones
**Goal:** `chargehand` reads tickets, computes the frontier, and prepares a run (clone, branch, brief, state) without touching the user's checkout. The worker doesn't start yet.

**Tasks**
- [ ] Ask the human for a real `/to-tickets` sample, made in any scratch repo:
  1. install the skills with `npx skills@latest add mattpocock/skills -a claude-code`;
  2. run `/setup-matt-pocock-skills` and pick the local markdown tracker;
  3. give `/to-spec`, then `/to-tickets`, a toy idea small enough for 3–4 tickets, where at least one ticket depends on another;
  4. keep the generated `.scratch/<feature>/issues/` folder.

  Copy it into `tests/fixtures/tickets/real/`. If it differs from SPEC §6.1, update the SPEC first and note it in PROGRESS.

  Still open: asked on 2026-12-05, and the human doesn't have it yet (see PROGRESS). The published template's forms are already in SPEC §6.1.
- [x] `errors.py`, `paths.py`, `config.py` (SPEC §4.2: strict keys, durations, `~` expansion).
- [x] `gitx.py`: the safe environment of SPEC §6.2, and helpers for rev-parse, update-ref (with old value), clone, fetch, worktree list, diff numstat and name-status, and merge-tree.
- [x] `tickets.py`: SPEC §6.1 and the derived states of §4.4. Fixtures: `tests/fixtures/tickets/{basic,cycle,real}/` (`real/` comes with the sample).
- [x] `state.py`: the `run.json` model, atomic writes, the transition table (SPEC §4.4), and `flock` on `<state root>/lock`.
- [x] `workspace.py`: create, fetch back and remove (SPEC §6.2), with the marker check.
- [x] `brief.py`: render `brief.md` from SPEC §4.7 and write `schema.json`.
- [x] CLI: `init`, `tickets`, `frontier`, `mark-done`, `dispatch` (stops after step 5, leaving the run `preparing` until Phase 2 starts the supervisor), `status`, and `clean`.
- [x] `tests/support.py` (temporary repos, the toy repo copy) and the `checkout_snapshot` fixture.

**Acceptance criteria:** AC1.1–AC1.5, AC2.1, AC2.2 (all refusals except cooldown, which comes in Phase 2), AC2.3, AC8.3.

**Tests to add**
- `tests/test_tickets.py`: `test_ac1_1_parses_ticket_files`, `test_ac1_2_blocked_by_edges`, `test_ac1_3_ready_rules`, `test_ac1_4_cycles_never_ready`, `test_ac1_5_mark_done`, plus `test_real_sample_parses` on the real fixture
- `tests/test_dispatch.py`: `test_ac2_1_dispatch_creates_run`, `test_ac2_2_dispatch_refusals`, `test_ac2_3_user_checkout_untouched`
- `tests/test_clean.py`: `test_ac8_3_clean_only_marked`
- `tests/test_config.py`: unknown keys rejected, durations parsed, defaults applied

**Verification (expected output)**
- `make check`: exits 0.
- In a copy of the toy repo:
  - `uv run chargehand frontier`: `calc/01`;
  - `uv run chargehand dispatch calc/01`: `calc-01-a1`;
  - `uv run chargehand status`: one run, `preparing`;
  - `git status --porcelain=v2` in the copy: unchanged.

**Planned commits**
1. `feat: add errors, paths and config loading`
2. `feat(gitx): add safe git runner and plumbing helpers`
3. `feat(tickets): parse tickets, edges, cycles and frontier`
4. `feat(state): add run records, transitions and locking`
5. `feat(workspace): create run clones, brief and schema`
6. `feat(cli): add init, tickets, frontier, mark-done, dispatch, status and clean`

---

## Phase 2: supervisor, watchdog and classification
**Goal:** a dispatched run starts a detached supervisor that runs the worker (the fake worker in tests), kills it cleanly on stall or timeout, classifies the outcome, fetches the branch back and records usage. The lead can `wait`, `show` and `cancel`.

**Tasks**
- [x] `proc.py`: process groups (`start_new_session=True`), streaming with `selectors`, stall and hard timeouts, TERM then KILL on the group, cancel requests.
- [x] `adapter.py`: argv, stdin mode and scrubbed environment (SPEC §6.4). `binary` is split with `shlex`. The sandbox prefix is a no-op until Phase 4. Until then `auto` runs as `scoped`, and `bwrap` makes `dispatch` refuse rather than run the worker without a sandbox.
- [x] `classify.py`: SPEC §6.3's order, the minimal schema validator, generated `feedback.md`.
- [x] `supervise.py`: the `_supervise` entry point. In this phase, gates other than `commits` record `skip` with detail `added in Phase 3`.
- [x] `dispatch` starts the supervisor (AC2.4). `status`, `wait` and `dispatch` detect a lost supervisor (AC3.7).
- [x] CLI: `wait`, `show`, `cancel`, `usage`.
- [x] `cooldown.py` and the cooldown refusal in `dispatch`. `usage.py`.
- [x] `tests/fake_agy.py` with every SPEC §9.2 scenario, and the `no_orphans` fixture.
- [x] Prove the gotcha. From this Claude Code session:
  1. In a toy copy whose `chargehand.toml` points `binary` at the fake and lists the `FAKE_AGY_*` names in `env_allow`, run `FAKE_AGY_SCENARIO=slow FAKE_AGY_SECONDS=20 uv run chargehand dispatch calc/01`.
  2. Let the Bash call end.
  3. Run `chargehand status` 10 seconds and 30 seconds later.
  Record the output in PROGRESS.

**Acceptance criteria:** AC2.2 (cooldown), AC2.4, AC3.1–AC3.7, AC6.1, AC6.2, AC8.1, AC8.2.

**Tests to add**
- `tests/test_supervise.py`:
  - `test_ac2_4_supervisor_detaches`
  - `test_ac3_1_worker_env_and_cwd`
  - `test_ac3_2_events_and_result_captured`
  - `test_ac3_3_stall_kills_whole_group`
  - `test_ac3_3_hard_timeout`
  - `test_ac3_5_branch_fetched_back`
  - `test_ac3_6_cancel`
  - `test_ac3_7_supervisor_lost`
- `tests/test_classify.py`: `test_ac3_4_classification`, parametrized over every scenario and its expected reason, and `test_generated_feedback`
- `tests/test_cooldown.py`: `test_ac6_1_quota_cooldown` and `test_ac2_2_refuses_during_cooldown`
- `tests/test_usage.py`: `test_ac6_2_usage_totals`
- `tests/test_views.py`: `test_ac8_1_wait`, `test_ac8_2_show_truncates`

**Verification (expected output)**
- `make check`: exits 0.
- The Claude Code detach check above shows the run moving from `running` to `review`. `ps -eo pid,sess,args | grep fake_agy` shows nothing left afterwards.
- `uv run pytest -q tests/test_supervise.py -k ac3_3`: the stall test passes in under 15 seconds.

**Planned commits**
1. `feat(proc): add process groups, streaming and timeouts`
2. `feat(adapter): build agy argv, stdin and scrubbed env`
3. `feat(classify): classify outcomes and validate results`
4. `feat(supervise): run workers detached and fetch back`
5. `feat(cli): add wait, show, cancel and usage`
6. `feat(cooldown): back off after quota outcomes`

---

## Phase 3: gates, review and integration
**Goal:** finished runs pass through the six gates, the lead's verdict is recorded, and approved runs merge into the integration branch with plumbing only. The end-to-end flow of SPEC §12.1 passes in CI.

**Tasks**
- [x] `gates.py`: the six gates of SPEC §6.6, including the `**` glob translator and gitleaks exit-code handling.
- [x] `review.py`: `review` (AC5.1).
- [x] `integrate.py`: `accept`, covering preconditions, merge-tree, `verify_merged`, compare-and-swap and the checked-out guard (SPEC §6.7). Also `reject` and attempt counting (AC5.6, AC5.7).
- [x] `tests/fixtures/toyrepo/` and its fake plan, then `tests/test_e2e.py`.
- [x] `scripts/demo.sh`: runs the §12.1 flow on a temp copy with the fake worker and prints `git log --oneline --graph` of the integration branch. The README will use it.

**Acceptance criteria:** AC4.1–AC4.6, AC5.1–AC5.7, and SPEC §12.1.

**Tests to add**
- `tests/test_gates.py`:
  - `test_ac4_1_gate_order_and_report`
  - `test_ac4_2_scope_gate`
  - `test_ac4_3_tests_not_weakened`
  - `test_ac4_4_secrets_gate` (marker `gitleaks`)
  - `test_ac4_5_verify_runs_itself`
  - `test_ac4_6_overall_result`
- `tests/test_integrate.py`:
  - `test_ac5_1_review_record`
  - `test_ac5_2_accept_preconditions`
  - `test_ac5_3_accept_merges_without_checkout`
  - `test_ac5_4_conflict`
  - `test_ac5_5_verify_merged`
  - `test_ac5_6_reject_feedback_in_next_brief`
  - `test_ac5_7_attempt_limits`
- `tests/test_e2e.py`: `test_e2e_feature_flow`

**Verification (expected output)**
- `make check`: exits 0. Run `uv run pytest -q -rs` and list which `gitleaks` and `bwrap` tests ran or were skipped.
- `bash scripts/demo.sh`: a graph with three merge commits on `crew/integration/calc`, and `pytest` passing on its head.

**Planned commits**
1. `feat(gates): add commits, scope and test-weakening gates`
2. `feat(gates): add secrets, verify and extra gates`
3. `feat(review): record lead verdicts`
4. `feat(integrate): merge accepted runs with merge-tree and CAS`
5. `feat: send runs back with feedback and cap attempts`
6. `test: add end-to-end feature flow with the fake worker`

---

## Phase 4: sandbox, real worker, doctor and plugin
**Goal:** workers and repository code run in the sandbox, the adapter matches the real `agy` (from SPIKE), `doctor` checks the setup, the Claude Code plugin is valid and installed, and one live run passes.

**Tasks**
- [x] `sandbox.py`: `scoped`, `bwrap` and `auto` with the probe (SPEC §6.5). Apply it to the worker, setup, verify, extra and `verify_merged`. Remove Phase 2's `bwrap` refusal in `dispatch`, and Phase 3's in `accept` (`test_ac5_5_merged_verify_refuses_bwrap_until_phase_4`).
- [x] Close the session-bus gap in SPEC §6.5 (docs/SPIKE.md P5b). Either expose only what agy's sign-in needs, for example the bus socket alone or a D-Bus proxy limited to the Secret Service, and test that `systemd --user` and the SSH and gpg agent sockets are unreachable from the sandbox; or record the accepted risk in an ADR.
- [x] Rerun SPIKE P6 (`structured_output`) and P7 (workspace skills) once the agy quota allows. Confirm that `AGY_CLI_DISABLE_AUTO_UPDATE=true` works: at least 15 minutes after the last agy run (agy's update debounce), run `agy models` with it set and check that no `agy --bg-updater` starts. Update SPEC where the results disagree with agy's docs.
- [x] `adapter.py`: apply the SPIKE findings (pty stdin and stream input if needed, agy install paths).

  Phase 2's adapter already had pty stdin and stream input, and the sandbox binds agy's directories. The one finding that needed code, SPIKE P6b (the model never sees `--json-schema`'s schema), changed the brief instead (SPEC §4.7).
- [x] `doctor.py` and `chargehand doctor [--live]` (AC8.4).
- [x] Plugin:
  - check `plugin/.claude-plugin/plugin.json`, `plugin/hooks/hooks.json` and `.claude-plugin/marketplace.json` against the current Claude Code docs (plugins reference and marketplace reference), and fix any drift;
  - run `claude plugin validate ./plugin` and `claude plugin validate .`;
  - make the guard fail closed on any input that isn't a JSON object with the expected fields (exit 2; a crash exits 1, which Claude Code treats as allow), and block `agy` started through `env`, `nohup`, `command` or `exec`. AC9.1's test covers each case.
- [x] Tests for the guard and the manifest. The live smoke test in `tests/live/`.
- [x] Ask the human to:
  - install the plugin in a scratch repo with `/plugin marketplace add <abs path>` and `/plugin install chargehand@chargehand`;
  - confirm `/chargehand` and the `chargehand-reviewer` agent appear.
  Record the result in PROGRESS.
- [x] README: what it is, install, a quick start with `scripts/demo.sh`, configuration, the safety model (sandbox, gates, review, no push), compliance (one account, official binary, link to `docs/RESEARCH.md`), limitations, and credits (Matt Pocock's skills, gitleaks, bubblewrap).

**Acceptance criteria:** AC7.1–AC7.3, AC8.4, AC9.1, AC9.2, and SPEC §12.2.

**Tests to add**
- `tests/test_sandbox.py`: `test_ac7_1_bwrap_profile` (marker `bwrap`), `test_ac7_2_skip_permissions_only_in_bwrap`, `test_ac7_3_auto_mode_selection`
- `tests/test_doctor.py`: `test_ac8_4_doctor`
- `tests/test_plugin.py`: `test_ac9_1_guard_hook` (parametrized over allowed and blocked inputs) and `test_ac9_2_plugin_manifest_valid`
- `tests/live/test_live_smoke.py`: `test_live_smoke_one_ticket` (marker `live`)

**Verification (expected output)**
- `make check`: exits 0.
- `uv run chargehand doctor`: no errors, and the sandbox mode it chose.
- `claude plugin validate ./plugin` and `claude plugin validate .`: `Validation passed`, with any warnings explained.
- `CHARGEHAND_LIVE=1 uv run pytest -q -m live -rs`: pass, with duration, tokens and outcome in PROGRESS.
- In bwrap mode, the `escape` scenario's canary file does not exist after the run.

**Planned commits**
1. `feat(sandbox): add scoped and bwrap modes with probe`
2. `feat(adapter): apply spike findings for stdin and prompt modes`
3. `feat(doctor): check tools, config, sandbox and agy`
4. `feat(plugin): validate manifests and test the guard hook`
5. `test: add live smoke test against the real agy`
6. `docs: write README usage, safety model and credits`

---

## Phase 5 (after a week of real use): dogfood and decide
**Goal:** evidence on whether Chargehand saves Claude usage on real work, and a keep, change or publish decision.

**Tasks**
- [ ] Run one real feature in another repo (3–8 tickets) with `/chargehand`.
- [ ] Record in PROGRESS:
  - tickets, runs, attempts per ticket, conflicts, gate failures by gate, and reasons for failed runs;
  - wall-clock time;
  - `chargehand usage`;
  - Claude usage from `/usage` before and after;
  - how many reviewer verdicts you overruled, and why.
- [ ] Decide: keep private, publish v0.1.0, or stop. If you publish:
  - update CHANGELOG;
  - `git tag v0.1.0 && git push origin v0.1.0`;
  - `gh release create v0.1.0 --notes-file <notes>`;
  - publish to PyPI only after checking the name is still free.

**Acceptance criteria:** a PROGRESS entry with the numbers above and a decision with its reason.
