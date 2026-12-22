"""Tickets from the `/to-tickets` local tracker: parsing, blocking edges, cycles and states.

It reads only the tickets directory. Run summaries and done marks are handed in
(SPEC §4.4, §6.1). Bad ticket content gives a warning, never an exception.
"""

import re
import stat
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from chargehand.errors import NotFoundError, UsageError

FEATURE = re.compile(r"[a-z0-9][a-z0-9-]*")
_TICKET_FILE = re.compile(r"(\d{2,3})-([a-z0-9][a-z0-9-]*)\.md")
_TICKET_ARG = re.compile(r"(?:([a-z0-9][a-z0-9-]*)/)?(\d{1,3})")

_HEADING = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_BLOCKED_LABEL = re.compile(
    r"\s*(?:[-*+]\s+)?[*_]{0,2}blocked by\s*(?::[*_]{0,2}|[*_]{0,2}\s*:)(.*)", re.IGNORECASE
)
# SPEC §6.1 step 7: a line that holds the label `Agent:` and one agent name.
_AGENT_LABEL = re.compile(
    r"\s*(?:[-*+]\s+)?[*_]{0,2}agent\s*(?::[*_]{0,2}|[*_]{0,2}\s*:)\s*[`*_]{0,2}"
    r"([a-z][a-z0-9-]*)[`*_]{0,2}\s*",
    re.IGNORECASE,
)
# SPEC §6.1 step 8: a line that holds the label `Needs:` and one skill name (AC11.1).
_NEEDS_LABEL = re.compile(_AGENT_LABEL.pattern.replace("agent", "needs", 1), re.IGNORECASE)
_BOLD_LABEL = re.compile(r"\s*(?:[-*+]\s+)?(?:\*\*|__)[^*_]+?(?::(?:\*\*|__)|(?:\*\*|__)\s*:)")
_TITLE_NUMBER = re.compile(r"(\d{1,3})\s*[:.)-]\s*(\S.*)")

# SPEC §6.1 step 3. A `<NN>-<slug>` that names a sibling also matches _BARE_EDGE, which
# covers the slug rule. "none" holds no digits, so it can't become an edge.
_LINK_EDGE = re.compile(r"\[[^\]]*\]\((?:\./)?(\d{2,3})-[^)]*\.md\)")
_BARE_EDGE = re.compile(r"(?<![\w-])#?(\d{2,3})(?:-[a-z0-9-]+)?\b")

# Run states as SPEC §4.4 names them. state.py owns the transitions; a test keeps both
# modules' names in step.
ACTIVE_STATES = frozenset({"preparing", "running", "gating"})
FINAL_STATES = frozenset({"integrated", "changes_requested", "conflict", "failed", "canceled"})
_FREE_REASONS = frozenset({"quota", "auth", "supervisor_lost"})  # failed runs that cost nothing


@dataclass(frozen=True)
class Ticket:
    id: str  # "<feature>/<NN>", with NN as written in the file name
    feature: str
    number: str
    slug: str
    title: str
    path: Path
    body: str  # the file verbatim
    seams: str  # the text of sections whose heading contains "seam"
    blocked_by: tuple[str, ...]  # ticket ids, including ones that don't exist
    agent: str | None = None  # the agent its `Agent:` label names (SPEC §6.1 step 7)
    needs: str | None = None  # the skill its `Needs:` label names (SPEC §6.1 step 8)

    @property
    def sort_key(self) -> tuple[str, int]:
        return self.feature, int(self.number)


@dataclass(frozen=True)
class Board:
    """The parsed tickets of one feature or of all of them, sorted by feature, then number."""

    tickets: tuple[Ticket, ...]
    cycles: tuple[tuple[str, ...], ...]  # each cycle once, starting at its lowest number
    in_cycle: frozenset[str]  # every ticket on a reported cycle: all that can reach themselves
    warnings: tuple[str, ...]

    def get(self, ticket_id: str) -> Ticket | None:
        return next((t for t in self.tickets if t.id == ticket_id), None)

    def find(self, feature: str, number: int) -> Ticket | None:
        """The ticket with this number in `feature`, so `calc/1` finds `calc/01`."""
        return next(
            (t for t in self.tickets if t.feature == feature and int(t.number) == number), None
        )


@dataclass(frozen=True)
class RunSummary:
    """The facts about one run that ticket states depend on."""

    run_id: str
    ticket: str
    state: str
    reason: str | None
    attempt: int


