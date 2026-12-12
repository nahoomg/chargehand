# 0002: One local clone per run, merged through git plumbing

- **Status:** accepted
- **Date:** 2026-12-02

## Context
Worktrees share refs, stash, hooks and config with the main repository. A worker with write access there could move `main`, and parallel sessions in one repository collide on the shared stash. The user's checkout must never change while workers run.

## Decision
- Each run gets `git clone --local` under the state root, outside the repository. The clone has push URL `DISABLED` and a local commit identity.
- After the worker exits, its branch is fetched into `refs/chargehand/runs/<run-id>`.
- `accept` builds the merge with `git merge-tree --write-tree` and `git commit-tree`, then moves the integration branch with a compare-and-swap `git update-ref`. It refuses when that branch is checked out in any worktree.

## Consequences
- This needs git 2.38 or later.
- Each clone has its own build cache, so a run's first build is slow. Hardlinks kept disk use small until ADR 0003. A hardlinked object file let code that writes the clone rewrite the main repo's objects, so clones now copy them.
- Workers can't change the main repository's refs, stash, hooks or config, even without the sandbox.
- Integration never touches a working tree or index, so it's safe while the human keeps working.
