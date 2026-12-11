"""The lead's verdict on a run waiting in review (AC5.1, SPEC §6.7)."""

from chargehand import paths, state
from chargehand.errors import RefusedError, UsageError
from chargehand.paths import Repo

VERDICTS = ("approve", "changes")
DEFAULT_REVIEWER = "claude"


def record(
    repo: Repo, run_id: str, verdict: str, notes: str, reviewer: str = DEFAULT_REVIEWER
) -> state.Run:
    """Store the verdict, the reviewer, the time and a copy of the notes (AC5.1).

    Only a run in review takes a verdict, and a later one replaces the earlier one. accept
    reads the verdict from run.json; review.json and review-notes.md are for `show --review`.
    """
    if verdict not in VERDICTS:
        raise UsageError(f"the verdict is {verdict!r}, not one of {', '.join(VERDICTS)}")
    name = " ".join(reviewer.split())
    if not name:
        raise UsageError("the reviewer's name is empty")
    with state.locked(repo):
        run_dir = repo.run_dir(run_id)
        run = state.read_run(run_dir)
        if run.state != "review":
            raise RefusedError(f"{run_id} is {run.state}; only a run in review takes a verdict")
        verdict_record = {"verdict": verdict, "reviewer": name, "at": state.now()}
        (run_dir / paths.REVIEW_NOTES).write_text(notes, encoding="utf-8")
        state.write_json(run_dir / paths.REVIEW, verdict_record)
        return state.record(repo, run_id, expect=frozenset({"review"}), review=verdict_record)