@dataclass(frozen=True)
class Status:
    ticket: Ticket
    state: str  # done, active, review, exhausted, blocked or ready (SPEC §4.4)
    waiting_on: tuple[str, ...]  # blockers that aren't done
    in_cycle: bool
    attempts_used: int
    runs: tuple[RunSummary, ...]


@dataclass(frozen=True)
class _Line:
    text: str
    level: int  # heading level, or 0 for any other line
    heading: str  # the heading's text
    literal: bool  # in front matter or a code fence, so never a heading or a label


def load(root: Path, feature: str | None = None) -> Board:
    """Parse `<root>/<feature>/issues/*.md` for one feature, or for every feature."""
    warnings: list[str] = []
    if feature is not None:
        if not FEATURE.fullmatch(feature):
            raise UsageError(f"not a feature name: {feature!r}")
        if not _is_dir(root / feature / "issues", root, warnings):
            if warnings:
                return Board((), (), frozenset(), tuple(warnings))
            raise NotFoundError(f"no feature {feature!r}: {root / feature / 'issues'} is missing")
        feature_dirs = [root / feature]
    elif not _is_dir(root, root, warnings):
        return Board((), (), frozenset(), (*warnings, f"no tickets: {root} is missing"))
    else:
        entries = _listing(root, root, warnings)
        feature_dirs = [p for p in entries if _is_dir(p / "issues", root, warnings)]
    tickets: list[Ticket] = []
    for feature_dir in feature_dirs:
        if FEATURE.fullmatch(feature_dir.name):
            tickets += _load_feature(root, feature_dir.name, warnings)
        else:
            warnings.append(f"ignored {_show(root, feature_dir)}: not a feature name")
    tickets.sort(key=lambda t: t.sort_key)
    order = [t.id for t in tickets]
    known = set(order)
    graph = {t.id: [b for b in t.blocked_by if b in known] for t in tickets}
    cycles = _find_cycles(graph, order)
    in_cycle = frozenset(ticket_id for cycle in cycles for ticket_id in cycle)
    return Board(tuple(tickets), cycles, in_cycle, tuple(warnings))


def derive(
    board: Board, runs: Iterable[RunSummary], done: Iterable[str], max_attempts: int
) -> dict[str, Status]:
    """Each ticket's derived state, in board order. `done` holds mark-done ticket ids."""
    by_ticket: dict[str, list[RunSummary]] = {}
    for run in runs:
        by_ticket.setdefault(run.ticket, []).append(run)
    marked = set(done)
    done_ids = {
        t.id
        for t in board.tickets
        if t.id in marked or any(r.state == "integrated" for r in by_ticket.get(t.id, ()))
    }
    statuses = {}
    for ticket in board.tickets:
        ticket_runs = tuple(sorted(by_ticket.get(ticket.id, ()), key=lambda r: r.attempt))
        # By attempt number: a best-of-two pair shares one (AC11.7).
        used = len({r.attempt for r in ticket_runs if counts_as_attempt(r)})
        waiting = tuple(b for b in ticket.blocked_by if b not in done_ids)
        cyclic = ticket.id in board.in_cycle
        if ticket.id in done_ids:
            state = "done"
        elif any(r.state in ACTIVE_STATES for r in ticket_runs):
            state = "active"
        elif any(r.state == "review" for r in ticket_runs):
            state = "review"
        elif used >= max_attempts:
            state = "exhausted"
        elif waiting or cyclic:
            state = "blocked"
        else:
            state = "ready"
        statuses[ticket.id] = Status(ticket, state, waiting, cyclic, used, ticket_runs)
    return statuses


def counts_as_attempt(run: RunSummary) -> bool:
    """Final runs count, except canceled ones and failures on quota, auth or a lost supervisor."""
    if run.state not in FINAL_STATES or run.state == "canceled":
        return False
    return not (run.state == "failed" and run.reason in _FREE_REASONS)


def frontier(statuses: dict[str, Status]) -> list[Ticket]:
    """The ready tickets, sorted by feature, then number."""
    return [s.ticket for s in statuses.values() if s.state == "ready"]


def parse_ticket_arg(arg: str, feature: str | None) -> tuple[str, int]:
    """The feature and number named by `feature/NN`, or by `NN` with `--feature`."""
    match = _TICKET_ARG.fullmatch(arg)
    if not match:
        raise UsageError(f"not a ticket: {arg!r} (use feature/NN, or NN with --feature)")
    if match[1] and feature and match[1] != feature:
        raise UsageError(f"{arg} isn't in feature {feature}")
    chosen = match[1] or feature
    if not chosen:
        raise UsageError(f"{arg}: name the feature, as feature/NN or with --feature")
    return chosen, int(match[2])


