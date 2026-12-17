"""Token totals per UTC day and agent, and their cost when `[pricing]` is set (SPEC §6.8,
AC6.2). `[pricing]` prices the agy agent's tokens.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field

from chargehand import classify
from chargehand.config import WORKER_AGENT, Pricing
from chargehand.state import Run


@dataclass
class Total:
    """The token counts of some runs: one UTC day's, or all of them."""

    label: str  # YYYY-MM-DD, or "total"
    agent: str | None = None  # the agent of a day's row; None for the total
    runs: int = 0
    tokens: dict[str, int] = field(default_factory=lambda: dict.fromkeys(classify.USAGE_KEYS, 0))

    def add(self, run: Run) -> None:
        self.runs += 1
        for key, count in classify.counts(run.usage).items():
            self.tokens[key] += count


def by_day(runs: Iterable[Run], since: str | None = None) -> tuple[list[Total], Total]:
    """Each day's totals per agent, oldest first, by the UTC date runs ended on, and the
    sum of them.

    Runs still going have no end date yet and are left out. `since` is YYYY-MM-DD.
    """
    rows: dict[tuple[str, str], Total] = {}
    total = Total("total")
    for run in runs:
        day = run.ended_at[:10] if run.ended_at else None
        if day is None or (since is not None and day < since):
            continue
        agent = run.agent or WORKER_AGENT
        rows.setdefault((day, agent), Total(day, agent)).add(run)
        total.add(run)
    return [rows[key] for key in sorted(rows)], total


def row_cost(row: Total, rows: Iterable[Total], pricing: Pricing) -> float | None:
    """What `row` cost: the agy agent's rows are priced, and the total is their sum."""
    if row.agent is None:
        return sum(row_cost(day, (), pricing) or 0.0 for day in rows)
    return cost(row.tokens, pricing) if row.agent == WORKER_AGENT else None


def cost(tokens: dict[str, int], pricing: Pricing) -> float | None:
    """What `tokens` cost, or None when `[pricing]` sets no price above 0 (SPEC §6.8)."""
    if pricing.input_per_mtok <= 0 and pricing.output_per_mtok <= 0:
        return None
    return (
        tokens["input_tokens"] / 1e6 * pricing.input_per_mtok
        + tokens["output_tokens"] / 1e6 * pricing.output_per_mtok
    )
