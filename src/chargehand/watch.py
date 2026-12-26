"""The terminal's live view, `chargehand status --watch` (SPEC §4.10, AC12.11).

It turns a snapshot of `view` into plain text lines. `cli` prints them. Like the web view,
it only reads: it takes no lock, and marks no run lost.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

from chargehand import state

FINISHED = 5  # finished runs shown under the active ones
STEP_CHARS = 40
_TIME = "%Y-%m-%dT%H:%M:%SZ"


def render(snap: dict, now: datetime, width: int = 80, height: int | None = None) -> list[str]:
    """The view as lines of at most `width` characters, and at most `height` of them."""
    runs = snap["runs"]
    active = [r for r in runs if r["state"] in state.ACTIVE_STATES]
    waiting = [r for r in runs if r["state"] == "review"]
    rest = [r for r in runs if r not in active and r not in waiting][:FINISHED]
    capacity = snap["capacity"]
    lines = [
        f"chargehand  {snap['repo']}  {capacity['active']} running, {len(waiting)} in review, "
        f"{capacity['slots_free']} free slots  {now.strftime('%H:%M:%S')} UTC",
        _lead(snap["lead"]),
        "",
    ]
    lines += _table(
        ("AGENT", "KIND", "BUSY", "COOLDOWN"),
        [
            (a["name"], a["kind"], f"{a['busy']}/{a['max_parallel']}", _cooldown(a, now))
            for a in snap["agents"]
        ],
    )
    if active or waiting or rest:
        lines += ["", *_table(_RUN_COLUMNS, [_run(r, now) for r in (*active, *waiting, *rest)])]
    ready = [t["ticket"] for t in snap["tickets"] if t["state"] == "ready"]
    lines += ["", f"ready: {', '.join(ready) or '-'}"]
    lines += [f"warning: {w}" for w in snap["warnings"]]
    lines = [_plain(line)[:width].rstrip() for line in lines]
    if height is not None and len(lines) > height:
        more = len(lines) - height + 1
        lines = [*lines[: height - 1], f"[... {more} more lines]"[:width]]
    return lines


def key(snap: dict) -> tuple:
    """What has to change for a log of the view to get a new block: not the clock."""
    return (
        tuple((r["run"], r["state"], r["reason"], _step(r)) for r in snap["runs"]),
        tuple((a["name"], a["busy"], a["cooldown_until"]) for a in snap["agents"]),
        tuple((t["ticket"], t["state"]) for t in snap["tickets"]),
        (snap["lead"]["state"], snap["lead"]["run"]),
        tuple(snap["warnings"]),
    )


_RUN_COLUMNS = ("RUN", "TICKET", "AGENT", "STATE", "ELAPSED", "LAST EVENT", "STEP")


def _run(run: dict, now: datetime) -> tuple[str, ...]:
    active = run["state"] in state.ACTIVE_STATES
    end = now if active else _parse(run["ended_at"]) or now
    since = _parse(run["last_event_at"]) if active else None
    status = f"{run['state']} ({run['reason']})" if run["reason"] else run["state"]
    if run["supervisor"] == "gone":
        status += " (supervisor gone)"
    return (
        run["run"],
        run["ticket"],
        run["agent"],
        status,
        _span(_parse(run["started_at"] or run["created_at"]), end),
        f"{_span(since, now)} ago" if since else "-",
        _step(run) if active else "-",
    )


def _step(run: dict) -> str:
    line = run["last_line"] or {}
    return str(line.get("text") or line.get("step") or line.get("kind") or "-")[:STEP_CHARS]


def _lead(lead: dict) -> str:
    about = lead.get("run") or lead.get("ticket")
    guess = " (inferred)" if lead.get("inferred") else ""
    return f"lead: {lead['name']}, {lead['state']}{f' {about}' if about else ''}{guess}"


def _cooldown(agent: dict, now: datetime) -> str:
    until = _parse(agent["cooldown_until"])
    return f"{_span(now, until)} left" if until and until > now else "-"


def _parse(when: str | None) -> datetime | None:
    try:
        return datetime.strptime(when, _TIME).replace(tzinfo=UTC) if when else None
    except ValueError:
        return None


def _span(start: datetime | None, end: datetime | None) -> str:
    if start is None or end is None:
        return "-"
    seconds = max(0, int((end - start).total_seconds()))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    cells = [[_plain(str(cell)) for cell in row] for row in (header, *rows)]
    widths = [max(len(cell) for cell in column) for column in zip(*cells, strict=True)]
    return ["  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)) for row in cells]


def _plain(text: str) -> str:
    """`text` with nothing a terminal would obey: a ticket's title or a worker's step can
    hold escape sequences."""
    return "".join(c if c.isprintable() else " " for c in text)
