"""accept and reject: what becomes of a run in review (SPEC §6.7, AC5.2 to AC5.6).

accept merges with plumbing only, so no working tree or index changes: merge-tree,
commit-tree, then a compare-and-swap update-ref (ADR 0002). It holds the state-root lock
for every step except the merged verify, which may run for minutes.
"""

import contextlib
import functools
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NoReturn

from chargehand import (
    adapter,
    classify,
    gates,
    gitx,
    paths,
    proc,
    review,
    runs,
    sandbox,
    state,
    workspace,
)
from chargehand.config import Config
from chargehand.errors import ChargehandError, ConflictError, GitError, RefusedError
from chargehand.paths import Repo

LOG_LINES = 20  # commits of the integration branch that accept shows (SPEC §6.7 step 7)
DETAIL_PATHS = 5  # conflicting paths named in run.json's detail; feedback.md names them all


@dataclass(frozen=True)
class Accepted:
    run: state.Run
    log: tuple[str, ...]  # `git log --oneline <base>..<integration branch>`, newest first
    warnings: tuple[str, ...] = ()


def accept(repo: Repo, cfg: Config, run_id: str, stop: proc.Stop | None = None) -> Accepted:
    """Merge an approved run into its integration branch (SPEC §6.7).

    A conflict makes the run `conflict` and raises ConflictError. A merge result that fails
    the verify commands makes it `changes_requested` and raises RefusedError. Either way
    the branch doesn't move. If the branch moves while the verify runs, the merge is made
    again, once, on its new head. A caller that already handles stop signals passes its
    `stop`, so a signal that comes during accept isn't lost to it.
    """
    verify = cfg.integration.verify_merged and bool(cfg.verify.commands)
    # A stop signal cancels the merged verify's commands, and takes effect only before the
    # branch moves: never between the move and the record of it.
    with proc.stop_on_signals() if stop is None else contextlib.nullcontext(stop) as stop:
        for _ in range(2):
            with state.locked(repo):
                stop.check()
                run = _acceptable(repo, run_id)
                ref = f"refs/heads/{run.integration_branch}"
                old = gitx.commit_of(repo.root, ref)
                if old is None:
                    raise ChargehandError(
                        f"the integration branch {run.integration_branch} is gone"
                    )
                new = _merge(repo, run, old)
            if verify:
                _verify_merged(repo, cfg, run, new, stop)
            with state.locked(repo):
                stop.check()
                run = _acceptable(repo, run_id)  # it may have changed while the verify ran
                try:
                    gitx.update_ref(repo.root, ref, new, old)
                except GitError:
                    if gitx.rev_parse(repo.root, ref) == old:
                        raise
                    continue  # the branch moved: merge again on its new head
                done = state.transition(repo, run_id, "integrated", integrated_sha=new)
                dropped = runs.discard_pair(repo, done)  # best of two (AC11.7)
                since = gitx.commit_of(repo.root, cfg.integration.base) or run.base_sha
                log = tuple(gitx.log_oneline(repo.root, since, new, LOG_LINES))
                return Accepted(done, log, (dropped,) if dropped else ())
    raise ChargehandError(f"{run.integration_branch} kept moving during accept; try again")


def reject(repo: Repo, run_id: str, feedback: str, by: str = "the lead") -> state.Run:
    """Send a run in review back with feedback from `by`, for the next brief (AC5.6)."""
    with state.locked(repo):
        run = state.read_run(repo.run_dir(run_id))
        if run.state != "review":
            raise RefusedError(f"{run_id} is {run.state}; only a run in review can be rejected")
        (repo.run_dir(run_id) / paths.FEEDBACK).write_text(feedback, encoding="utf-8")
        return state.transition(repo, run_id, "changes_requested", detail=f"rejected by {by}")


def _acceptable(repo: Repo, run_id: str) -> state.Run:
    """The run, if AC5.2 lets accept merge it: in review, gates passed, approved, and its
    integration branch checked out in no worktree.
    """
    run = state.read_run(repo.run_dir(run_id))
    if run.pair is not None:  # best of two: one of the pair at most (AC11.7)
        other = None
        with contextlib.suppress(ChargehandError, OSError):
            other = state.read_run(repo.run_dir(run.pair))
        if other is not None and other.state == "integrated":
            raise RefusedError(f"{run_id}'s pair {run.pair} is already integrated")
    if run.state != "review":
        raise RefusedError(f"{run_id} is {run.state}; only a run in review can be accepted")
    if run.gates != "pass":
        raise RefusedError(f"{run_id}'s gates are {run.gates or 'not recorded'}, not pass")
    verdict = (run.review or {}).get("verdict")
    if verdict != "approve":
        raise RefusedError(
            f"{run_id}'s verdict is {verdict or 'not recorded'}; "
            "accept needs `review --verdict approve` first"
        )
    where = gitx.checked_out_branches(repo.root).get(f"refs/heads/{run.integration_branch}")
    if where is not None:
        raise RefusedError(
            f"{run.integration_branch} is checked out in {where}; switch it away first"
        )
    return run


