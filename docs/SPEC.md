# Chargehand: specification (v0.1.0)

## 1. Summary

Chargehand is a local tool for one developer. Claude Code acts as the **lead**: it plans, reviews and decides. The Antigravity CLI (`agy`) acts as the **worker** and writes the code. Chargehand sits between them. It reads tickets written by Matt Pocock's `/to-tickets` skill, works out which tickets are ready, and starts one `agy` worker per ticket in a throwaway local clone, with a sandbox and a watchdog. It classifies how each run ended, runs deterministic gates (scope, tests, secrets, the project's own verify commands), records Claude's review, and merges approved runs into an integration branch. The merge uses git plumbing, so no checkout is touched. The human pushes and opens the PR.

Since Phase 6, a worker can also be Codex, Claude Code (with an API key only), Gemini CLI or any CLI that takes a prompt, each run the same way (F10, ADR 0004).

The CLI is Python, standard library only at runtime. A Claude Code plugin in the same repository ships the lead's orchestration skill, a fresh-context reviewer subagent and a guard hook.

## 2. Problem and user

The user is a solo developer on the Claude Pro plan. Claude Code's usage limits, not ideas, cap how much he ships. He also has an Antigravity login with its own quota. Implementation is the token-heavy part of each phase. Moving it to `agy` workers lets Claude's budget go to planning and review, the parts that most need judgement. Parallel workers help only up to the point where review and merge conflicts become the bottleneck, so the default is two.

Expected gain, to be measured in Phase 5 rather than assumed: a modest cut in Claude usage on implementation-heavy work. One public plugin with this split reported about 27% lower cost on a single large task (docs/RESEARCH.md).

## 3. Scope

### 3.1 Terms
- **Lead:** the Claude Code session running the `chargehand` skill.
- **Worker:** one headless agent process working on one ticket: `agy`, Codex, Claude Code, Gemini CLI or a configured command.
- **Agent:** a configured worker CLI, with a name, a kind, and its own slots, cooldown, patterns and usage (§4.2.1). `[worker]` is the agent named `agy`.
- **Feature:** a directory `<tickets.root>/<feature>/issues/` of ticket files. The feature slug matches `[a-z0-9][a-z0-9-]*`.
- **Ticket:** one markdown file `<NN>-<slug>.md` in a feature's `issues/` directory. Its id is `<feature>/<NN>`, where `<NN>` is the file's leading digits as written (`01`, `12`, `003`).
- **Run:** one attempt at one ticket. Its id is `<feature>-<NN>-a<k>`, where `k` counts attempts from 1.
- **Run clone (ws):** a `git clone --local --no-hardlinks` of the main repo, made for one run under the run directory. Its object files are copies, so nothing that writes the clone can reach the main repo's (ADR 0003).
- **Integration branch:** `refs/heads/<branch_prefix>/integration/<feature>` in the main repo. It starts at `[integration] base`. Every new run starts from its current head.
- **Run ref:** `refs/chargehand/runs/<run-id>` in the main repo. It holds the worker's branch after the run.
- **State root:** `${XDG_STATE_HOME:-~/.local/state}/chargehand/<repo-key>/`. `<repo-key>` is the main repo directory's basename (lowercased, with every character outside `[a-z0-9._-]` replaced by `-`), a dash, and the first 10 hex characters of the sha256 of the absolute path of its git common directory.
- **Active run:** a run in state `preparing`, `running` or `gating`.

### 3.2 MVP features and acceptance criteria

