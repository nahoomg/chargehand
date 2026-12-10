"""Token totals per UTC day, and their cost when `[pricing]` is set (SPEC §6.8, AC6.2)."""

from collections.abc import Iterable
from dataclasses import dataclass, field

from chargehand import classify
from chargehand.config import Pricing
from chargehand.state import Run


@dataclass
class Total:
    """The token counts of some runs: one UTC day's, or all of them."""

    label: str  # YYYY-MM-DD, or "total"
    runs: int = 0
    tokens: dict[str, int] = field(default_factory=lambda: dict.fromkeys(classify.USAGE_KEYS, 0))

    def add(self, run: Run) -> None:
        self.runs += 1
        for key, count in classify.counts(run.usage).items():
            self.tokens[key] += count


def by_day(runs: Iterable[Run], since: str | None = None) -> tuple[list[Total], Total]:
    """Each day's totals, oldest first, by the UTC date runs ended on, and the sum of them.

    Runs still going have no end date yet and are left out. `since` is YYYY-MM-DD.
    """
    days: dict[str, Total] = {}
    total = Total("total")
    for run in runs:
        day = run.ended_at[:10] if run.ended_at else None
        if day is None or (since is not None and day < since):
            continue
        days.setdefault(day, Total(day)).add(run)
        total.add(run)
    return [days[day] for day in sorted(days)], total


def cost(tokens: dict[str, int], pricing: Pricing) -> float | None:
    """What `tokens` cost, or None when `[pricing]` sets no price above 0 (SPEC §6.8)."""
    if pricing.input_per_mtok <= 0 and pricing.output_per_mtok <= 0:
        return None
    return (
        tokens["input_tokens"] / 1e6 * pricing.input_per_mtok
        + tokens["output_tokens"] / 1e6 * pricing.output_per_mtok
    )
