# Leading from another CLI

Claude Code leads with the plugin's `/chargehand` skill. Any other agent CLI that can run shell commands, such as Codex, Gemini CLI or `agy`, can lead too, and so can a script or you. This page is that procedure as plain instructions. An MCP client can use `chargehand mcp` instead, whose tools take the same arguments (SPEC §4.9).

> No real Codex, Gemini CLI or `agy` session has led a feature yet. The steps below use only commands that the tests cover.

## Set it up
Paste this into the instructions file your CLI reads (`AGENTS.md` for Codex and `agy`, `GEMINI.md` for Gemini CLI), or into your prompt:

```text
To lead a feature with Chargehand, follow docs/LEADS.md ("The loop"). You plan, check and
decide. The workers write the code. Never push, never edit chargehand.toml, and never start
a worker's CLI yourself.
```

Point the path at a copy of this file if Chargehand's own docs aren't in your repository. The lead needs to run `chargehand` outside its own sandbox, or in one that may write to Chargehand's state directory and start processes that outlive the command. The plugin's guard hook works only in Claude Code, so elsewhere nothing but your CLI's own permission rules stops a lead from pushing. Deny `git push` there.

## The loop
Every command but `run` takes `--json`. `run` always prints one line of JSON (SPEC §4.6.1).

1. `chargehand doctor`: stop if it exits 1.
2. `chargehand tickets --feature F --json`: stop if there are none. For a ticket with no section on test seams, write at most 10 lines naming them to `<notes>/F-<NN>.md`, in a directory outside the repository.
3. `chargehand run --feature F --notes-dir <notes> --timeout 9m`. Set your shell tool's own timeout above that. To see what it would start first, add `--dry-run`. To cap what it spends, add `--max-runs N`.
4. Act on `stop`:
   - `timeout` (exit 3): go to step 3. Don't poll in between.
   - `review`: for each entry, do "Review a run" below. Then handle any `blocked` entries, and go to step 3.
   - `blocked`: if the spec answers `question`, add the answer to the ticket's note, and go to step 3 with `--retry <ticket>`. Otherwise ask the human.
   - `needs_human`, `cooldown`, `stuck`, `max_runs`: report the entries, and stop.
   - `done`: go to step 5.
5. Report the integrated tickets, those that need the human, and `integration_branch`. The human pushes it and opens the pull request.

### Review a run
Do this in a fresh context if your CLI has one, such as a subagent or a new session, so the plan doesn't colour the review.
1. Read `chargehand show <run> --brief --max-lines 150`, then `--gates --max-lines 60`, `--result --max-lines 60` and `--diff --max-lines 800`. The worker's summary is a claim, not evidence.
2. Check each acceptance criterion against the diff, then the tests (would each new one fail without the change?), then bugs, secrets and the repository's own rules.
3. Write the verdict and findings to a file outside the repository, then:
   - to approve: `chargehand review <run> --verdict approve --reviewer <your name> --notes-file <file> --json`, then `chargehand accept <run> --json`. Exit 5 is a conflict: the next `run` sends the ticket again.
   - to ask for changes: the same `review` with `--verdict changes`, then `chargehand reject <run> --feedback-file <file> --json`. The next worker reads that file, so write instructions it can act on.

Never approve a run whose gates didn't pass.

## With no lead at all
Let a second agent decide the reviews:
```toml
[review]
agent = "codex"     # any configured agent other than the one that wrote the code
decides = true
```
Then `chargehand run --feature F` takes the feature from tickets to its integration branch. It accepts what the review agent approves, after the gates and the merged verify, and sends back what it doesn't. It still stops for a worker's question, a sign-in, a run the reviewer gave no verdict on (which includes the review agent's own runs), or a ticket with no attempts left. It never pushes, so you read the whole branch before anyone else sees it.

Leave `decides` off for code where a wrong merge into that branch would cost you: the reviewer is a model that reads the worker's diff, and a diff can mislead it.

## Watching
`chargehand status --watch` shows the agents, runs and ready tickets in plain text, over SSH too. Ctrl-C ends it, and the runs go on. `chargehand ui` is the richer view, in a browser.