def _merge(repo: Repo, run: state.Run, old: str) -> str:
    """Steps 3 and 4: the merge commit of the run ref into `old`. No ref points at it yet."""
    theirs = gitx.commit_of(repo.root, run.run_ref)
    if theirs is None:
        raise ChargehandError(f"{run.run_id}'s run ref {run.run_ref} is gone")
    merge = gitx.merge_tree(repo.root, old, theirs)
    if merge.conflicts:
        _conflict(repo, run, merge)
    reviewer = (run.review or {}).get("reviewer") or review.DEFAULT_REVIEWER
    message = (
        f"Merge {run.ticket} ({run.run_id})\n\n"
        f"Ticket: {run.ticket}\nChargehand-Run: {run.run_id}\nReviewed-by: {reviewer}"
    )
    name = gitx.config_get(repo.root, "user.name") or workspace.DEFAULT_NAME
    email = gitx.config_get(repo.root, "user.email") or workspace.DEFAULT_EMAIL
    return gitx.commit_tree(repo.root, merge.tree, (old, theirs), message, name, email)


def _conflict(repo: Repo, run: state.Run, merge: gitx.MergeResult) -> NoReturn:
    """Make the run `conflict`, with feedback naming the paths (AC5.4, AC5.6)."""
    text = classify.feedback(
        run_id=run.run_id,
        reason="conflict",
        detail="rebase your change onto the latest integration head; "
        f"conflicts in: {', '.join(merge.conflicts)}",
        evidence=[classify.Evidence("Git's merge messages:", merge.messages)]
        if merge.messages
        else (),
    )
    (repo.run_dir(run.run_id) / paths.FEEDBACK).write_text(text, encoding="utf-8")
    detail = f"conflicts in {_listed(merge.conflicts)}"
    state.transition(repo, run.run_id, "conflict", detail=detail)
    raise ConflictError(
        f"{run.run_id} doesn't merge cleanly into {run.integration_branch}, "
        f"so it's now conflict: {detail}",
        merge.conflicts,
    )


def _verify_merged(repo: Repo, cfg: Config, run: state.Run, new: str, stop: proc.Stop) -> None:
    """Step 5, without the lock: run the setup and verify commands on the merge result.

    `new` is reachable from refs/chargehand/verify/<run-id> while `<run>/merged` exists.
    When a command fails, the run becomes `changes_requested` if it's still in review, with
    the end of the output as feedback, and RefusedError says so. A stop signal cancels the
    commands instead, and once the clone and ref are gone, StoppedError says so.
    """
    mode = _merged_mode(cfg, run)
    ref = f"refs/chargehand/verify/{run.run_id}"
    try:
        gitx.update_ref(repo.root, ref, new, gitx.rev_parse(repo.root, ref) or "")
        merged = workspace.create_merged(repo, run.run_id, new)
        env = adapter.base_env(cfg, run.run_id)
        wrap = functools.partial(sandbox.wrap, mode, cfg.sandbox, workdir=merged)
        shell = gates.Shell(merged, env, cfg.verify.timeout, canceled=stop, wrap=wrap)
        failures, output = gates.run_commands(shell, cfg.setup.commands)
        if not failures:
            failures, verify_output = gates.run_commands(shell, cfg.verify.commands)
            output += verify_output
    finally:
        with contextlib.suppress(ChargehandError, OSError):
            workspace.remove_merged(repo, run.run_id)
        with contextlib.suppress(ChargehandError):
            gitx.delete_ref(repo.root, ref, new)
    stop.check()  # a canceled command isn't the merge result failing
    if not failures:
        return
    what = f"{'; '.join(failures)} on the merge into {run.integration_branch}"
    with state.locked(repo):
        if state.read_run(repo.run_dir(run.run_id)).state != "review":
            raise RefusedError(f"{run.run_id}: {what}")
        text = classify.feedback(
            run_id=run.run_id,
            reason="changes_requested",
            detail=what,
            evidence=[classify.Evidence("The end of the output:", output)],
        )
        (repo.run_dir(run.run_id) / paths.FEEDBACK).write_text(text, encoding="utf-8")
        state.transition(
            repo, run.run_id, "changes_requested", detail="verify failed on the merge result"
        )
    raise RefusedError(f"{run.run_id} is now changes_requested: {what}")


def _merged_mode(cfg: Config, run: state.Run) -> str:
    """The merged verify's sandbox: bwrap when the run's gates ran in it, or when the config
    chooses it now (SPEC §6.7). A bwrap whose probe fails is an error, before anything runs.
    """
    if run.sandbox == "bwrap":
        if failure := sandbox.probe(cfg.sandbox):
            raise ChargehandError(
                f"{run.run_id}'s gates ran in bwrap, but its probe fails now: {failure}"
            )
        return "bwrap"
    return sandbox.choose(cfg.sandbox).mode


def _listed(items: Sequence[str]) -> str:
    """The first DETAIL_PATHS items, then how many more there are."""
    shown = ", ".join(items[:DETAIL_PATHS])
    more = len(items) - DETAIL_PATHS
    return f"{shown} and {more} more" if more > 0 else shown