def _show(root: Path, path: Path) -> str:
    return str(Path(root.name) / path.relative_to(root))


def _is_dir(path: Path, root: Path, warnings: list[str]) -> bool:
    """Whether `path` is a directory. A missing path is quietly not one; any other error
    gives a warning. (`Path.is_dir` hides permission errors on some Python versions.)
    """
    try:
        return stat.S_ISDIR(path.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as e:
        warnings.append(f"ignored {_show(root, path)}: {e.strerror}")
        return False


def _listing(root: Path, directory: Path, warnings: list[str]) -> list[Path]:
    """The entries of `directory`, sorted. One that can't be read gets a warning."""
    try:
        return sorted(directory.iterdir())
    except OSError as e:
        warnings.append(f"ignored {_show(root, directory)}: {e.strerror}")
        return []


def _load_feature(root: Path, feature: str, warnings: list[str]) -> list[Ticket]:
    issues = root / feature / "issues"
    by_number: dict[int, list[tuple[Path, str, str]]] = {}
    for path in _listing(root, issues, warnings):
        if path.suffix != ".md" or _is_dir(path, root, warnings):
            continue
        match = _TICKET_FILE.fullmatch(path.name)
        if match:
            by_number.setdefault(int(match[1]), []).append((path, match[1], match[2]))
        else:
            warnings.append(f"ignored {_show(root, path)}: the name isn't <NN>-<slug>.md")
    parsed = []
    for number, files in by_number.items():
        if len(files) > 1:
            names = ", ".join(_show(root, path) for path, _, _ in files)
            warnings.append(f"ignored {names}: they share the number {number}")
            continue
        path, number_text, slug = files[0]
        body = _read(root, path, warnings)
        if body is not None:
            parsed.append((path, number_text, slug, body))
    ids = {int(number_text): f"{feature}/{number_text}" for _, number_text, _, _ in parsed}
    tickets = []
    for path, number_text, slug, body in parsed:
        ticket_id = f"{feature}/{number_text}"
        lines = _lines(body)
        blocked_by: list[str] = []
        for ref in _references(_blocked_by_text(lines)):
            blocker = ids.get(int(ref), f"{feature}/{ref}")
            if blocker not in blocked_by:
                blocked_by.append(blocker)
                if int(ref) not in ids:
                    warnings.append(f"{ticket_id} is blocked by {blocker}, which doesn't exist")
        seams = "\n\n".join(
            "\n".join(section).strip() for _, section in _heading_sections(lines, "seam")
        ).strip()
        tickets.append(
            Ticket(
                ticket_id,
                feature,
                number_text,
                slug,
                _title(lines, number_text, slug),
                path,
                body,
                seams,
                tuple(blocked_by),
                _label(lines, _AGENT_LABEL),
                _label(lines, _NEEDS_LABEL),
            )
        )
    return tickets


def _label(lines: list[_Line], label: re.Pattern[str]) -> str | None:
    """The name on the first `Agent:` or `Needs:` label line, outside code and front matter."""
    for line in lines:
        if not line.literal and not line.level and (match := label.fullmatch(line.text)):
            return match[1].lower()
    return None


def _read(root: Path, path: Path, warnings: list[str]) -> str | None:
    try:
        data = path.read_bytes()
    except OSError as e:
        warnings.append(f"ignored {_show(root, path)}: {e.strerror}")
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        warnings.append(f"{_show(root, path)} isn't valid UTF-8; bad bytes were replaced")
        return data.decode("utf-8", errors="replace")


def _lines(text: str) -> list[_Line]:
    """Classify each line, so headings and labels in front matter or code fences don't count."""
    raw = text.splitlines()
    literal_until = 0
    if raw and raw[0].strip() == "---":
        closing = next((i for i in range(1, len(raw)) if raw[i].strip() in ("---", "...")), None)
        if closing is not None:
            literal_until = closing + 1
    lines, fence = [], ""
    for i, line in enumerate(raw):
        if i < literal_until:
            lines.append(_Line(line, 0, "", True))
        elif fence:
            if re.fullmatch(rf" {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*", line):
                fence = ""
            lines.append(_Line(line, 0, "", True))
        elif match := _FENCE.match(line):
            fence = match[1]
            lines.append(_Line(line, 0, "", True))
        elif match := _HEADING.fullmatch(line):
            lines.append(_Line(line, len(match[1]), (match[2] or "").strip(), False))
        else:
            lines.append(_Line(line, 0, "", False))
    return lines


def _title(lines: list[_Line], number: str, slug: str) -> str:
    """The first `# ` heading, without a leading copy of the file's number."""
    heading = next((line.heading for line in lines if line.level == 1), "")
    match = _TITLE_NUMBER.fullmatch(heading)
    if match and int(match[1]) == int(number):
        heading = match[2].strip()
    return heading or slug.replace("-", " ")


def _heading_sections(lines: list[_Line], word: str) -> list[tuple[str, list[str]]]:
    """Each section whose heading contains `word`, up to the next heading at its level or above."""
    sections, i = [], 0
    while i < len(lines):
        line = lines[i]
        if line.level and word in line.heading.lower():
            end = i + 1
            while end < len(lines) and not (lines[end].level and lines[end].level <= line.level):
                end += 1
            sections.append((line.heading, [entry.text for entry in lines[i + 1 : end]]))
            i = end
        else:
            i += 1
    return sections


def _label_sections(lines: list[_Line]) -> list[str]:
    """The text after each `Blocked by:` label, to the end of its paragraph (SPEC §6.1)."""
    sections = []
    for i, line in enumerate(lines):
        match = None if line.literal or line.level else _BLOCKED_LABEL.fullmatch(line.text)
        if not match:
            continue
        parts, end = [match[1]], i + 1
        if not match[1].strip(" \t*_"):  # nothing after the label: take the next paragraph
            while end < len(lines) and not lines[end].text.strip() and not lines[end].literal:
                end += 1
        while end < len(lines):
            line_after = lines[end]
            if (
                line_after.level
                or line_after.literal
                or not line_after.text.strip()
                or _BOLD_LABEL.match(line_after.text)
                or _BLOCKED_LABEL.fullmatch(line_after.text)
            ):
                break
            parts.append(line_after.text)
            end += 1
        sections.append("\n".join(parts))
    return sections


def _blocked_by_text(lines: list[_Line]) -> str:
    heading_form = [
        "\n".join([heading, *body]) for heading, body in _heading_sections(lines, "blocked by")
    ]
    return "\n".join(heading_form + _label_sections(lines))


def _references(text: str) -> list[str]:
    """The ticket numbers a blocked-by section names, in the order they appear."""
    found = [(m.start(), m[1]) for m in _LINK_EDGE.finditer(text)]
    found += [(m.start(1), m[1]) for m in _BARE_EDGE.finditer(text)]
    return [number for _, number in sorted(found)]


def _find_cycles(graph: dict[str, list[str]], order: list[str]) -> tuple[tuple[str, ...], ...]:
    """Each cycle once, rotated to start at its lowest ticket (SPEC §6.1 step 4).

    Depth-first search with colours finds most of them. A ticket that can reach itself but
    sits on none of those then gets the shortest cycle through it, so every ticket in a
    cycle appears in a reported one.
    """
    rank = {ticket_id: i for i, ticket_id in enumerate(order)}
    cycles: list[tuple[str, ...]] = []

    def report(cycle: list[str]) -> None:
        low = min(range(len(cycle)), key=lambda k: rank[cycle[k]])
        rotated = tuple(cycle[low:] + cycle[:low])
        if rotated not in cycles:
            cycles.append(rotated)

    colour = dict.fromkeys(graph, 0)  # 0 unvisited, 1 on the current path, 2 finished
    for start in order:
        if colour[start]:
            continue
        colour[start] = 1
        path, pending = [start], [iter(graph[start])]
        while pending:
            nxt = next(pending[-1], None)
            if nxt is None:
                colour[path.pop()] = 2
                pending.pop()
            elif colour[nxt] == 0:
                colour[nxt] = 1
                path.append(nxt)
                pending.append(iter(graph[nxt]))
            elif colour[nxt] == 1:
                report(path[path.index(nxt) :])
    for start in order:
        if not any(start in cycle for cycle in cycles) and (cycle := _shortest_cycle(graph, start)):
            report(cycle)
    return tuple(cycles)


def _shortest_cycle(graph: dict[str, list[str]], start: str) -> list[str] | None:
    """The shortest path from `start` through its blockers back to itself, if there is one."""
    parents: dict[str, str] = {}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        for nxt in graph[node]:
            if nxt == start:
                cycle = [node]
                while cycle[-1] != start:
                    cycle.append(parents[cycle[-1]])
                return cycle[::-1]
            if nxt not in parents:
                parents[nxt] = node
                queue.append(nxt)
    return None
