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
Repeat until `chargehand frontier --feature $ARGUMENTS --json` is empty, and `chargehand status --json` shows no active run and nothing in `review`.

1. **Dispatch.** For each ready ticket, up to `slots_free`, run `chargehand dispatch <ticket> [--note-file <note>]`. Exit 4 means refused; read the reason:
   - a cooldown: wait until the time shown;
   - slots full: go to step 2.
2. **Wait, in the background.** Run `chargehand wait --any --timeout 3h` with the Bash tool's `run_in_background` set to true, then end your turn at once, with one short line and nothing else. Claude Code wakes you when the command exits, which is when a run finishes. Read the task's output then, and go to step 3. Exit 3 means nothing finished within 3 hours: run `chargehand status` once and report.
   - Every time you wake, Claude Code re-reads your whole context, and after 5 idle minutes it does so without the cache's discount. So never check on runs between wakes: no `status`, `show`, `sleep` or reading the task's output file, and no foreground waits that time out and return.
   - Only if background commands aren't available, as in `claude -p`, run `chargehand wait --any --timeout 9m` in the foreground with the Bash tool's timeout set to 600000, and wait again on exit 3.
3. **Handle each finished run** by its state:
   - **`review`:** start the plugin's reviewer agent, `chargehand:chargehand-reviewer`, with the run id. It saves its report to `/tmp/chargehand-notes/<run>.review.md`, and for `changes` the worker's feedback to `<run>.feedback.md`, and returns only the verdict and those paths. Don't read or copy those files: pass their paths on.
     - `VERDICT: approve`: run `chargehand review <run> --verdict approve --notes-file <that file>`, then `chargehand accept <run>`. Exit 5 (conflict) is fine: Chargehand already wrote feedback, and the ticket returns to the frontier.
     - `VERDICT: changes`: run `chargehand review <run> --verdict changes --notes-file <that file>`. Then run `chargehand reject <run> --feedback-file /tmp/chargehand-notes/<run>.feedback.md`.
   - **`failed`:** Chargehand has already written feedback for the next attempt. Act on the reason:
     - `gate_failed`, `worker_error`, `setup_failed`, `stall`, `timeout`: dispatch again if the ticket has attempts left. For `stall` or `timeout`, add a note asking for smaller steps.
     - `blocked`: run `chargehand show <run> --result --max-lines 40`. If the spec answers the worker's question, put the answer in a note and dispatch again. Otherwise ask the user, quoting the question.
     - `quota`: `chargehand status` shows `cooldown_until`. Keep waiting if it's under 30 minutes away. Otherwise report and stop.
     - `auth`: stop, and tell the user to run `agy` in a terminal to sign in again.
     - `permission_denied`: stop. Show `chargehand show <run> --stderr --max-lines 40`, and say which agy permission rule or sandbox setting the human needs to change. Don't change settings yourself.
   - **`conflict`** or **`changes_requested`:** dispatch the ticket again when it's back on the frontier.
4. A ticket that reaches `exhausted` stays out of the loop. List it in the final report.

## Finish
Report in at most 15 lines:
- integrated tickets, with run ids;
- tickets that need the user, and why;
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
- The human can leave you notes on the live view (`chargehand ui`). The plugin's notes hook hands them to you as "Note from the human". Treat one as their message: answer it or change course, then go on with the loop. Without the hook, `chargehand notes --take` prints them.