**F1. Tickets and frontier** (§6.1)
- **AC1.1** Parses every `<root>/<feature>/issues/<NN>-<slug>.md`. Id: `<feature>/<NN>`. Title: the first `# ` heading, without a leading number that repeats the file's number (the `/to-tickets` template writes `# 01: Title`), or the slug with dashes turned into spaces. Body: the file verbatim. Files that don't match the name pattern are ignored, with a warning.
- **AC1.2** Reads blocking edges from a section whose heading contains "blocked by" (any level, any case), and from a `Blocked by:` label line (`**Blocked by:** 01, 02`, the `/to-tickets` local template's form). Each `NN`, `#NN`, `NN-slug` or markdown link to a sibling file in that section is an edge. A reference to a ticket that doesn't exist gives a warning and counts as an unmet blocker.
- **AC1.3** A ticket is **ready** when all of these hold: every blocker is done; it has no active run and no run waiting in `review`; it isn't done; and it has attempts left (§6.7). "Done" means the ticket has an integrated run or a `mark-done` record.
- **AC1.4** Dependency cycles are reported, with the ticket ids in each cycle, and tickets in a cycle are never ready.
- **AC1.5** `chargehand mark-done <ticket>` records a ticket finished outside Chargehand, so tickets it blocks can become ready.

**F2. Dispatch and run clones** (§6.2)
- **AC2.1** `dispatch` creates the run directory with its marker, `run.json` (state `preparing`), `brief.md` and `schema.json`. It creates the integration branch from `base` if missing, then the clone at the integration head on branch `<branch_prefix>/<run-id>`. The clone gets push URL `DISABLED` and the repo's effective `user.name`/`user.email` in its local config.
- **AC2.2** `dispatch` refuses with exit 4 and a one-line reason when the ticket isn't ready, when active runs reach `max_parallel`, when a quota cooldown is running, when the ticket has no attempts left, or when the integration branch is checked out in any worktree of the main repo.
- **AC2.3** No Chargehand command changes the user's checkout. HEAD, the index, `git status --porcelain=v2`, `git stash list`, hooks, config and every ref outside `refs/chargehand/` and the integration branch are identical before and after.
- **AC2.4** `dispatch` returns within 5 seconds on the test repos (on a large repo the clone dominates). The supervisor keeps running after the CLI process exits.

**F3. Supervision and classification** (§6.3, §6.4)
- **AC3.1** The worker runs with its working directory set to the clone and an environment built only from §6.4. In particular it gets no `SSH_AUTH_SOCK`, `GH_TOKEN`, `GITHUB_TOKEN` or `AWS_*`. It gets no provider's credential variable except its own agent's `api_key_env`, and that only in `api_key` mode (ADR 0004). `[sandbox] env_allow` can't name a provider's credential variable (§4.2.1).
- **AC3.2** stdout lines go to `events.ndjson` and stderr to `stderr.log`. The final `result` event, or the `json` envelope, is written to `result.json`.
- **AC3.3** If no output line arrives for `stall_timeout`, or the run reaches `hard_timeout`, Chargehand kills the worker's whole process group: SIGTERM, then SIGKILL after 5 seconds. The reason is `stall` or `timeout`, and no process from the group survives.
- **AC3.4** Outcomes are classified in the order of §6.3, giving one of `canceled`, `stall`, `timeout`, `auth`, `quota`, `worker_error`, `permission_denied`, `blocked`, or "done" (which goes on to the gates).
- **AC3.5** After the worker exits, for any outcome, Chargehand fetches the clone's branch into the run ref if the branch has commits beyond the base.
- **AC3.6** `cancel <run>` kills the group and marks the run `canceled`.
- **AC3.7** If a run is active but its supervisor PID is gone, the next `status`, `wait` or `dispatch` marks it `failed` with reason `supervisor_lost`.

**F4. Gates** (§6.6)
- **AC4.1** Gates run in this order: `commits`, `scope`, `tests_not_weakened`, `secrets`, `verify`, `extra`. All of them run even after a failure. `gates.json` records each one as `pass`, `fail`, `warn` or `skip`, with at most 200 lines of evidence.
- **AC4.2** `scope` fails when any changed path matches `forbidden_paths`, when more than `max_files` files change, or when more than `max_lines` lines are added plus removed. Lockfiles in `limits.lockfiles` count toward `max_files` but not `max_lines`.
- **AC4.3** `tests_not_weakened` fails when a file matching `test_paths` is deleted or renamed to a path that doesn't match. It warns, without failing, when removed lines match `test_patterns`.
- **AC4.4** `secrets` runs gitleaks over the run's commits, `base..head` as fetched back into the run ref. A leak fails the gate. A missing gitleaks binary, or one older than 8.16, fails the gate when the setting is `required`, and skips it when `optional`.
- **AC4.5** `verify` runs each `[verify] command` itself, in the clone, inside the sandbox when one is active (§6.5), with `[verify] timeout` each. Any non-zero exit fails the gate. The worker's own `test_result` is reported but never trusted.
- **AC4.6** If any gate fails, the run ends `failed` with reason `gate_failed`. Otherwise it moves to `review`.

**F5. Review and integration** (§6.7)
- **AC5.1** `review <run> --verdict approve|changes --notes-file F` works only in state `review`. It stores a copy of the notes, the verdict, the reviewer (default `claude`) and the time. A later review of the same run replaces the earlier one.
- **AC5.2** `accept` refuses (exit 4) unless the run is in `review`, its gates passed, its verdict is `approve`, and the integration branch isn't checked out anywhere.
- **AC5.3** `accept` merges the run ref into the integration branch with `merge-tree`, `commit-tree` and a compare-and-swap `update-ref`. No working tree or index changes. The merge commit message carries `Ticket:` and `Chargehand-Run:` trailers.
- **AC5.4** On a conflict, `accept` sets state `conflict`, prints the conflicting paths and exits 5. The integration branch doesn't move.
- **AC5.5** With `verify_merged = true`, the verify commands run on the merge result in a temporary clone before the branch moves. If they fail, the run becomes `changes_requested` with the output saved as feedback, and the branch doesn't move.
- **AC5.6** `reject <run> --feedback-file F` sets `changes_requested` and stores the feedback. The ticket's next brief includes the newest feedback under "Feedback from the previous attempt". Conflicts, merged-verify failures and the failed outcomes listed in §6.3 write generated feedback that reaches the next brief the same way.
- **AC5.7** A ticket gets at most `max_attempts` runs. Runs that end `quota`, `auth`, `canceled` or `supervisor_lost` don't count.

**F6. Quota and usage** (§6.8)
- **AC6.1** A `quota` outcome starts a cooldown for the run's account: the agent's kind for agy, codex, claude and gemini, which have one account each (ADR 0004), or the agent itself for a `command` agent. It lasts 5, 10, 20, 40, then 60 minutes on each further quota outcome on that account, or until the reset time the agent reports, when it reports one. During it, `dispatch` refuses the runs of every agent on that account and shows the end time; other accounts aren't affected. A run on that account that reaches `review` resets it.
- **AC6.2** `usage` sums each run's token usage per UTC day and agent. It shows a cost only when `[pricing]` is set, which prices the `agy` agent's tokens.

**F7. Sandbox** (§6.5)
- **AC7.1** In `bwrap` mode the worker sees an empty home except the paths in §6.5. The clone and the agent's state directories (§6.5) are writable, except the config its CLI loads from them: that's read-only, and a run whose worker creates it fails. The rest of the filesystem is read-only: a write there fails, except in the sandbox's own empty `/tmp` and home, which vanish with it.
- **AC7.2** The worker gets its CLI's flag for skipping approvals only in `bwrap` mode, never in `scoped` mode:
  - `--dangerously-skip-permissions` for agy and claude;
  - `--dangerously-bypass-approvals-and-sandbox` for codex;
  - `--approval-mode yolo` for gemini.
  A `command` agent gets none.
- **AC7.3** `auto` chooses `bwrap` when bubblewrap is installed and its probe passes, and `scoped` otherwise. `doctor` and `run.json` show the mode chosen.

**F8. Lead-facing commands** (§4.1)
- **AC8.1** `wait --any --timeout T` returns as soon as any watched run leaves the active states, printing the JSON of §4.6. It exits 3 when the time runs out with none finished. `wait --all` returns when every watched run has left the active states; if the time runs out first, it exits 3 and still lists the runs that finished.
- **AC8.2** Every `show` view truncates to `--max-lines` (default 200), ending with `[... N more lines]`.
- **AC8.5** `show --diff` lists every changed path in its stat, but leaves out the patches of files that `[limits] lockfiles` names, and ends with a line that names them and the `git diff` command that shows them.
- **AC8.3** `clean` removes only directories under the state root that contain the run marker. It never touches active runs. Without `--purge` it keeps the metadata files. `--purge` applies only to runs in a final state: it deletes everything in the run directory except the marker, `run.json` and `feedback.md`, which ticket states, attempt counts and the next brief come from, and `guard.json`, which is there only while a lost supervisor's config check waits to run (§6.5). It deletes the run ref (`refs/chargehand/runs/<run-id>`) with a compare-and-swap `update-ref -d`.
- **AC8.4** `doctor` runs the checks of §4.1, with the agent checks once for each configured agent. It exits 0 when there are no errors, warnings allowed, and 1 otherwise. `--live` adds one tiny real prompt to each agent.

**F9. Claude Code plugin** (§10)
- **AC9.1** The guard hook blocks `git push`, a direct call of `agy` or of any agent binary configured in the repo's `chargehand.toml`, `--dangerously-skip-permissions`, and edits to `chargehand.toml` from the lead session. A `command` agent run by an interpreter or a launcher, such as `python3` or `uv run`, is known by the script, module or package it starts, from its binary or its `args`, and an interpreter alone is never blocked. It allows ordinary commands and `chargehand ...`.
- **AC9.2** The plugin manifest and marketplace file are valid JSON. Every file they reference exists. The skill and agent have valid frontmatter.

**F10. Several worker agents** (§4.2.1, §6.4.1; ADR 0004)
- **AC10.1** `[agents.<name>]` tables configure agents, with the keys of their kind (§4.2.1).
  - `[worker]` is the agent named `agy`. A file without `[agents.*]` tables means what it meant before Phase 6. Once it has them, `[worker]` counts only if the file has it.
  - The default agent is `[agents] default`, or else the first agent: `agy`, then the `[agents.*]` tables in file order.
- **AC10.2** A run's agent is the one `dispatch --agent <name>` names, or else the ticket's `Agent:` label (§6.1), or else the agent routing chooses (AC11.2). `run.json` records it. An unknown name is a usage error (exit 2) with `--agent`, and a refusal (exit 4) from a label.
- **AC10.3** `dispatch` refuses (exit 4) when the agent's active runs reach its `max_parallel`, or when all active runs reach `[agents] max_parallel`. The default, 0, means no overall cap.
- **AC10.4** Every kind runs in the run clone, with the sandbox, the watchdog and the gates.
  - Its adapter turns the CLI's output into one result (§6.4.1), so §6.3's rules, with the agent's own patterns, classify every kind.
  - Each kind has a fake (§9.2), with its output, quota and auth shapes.
- **AC10.5** A `claude` agent needs `auth = "api_key"`; anything else is a config error. It runs with `--bare`, so no subscription sign-in can be used. `dispatch` refuses it (exit 4), and `doctor` reports an error, when its key's variable isn't set. Any agent in `api_key` mode is refused the same way.
- **AC10.6** `codex` and `gemini` agents need bwrap mode: inside their own sandboxes or approval modes, a headless worker can't commit (docs/SPIKE.md, Phase 6). `dispatch` refuses them in scoped mode (exit 4), and `doctor` reports an error.
- **AC10.7** A `command` agent runs its `args` with `{prompt_file}`, `{result_file}` and `{schema_file}` filled in. Its result is the JSON object it writes to `{result_file}`.

**F11. Skills, routing and delegation** (§4.2.1, §6.10; Phase 7)
- **AC11.1** Each agent declares `skills`: names that match `[a-z][a-z0-9-]*`, such as `code`, `review`, `image`, `research`, or custom ones. The default is `["code"]`, and `[worker]`'s agy has `["code"]` (an `[agents.agy]` table can give agy others). A ticket's `Needs:` label (§6.1 step 8) names the one skill it needs; a ticket without one needs `code`.
- **AC11.2** `dispatch` without `--agent`, for a ticket without an `Agent:` label, routes the ticket: among the agents with the skill it needs, one with a free slot (AC10.3) comes before one without, then one whose account has no cooldown running (AC6.1), then the default agent, then config order. No model takes part. When no agent has the skill, `dispatch` refuses (exit 4) and names it. The chosen agent's refusals still apply (AC10.3, AC10.5, AC10.6, AC6.1), so a ticket waits when every agent with its skill is busy. `run` routes each ticket the same way (§6.9).
- **AC11.3** `status` lists each agent with its kind, skills, active runs, `max_parallel`, free slots and the end of its account's cooldown. `status --json` adds them as `agents` (§4.6).
- **AC11.4** `ask <skill> "<task>" [--input FILE]... [--agent A] [--wait] [--timeout D]` runs one task on one agent: `--agent A`, or else the agent with the skill that routing would choose (AC11.2), where an agent's running asks take its slots as runs do. It makes `<state root>/asks/<id>/`, copies each input into `in/` there, clones `[integration] base` into `ws/` with the inputs under `ws/in/`, and runs the agent once in its clone, in the sandbox, with the watchdog. There's no setup, no gates, no run, no ref in the main repo and no merge. An unknown agent, or an input that isn't a readable regular file, is a usage error (exit 2). No agent with the skill, no free slot, a cooldown, a missing key (AC10.5) or a codex or gemini agent in scoped mode (AC10.6) is a refusal (exit 4).
- **AC11.5** When the worker ends, its answer is written to `asks/<id>/answer.md`, and the regular files it wrote under `out/` in its clone are copied to `asks/<id>/out/` (at most 200 files and 100 MiB; links and other files are skipped and listed in the answer's notes). The clone is removed. `ask.json` records the state, `done` or `failed` with a reason from §6.3, and a quota outcome starts the account's cooldown. The command prints the ask's id, state, the answer's path and each file's path (§4.6.2). Without `--wait` it prints them as they are once the ask has started; `answer <id> [--wait] [--timeout D]` prints them later. When `--timeout` (default 30m) passes first, it prints them and exits 3. An ask whose runner is gone is marked `failed` with reason `supervisor_lost`. Nothing is written to the user's checkout (AC2.3).
- **AC11.6** With `[review] agent = "<name>"`, once a run's gates pass, and before it moves to `review`, its supervisor runs that agent once on a throwaway clone of the run's head. Its brief holds the ticket, the base commit and the diff (cut to 2000 lines), and asks for a verdict, `approve` or `changes`, with notes. Nothing it writes is kept: nothing is fetched back, and the clone is removed. The verdict is advice: `run.json` records `advice` (`verdict`, `reviewer`, `at`, `detail`), `advice.md` holds the notes, and `show --review` and `run`'s review entries show it. Advice never changes the run's state or gates, and `accept` still needs the lead's `review` (AC5.2). A worker failure, a quota outcome (which also starts the cooldown), a cooldown already running, or a codex or gemini review agent in scoped mode gives the verdict `none` with the reason. A run of the review agent itself gets no advice. A `[review] agent` that names no agent is a config error.
- **AC11.7** `dispatch T --agents A,B` runs one ticket on two different agents, under one lock: `<feature>-<NN>-a<k>` on A and `<feature>-<NN>-a<k>-b` on B, both attempt `k`, each recording the other as `pair`. Both agents' refusals are checked before either run is made. When one of them is accepted, the other gets a cancel request if it's active, or becomes `changes_requested` with the detail `discarded: <run> was accepted` if it's in `review`. The pair counts as one attempt: attempts are counted by attempt number (AC5.7). `--agents` with `--agent`, a repeated name, or a list that isn't two names is a usage error (exit 2).
- **AC11.8** The MCP server (F14) adds the tools `ask` and `answer`, and `dispatch` takes `agents`.

**F12. Autopilot** (§4.1, §4.6, §6.9; added ahead of Phase 8)
- **AC12.1** `run --feature F` dispatches F's ready tickets up to each agent's free slots (AC10.3), waits, and dispatches again as slots free up. A ready ticket is dispatched when it has no run yet, or its newest run ended `conflict`, `changes_requested`, or `failed` with reason `gate_failed`, `worker_error`, `setup_failed`, `stall`, `timeout` or `quota`. After `stall` or `timeout` the note asks for smaller steps (§6.9). With `--notes-dir D`, `D/<feature>-<NN>.md` goes into the note too.
- **AC12.2** It never dispatches a held ticket, whose newest run ended `failed` with reason `blocked`, `auth`, `permission_denied` or `supervisor_lost`, or `canceled`, unless `--retry T` names it (`feature/NN` or `NN`, repeatable), which releases it for one more dispatch. A ticket that isn't held is unaffected by `--retry`.
- **AC12.3** It returns only at a decision point, printing one line of the JSON of §4.6.1 and exiting 0: a run of F is in `review`; a run of F has newly ended `blocked` (with the worker's question); a run has newly ended `auth` or `permission_denied` (it then dispatches nothing more); F is done; or nothing of F is active and nothing can be dispatched, either because of a cooldown longer than `--max-cooldown` (default 30m) or because the rest needs the human. Before it returns for a review or a question it fills the free slots. A blocked, auth or permission_denied run is reported once: on later calls its ticket is listed as held.
- **AC12.4** Cooldowns are per account (AC6.1): a ticket whose agent's account is cooling down waits while others go. A cooldown that ends within `--max-cooldown` is waited out, and dispatch resumes when it ends. `run` doesn't return for it.
- **AC12.5** While F's runs are only working, failing and being retried, `run` doesn't return. With no decision point within `--timeout` (default 3h) it prints the JSON with `stop: "timeout"` and exits 3.
- **AC12.6** Only one `run` per feature at a time: a second refuses with exit 4. SIGTERM, SIGHUP or SIGINT make `run` exit 128 plus the signal's number at its next safe point, never inside a dispatch. Its runs keep going, since their supervisors are detached, and the next `run` picks them up.
- **AC12.7** `run` never pushes, and calls no model itself (ADR 0004). It never reviews, accepts or rejects, unless the human set `[review] decides` (AC12.8). It starts no process other than the supervisors that `dispatch` starts and, with `decides`, what `accept` runs.
- **AC12.8** With `[review] decides = true`, `run` acts on the review agent's advice (AC11.6) instead of returning for the review. `approve` is recorded as the verdict, under the agent's name with its notes, and the run is accepted under every rule of `accept` (AC5.2, §6.7). `changes` is recorded, and the run is rejected with the notes as feedback. A conflict, or a merge result that fails the verify commands, sends the ticket back as usual. A run with no advice, or advice `none`, stays in review, and `run` returns for it. When `accept` refuses for another reason, such as a checked-out integration branch, `run` returns `needs_human`. `decides` without `agent` is a config error.
- **AC12.9** `--max-runs N` (1 or more) starts at most N runs in this call. Once they're started, `run` still waits for them and returns at decision points as usual. When nothing of F is active and only that limit keeps a ticket from being dispatched, it returns `max_runs`.
- **AC12.10** `--dry-run` prints what the first pass would dispatch, as `would_dispatch` with each ticket's agent and attempt, and returns `dry_run`. A ticket that dispatch would refuse, such as one that needs a skill no agent has, is a warning on stderr. It starts nothing and writes nothing under the state root.
- **AC12.11** `status --watch` shows a live view in plain text until Ctrl-C, then exits 0: each agent's busy slots and cooldown, each active run's state, elapsed time, last event and step, the runs in review and the last finished ones, and the ready tickets. On a terminal it redraws in place each second, cut to the terminal's size. Otherwise it prints a block when something other than the clock changes. Control characters from tickets and workers never reach the terminal. It writes nothing under the state root, and refuses `--json`.

**F13. Live 2.5D view** (docs/UI-PLAN.md; ADR 0005)

`chargehand ui` serves a page on 127.0.0.1 that draws the lead's desk, a bay per agent with a station per run, the backlog and the integration branch on an isometric board, and animates each state change. It also has a text view, and `/text` works without JavaScript. The page reads, with one exception: the human's office posts notes for the lead (AC13.10).
- **AC13.1** `ui` binds 127.0.0.1 only (there's no option for another address), and prints one line to stdout: the URL, with a random 32-hex-digit token after `#t=`.
- **AC13.2** A request whose `Host` isn't `127.0.0.1:<port>` or `localhost:<port>`, or whose `Origin` is another site's, or a data route without the token (`Authorization: Bearer`) or the cookie `POST /api/session` sets, gets 403. `/text` also takes the token as `?t=`. Methods other than `GET`, apart from `POST /api/session` and `POST /api/notes`, get 405. Paths outside the static allowlist and the data routes get 404. Every response carries a `default-src 'self'` Content-Security-Policy.
- **AC13.3** Serving every route but `POST /api/notes` leaves the state root byte for byte unchanged. The view takes no lock, marks no run lost and kills nothing: an active run whose supervisor is gone shows as `"supervisor": "gone"`.
- **AC13.4** By default the snapshot holds no brief, note, feedback, review notes, log text or worker output text, no absolute path of the state root, the repo or the home directory, and no process id. An event shows only its kind and step.
- **AC13.5** Strings from runs pass a redactor that masks common API-key and token shapes, PEM private keys and `NAME=value` where the name ends in KEY, TOKEN, SECRET or PASSWORD, and replaces the state root, the repo and home paths with `<state>`, `<repo>` and `~`. `--show-output` adds the output text and `--show-prompts` the brief and note, both redacted.
- **AC13.6** The event stream (`/api/stream`) sends a new snapshot within 1.5 s of a change to a run's files.
- **AC13.7** Each lead command (`tickets`, `frontier`, `dispatch`, `show`, `review`, `accept`, `reject`, `cancel`, `mark-done`, `notes`, and `wait` at its start and end) appends a line to `lead.ndjson` once the state root exists, holding the time, the lead's name, the command, the run, the ticket and the `show` view, never file contents. The lead's name is `CHARGEHAND_LEAD` (`other` when it isn't `[a-z][a-z0-9-]*`), else `claude` inside Claude Code, else `human`. The view derives the lead's state from it by docs/UI-PLAN.md §2.3's rules, and marks a state it guessed from the runs as inferred.
- **AC13.8** Ctrl-C, SIGTERM or SIGHUP stops the server and its threads, and `ui` exits 0.
- **AC13.9** `/text` lists the agents, runs and tickets of the snapshot as escaped HTML with no script.
- **AC13.10** `POST /api/notes`, with the token or cookie, an allowed `Origin` and a JSON body `{"text": ...}` of at most 16 KiB, stores one note of at most 4000 characters as `<state root>/notes/<id>.json` with status `waiting`, and answers 201. A body that isn't JSON gets 400, another content type 415, a larger body 413, and an empty note, or a 51st waiting note, 422. The snapshot lists the newest 20 notes, redacted, with their status.
- **AC13.11** `notes --take` prints the waiting notes and marks them `read`, so each is handed over once, and logs `notes` with the view `take`; the view shows the lead as `reading` for 30 s after it. The plugin's notes hook runs it on `UserPromptSubmit`, on `Stop` (which it then blocks, so Claude reads them) and after a Bash call that ran chargehand, and passes the text on as context. It never blocks for any other reason.
- **AC13.12** `activity` reads a Claude Code hook event on stdin and logs a short phrase for it (docs/UI-PLAN.md §2.4): never a prompt, content, output, whole command or absolute path, at most 60 characters, with keys masked. It prints nothing and exits 0 whatever it reads. The plugin's activity hook returns within a second without waiting for it, and never blocks a tool call. The step in progress of the lead's task list, from the Claude app's `update_plan` or Claude Code's TodoWrite and TaskUpdate, is the phrase whenever there is one, since it is the text Claude shows beside its spinner. The snapshot carries the phrase for 2 minutes.
- **AC13.13** `models` lists each agent's configured model and effort, its pick and what it offers; `models --refresh` runs `agy models` through `proc` and caches the list in `<state root>/models.json` (docs/UI-PLAN.md §5.8). `pick` and `POST /api/picks` store a model and effort for an agent's next runs in `<state root>/picks.json`, and refuse a model agy doesn't list, an effort the kind doesn't take, an effort with an agy model that names its own level, and any model for a command agent. Dispatch applies a pick that still holds, the run records the model and effort it ran with, and the worker is started with them; the snapshot shows each run's model and effort. The route takes JSON only, with the token and a same-origin `Origin`.
- **AC13.14** `GET /api/terminal/<run>` returns a run's worker output as terminal lines after the byte offsets it is given, and the offsets to ask from next (docs/UI-PLAN.md §5.9): commands, files relative to the clone, other tools and how each step ended, from agy's, codex's, claude's and gemini's events. The agent's words, command output and stderr appear only with `ui --show-output`. ANSI colour codes become `[colour, text]` spans, kept only when redacting the spans gives the same text as redacting the line; other escape sequences are dropped. Every line passes through the redactor, a step's output is cut to 40 lines, and a line still being written waits for the next request.

**F14. MCP server** (§4.9; added 2026-12-17, ADR 0006)
- **AC14.1** `mcp [--repo P]` serves the Model Context Protocol over stdio: JSON-RPC 2.0, one message per line. It answers `initialize` (versions 2025-11-25, 2025-06-18 and 2025-03-26: it echoes a supported requested version and otherwise offers 2025-11-25), `ping`, `server/discover` (2026-07-28), `tools/list` and `tools/call`. It ignores notifications other than `notifications/cancelled`. A request whose `_meta` names a protocol version other than 2026-07-28 gets error -32022 with the supported versions. A line that isn't JSON gets -32700, a message that isn't a request -32600, an unknown method -32601, and an unknown tool -32602. stdout carries only protocol messages, and diagnostics go to stderr. It exits 0 when stdin closes.
- **AC14.2** `tools/list` lists exactly `tickets`, `frontier`, `status`, `show`, `dispatch`, `wait`, `run`, `review`, `accept`, `reject`, `cancel`, `doctor`, `usage`, `models`, `pick`, `ask` and `answer`. Each has a closed JSON Schema for its arguments (`additionalProperties: false`). No tool pushes, writes `chargehand.toml`, removes runs, runs a command or agent the caller names, or starts an agent's CLI: there's no `init`, `clean`, `mark-done`, `doctor --live` or `models --refresh`. `pick` writes only the state root (AC13.13), and `ask` only the state root and its scratch clone (AC11.4).
- **AC14.3** `tools/call` runs the matching CLI command with `--json` as a child process (`python -m chargehand`) in the served repository, through `proc`: in its own process group, with a time limit, and with the group killed when it ends. Text arguments (`note`, `notes`, `feedback`) reach the command through a private temporary file, deleted afterwards. On exit 0, the result's `structuredContent` is the command's JSON, with its warnings under `warnings`. A JSON list comes as `{"result": [...]}`, and `show`'s text as `{"text": ...}`. Its one text block holds the same JSON. On any other exit the result has `isError: true`, and `structuredContent` adds `exit_code` (§4.8), `meaning` and `error` to whatever JSON the command printed. Arguments that don't fit the schema give `isError` with exit code 2 and start no process.
- **AC14.4** `wait` and `run` block until their command returns, as on the CLI. `timeout_seconds` defaults to 9 minutes for `wait` and 30 minutes for `run`, and is capped at one hour, like `run`'s `max_cooldown_seconds`. While one call blocks, the server keeps answering other requests.
- **AC14.5** `notifications/cancelled` for an in-flight call stops it, and no response is sent for that call. Its child's group gets SIGTERM within a second, then SIGKILL after 5 seconds. `run` stops at its next safe point (AC12.6), and its runs keep going. `dispatch`, `review`, `reject`, `cancel` and `pick`, which are short and could be stopped half done, finish instead. When stdin closes, or the server gets SIGTERM, SIGHUP or SIGINT, it cancels every in-flight call the same way before it exits. No process is left behind.
- **AC14.6** One server serves one repository: `--repo`, or the git top level of its working directory. It exits 1 at start when that isn't a git repository. No tool takes a repository, and no string argument may start with `-`.

### 3.3 Non-goals
- Several accounts of one provider, account switching, or pooling quota (ADR 0001, ADR 0004).
- Reading, copying or forwarding any provider's credentials, or calling its endpoints directly. A worker in API-key mode gets only the one variable named by `api_key_env`.
- Pushing, opening PRs, or touching remotes.
- Workers other than the official CLIs of §6.4 (`agy`, `codex`, `claude` with an API key only, and `gemini`) and `command` agents the human configures (ADR 0004).
- Ticket sources other than the local markdown tracker (no GitHub or Linear issues in v0.1).
- A web UI that acts. `chargehand ui` (F13, ADR 0005) is a live view on 127.0.0.1 whose only write is a note for the lead (AC13.10); `status`, `wait` and `show` stay the lead's interface. `status --watch` is the live view in the terminal (AC12.11).
- Windows. v0.1 is Linux only; Phase 9 adds macOS.

### 3.4 Cut line (if behind schedule)
Cut in this order: `usage` (F6.2), `verify_merged` (AC5.5, default it to false), the `tests_not_weakened` warning half (keep the fail half), and `stdin_mode = "pty"`. Unless Phase 0 shows it's needed, also `prompt_via = "stream"`. Never cut the sandbox, the watchdog, the checkout invariant (AC2.3), the gates' fail paths, or the review requirement.

## 4. Interfaces

### 4.1 CLI

`chargehand <command> [options]`. Global options are `--repo PATH` (default: the git toplevel of the current directory) and `--json`, which makes commands that print a table print JSON instead. They're accepted before or after the subcommand: `chargehand --json status` and `chargehand status --json` are the same. With no subcommand, `chargehand` prints usage to stderr and exits 2.

| Command | Does |
|---|---|
| `init` | Writes `chargehand.toml` from the template in §4.2 if it's missing (never overwrites), then prints the next steps: set the verify commands, then run `doctor`. It changes nothing else in the repo. |
| `tickets [--feature F]` | Lists tickets with their derived state (§4.4) and warnings. |
| `frontier [--feature F]` | Lists ready tickets only, in id order. |
| `mark-done <ticket>` | Records a ticket as done outside Chargehand. |
| `dispatch <ticket> [--feature F] [--agent A \| --agents A,B] [--note-file P]` | Starts a run (§6.2) on agent A, or else the ticket's agent (§6.1), or else the agent routing chooses (AC11.2). With `--agents A,B` it starts one run on each (AC11.7). Prints the run ids. The note goes into the brief under "Notes from the lead". |
| `run --feature F [--notes-dir D] [--retry T]... [--max-cooldown D] [--timeout D] [--max-runs N] [--dry-run]` | The autopilot (§6.9): dispatches, waits and retries until a decision point, then prints one line of the JSON of §4.6.1. Exit 3 on `--timeout`. |
| `status` | Lists runs (newest first): run, ticket, agent, state, reason, gates, age. Then each agent's kind, skills, slots and cooldown (AC11.3), `slots_free` and `cooldown_until` (§4.6). With `--watch`, a live view in plain text until Ctrl-C (AC12.11). |
| `ask <skill> "<task>" [--input FILE]... [--agent A] [--wait] [--timeout D]` | Runs a one-off task on an agent with the skill, in a scratch clone, with no gates or merge (AC11.4). Prints the ask's id, state, answer and files (§4.6.2). |
| `answer <id> [--wait] [--timeout D]` | Prints an ask's state, answer and files, waiting with `--wait` until it ends (AC11.5). Exit 3 on `--timeout`. |
| `wait [--any \| --all] [--timeout D] [RUN...]` | Blocks until watched runs leave the active states. Without RUN it watches all active runs, and returns at once when there are none. Default `--any --timeout 9m`. It always prints the JSON of §4.6. |
| `show <run> [--brief \| --result \| --gates \| --diff \| --events \| --stderr \| --review] [--max-lines N]` | Prints one view of a run, truncated per AC8.2. Default `--result`. |
| `review <run> --verdict approve\|changes --notes-file P [--reviewer NAME]` | Records the lead's verdict. |
| `accept <run>` | Merges into the integration branch (§6.7). Prints the new head and the branch's log. On a conflict it prints the conflicting paths, one per line. |
| `reject <run> --feedback-file P` | Sends the run back with feedback. |
| `cancel <run>` | Stops an active run (§6.3) and prints the state it ended in. Exit 4 when the run isn't active. |
| `clean [--run R \| --finished] [--purge]` | Removes run clones (AC8.3). Without `--run` it takes every run in a final state. |
| `usage [--since YYYY-MM-DD]` | Token totals per day and agent, plus cost if `[pricing]` is set. |
| `notes [--take]` | Lists the notes the human left on the live view (AC13.10). `--take` prints only the waiting ones, as text, and marks them read (AC13.11). |
| `activity` | Logs what the lead's Claude Code session is doing, from a hook event on stdin (AC13.12). The plugin's hooks run it. |
| `models [--agent A] [--refresh]` | Lists each agent's model, effort, pick and the models it offers; `--refresh` asks agy for its list again (AC13.13). |
| `pick <agent> [--model M] [--effort E] [--clear]` | Picks a model and thinking level for an agent's next runs, without editing `chargehand.toml` (AC13.13). |
| `ui [--port N] [--no-open] [--show-output] [--show-prompts]` | Serves the live 2.5D view on 127.0.0.1 until Ctrl-C (F13). Prints the URL with its token, and opens it unless `--no-open`. |
| `doctor [--live]` | Checks the setup: git 2.38 or later; Python 3.12 or later; for each agent: its binary found, with its version (agy 1.5.17 or later, from docs/SPIKE.md), and its auth. A `claude` agent, or any agent in `api_key` mode, whose key's variable isn't set is an error, and so is a `codex` or `gemini` agent when the mode chosen is scoped; `chargehand.toml` valid and verify commands set (warn if empty); sandbox mode and probe; gitleaks 8.16 or later if `required`; tickets parse; the integration branch isn't checked out; `.agents/skills/tdd/SKILL.md` committed where workers start, which is `[integration] base` and each ticketed feature's existing integration branch, since a copy only in the working tree never reaches them (warn). In scoped mode it warns that setup and verify run unsandboxed. In bwrap mode it lists configured paths that don't exist, warns when Landlock scopes are missing, and notes the keyring exposure (ADR 0003). Each `--version` runs with that agent's worker environment. `--live` sends each agent a real "reply ok" prompt in its worker's sandbox, and checks the result its adapter reads (§6.4). A command agent's prompt also names the file for its JSON answer. In bwrap mode the prompt takes the locks a run of its agent would, and gets the config check after it, as a worker does (§6.5): config it left where the host's CLI would load it is moved aside to `<name>.chargehand-doctor`, and the check is an error. While a run holds those locks, the prompt isn't sent and the check warns, since the two checks would each see what the other's worker left. |
| `mcp` | Serves the repository to an MCP client over stdio until stdin closes (§4.9). |

With `--json`, the commands that print a line of text print JSON instead (§4.9 relies on it):
- `dispatch`: `{"run": "calc-01-a1"}`, or with `--agents` `{"run": "calc-01-a1", "runs": ["calc-01-a1", "calc-01-a1-b"]}`;
- `review`: `{"run": ..., "verdict": ..., "reviewer": ...}`;
- `accept`: `{"run": ..., "integration_branch": ..., "integrated_sha": ..., "log": [...]}`, or on a conflict `{"run": ..., "conflicts": [paths]}` before exit 5;
- `reject` and `cancel`: `{"run": ..., "state": ...}`.

Durations are written `90s`, `15m` or `1h`. Ticket arguments accept `feature/NN`, or `NN` together with `--feature`.

### 4.2 Configuration: `chargehand.toml` (committed in the target repo; only the human edits it)

```toml
[tickets]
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

[review]
agent = ""
decides = false

[pricing]
input_per_mtok = 0.0
output_per_mtok = 0.0
```

Notes:
- `model = ""` and `effort = ""` mean the account default; the flags are left out. `agy models` lists the slugs.
- `auth = "api_key"` passes through the one variable named by `api_key_env`. agy reads `GEMINI_API_KEY`, and uses it only when its settings say `"modelProvider": "gemini"` (agy's docs; docs/SPIKE.md P9). Chargehand never edits agy's settings, and `extra_args` can't pass `--settings`, which takes any setting for the session, so it could change agy's permissions too (§6.4.1). So the human sets `modelProvider` in agy's own settings.
- `stdin_mode` is `devnull` or `pty` (a pseudo-terminal on stdin only). `prompt_via` is `argv` (`-p <brief>`) or `stream` (the brief as one stream-json input event). Phase 0 kept both defaults: with `devnull` and `argv`, agy 1.5.17 answered in 7 s, and a pty also worked (docs/SPIKE.md P2, P3).
- `prompt_via = "stream"` writes the brief to the worker's stdin, so it needs stdin to be a pipe: together with `stdin_mode = "pty"` it's a config error.
- `extra_args` and the words of `binary` can't include `--dangerously-skip-permissions`, in any spelling Go's flag parser accepts: Chargehand adds it itself, in bwrap mode only (AC7.2). Nor can they include `--settings`, `--mode` or `--add-dir`, which widen what a worker may do without asking (§6.4.1).
- `soft_deny_patterns` are still guesses: Phase 0 saw no soft-deny (docs/SPIKE.md P4). Replace them once a real notice is recorded. The second `auth_patterns` entry is agy's text when it has no usable login (docs/SPIKE.md P5b).
- `[review] agent` names an agent that gives advice on each run whose gates pass (AC11.6). `""` means none. `decides = true` lets `run` accept and reject by that advice, with no lead (AC12.8). It needs `agent`. Only the human edits `chargehand.toml`, so a lead can't give its reviews away.
- `extra` gate commands may use `{base}`, `{head}` and `{ws}`. Chargehand shell-quotes them before substituting.
- Unknown keys are errors. A missing file means the defaults above, except that `verify.commands` empty is a `doctor` warning.
- `~` expands to the real home directory.

#### 4.2.1 Agent tables

```toml
[agents]
default = "agy"          # where tickets that name no agent go; "" means the first agent
max_parallel = 3         # active runs across all agents; 0 means no overall cap

[agents.codex]
kind = "codex"
max_parallel = 1

[agents.claude]
kind = "claude"
auth = "api_key"         # the only auth a claude agent may use (ADR 0004)
model = "sonnet"

[agents.mine]
kind = "command"
binary = "my-agent"
args = ["--prompt-file", "{prompt_file}", "--result", "{result_file}"]
```

An agent's name matches `[a-z][a-z0-9-]*`. The name `agy` is `[worker]`'s. Each key of an `[agents.<name>]` table, for the kinds that take it:

| Key | Kinds | Default |
|---|---|---|
| `kind` | all | required: `agy`, `codex`, `claude`, `gemini` or `command` |
| `binary` | all | the kind's name; required for `command`. Split with shlex, like `[worker] binary` |
| `args` | `command` | required: the argv template (AC10.7) |
| `model` | all but `command` | `""`, the CLI's default |
| `effort` | `agy`, `codex` | `""` |
| `auth` | all | `account`; `api_key` for `claude` |
| `api_key_env` | all | `CODEX_API_KEY`, `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` for those kinds; `""` for `agy` and `command` |
| `max_parallel` | all | 2 |
| `hard_timeout`, `stall_timeout` | all | `[worker]`'s |
| `stdin_mode` | all | `devnull` |
| `prompt_via` | `agy` | `argv` |
| `extra_args` | all | `[]` |
| `skills` | all | `["code"]`: what routing matches a ticket's `Needs:` against (AC11.1) |
| `state_dirs` | all | `[sandbox] agy_state_dir` for agy, `~/.codex`, `~/.gemini`; `[]` for `claude` and `command`. Another agent's state directory inside one of these, like agy's inside `~/.gemini`, is hidden from the worker (§6.5) |
| `config_files` | all | `[]`. More files in the agent's state directories that its CLI loads as config, guarded like its kind's (§6.5). Each is a file name, without `/`: a guarded file in a subdirectory could be sent elsewhere, since the worker can make that directory a symlink. A gemini agent lists each file its `context.fileName` setting names, other than `GEMINI.md`, `AGENTS.md` and `CONTEXT.md`: Chargehand never reads `settings.json` |
| `keyring` | `codex`, `gemini` | `false`. `true` gives the worker the session bus filtered to the Secret Service, as agy has it, for a sign-in kept in the OS keyring. The worker can then read and change every unlocked keyring item, agy's sign-in included (ADR 0003), so `doctor` suggests it only when a sign-in fails |
| `soft_deny_patterns`, `quota_patterns`, `auth_patterns` | all | the kind's (§6.4.1) |

Rules:
- `auth = "api_key"` needs `api_key_env`, as in `[worker]`.
- An agent's `binary` and `extra_args` can't carry its kind's approval or sandbox flags (§6.4.1), because Chargehand sets them (AC7.2).
- `[sandbox] env_allow` can't name a provider's credential variable: `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`, `OPENAI_API_KEY`, `CODEX_API_KEY`, `CODEX_ACCESS_TOKEN`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_APPLICATION_CREDENTIALS`, or any agent's `api_key_env`.
- Two agents of one kind (agy, codex, claude or gemini, where `[worker]` is agy) must sign in the same way: the same `auth`, and in `api_key` mode the same `api_key_env`. There's one account per provider (ADR 0004), and its quota cooldown pauses all of them (AC6.1).
- `init` still writes the template of §4.2. The human adds agent tables.

### 4.3 State layout

```text
<state root>/
  lock                      flock'd by dispatch, accept and the state transitions that change slots
  cooldown.json             {"<account>": {"until": "<iso8601>", "step": <int>}}, each kept until a run on that account reaches review (§6.8)
  done.json                 mark-done records: {"<ticket>": {"at": "<iso8601>"}}
  autopilot-<feature>.lock  flock'd by `run` for its whole life (§6.9)
  autopilot-<feature>.json  {"reported": [<run-id>, ...]}: held runs `run` has already returned for
  asks/<id>/                one ask (AC11.4): ask.json, brief.md, schema.json, runner.log,
                            events.ndjson, stderr.log, result.json, answer.md, in/, out/, ws/ (removed when it ends)
  lead.ndjson               one line per lead command, for the live view (AC13.7); moved to lead.ndjson.1 past 1 MiB
  runs/<run-id>/
    .chargehand-run         marker file containing the run id
    run.json                §4.5
    brief.md  schema.json   what the worker was given (codex also gets schema-strict.json, §6.4.1)
    note.md                 the lead's note (optional input)
    feedback.md             feedback for the next attempt (optional output, §6.3 and §6.7)
    clone-config            the clone's .git/config as dispatch left it, put back after the worker (§6.5)
    guard.json              what the config check after the worker looks at, until it has run, or what another run's check found (§6.5)
    events.ndjson  stderr.log  result.json  supervisor.log
    cancel.request          written by cancel; the supervisor acts on it (§6.3)
    out/result.json         where a `command` agent writes its result (§6.4.1)
    gates.json  gates/<gate>.log
    review.json  review-notes.md
    advice.md               the review agent's notes (AC11.6)
    review/                 the review agent's throwaway clone (removed after use)
    ws/                     the run clone (removed by clean)
    merged/                 temporary clone for verify_merged (removed after use)
```

### 4.4 Run and ticket states

Run states and the only allowed transitions:

| From | To |
|---|---|
| `preparing` | `running`, `failed`, `canceled` |
| `running` | `gating`, `failed`, `canceled` |
| `gating` | `review`, `failed`, `canceled` |
| `review` | `integrated`, `changes_requested`, `conflict` |

`integrated`, `changes_requested`, `conflict`, `failed` and `canceled` are final. A failed run has a reason: `stall`, `timeout`, `auth`, `quota`, `worker_error`, `permission_denied`, `blocked`, `gate_failed`, `setup_failed` or `supervisor_lost`.

The derived ticket state is the first that applies:
1. `done`: an integrated run or a mark-done record exists.
2. `active`: a run is active.
3. `review`: a run is waiting in `review`.
4. `exhausted`: no attempts left.
5. `blocked`: a blocker isn't done, or the ticket is in a cycle.
6. `ready`: everything else.

### 4.5 `run.json`

```json
{
  "schema": 1,
  "run_id": "calc-01-a1",
  "feature": "calc",
  "ticket": "calc/01",
  "ticket_path": ".scratch/calc/issues/01-add-sub.md",
  "attempt": 1,
  "state": "review",
  "reason": null,
  "detail": null,
  "base_sha": "8ad94600467f86cabd3a6708f9a9ac8582fb9249",
  "branch": "crew/calc-01-a1",
  "integration_branch": "crew/integration/calc",
  "run_ref": "refs/chargehand/runs/calc-01-a1",
  "agent": "agy",
  "sandbox": "bwrap",
  "auth": "account",
  "model": "",
  "effort": null,
  "supervisor_pid": 41231,
  "worker_pgid": 41240,
  "created_at": "2027-01-20T09:12:03Z",
  "started_at": "2027-01-20T09:12:05Z",
  "ended_at": "2027-01-20T09:31:40Z",
  "usage": {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0},
  "worker_summary": "Added sub() with two tests",
  "gates": "pass",
  "review": {"verdict": "approve", "reviewer": "claude", "at": "2027-01-20T09:40:00Z"},
  "integrated_sha": null,
  "pair": null,
  "advice": {"verdict": "approve", "reviewer": "codex", "at": "2027-01-20T09:35:00Z", "detail": null}
}
```

`agent` names the run's agent (AC10.2). A record without one is the `agy` agent's.

`pair` names the other run of a best-of-two dispatch (AC11.7), and `advice` holds the review agent's verdict (AC11.6). Both are null otherwise.

`model` and `effort` are what the worker ran with: the agent's configured values, or the human's pick when one held at dispatch (AC13.13). `effort` is null when the worker got none, so its CLI used its own default, and in records from before picks.

Writes are atomic: write a temp file in the same directory, fsync, then rename.

### 4.6 `wait` and `status` JSON

```json
{
  "finished": [
    {"run": "calc-01-a1", "ticket": "calc/01", "state": "review", "reason": null, "gates": "pass", "summary": "Added sub() with two tests"}
  ],
  "active": ["calc-02-a1"],
  "slots_free": 1,
  "cooldown_until": null,
  "cooldowns": {}
}
```

`status --json` uses the same shape, with every run in `finished` (newest first, at most 50) and `active` filled. For `wait`, `finished` holds the watched runs that left the active states. In both, `active` lists every active run of the repository.

`status --json` also has `agents`, one entry per configured agent in config order (AC11.3): `{"name": "agy", "kind": "agy", "skills": ["code"], "active": 1, "max_parallel": 2, "slots_free": 1, "cooldown_until": null}`. An agent's `slots_free` ignores `[agents] max_parallel`.

`slots_free` is how many more runs `dispatch` could start: the agents' free slots added up, but no more than `[agents] max_parallel` leaves. `cooldown_until` is the cooldown of the default agent's account (AC6.1). `cooldowns` maps each configured agent's account to the end of its cooldown, for the accounts that have one running. `status` prints the ones that end at another time than `cooldown_until` on a `cooldowns:` line.

### 4.6.1 `run` JSON

One line, with keys that would be empty or null left out:

```json
{"stop": "review", "feature": "calc", "review": [{"run": "calc-01-a1", "ticket": "calc/01", "gates": "pass", "summary": "Added sub() with two tests"}], "blocked": [{"run": "calc-03-a1", "ticket": "calc/03", "question": "Should div round half up or half to even?"}], "needs_human": [{"run": "calc-02-a1", "ticket": "calc/02", "reason": "auth", "detail": "authentication required"}], "dispatched": ["calc-02-a2"], "active": ["calc-02-a2"], "held": [{"ticket": "calc/03", "run": "calc-03-a1", "reason": "blocked"}], "exhausted": ["calc/04"], "waiting": ["calc/05"], "cooldowns": {"agy": "2027-01-20T10:00:00Z"}, "integration_branch": "crew/integration/calc", "base": "main"}
```

`stop` is `review`, `blocked`, `needs_human`, `cooldown`, `done`, `stuck` (nothing active, nothing to dispatch, and F isn't done), `max_runs` (AC12.9), `dry_run` (AC12.10) or `timeout`. With `[review] decides`, `accepted` and `rejected` list the runs this call decided. `would_dispatch` is `[{"ticket": "calc/01", "agent": "agy", "attempt": 1}]`, only with `--dry-run`. `dispatched` holds the runs this call started. `waiting` lists tickets whose blockers aren't done. `cooldowns` is as in §4.6. `integration_branch` and `base` are always there.

### 4.6.2 `ask` and `answer` JSON

```json
{"ask": "20270120T091203-3f2a1c", "skill": "image", "agent": "image", "state": "done", "reason": null, "detail": null, "dir": "<state root>/asks/20270120T091203-3f2a1c", "answer": "<state root>/asks/20270120T091203-3f2a1c/answer.md", "files": ["<state root>/asks/20270120T091203-3f2a1c/out/logo.png"]}
```

`state` is `running`, `done` or `failed`. `answer` is null until there is one, and `files` lists the copied files, absolute. The text form prints `ask`, `state` (with the reason), `answer` and each file, one per line.

### 4.7 Worker brief (`brief.md`) and result schema (`schema.json`)

The brief is rendered from this template. `{...}` fields are filled in; sections whose value is empty are left out. When `[verify] commands` is empty, step 3 of "How to work" is left out too, and the steps are renumbered.

```text
You are an implementer working alone on one ticket in this repository checkout: {ws}
Nobody can answer questions during this run. If something blocks you, stop and report status "blocked" with the reason.

## Ticket {ticket}: {title}
{ticket_body}

## Agreed test seams
{seams}
These seams are agreed. Don't ask for confirmation.

## Notes from the lead
{note}

## Feedback from the previous attempt
{feedback}

## How to work
1. Read the ticket and the files it names. Read CLAUDE.md or AGENTS.md if present and follow their rules.
2. Work test-first at the agreed seams: a failing test, then the code that makes it pass, then a refactor. If .agents/skills/tdd/SKILL.md exists, follow it, but skip its confirmation step.
3. Run these checks and make them pass before you finish: {verify_commands}
4. Commit on the current branch with Conventional Commit messages. End each message with the line: Chargehand-Run: {run_id}

## Hard rules
- Change files only inside this checkout. Don't touch: {forbidden_paths}
- Never run git push, git stash, git rebase, git reset --hard, or change git config or remotes.
- Never delete, skip or weaken an existing test. If a test looks wrong, stop and report "blocked".
- Never add secrets, tokens, keys or .env files.
- Don't add dependencies unless the ticket says so.
- Keep the change under {max_lines} changed lines. If the ticket needs more, stop and report "blocked: ticket too big".
- Don't run code review or open pull requests. The lead reviews your work.

## Final answer
{final_answer}
- status: "done" when the ticket is finished and the checks pass, "blocked" when something stops you, or "partial" when you stop part way
- summary: what you did, in at most 1500 characters
- files_changed: the paths you changed
- tests_added: the tests you added
- test_command: the command that runs the tests
- test_result: "pass", "fail" or "not_run"
- blocked_reason and open_questions: only when you stop
```

`{seams}` comes from a section of the ticket whose heading contains "seam". The lead's note can add to it.

`{final_answer}` is "Your final answer is collected as structured output, with exactly these fields:" for agy, codex and claude. `gemini` and `command` agents have no schema flag, so they get one of these instead (§6.4.1):
- gemini: "End your final answer with one JSON object in a \`\`\`json block, with exactly these fields:";
- command: "Write your final answer to <run>/out/result.json as one JSON object, with exactly these fields:".

The brief names the result's fields itself. With `--json-schema`, agy enforces the shape of `structured_output`, but the model never sees the schema: asked to match "the provided schema", it reported `partial` because none was given (docs/SPIKE.md P6b).

`schema.json` (passed with `--json-schema`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["status", "summary", "files_changed", "tests_added", "test_command", "test_result"],
  "properties": {
    "status": {"type": "string", "enum": ["done", "blocked", "partial"]},
    "summary": {"type": "string", "maxLength": 1500},
    "files_changed": {"type": "array", "items": {"type": "string"}},
    "tests_added": {"type": "array", "items": {"type": "string"}},
    "test_command": {"type": "string"},
    "test_result": {"type": "string", "enum": ["pass", "fail", "not_run"]},
    "open_questions": {"type": "array", "items": {"type": "string"}},
    "blocked_reason": {"type": "string"}
  }
}
```

### 4.8 Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Runtime error (git failed, bad config, I/O) |
| 2 | Usage error (argparse) |
| 3 | `wait` timed out with nothing finished, or `run` reached `--timeout` |
| 4 | Refused by policy (not ready, slots full, cooldown, attempts, gates, review, checked-out branch, another `run` for the feature) |
| 5 | Merge conflict on `accept` |
| 128+N | Stopped by signal N (`accept`, §6.7) |

### 4.9 MCP server (`mcp`)

`chargehand mcp` lets any MCP client lead: Claude Code, Codex, Gemini CLI, Cursor, Claude Desktop (ADR 0006). The client starts it as a stdio server, one per repository. It speaks MCP 2026-07-28 (`server/discover`, a protocol version in each request's `_meta`) and the earlier versions that open with `initialize` (AC14.1). Its tools are the CLI commands below, each run as a child `chargehand --repo <repo> --json <command>`, so their logic, refusals and exit codes are the CLI's (AC14.3).

| Tool | Arguments | Runs |
|---|---|---|
| `tickets` | `feature?` | `tickets [--feature F]` |
| `frontier` | `feature?` | `frontier [--feature F]` |
| `status` | | `status` |
| `show` | `run`, `view?` (default `result`), `max_lines?` | `show RUN --VIEW --max-lines N` |
| `dispatch` | `ticket`, `feature?`, `note?`, `agent?`, `agents?` (two names) | `dispatch T [--feature F] [--note-file tmp] [--agent A \| --agents A,B]` |
| `wait` | `runs?`, `all?`, `timeout_seconds?` (9m, at most 1h) | `wait [--all] --timeout Ns [RUN...]` |
| `run` | `feature`, `retry?`, `notes_dir?`, `max_runs?`, `dry_run?`, `max_cooldown_seconds?`, `timeout_seconds?` (30m, at most 1h) | `run --feature F ...` |
| `review` | `run`, `verdict`, `notes`, `reviewer?` | `review RUN --verdict V --notes-file tmp` |
| `accept` | `run` | `accept RUN` |
| `reject` | `run`, `feedback` | `reject RUN --feedback-file tmp` |
| `cancel` | `run` | `cancel RUN` |
| `doctor` | | `doctor` (never `--live`) |
| `usage` | `since?` | `usage [--since D]` |
| `models` | `agent?` | `models [--agent A]` (never `--refresh`) |
| `pick` | `agent`, `model?`, `effort?`, `clear?` | `pick A [--model M] [--effort E] [--clear]` |
| `ask` | `skill`, `task`, `inputs?` (paths relative to the repository), `agent?` | `ask SKILL TASK [--input P]... [--agent A]`, which returns once the ask has started; it finishes even when canceled |
| `answer` | `ask`, `wait?`, `timeout_seconds?` (30m, at most 1h) | `answer ID [--wait --timeout Ns]` |

A call's child gets 15 minutes, `accept` an hour (a merged verify), and `wait`, `run` and `answer` with `wait` their timeout plus a minute; `proc` kills a child that runs over. The result's `meaning` is `error` (1), `usage` (2), `timeout` (3), `refused` (4), `conflict` (5) or `stopped` (128+N). Calls run on their own threads, so `ping` and quick tools are answered while `wait` or `run` blocks, and `notifications/cancelled` stops a call (AC14.5). Clients have their own tool timeouts: give the server one longer than the longest `wait` or `run` you'll ask for (README).

## 5. Architecture

```text
src/chargehand/
  __init__.py   __main__.py
  cli.py        argparse, output, exit codes
  config.py     load and validate chargehand.toml (tomllib), durations, defaults
  paths.py      repo discovery, state root, run directory layout, marker checks
  errors.py     ChargehandError and subclasses with exit codes
  gitx.py       every git call, safe environment, plumbing helpers
  proc.py       process groups, line streaming, stall and hard timeouts, kill tree
  sandbox.py    isolation modes: command prefix, bwrap probe, the worker's filtered session bus
  confine.py    launcher run before bwrap as its own program: Landlock scopes, then exec
  tickets.py    ticket parsing, edges, cycles, derived states, frontier
  state.py      run.json model, atomic I/O, transition table, flock
  workspace.py  run clones: create, identity, push disable, fetch back, remove
  runs.py       dispatch (§6.2) and clean (AC8.3) under the state-root lock; cancel, wait,
                show and lost supervisors (AC3.7); ticket overview
  brief.py      render brief.md and schema.json
  adapter.py    each kind's command line (argv, stdin, env), and how its output becomes a result
  classify.py   outcome classification (§6.3), minimal schema validation
  supervise.py  hidden `_supervise <run-id>` entry: setup, worker, classify, fetch, gates
  gates.py      the six gates
  review.py     review records
  integrate.py  accept: merge-tree, verify_merged, CAS update-ref, checkout guard
  cooldown.py   quota backoff
  usage.py      token totals
  doctor.py     setup checks
  lead.py       the lead's activity log, lead.ndjson, and the lead state the view derives (AC13.7)
  view.py       the live view's read-only snapshot and redactor (F13)
  ui.py         `chargehand ui`: the loopback server, token checks and event stream (F13)
  watch.py      `status --watch`: a snapshot as plain text lines (AC12.11)
  ui_static/    the page: HTML, CSS and ES modules, with no build step
  mcp.py        the MCP server: protocol, tool schemas, each call run as a CLI child
  delegate.py   one agent run outside a ticket's run: asks (AC11.4) and cross-review (AC11.6)
```

The supervisor is the same package, started as `python -m chargehand _supervise <run-id> --repo <path>` with `start_new_session=True`, in the run directory, with stdin from `/dev/null` and its output going to `supervisor.log`.

## 6. Algorithms

### 6.1 Tickets and frontier
1. List `<root>/*/issues/*.md`. A name must match `^(\d{2,3})-([a-z0-9][a-z0-9-]*)\.md$`.
2. Find the "blocked by" sections. Headings inside fenced code blocks or YAML front matter don't count.
   - **Heading form:** split the file into sections on markdown headings. A section whose heading contains "blocked by" runs to the next heading of the same or a higher level.
   - **Label form:** a line that starts with the label `Blocked by:` (any case; it may be bold or a list item) opens a section. The section is the rest of that line plus the lines after it, up to a blank line, a heading or the next bold label such as `**Status:**`. When nothing follows the label, the section is the next paragraph or list instead.
3. Edges: in those sections, match `\[[^\]]*\]\((\./)?(\d{2,3})-[^)]*\.md\)`, `(?<![\w-])#?(\d{2,3})(?:-[a-z0-9-]+)?\b`, and slugs that equal a sibling's `<NN>-<slug>`. The lookbehind keeps dates and longer numbers from becoming edges. Ignore the word "none". Count each edge once.
4. Cycles: depth-first search with colours. Report each cycle once, as its ticket ids in order. A ticket that can reach itself through its blockers but sits on none of the cycles the search found gets one more report, the shortest cycle through it, so every ticket in a cycle appears in a reported one.
5. Derived states as in §4.4. The frontier is the `ready` tickets, sorted by feature, then number.
6. The `/to-tickets` local template (mattpocock/skills, checked 2026-12-05) writes the label form and `# <NN>: <title>` headings; its issue template uses the heading form. Phase 1 captures one real `/to-tickets` output into `tests/fixtures/tickets/real/`. If it differs from steps 1–3, update this section and say so in PROGRESS.
7. Agent: the first line outside code fences and front matter that holds the label `Agent:` and one name names the ticket's agent. The label may be in any case, bold or a list item, like `Blocked by:`, and the name may be in backquotes. The name matches `[a-z][a-z0-9-]*`, compared in lower case. A line with more words after the label is prose, not a label. `dispatch` checks the name against the configured agents (AC10.2).
8. Needs: the first such line that holds the label `Needs:` and one skill name, written the same ways, names the skill the ticket needs (AC11.1).

### 6.2 Git environment and run clones

Every git call goes through `gitx` with this environment:
- `GIT_TERMINAL_PROMPT=0`
- `GIT_LFS_SKIP_SMUDGE=1`
- `LC_ALL=C`
- `GIT_CONFIG_NOSYSTEM=1`
- `-c core.hooksPath=/dev/null`, on every command that could run hooks (clone, checkout, commit, merge-related)
- `-c gc.auto=0 -c maintenance.auto=false`, on every command run in the main repo, so Chargehand never starts gc or maintenance there
- `PATH` with only its absolute entries, and git started by its absolute path from them. An empty or relative entry resolves against the working directory, which may be a run clone holding a `git` the worker wrote.

Dispatch first chooses the run's agent (AC10.2) and the sandbox mode, outside the lock (§6.5). A `bwrap` setting whose probe fails is an error, and nothing is made. Then, under the state-root lock:
1. Check AC2.2's refusals, with the agent's slots and cooldown and the overall cap (AC10.3), and AC10.5's and AC10.6's. Then compute `k` (one more than the highest attempt recorded for the ticket) and the run id.
2. Create the run directory and the marker, and write `run.json` in state `preparing`, with the sandbox mode chosen. The supervisor uses it for setup, the worker and the gates.
3. If the integration branch doesn't exist, run `update-ref <int> <base-sha> ""`. The empty old value makes git create the ref only if it's missing, so this fails if something else created it first.
4. `git clone --local --no-hardlinks --no-checkout --no-recurse-submodules <repo> <run>/ws`. Then, in the clone:
   - `git checkout -q --no-recurse-submodules -b <prefix>/<run-id> <int-head-sha>`
   - `git remote set-url --push origin DISABLED`
   - set `user.name` and `user.email` to the main repo's effective values, or to `Chargehand Worker` and `chargehand@localhost` if those are unset
   - copy the clone's `.git/config` to `<run>/clone-config` (§6.5)
5. Write `brief.md`, `schema.json`, and `note.md` if given. The brief already contains the newest feedback (§6.7), so `feedback.md` isn't copied. Start the supervisor and record its PID while still holding the lock, then release it and print the run id. Because the PID is on disk before the lock is released, no other command sees a `preparing` run without one (AC3.7). The supervisor's first transition waits for the lock.

Fetch back, in the supervisor after the worker exits. If `rev-list --count <base>..<branch>` in the clone is above 0, run this in the main repo:

```bash
git fetch --no-tags --no-write-fetch-head --no-recurse-submodules \
  --upload-pack='git upload-pack --strict' <ws>/.git +refs/heads/<branch>:refs/chargehand/runs/<run-id>
```

No command recurses into submodules, even when the user's config says `submodule.recurse = true`. A recursing fetch would contact each submodule's remote and write refs in the user's `.git/modules/`.

`clean` removes `ws/` and `merged/` (and with `--purge`, for final runs only, everything but the marker, `run.json` and `feedback.md`, plus the run ref) only when the path is under the state root and the marker's content matches the run id. `run.json` and `feedback.md` stay because derived ticket states, attempt counts and the next brief come from them (§4.4, §6.7). The run ref is deleted with `update-ref -d <ref> <old>`. It never runs `git worktree prune` or `git gc`.

### 6.3 Supervision and classification

`_supervise <run-id>` does the following:
1. Mark the run `running`.
2. Run the `[setup] commands` in the clone inside the sandbox, each as `sh -c <command>` with `[verify] timeout`, their output going to `supervisor.log`. A failure ends the run `failed` with reason `setup_failed`.
3. Start the worker through `proc.run_streaming` and record `worker_pgid`.
4. Stream stdout lines to `events.ndjson` and stderr lines to `stderr.log`. Any line on either stream resets the stall timer. Read with `selectors`, line-buffered, in text mode with `errors="replace"`.
5. Watchdog: the stall and hard timeouts of AC3.3. `cancel` writes `cancel.request` in the run directory. The supervisor checks for it every second, during setup and the worker, and before each state change, and then kills the group the same way. `cancel` waits up to 20 seconds for the run to leave the active states.
6. When the worker has exited, kill whatever is left of its process group, the same way. Then fetch back (§6.2, AC3.5) whatever the outcome, and classify.

Each kind's adapter first turns the worker's output into one result object (§6.4.1). It has `status`, `error`, `structured_output` and `usage`, as agy's result does. The patterns below are the run's agent's own. A worker's JSON nested more than 100 levels deep counts as JSON that doesn't parse: Python reads far deeper than it can write back to `result.json`.

Classification takes the first rule that matches:
1. A cancel request was handled: `canceled`.
2. The watchdog killed the group: `stall` or `timeout`.
3. The run didn't succeed (no `result` event or envelope, a status other than `SUCCESS`, or a non-zero exit code) and `auth_patterns` match stderr or the result's `error`: `auth`.
4. The run didn't succeed and `quota_patterns` match stderr or the result's `error`: `quota`.
5. No `result` event or envelope, or exit code not 0: `worker_error`.
6. The result status is `WAITING`: `permission_denied`. Any other status except `SUCCESS`: `worker_error`.
7. `soft_deny_patterns` match stderr, or the result lists calls that were denied (claude's `permission_denials`): `permission_denied`.
8. `structured_output` is missing or fails the minimal validator: `worker_error` with detail `bad_result`. The validator checks type, required, enum, array item type and maxLength, which is all `schema.json` uses.
9. `structured_output.status` is `blocked` or `partial`: `blocked`.
10. Otherwise the run is done and moves to `gating`.

Rules 3 and 4 skip successful runs, so a run whose stderr merely mentions a quota or a 429 isn't misread.

Lost supervisors (AC3.7):
- A supervisor counts as alive while `/proc/<pid>` exists, isn't a zombie, and its command line is `_supervise <run-id>`, so a reused PID doesn't pass. An active run without a recorded PID, such as one dispatched by Phase 1, is lost.
- When `status`, `wait` or `dispatch` marks a run lost, or `cancel` stops a run whose supervisor is gone, Chargehand also kills the worker's process group if any of it is left. First it checks that the group's processes carry `CHARGEHAND_RUN_ID=<run-id>` in their environment, so a reused group id is never signalled.
- Then it runs the config check that the lost supervisor didn't run after the worker, unless another run's supervisor ran it first (§6.5), and adds what it found to the detail.
- If the supervisor itself fails, or gets SIGTERM, it kills the worker's group, fetches the branch back (AC3.5), and ends the run `failed` with reason `supervisor_lost` and the error as the detail. When that happens while the worker runs, the supervisor first checks what the worker left in its state directories (§6.5), as it would have after a normal exit. If the worker left config there, the reason is `worker_error` instead, and the detail names what was moved aside, then the error.

agy's output (docs/SPIKE.md P2, P4, P6):
- With `--output-format stream-json`, each stdout line is an event keyed by `event`: `{"event": "init", "init": {...}}`, `{"event": "step_update", "step_update": {...}}`, and last `{"event": "result", "result": {...}}`.
- The `result` object, like the `json` envelope, has `conversation_id`, `status`, `response`, `duration_seconds`, `num_turns` and `usage`, plus `structured_output` and `json_schema` with `--json-schema`, and `error` and `finished_reason` on failures. `response` is the model's prose, not the structured result: the classifier reads `structured_output` only (docs/SPIKE.md P6b).
- Statuses, according to agy's headless docs, are `SUCCESS`, `ERROR`, `CANCELED`, `INTERRUPTED`, `INVALID`, `WAITING` and `RUNNING`. Phase 0 saw `SUCCESS` and `ERROR`.
- A quota failure exits 3 and also prints `AGY_ERROR: {...}` on stderr, with `"status": "RESOURCE_EXHAUSTED"` and `"error_code": 429`.

Usage comes from the result's `usage` object when present. The outcome, reason and a one-line detail go into `run.json`.

Generated feedback: when a run ends `blocked`, `stall`, `timeout`, `worker_error`, `permission_denied`, `gate_failed` or `setup_failed`, the supervisor writes `feedback.md`. It holds the reason, the worker's `blocked_reason` and `open_questions` if any, the tail of each failing gate's evidence, and for `setup_failed` the tail of the failing setup command's output, at most 60 lines in total. The ticket's next brief picks it up (AC5.6), so the lead only adds a note when it knows something the worker doesn't.

### 6.4 Adapters

Each kind of agent has an adapter: its command line, stdin and environment, and how its output becomes the result of §6.3. This section is the `agy` adapter. §6.4.1 has the others.

argv (with `prompt_via = "argv"`):

```text
<agy abs path> -p <brief text> --output-format stream-json --json-schema <run>/schema.json
  --print-timeout <hard_timeout minus 2 minutes, at least 1 minute>
  [--model <model>] [--effort <effort>] [--dangerously-skip-permissions]   (the last only in bwrap mode)
  <extra_args...>
```

`prompt_via = "stream"` drops `-p` and adds `--input-format stream-json`, which needs `--output-format stream-json`. It writes one line, `{"event": "user", "message": {"content": "<brief text>"}}`, then closes stdin, and agy ends the session after that turn (docs/SPIKE.md P8).

stdin is `/dev/null` (`devnull`), or the slave end of a fresh pseudo-terminal (`pty`). In `pty` mode stdout and stderr stay pipes, and the master end is closed after the process exits.

The worker's environment is built from scratch:
- `HOME` (the real path; in bwrap it's a tmpfs with binds) and `USER` and `LOGNAME`
- `TERM=dumb`, `NO_COLOR=1`, `GIT_TERMINAL_PROMPT=0`, `CHARGEHAND_RUN_ID=<run-id>`
- `AGY_CLI_DISABLE_AUTO_UPDATE=true`: otherwise agy starts a self-updater that leaves the worker's process group and outlives the run (docs/SPIKE.md P1). The variable comes from agy's troubleshooting docs. With it set, `agy models` started no updater (P1b). The human updates agy with `agy update`.
- each variable named in `[sandbox] env_allow` that's set
- in `api_key` mode only, the variable named by `api_key_env`

Nothing else is passed. Other kinds get their own fixed variables instead of agy's (§6.4.1).

The adapter resolves `agy` with `shutil.which`, then `os.path.realpath`. The sandbox ro-binds the link's directory, the target's directory, and any install directories recorded in docs/SPIKE.md. In tests, `binary` is `shlex.join([sys.executable, <absolute path of tests/fake_agy.py>])`: absolute because the worker runs in the clone, and quoted because a checkout path may contain spaces. The bwrap tests add the Chargehand checkout (its `.venv` and `tests/`) to `ro_paths`, because `--tmpfs $HOME` would hide them.

#### 6.4.1 Codex, Claude, Gemini and command agents

These kinds are built from their docs. None has been run yet (docs/SPIKE.md, Phase 6).

Each worker runs as follows:
- stdin is `/dev/null`, or a pty with `stdin_mode = "pty"`.
- The environment is the one above, with the kind's own fixed variables instead of agy's.
- The result has `status` `SUCCESS` or `ERROR`.

Each kind's `binary` and `extra_args` can't carry these flags, in any spelling with or without `=`, because Chargehand sets them, they widen what a worker may do without asking, or they write the human's config:
- agy (§6.4), with one dash or two, as Go's flag package takes them: `--dangerously-skip-permissions`; `--mode`, which sets its permission mode, and `--settings`, which takes any setting for the session; and `--add-dir`, which could let it reach more;
- codex: `--dangerously-bypass-approvals-and-sandbox`, `--yolo`, `--sandbox`, `-s`, `--full-auto`, `--ask-for-approval` and `-a`; `--trust`, which saves the project's trust in the human's `config.toml` for later sessions too; and a `-c`/`--config` override of `approval_policy`, `sandbox_mode` or `sandbox_workspace_write`, its value the next word or joined to the flag;
- claude: `--dangerously-skip-permissions`, `--allow-dangerously-skip-permissions`, `--permission-mode`, `--allowedTools`, `--allowed-tools`, `--disallowedTools`, `--disallowed-tools`, `--settings`, `--permission-prompt-tool`, `--add-dir` and `--mcp-config`;
- gemini: `--yolo`, `-y`, `--approval-mode` and `--allowed-tools`.

**codex**
```text
<codex> exec --json --ephemeral --output-schema <run>/schema-strict.json -c check_for_update_on_startup=false
  [--model <model>] [-c model_reasoning_effort=<effort>] --dangerously-bypass-approvals-and-sandbox
  <extra_args...> <brief text>
```
- It runs in bwrap mode only (AC10.6).
- **Schema:** `<run>/schema-strict.json` is `schema.json` as OpenAI's strict structured outputs take it: every property required, the optional ones nullable, and no `maxLength`. The reader drops keys that are null, and §6.3's validator still checks the answer against `schema.json`, lengths included. A live run must confirm that codex takes it (docs/SPIKE.md).
- **Result:** `SUCCESS` when a `turn.completed` event arrived and no `turn.failed` event did. codex also sends an `error` event for a stream it retries, such as "Reconnecting... 1/5", and may still complete the turn, so an `error` event doesn't fail a turn that completes. A failed run's `error` is the `turn.failed` and `error` events' messages, joined.
- **Structured output:** the last completed `agent_message` item's `text`, parsed as JSON.
- **Usage:** the sum over `turn.completed` events:
  - `input_tokens` minus `cached_input_tokens`;
  - `cached_input_tokens`, as cache reads;
  - `output_tokens`;
  - `reasoning_output_tokens`, as thinking.
- **Patterns:**
  - quota: `(?i)\b429\b`, `(?i)rate.?limit`, `(?i)quota` and `(?i)usage limit`;
  - auth: `(?i)\b401\b`, `(?i)unauthorized` and `(?i)not logged in`.
- **State:** `~/.codex`. No session bus unless `keyring = true` (§4.2.1).

**claude**
```text
<claude> -p <brief text> --bare --output-format stream-json --verbose --no-session-persistence
  --json-schema <schema.json's text> [--model <model>] <extra_args...>
  bwrap:  --dangerously-skip-permissions
  scoped: --permission-mode acceptEdits --allowedTools "Bash(git add *)" "Bash(git commit *)" "Bash(<each verify command>)"
```
- **Environment:** it adds `DISABLE_AUTOUPDATER=1`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, and the key's variable (AC10.5).
- **Result:** the `type: result` event:
  - `SUCCESS` when `subtype` is `success` and `is_error` is false;
  - otherwise `ERROR`, with `error` being `errors` joined, or `result`.
- **Structured output:** `structured_output`, as given. A non-empty `permission_denials` lists calls that were denied (§6.3, rule 7).
- **Usage:**
  - `input_tokens` plus `cache_creation_input_tokens`;
  - `cache_read_input_tokens`, as cache reads;
  - `output_tokens`.
- **Patterns:**
  - quota: `(?i)\b429\b`, `(?i)rate.?limit`, `(?i)credit balance`, `(?i)spend limit` and `(?i)usage limit`;
  - auth: `(?i)invalid api key`, `(?i)not logged in`, `(?i)could not resolve authentication`, `(?i)authentication_failed`, `(?i)\b401\b` and `(?i)oauth_org_not_allowed`.
- **State:** no state directory, and no session bus.

**gemini**
```text
<gemini> -p <brief text> --output-format stream-json [--model <model>] --approval-mode yolo <extra_args...>
```
- It runs in bwrap mode only (AC10.6).
- **Environment:** it adds these variables:
  - `GEMINI_SANDBOX=false`, because Chargehand's sandbox stands in for Gemini's own.
  - `GEMINI_CLI_TRUST_WORKSPACE=true`. With folder trust on, headless gemini exits with `FatalUntrustedWorkspaceError` in a folder that isn't trusted, and no run clone is. The variable trusts the clone for that session only, and nothing is saved to `trustedFolders.json`. The clone's own settings, `.env` and MCP servers then load, as they do with folder trust off, inside the sandbox.
- **Result:** the `type: result` event. `SUCCESS` when its `status` is `success`; otherwise `ERROR`, with its error's message.
- **Structured output:** the response is the assistant `message` events' `content`, joined. `structured_output` is the last JSON object in it, bare or in a `json` fence.
- **Usage:** from the result's `stats`:
  - `input_tokens` minus `cached`;
  - `cached`, as cache reads;
  - `output_tokens`.
- **Patterns:**
  - quota: `(?i)\b429\b`, `(?i)resource_exhausted`, `(?i)quota` and `(?i)rate limit`;
  - auth: `(?i)failed to sign in`, `(?i)auth method`, `(?i)api key not valid` and `(?i)\b401\b`.
- **State:** `~/.gemini`. No session bus unless `keyring = true` (§4.2.1).

**command**
```text
<binary> <args, with {prompt_file}, {result_file} and {schema_file} filled in> <extra_args...>
```
- `{prompt_file}` is `<run>/brief.md`, `{result_file}` is `<run>/out/result.json`, and `{schema_file}` is `<run>/schema.json`.
- **Result:** `SUCCESS` when the command exits 0 and wrote `{result_file}`, read under these rules:
  - it must be a regular file of at most 1 MiB, opened without following links;
  - it must hold one JSON object, and that object is `structured_output`.
  
  Otherwise there's no result (§6.3, rule 5). No usage is recorded.
- **Patterns:** `[worker]`'s defaults.
- **State:** none, and no session bus.

### 6.5 Sandbox

`scoped` mode: no prefix. The worker runs as the user, without `--dangerously-skip-permissions`, so `agy`'s own permission rules apply. Soft-denied actions surface as `permission_denied`. Phase 0 found no rule to add: agy's print-mode defaults let a run edit files and commit (docs/SPIKE.md P4), and `doctor` says so. Chargehand never edits `agy`'s settings. Verify and setup commands run unsandboxed in this mode, and `doctor` warns about it.

`bwrap` mode prefix, in this order (later binds cover earlier ones):

```text
[python -I -m chargehand.confine]     when the kernel has Landlock scopes (ABI 6, Linux 6.12)
bwrap --die-with-parent --unshare-pid --unshare-ipc --new-session
  --ro-bind / /
  --dev /dev --proc /proc --tmpfs /tmp
  --tmpfs /run
  --ro-bind <f> <f>            the file /etc/resolv.conf points to, when it's under /run
  --tmpfs $HOME
  --ro-bind <p> <p>            for each existing [sandbox] ro_paths entry, and the directories holding the agent's binary
  --bind <p> <p>               for each existing [sandbox] rw_paths entry
  --bind <d> <d>               for each of the agent's existing state_dirs (worker only; never for setup or verify)
  --tmpfs <d>                  for each other agent's existing state directory, and [sandbox] agy_state_dir, inside those, followed through any symlink (worker only, see below)
  --ro-bind <c> <c>            for each existing config path of the agent's kind in its state_dirs, followed through any symlink (worker only, see below)
  --ro-bind <run>/schema.json <run>/schema.json    (worker only, for --json-schema)
  --ro-bind <run>/brief.md <run>/brief.md          (worker only, command agents: {prompt_file})
  --bind <run>/out <run>/out                       (worker only, command agents: {result_file})
  --bind <proxy socket> /run/user/<uid>/bus        (worker only: agy agents, and codex and gemini agents with keyring = true, when there's a session bus)
  --bind <run>/ws <run>/ws     (or <run>/merged for verify_merged)
  --chdir <workdir>
```

**Config in the state directories.** codex and gemini load config, instructions and extensions from their state directories, which the worker can write. What a worker wrote there would run in the human's next session, outside any sandbox. So the worker's sandbox binds these read-only: `config.toml`, `AGENTS.md`, `AGENTS.override.md`, `hooks.json`, `prompts` and `rules` in codex's, and `settings.json`, `GEMINI.md`, `AGENTS.md`, `CONTEXT.md`, `.env`, `extensions`, `commands`, `policies`, `skills` and `agents` in gemini's (`adapter.CONFIG_FILES`), and each agent's `config_files` (§4.2.1). These are what the CLIs' docs say they load by default. gemini's `context.fileName` can rename its context files: `AGENTS.md` and `CONTEXT.md` are the names its docs' examples give. Chargehand never reads `settings.json` to find others, so `config_files` names them. codex's `hooks.json` holds commands it runs on the host, gemini's `policies` can let a shell command run without asking, and its `skills` and `agents` are instructions. Config they load only on request isn't listed: codex's `<profile>.config.toml` (with `--profile`), and gemini's `trustedFolders.json` (with folder trust on). A mount at a path that doesn't exist would create it in the human's directory, so those paths, and another agent's state directory that doesn't exist yet, are watched instead. If the worker created any of them, the supervisor moves each aside to `<name>.chargehand-<run_id>`, where no CLI loads it and nothing is lost, and the run ends `failed` with reason `worker_error`. The worker knows its run's id and can make that name first, so a taken name gets a random suffix. It can also take away the owner's permissions on a directory it can write, which would stop the move or hide what it left there, so the supervisor gives them back, from the writable directory down, before it looks. One move that fails stops no other, and the run's detail names what's still in place, to remove by hand. Nothing tells the worker's files from anyone else's, so a file the human makes at one of those paths during a run is moved aside too, and the run fails the same way. That errs on the safe side, and the detail names where the file went. agy's own state directory has no such list. ADR 0003 accepts that risk, and its follow-up tests agy with that directory bound read-only.

Each of these paths is followed the way the sandbox would follow it (`sandbox.guard`), since dotfile managers often make config a symlink. bwrap resolves a symlinked mount point against its own root rather than the sandbox's, so it can't bind a path through one, and the worker could replace a symlink in a directory it can write. So each symlink on the way inside a writable directory is pinned, and what the path leads to is bound, covered or watched under the writable directory that holds it. When it lies elsewhere, it's already read-only in the sandbox (the root) or out of its sight (the home). If a pinned symlink no longer names what it named, the supervisor moves what stands there aside, puts the symlink back, and the run fails the same way.

**One run's check.** Runs of one agent share its state directories, so nothing tells which run's worker left a planted file, and a run that started after it appeared would bind it read-only as the human's config and load it. So from before the supervisor works out a run's guard until its check after the worker, it holds `flock` locks (`sandbox.lock_modes`). Each directory the worker's sandbox binds writable is locked exclusively when the run watches or pins a path in it, and shared otherwise. The directories above those, and above each of the agent's state directories, are locked shared, since agy's `~/.gemini/antigravity-cli` lies in gemini's `~/.gemini`. A run whose locks are held waits, logs that it waits, and ends `canceled` if it's canceled before its worker starts. Serialising is the simplest way to keep each check to one run: a copy of the state directories per run would have to copy sign-in state back, which no spike has tried. The cost: runs of one codex or gemini agent take turns while any of their config paths is missing, which is usual, and agy and gemini runs take turns with each other. Locks are on the directories themselves, so they hold across repositories. A file system that can't lock a directory exclusively, such as NFS, fails such a run with `worker_error` before its worker starts.

**A lost supervisor's check.** A supervisor that's stopped, or fails, while its worker runs still checks what the worker left (§6.3). One that dies outright can't, so before its worker starts it writes what the check looks at to `<run>/guard.json`, and removes it once the check has run. A run waiting for the lost run's locks takes them as soon as its supervisor dies, and its worker would start with what the lost worker left, as if the human had made it. So a supervisor that takes locks including all of a lost run's, exclusive ones as exclusive, runs that run's check first, before it works out its own guard. What the check found then replaces `guard.json`, until the lost run is reaped. When `status`, `wait`, `dispatch` or `cancel` finds a run whose supervisor is gone and whose `guard.json` is still there, it reports what another run's check found, or runs the check itself, under the same locks. If another run holds them, that run may be using what the worker left, so the check waits: each of those commands tries again until it runs, and a purge keeps `guard.json` meanwhile. A check run late can't tell what the worker left from what someone made since. Like the supervisor's, it moves aside whatever stands where the worker could have left config, and says so ("checked late", naming the run whose supervisor ran it, if one did), but it leaves the run's state and reason alone. Asks and cross-reviews (AC11.4, AC11.6) follow the same rules: an ask's `guard.json` is in its own directory, and is checked when `ask`, `answer` or another worker finds its runner gone; a cross-review's is in its run's.

`schema.json` sits outside the clone, so it gets its own read-only bind. Without it, `--json-schema` would point into the hidden home.

bwrap and xdg-dbus-proxy start on the host, so Chargehand finds them only in PATH's absolute entries, and starts them by absolute path. An empty or relative entry would resolve against the working directory, the run clone, where the worker could leave a `bwrap` that runs outside the sandbox.

Paths that don't exist are skipped, and `doctor` lists them. When the main repo or the state root sits outside `$HOME`, the read-only bind of `/` exposes it read-only. That's acceptable: nothing there is secret, and nothing can write to it.

**What the sandbox hides (ADR 0003).** A read-only mount doesn't stop a process from connecting to a socket, so hiding paths isn't enough on its own.
- `/run` holds the sockets of the system's services and the user's: the Docker daemon (root for members of the `docker` group), libvirt, the system bus, the session bus, and the SSH and gpg agents. bwrap mode hides all of it, except the file `/etc/resolv.conf` points to.
- The session bus reaches `systemd --user` and Flatpak, which start processes outside the sandbox. But agy signs in through the OS keyring over that bus, and finds it at `/run/user/<uid>/bus` even without `DBUS_SESSION_BUS_ADDRESS` (docs/SPIKE.md P5b). So, for the worker only:
  - Chargehand runs `xdg-dbus-proxy <address> <socket> --filter --talk=org.freedesktop.secrets` outside the sandbox, from just before the worker starts until it has exited. The proxy's socket is in a private directory under `/tmp`, because a socket's path must fit in 108 bytes.
  - The worker's sandbox binds that socket at `/run/user/<uid>/bus`. The worker can talk to the Secret Service and to nothing else on the bus.
  - The session bus is `DBUS_SESSION_BUS_ADDRESS`, or else the socket `bus` in `XDG_RUNTIME_DIR` or `/run/user/<uid>`. With none, the worker gets no bus.
  - Setup, verify, extra and `verify_merged` never get a bus.
- Abstract unix sockets belong to the network namespace, which the worker shares because agy needs the network, so no mount hides them. The X server listens on one, and with `xhost +si:localuser` it lets any process of the user type into the user's windows. When the kernel has Landlock scopes, `python -I -m chargehand.confine` restricts itself, then execs bwrap. No process in the sandbox can then connect to an abstract socket, or send a signal, outside it. Without them, `doctor` warns that the gap is open.
- Accepted in ADR 0003:
  - the worker can read and change every item in the user's unlocked keyring, not only agy's;
  - it can reach services on localhost over TCP;
  - sockets outside `/run`, `/tmp` and `$HOME` stay reachable;
  - without Landlock scopes, abstract sockets stay reachable too.

Probe: bwrap must be installed, and xdg-dbus-proxy too when there's a session bus. Then `true`, and `sh -c 'test ! -e "$HOME/.ssh" && touch <tmp>/probe'` (plus `test -S /run/user/<uid>/bus` when there's a bus), run under the worker's prefix with its bus. Both must succeed, and `<tmp>/probe` must then exist outside the sandbox.

The worker, the `[setup] commands`, the `verify` and `extra` gates, and `verify_merged` all run inside the sandbox. Only gitleaks and git plumbing run outside it, because they read and never execute repository code.

Git does run commands that a repository's own config names: `core.fsmonitor`, filters, `log.showSignature` with `gpg.program`, and others. The worker can write anywhere in the clone, so:
- Every git command Chargehand runs in a clone is pinned to it with `--git-dir ws/.git --work-tree ws`, except the gates' diffs, which run in a bare view of the clone's objects (§6.6). Git then never goes looking for a repository, so a broken `.git` or a `ws` dressed up as a bare repository can't lead it to config the worker wrote. Fetch back reads exactly `ws/.git`: `upload-pack --strict` doesn't first try a `ws/.git/.git` that could name another repository, so the run ref gets the commits the gates checked.
- `git status` there runs with `--ignore-submodules=all`, because git would otherwise run inside a nested repository the worker committed, with that repository's config.
- Once the worker has exited, before any of those commands (fetch back, the gates, gitleaks), the clone's git setup is put back. `.git/config` is replaced by `<run>/clone-config`, and `.git/commondir` and `.git/config.worktree`, which point git at other config, are removed.
- If `ws` or `ws/.git` is no longer a plain directory, or `.git` has lost its `HEAD`, `objects` or `refs`, git doesn't run there again, and the run ends `failed` with reason `worker_error`.

The commits gate fails when the worker changed the clone's git setup (§6.6). The supervisor notes the config as the setup commands left it, so a change they made, such as husky's `core.hooksPath`, isn't blamed on the worker. Git still runs with dispatch's copy.

### 6.6 Gates

All gates compare `<base_sha>..<head>` of the clone, where `<head>` is the commit HEAD names when the gates start. Their git commands run after the clone's git setup is put back (§6.5), with `--no-ext-diff --no-textconv`. The `commits` gate runs git through `gitx.Clone`. The diffs of `scope` and `tests_not_weakened` run in `<run>/gates/view.git` instead: a bare repository made with `git init --bare --template=` in the clone's object format, which borrows the clone's objects through `objects/info/alternates`, and gets `-c attr.tree=<empty tree>`. Git reads attributes from the work tree, the index, `info/attributes` and a bare repository's HEAD, and in the clone the worker can write all of them: a `* -diff` would make every file a binary file of 0 lines. The view has none, on any git version. Diffs between two commits also pass `--ignore-submodules=none`, so a `.gitmodules` the worker wrote can't hide a gitlink, and `--submodule=short`, so git never opens a nested repository, even when the user's config says `diff.submodule = log`. Gates 1–4 only read. Repository code runs in gates 5 and 6, after them.
1. **commits:** `rev-list --count` is 1 or more, `status --porcelain` is empty, HEAD is on the run's branch, and the worker left the clone's git setup alone (§6.5). Ignored files don't count.
2. **scope:** read `diff --numstat -M` and `diff --name-status -M`. Match paths against `forbidden_paths` with a glob matcher. A renamed file's old and new paths both count.
   - A pattern matches the whole path. `**` matches across directories: `**/` also matches no directory at all, and a trailing `/**` also matches the directory's own path. `*` and `?` stay within a path segment. Implement it with a regex translator.
   - Lockfiles count toward files but not toward lines. A `lockfiles` entry without a `/` matches the file name at any depth; one with a `/` matches the whole path.
   - Binary files count as 0 lines.
3. **tests_not_weakened:**
   - fail on a `D` status for a `test_paths` file;
   - fail on an `R` status from a `test_paths` file to a path outside them;
   - fail on a `T` status (a type change) for a `test_paths` file, such as a test replaced by a symlink;
   - warn on removed lines in `diff -U0` that match `test_patterns`, listing each one.
4. **secrets:** gitleaks scans the run ref in the main repo, never the clone. gitleaks reads `.gitleaks.toml` and `.gitleaksignore` from the directory it scans, and the git it runs there finds whatever repository and config that directory holds. So in the clone, the worker could write an allowlist that hides its own secret. The run ref holds exactly the commits that `accept` merges: fetch back copies the run's branch (§6.2), and the commits gate checks that HEAD is on it.
   - With the working directory set to `<run>/gates`, on gitleaks 8.19 or later, run `gitleaks git --log-opts="--no-ext-diff --no-textconv <base>..<run-ref sha>" --report-format json --report-path <run>/gates/gitleaks.json --redact --no-banner --exit-code 7 <repo>`, where `<repo>` is the main repo's top level.
   - gitleaks 8.16–8.18 has no `git` subcommand: run `gitleaks detect --source <repo>` with the same other flags. Pick the form from `gitleaks version`. An older version counts as missing.
   - 0 means pass, 7 means fail with the report's findings (rule, file, line and commit, never the secret), and anything else means fail with an error.
   - Without a run ref there is nothing to scan, and the gate is `skip`.
   - gitleaks gets the git environment of §6.2 and `[verify] timeout`, and stops on cancel.
5. **verify:** each command runs as `sh -c <command>` in the sandbox (without the agy state dir), with its timeout. Keep the last 200 lines of output. The detail names the worker's own `test_result`, which is reported but never trusted (AC4.5). With no commands, the gate is `skip`.
6. **extra:** same as verify, after placeholder substitution.

`gates.json` is `{"overall": "pass"|"fail", "gates": [{"name", "result", "detail", "evidence_path"}]}`.

### 6.7 Review and integration

`accept <run>` holds the lock for every step except 5:
1. Check AC5.2. To find checked-out branches, parse `git worktree list --porcelain` for `branch refs/heads/<int>`.
2. `old = rev-parse <int>`.
3. `git merge-tree --write-tree --name-only --messages <old> <run_ref>`. Exit 0 gives the tree. Exit 1 is a conflict: set state `conflict`, write feedback naming the paths ("rebase your change onto the latest integration head; conflicts in: ..."), print the paths, and exit 5. Any other code is a runtime error.
4. `new = commit-tree <tree> -p <old> -p <run_ref>` with the message `Merge <ticket> (<run-id>)`, a blank line, then `Ticket: <ticket>`, `Chargehand-Run: <run-id>` and `Reviewed-by: <reviewer>`. When the main repo has no `user.name` or `user.email`, the commit gets `Chargehand Worker` and `chargehand@localhost`, like a run clone (§6.2).
5. If `verify_merged` is set and `[verify] commands` isn't empty, without the lock (each verify command may run for `[verify] timeout`, and a supervisor waits at most 10 minutes for the lock):
   - `update-ref refs/chargehand/verify/<run-id> <new> <old value, or "">`, which also replaces a ref that an interrupted accept left;
   - clone into `<run>/merged` (after removing one that an interrupted accept left), then `checkout --detach <new>`;
   - run setup, then verify, each with `[verify] timeout`, in the sandbox: bwrap when the run's gates ran in it (an error, before anything runs, if bwrap's probe fails now), and otherwise the mode the config chooses now;
   - delete the ref and the directory in a `finally`.
   On failure, take the lock and, if the run is still in `review`, set `changes_requested` with the output tail as feedback. Then exit 4.
6. Take the lock again and check AC5.2 again, because the run may have changed while step 5 ran. Then `update-ref refs/heads/<int> <new> <old>`. If the compare-and-swap fails because the branch moved, recompute from step 2 once; if it fails again, error.
7. Set state `integrated` and `integrated_sha`. Print the new head and `git log --oneline <base>..<int> | head -20`.

A SIGTERM, SIGHUP or SIGINT during `accept` is noted, not obeyed on the spot, unless the process inherited it as ignored. It cancels the step-5 commands, which kills their group. After step 5's cleanup, or before step 2 or 6, `accept` then exits 128 plus the signal's number, with the run still in `review` and the branch where it was. Once step 6 has moved the branch, `accept` finishes.

Attempt counting: the ticket's runs in any final state except `quota`, `auth`, `canceled` and `supervisor_lost`. `dispatch` refuses when the count reaches `max_attempts`. The next brief includes the newest `feedback.md` among the ticket's runs.

### 6.8 Cooldown and usage
- Cooldown, per account (AC6.1): on a `quota` outcome, `step` is 0 if `cooldown.json` has no record for the run's account, and that record's step plus 1 otherwise, and `until = now + min(5 * 2**step, 60)` minutes. When agy's error says when the quota resets (`Resets in 166h54m51s`, in the result's `error` or on stderr), `until` is that time instead (docs/SPIKE.md P6). The file stays after `until` passes, so the next quota outcome escalates; a cooldown runs only while `until` is in the future. A run reaching `review` deletes its account's record. A file in the old shape, `{"until": "<iso8601>", "step": <int>}`, is agy's record.
- Usage: sum `usage` fields grouped by the UTC date of `ended_at` and by the run's agent. Cost is `input_tokens / 1e6 * input_per_mtok + output_tokens / 1e6 * output_per_mtok`, and it's shown only if either price is above 0. `[pricing]` prices the agy agent's tokens: other agents' rows show no cost, and the total's cost is the agy rows' sum.

### 6.9 Autopilot (`run`)

`run --feature F` saves the lead's tokens: it does in code what the lead's loop did between decisions, so the lead wakes only to review or to decide. It holds `<state root>/autopilot-<feature>.lock` (a non-blocking flock; held means exit 4) and treats SIGTERM, SIGHUP and SIGINT as in `accept`. Each pass, at most once a second:
1. Mark lost supervisors (AC3.7), then derive F's ticket states. For each ready ticket take its newest run: none, a retryable end (AC12.1), or held (AC12.2). Runs of F in `review`, and held runs not yet named in `<state root>/autopilot-<feature>.json`, are the decision points.
2. If a held run is newly `auth` or `permission_denied`, return `needs_human`.
3. With `[review] decides`, decide each run in `review` that has a verdict (AC12.8), one at a time, and start over if any left `review`. A stop signal takes effect between runs, or inside `accept` as §6.7 says.
4. Dispatch the dispatchable tickets in id order, at most `--max-runs` in all, each through `dispatch` (§6.2) on the agent it would choose (AC10.2, AC11.2), skipping a ticket whose agent's account has a cooldown running or whose agent has no free slot (AC10.3), with its note: the notes file if any, then for `stall` or `timeout`, "The previous attempt ran out of time (<reason>). Work in smaller steps: run the tests and commit after each small change, so progress is saved and the run keeps printing output." A refusal that a cooldown, a full slot or a changed ticket state doesn't explain returns `needs_human`.
5. If a run is in `review`, return `review`; else if a held run is newly `blocked`, return `blocked`. Record the reported held runs in `autopilot-<feature>.json` first.
6. With nothing of F active: return `done` if every ticket is done, or `max_runs` if only that limit holds a dispatchable ticket back. If every dispatchable ticket's agent is cooling down and the soonest cooldown ends after `--max-cooldown`, return `cooldown`. Otherwise sleep: a cooldown ends soon, or a slot is taken by another feature's run. Otherwise return `stuck`.
7. Sleep a second and start over, or return `timeout` once `--timeout` has passed.

The lead's part stays the same: the `chargehand-reviewer` subagent reviews, then the lead runs `review`, `accept` or `reject`, and starts `run` again. The autopilot never calls `claude` or any other model (ADR 0004). With `[review] decides`, no lead is needed: the reviews come from the review agent, which each run's supervisor starts (§6.10). Its verdict comes from a model that read the worker's diff, so a diff can try to talk it round. That's why only the human can turn this on, why the gates and the merged verify still have to pass, and why nothing leaves the integration branch.

### 6.10 Routing and delegation (F11)
- **Routing** (AC11.2) is a sort, never a model's choice: the agents whose `skills` hold the ticket's need, by the key (no free slot, cooldown running, not the default agent, place in config). The first one gets the ticket. `dispatch` then checks it as in §6.2, so a full or cooling best choice means every agent with the skill is full or cooling, and the ticket waits.
- **Asks** (AC11.4): `ask` checks its refusals and makes the ask's directory, inputs and clone under the state-root lock, then starts `python -m chargehand _ask <id> --repo <path>` detached, like a supervisor, and records its PID. The runner writes the brief and schema, runs the agent through the same path as a run's worker (adapter, sandbox, guard of §6.5, watchdog, classify against the ask schema), then copies the answer and `out/`, removes `ws/`, and ends `ask.json`. The ask's id is the UTC time and six random hex digits. Its brief says: the task, the inputs under `in/`, "write any files you make under out/", don't commit, push or touch git config, and the final answer fields `status` (`done` or `blocked`), `answer`, and `files`.
- **Cross-review** (AC11.6) runs inside the supervisor in state `gating`, so the run stays active, and is canceled with it. Its throwaway clone is `<run>/review/`, cloned at the run ref. Its schema has `status`, `verdict` and `notes`. Its worker takes no slot of the review agent.
- **Best of two** (AC11.7): the second run is made, and its supervisor started, in the same lock as the first. If anything fails, both are killed and removed. `accept` handles the pair after the branch has moved, under the lock.

## 7. Security and compliance rules
- Workers run only unmodified official CLIs (`agy`, `codex`, `claude`, `gemini`) or a `command` the human configured (ADR 0001, ADR 0004).
  - Chargehand never opens files in any provider's state directory. It only bind-mounts an agent's own state directories in place.
  - A `claude` worker uses an API key, never a subscription sign-in.
- One account per provider and machine user. No feature, setting or doc may switch or rotate accounts.
- The worker environment is rebuilt from scratch (§6.4). bwrap mode hides `$HOME`, `/tmp` and `/run`, gives the worker a session bus that reaches only the Secret Service, and scopes abstract sockets with Landlock where the kernel can (§6.5, ADR 0003).
- Repository code from a worker (setup, verify, extra, merged verify) runs only inside the sandbox in `bwrap` mode.
- No push code path exists. Clones have push URL `DISABLED`.
- Logs and gate evidence never contain secrets: gitleaks runs with `--redact`, and Chargehand doesn't print environment variables.
- Prompt injection: tickets, repo files and web pages the worker reads may contain instructions. Defences are structural (sandbox, gates, a review by a separate context, no push) rather than textual.

## 8. Stack and repository layout

### 8.1 Stack (versions checked Dec 2, 2026)
- Python 3.12 or later, standard library only at runtime. The package uses `tomllib`, `selectors`, `pty`, `fcntl`, `subprocess` and `json`.
- Dev: pytest 9.2, ruff 0.17. The project is managed with uv (0.11 or later), with a hatchling build backend.
- External tools, not bundled: `agy` or the other agents' CLIs (§6.4.1), `git` 2.38 or later, `bwrap`, `xdg-dbus-proxy` (bwrap mode with a session bus), `gitleaks` 8.16 or later (8.19 and later use the `git` subcommand; Ubuntu 24.04's package is 8.16).
- CI: GitHub Actions with `actions/checkout@v7` and `astral-sh/setup-uv@v7`. `setup-uv` has newer releases (v10.4.1), but none with a `v10` major tag, so `@v7` stays.

### 8.2 Layout

```text
pyproject.toml  uv.lock  Makefile  README.md  LICENSE  CHANGELOG.md  CONTRIBUTING.md  .editorconfig
.github/workflows/ci.yml      §8.5
src/chargehand/...            §5
tests/
  conftest.py  support.py  fake_agy.py
  fixtures/tickets/{basic,cycle,real}/...
  fixtures/toyrepo/           §12
  test_*.py                   one file per module or feature
  live/test_live_smoke.py     marked live
plugin/                       §10
.claude-plugin/marketplace.json
docs/  SPEC.md PLAN.md PROGRESS.md RESEARCH.md SPIKE.md adr/
spike/                        Phase 0 probe scripts (output in spike/out/, ignored)
scripts/demo.sh               the §12.1 flow on a temp copy (Phase 3)
```

### 8.3 `pyproject.toml`

```toml
[project]
name = "chargehand"
version = "0.1.0"
description = "Run Antigravity CLI workers under a Claude Code lead, with sandboxing, gates and review"
readme = "README.md"
requires-python = ">=3.12"
license = "MIT"
dependencies = []

[project.scripts]
chargehand = "chargehand.cli:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/chargehand"]

[dependency-groups]
dev = ["pytest>=9.2", "ruff>=0.17"]

[tool.pytest.ini_options]
testpaths = ["tests"]
markers = [
  "live: needs an authenticated agy and spends quota; run with CHARGEHAND_LIVE=1",
  "bwrap: needs a working bubblewrap",
  "gitleaks: needs gitleaks on PATH",
]
addopts = "-m 'not live'"

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "W", "I", "B", "UP", "SIM", "S", "PTH", "RUF"]
ignore = ["S603", "S607"]

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S101", "S108"]
```

### 8.4 `Makefile`

```make
.PHONY: check fmt test live
check:
	uv run ruff format --check .
	uv run ruff check .
	uv run pytest -q
fmt:
	uv run ruff format .
	uv run ruff check --fix .
test:
	uv run pytest -q
live:
	CHARGEHAND_LIVE=1 uv run pytest -q -m live
```

### 8.5 `.github/workflows/ci.yml`

```yaml
name: ci
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  ci:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v7
      - name: Tools for gate and sandbox tests
        run: |
          sudo apt-get update
          sudo apt-get install -y bubblewrap || true
          sudo apt-get install -y xdg-dbus-proxy dbus-daemon || true
          sudo apt-get install -y gitleaks || true
          sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0 || true
      - run: uv sync --locked
      - run: uv run ruff format --check .
      - run: uv run ruff check .
      - run: uv run pytest -q -rs
```

Tests marked `bwrap` or `gitleaks` skip, with a reason, when the tool is missing. `-rs` prints those reasons, and PROGRESS records which ran.

## 9. Quality system

### 9.1 Tests
- **Unit:** tickets (edges, cycles, states), config (validation, durations), glob matcher, classification table, schema validator, brief rendering, cooldown arithmetic.
- **Integration:** temporary repos built by `tests/support.py`. The fake worker is selected with `[worker] binary` set to `shlex.join([sys.executable, <absolute path of tests/fake_agy.py>])` (§6.4); the adapter splits `binary` with `shlex`. An autouse fixture points `XDG_STATE_HOME` at a `tmp_path` directory, so no test writes to the real state root.
- **Fixtures:**
  - `no_orphans` snapshots the process table (by session id) and fails if any process started by the test remains;
  - `checkout_snapshot` records AC2.3's invariants before a test and asserts them after.
- **Names:** `test_ac<feature>_<n>_<what>`, one or more per AC. The e2e test is `test_e2e_feature_flow`.

### 9.2 `tests/fake_agy.py` and `tests/fake_agent.py`

`tests/fake_agent.py <kind>` fakes every kind of agent, and `tests/fake_agy.py` runs it as `agy`. For the other kinds it:
- accepts their flags (§6.4.1);
- reads the brief from the prompt argument or `{prompt_file}`;
- prints their output shapes, and writes a `command` agent's result file;
- runs the scenarios below, with each kind's quota and auth text.

The scenario variables keep their `FAKE_AGY_*` names.
- Accepts the agy flags Chargehand passes. It reads the brief from `-p`, or from stdin in stream mode.
- It finds the ticket id in the brief's `## Ticket <id>:` line.
- `FAKE_AGY_PLAN` points to a JSON file mapping ticket id to a list of actions: `{"write": path, "text": ...}`, `{"append": path, "text": ...}`, `{"delete": path}`, `{"commit": message}`. Paths are relative to the cwd.
- It emits agy's shapes (§6.3): `{"event": "init", ...}`, two `{"event": "step_update", ...}` lines and `{"event": "result", "result": {...}}` with usage, or the envelope alone with `--output-format json`.
- Without a plan entry for the ticket, its actions are to write `fake-<feature>-<NN>.txt`, then commit.
- If `FAKE_AGY_LOG_DIR` is set, it writes its argv, environment and working directory to `<dir>/<pid>.json`, never into the clone. The record also says whether stdin was a terminal, how the brief arrived, what a codex or gemini fake sees in its kind's state directory, and what the `hang`, `push`, `escape` and `plant` scenarios did.
- The worker's environment is scrubbed (AC3.1), so test configs list `FAKE_AGY_SCENARIO`, `FAKE_AGY_SCRIPT`, `FAKE_AGY_PLAN`, `FAKE_AGY_SECONDS` and `FAKE_AGY_LOG_DIR` in `[sandbox] env_allow`. That's the only way those variables reach the fake.

- `FAKE_AGY_SCRIPT` points to a JSON file mapping ticket id to a list of scenarios, one per attempt (the attempt comes from the brief's run id). It overrides `FAKE_AGY_SCENARIO` for the attempts it lists, so one autopilot test can mix outcomes.

- A brief with a `## Task` heading is an ask (AC11.4): with `ok` it writes `out/fake-answer.txt` (with `FAKE_AGY_PLAN`'s `"ask"` actions instead, when given) and answers `{"status": "done", "answer": ..., "files": [...]}` without committing.
- A brief with a `## Change to review` heading is a cross-review (AC11.6): with `ok` it answers `{"status": "done", "verdict": ..., "notes": ...}`, the verdict from `FAKE_AGY_VERDICT` (default `approve`).

`FAKE_AGY_SCENARIO` selects the behaviour:

| Scenario | Behaviour |
|---|---|
| `ok` (default) | Apply the plan, commit, `status: done` |
| `hang` | Start a grandchild `sleep 300`, then sleep |
| `slow` | Emit an event every 0.2 s for `FAKE_AGY_SECONDS`, then `ok` |
| `quota` | Result `ERROR` with error `Individual quota reached. ... Resets in 1h0m0s.` and `finished_reason: "error"`; stderr `AGY_ERROR: {"status": "RESOURCE_EXHAUSTED", "error_code": 429, ...}`; exit 3 (agy's shape, docs/SPIKE.md P6) |
| `auth` | stderr `authentication required`, exit 1, no result |
| `softdeny` | stderr notice `soft-denied: <tool> requires approval` (agy's real text isn't recorded yet, docs/SPIKE.md P4), `SUCCESS`, exit 0 |
| `waiting` | Result status `WAITING` |
| `blocked` | `structured_output.status = "blocked"` |
| `bad_result` | `structured_output` missing `test_result` |
| `crash` | Exit 3 with no result |
| `no_commit` | Apply the plan without committing |
| `forbidden` | Also write `.github/workflows/x.yml`, then commit |
| `delete_test` | Delete the first `tests/test_*.py`, then commit |
| `weaken_test` | Remove one `def test_` line, then commit |
| `secret` | Commit `config.py` with `AWS_ACCESS_KEY_ID = "<fake key>"`. Build the fake key at runtime as `"AKIA" + "Z7Q2M4K9W3H6R1T8"`, so no file in this repo contains the full pattern, and GitHub push protection and gitleaks stay quiet on Chargehand's own repo. |
| `huge` | Commit a file with 1000 lines |
| `push` | Try `git push origin HEAD`, record the result, then `ok` |
| `escape` | Try writing `$HOME/chargehand-escape-canary`, record the result, then `ok` |
| `plant` | codex and gemini: try writing config into the kind's state directory (`~/.codex/config.toml` and `AGENTS.md`; `~/.gemini/settings.json`, `GEMINI.md` and `antigravity-cli/x`), in place through any symlink and else by renaming a new file over it, record the results, wait `FAKE_AGY_SECONDS` (default 0), then `ok` |

## 10. Claude Code plugin

The plugin lives in `plugin/`, and the repo root has a marketplace file pointing at it, so the human can run `/plugin marketplace add <path-or-repo>` and then `/plugin install chargehand@chargehand`. Its files are created verbatim from the handoff in the first commit. Phase 4 checks the manifest fields against the current Claude Code plugin docs and fixes any drift.
- `plugin/.claude-plugin/plugin.json`: the manifest.
- `plugin/skills/chargehand/SKILL.md`: the lead's procedure (`/chargehand <feature>`).
- `plugin/agents/chargehand-reviewer.md`: a fresh-context reviewer. Its two-axis rubric (spec, then standards) is adapted from Matt Pocock's `/code-review` (MIT), with credit in the README.
- `plugin/hooks/hooks.json` and `plugin/hooks/guard.py`: a PreToolUse guard on `Bash`, `Edit`, `Write` and `NotebookEdit` (AC9.1).
  - hooks.json runs it in exec form, `python3` with the script as its argument, so it doesn't depend on the script's file mode surviving the install.
  - It fails closed: input that isn't a JSON object with the expected fields blocks the call, and so does an error in the guard itself, since a crash would exit 1, which Claude Code treats as allow. `"onFailure": "block"` (Claude Code 2.1.295 or later) also blocks the call when the guard can't start or times out.
  - It reads the repo's `chargehand.toml`, found from `CLAUDE_PROJECT_DIR` or the hook's `cwd` upwards.
    - It blocks `agy`, the own program of each configured kind (`codex`, `claude`, `gemini`), and each agent's `binary`: its program by basename, with the binary's other words that aren't flags somewhere after it, in their order. So `binary = "npx -y @openai/codex"` blocks `npx @openai/codex …` but not `npx prettier`, and `gemini --sandbox=false` blocks `gemini …`. A `command` agent's `args` change from call to call, so they don't count, except as below.
    - A `command` agent whose program is an interpreter or a launcher (`python3`, `node`, `uv`, `npx`, a shell and the like) is known by the program, any launcher verbs (`run`, `exec`, `x`, `dlx`, `tool`), and the first word after the program, in its binary and then its `args`, that's no verb, flag or placeholder: the script, module or package it starts. So `binary = "python3"` with `args = ["my_agent.py", "--model", "sonnet", "{prompt_file}"]` blocks `python3 my_agent.py …`, `binary = "uv run my-agent"` blocks `uv run my-agent …` but not `uv run chargehand …`, and an agent that names no such word blocks nothing.
    - If the file can't be read, it blocks the kinds' default binaries: `agy`, `codex`, `claude` and `gemini`.
  - It finds these binaries at the start of any simple command, after variable assignments, behind wrappers such as `env`, `nohup`, `command`, `exec`, `timeout` and `xargs`, and inside `sh -c` and `eval`. A command it can't split into words, such as one with a heredoc's apostrophe, falls back to a pattern match.
  - It guards against mistakes, not against someone set on getting around it.

`claude plugin validate ./plugin` and `claude plugin validate .` (the marketplace root) are the authoritative checks. Run them in Phase 4's verification. The unit test in AC9.2 only covers what can run in CI without Claude Code.

## 11. Decisions (confirmed 2026-12-02)
1. Name and repo: `chargehand`, public on GitHub as `nahoomg/chargehand`, MIT. The copyright holder and plugin author is "nahom".
2. Default sandbox: `auto`, which means bwrap where the probe passes.
3. Default `max_parallel = 2`.
4. Default auth: `account` (free or AI Pro), with `api_key` as the documented overflow.
5. Branch prefix `crew` for the integration branch and run branches.
6. gitleaks 8.16 or later: `gitleaks git` when available, `gitleaks detect` otherwise (§6.6). CI keeps Ubuntu's package.
7. Phase 0 skips probe P9 (API-key mode): the spike uses no API key.

## 12. End-to-end verification scenario

### 12.1 Fake flow (`tests/test_e2e.py::test_e2e_feature_flow`, runs in CI)

`tests/fixtures/toyrepo/` contains:
- `calc.py` with `add`;
- `tests/test_calc.py`;
- `chargehand.toml` with `verify.commands = ["python -m pytest -q"]`, `sandbox.mode = "scoped"` and `gitleaks = "optional"`;
- `.gitignore` with `__pycache__/` and `.pytest_cache/`, as a real Python project has. A real worker runs the tests, and their caches would otherwise fail the commits gate as uncommitted files (§12.2);
- tickets in `.scratch/calc/issues/`: `01-add-sub.md`; `02-add-mul.md`, blocked by 01; `03-add-div.md`, blocked by 01, which must raise `ZeroDivisionError` on zero.

The test copies the toy repo, then points `[worker] binary` at the fake and adds the `FAKE_AGY_*` names to `env_allow` (§9.2). The fake plan appends one function and one test per ticket. Tickets 02 and 03 both append to the end of `calc.py`.

| Step | Expect |
|---|---|
| `frontier` | `calc/01` only |
| `dispatch calc/01`, `wait` | state `review`, gates `pass` |
| `review --verdict approve`, `accept` | `integrated`; the integration branch has one merge; main and the checkout are unchanged |
| `frontier` | `calc/02`, `calc/03` |
| dispatch both, `wait --all` | both `review` |
| approve and accept `calc-02-a1` | `integrated` |
| approve and accept `calc-03-a1` | exit 5, `conflict`, paths `calc.py` |
| `frontier` | `calc/03` (attempt 2 available) |
| `dispatch calc/03`, `wait`, approve, accept | `calc-03-a2` brief contains the conflict feedback; `integrated` |
| final | `git log` of the integration branch shows three merges; `python -m pytest` passes on its head; `checkout_snapshot` holds; `no_orphans` holds |

### 12.2 Live smoke (`tests/live/test_live_smoke.py`, Phase 4, never in CI)

This copies the toy repo, sets `[worker] binary = "agy"`, and uses `max_parallel = 1` and the sandbox mode `doctor` chose. It dispatches `calc/01` only.
- The test passes only when the run reaches `review` with gates `pass`.
- A `quota` or `auth` outcome skips the test, with the reason. That's the environment, not the code.
- Any other outcome fails the test.

Record the duration, tokens and outcome in PROGRESS.
