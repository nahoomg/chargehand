---
name: chargehand
description: Leads one feature through Chargehand. Antigravity (agy) workers implement the feature's tickets. The lead dispatches the ready tickets, waits, has each result reviewed in a fresh context, then accepts it or sends it back, until the feature is integrated. Use when the user asks to run the crew, to dispatch tickets to agy workers, or types /chargehand.
argument-hint: "<feature-slug>"
---

You lead feature `$ARGUMENTS`. The agy workers write the code. You plan, check and decide. Don't write the feature's code yourself unless the user asks, and never push.

## Before the loop
1. Run `chargehand doctor`. If it reports errors, show them and stop.
2. Run `chargehand tickets --feature $ARGUMENTS`. If there are no tickets, stop and tell the user to create them with /to-spec and /to-tickets (local markdown tracker).
3. Create `/tmp/chargehand-notes/`. Read each ticket that is ready or blocked, once.
   - If a ticket has no section about test seams, write a note to `/tmp/chargehand-notes/$ARGUMENTS-<NN>.md`: at most 10 lines naming the public seams to test (functions, CLI commands, endpoints), plus anything the worker needs that the ticket doesn't say.
   - Don't restate the ticket.

## Loop
`chargehand run` is the autopilot. It dispatches the ready tickets, waits, retries failed runs that need no judgment (with a "smaller steps" note after a stall or timeout), sends conflicts and rejected runs back, and waits out short quota cooldowns, all without you. It returns only when you're needed, printing one line of JSON.

1. **Start it, in the background.** Run `chargehand run --feature $ARGUMENTS --notes-dir /tmp/chargehand-notes` with the Bash tool's `run_in_background` set to true, then end your turn at once, with one short line and nothing else. Claude Code wakes you when it exits. Read the task's output then.
   - Every wake re-reads your whole context, so never check on runs between wakes: no `status`, `show`, `wait`, `sleep`, or reading the task's output file early.
   - Exit 4 means another `run` for this feature is already going: end your turn and wait for that one.
   - Only if background commands aren't available, as in `claude -p`, run it in the foreground with `--timeout 9m` and the Bash tool's timeout set to 600000, and start it again on exit 3.
2. **Act on `stop`.** Handle every entry in the JSON, then go to step 1, unless this says to finish.
   - **`review`:** for each entry in `review`, start the plugin's reviewer agent, `chargehand:chargehand-reviewer`, with the run id. It saves its report to `/tmp/chargehand-notes/<run>.review.md`, and for `changes` the worker's feedback to `<run>.feedback.md`, and returns only the verdict and those paths. Don't read or copy those files: pass their paths on.
     - `VERDICT: approve`: run `chargehand review <run> --verdict approve --notes-file <that file>`, then `chargehand accept <run>`. Exit 5 (conflict) is fine: the autopilot dispatches the ticket again.
     - `VERDICT: changes`: run `chargehand review <run> --verdict changes --notes-file <that file>`, then `chargehand reject <run> --feedback-file /tmp/chargehand-notes/<run>.feedback.md`.
     - An entry may carry `advice`: the verdict of the review agent that `[review] agent` names. Pass it to the reviewer agent as a hint. It never replaces the reviewer's verdict.
     - An entry with `pair` is one of two runs of one ticket (`dispatch --agents`). Review both, accept at most one: accepting it drops the other.
     - Also handle any `blocked` entries in the same JSON, as below.
   - **`blocked`:** each entry has the worker's `question`. If the spec answers it, add the answer to `/tmp/chargehand-notes/$ARGUMENTS-<NN>.md` and add `--retry <ticket>` when you start `run` again in step 1. Otherwise ask the user, quoting the question, and go to step 1 without `--retry` so the other tickets keep going: the ticket stays held. When the user answers, add the answer to the note the same way and start `run` with `--retry <ticket>`.
   - **`needs_human`:** stop, and report each entry:
     - `auth`: tell the user to run `agy` in a terminal to sign in again. Once they have, start `run` again with `--retry <ticket>` for each `held` ticket whose reason is `auth`.
     - `permission_denied`: show `chargehand show <run> --stderr --max-lines 40`, and say which agy permission rule or sandbox setting the human needs to change. Don't change settings yourself.
     - `refused`: show the `detail`.
   - **`cooldown`:** every ticket left waits on an agent whose quota cooldown (`cooldowns`) runs longer than 30 minutes. Report it and stop.
   - **`stuck`** or **`done`:** go to Finish. `accepted` and `rejected`, if there, are runs the human's review agent decided (`[review] decides`): report them, and don't review them again. `held` and `exhausted` tickets need the user; `waiting` ones wait on them.
   - **`timeout`** (exit 3): nothing happened for 3 hours. Run `chargehand status` once and report.

## Finish
Report in at most 15 lines:
- integrated tickets, with run ids;
- tickets that need the user (`held`, `exhausted`, and the `waiting` ones behind them), and why;
- the integration branch, and the output of `git log --oneline <base>..<integration branch>`;
- the commands the user runs to publish:
  - `git push -u origin <integration branch>`
  - `gh pr create --base <base> --head <integration branch>`

Then stop.

## Rules
- Never push, never run agy directly, and never edit chargehand.toml. The guard hook blocks all three.
- Never accept a run without a reviewer verdict of approve. Never approve a run whose gates didn't pass.
- Keep reads small: always pass `--max-lines`. Diffs are read by the reviewer agent, not in this context.
- If the user is away and a decision needs them (a blocked question, permissions, sign-in, a long cooldown), stop with a clear summary instead of guessing.
- For a one-off task that isn't a ticket (an image, research), run `chargehand ask <skill> "<task>" [--input FILE]... --wait`, and read the answer and files at the paths it prints. It never touches the checkout.
- The human can leave you notes on the live view (`chargehand ui`). The plugin's notes hook hands them to you as "Note from the human". Treat one as their message: answer it or change course, then go on with the loop. Without the hook, `chargehand notes --take` prints them.
