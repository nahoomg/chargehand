"""Tickets, blocking edges, cycles, derived states and the frontier (SPEC §4.4, §6.1)."""

import json
import os
import re
import shutil
from pathlib import Path

import pytest
from support import copy_toyrepo, make_repo, run_cli, write

from chargehand import state, tickets
from chargehand.errors import NotFoundError, UsageError
from chargehand.paths import Repo
from chargehand.tickets import RunSummary

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "tickets"


def run(ticket: str, state: str, reason: str | None = None, attempt: int = 1) -> RunSummary:
    feature, number = ticket.split("/")
    return RunSummary(f"{feature}-{number}-a{attempt}", ticket, state, reason, attempt)


def states(board, runs=(), done=(), max_attempts=2) -> dict[str, str]:
    return {tid: s.state for tid, s in tickets.derive(board, runs, done, max_attempts).items()}


def one_ticket(tmp_path: Path, text: str, name: str = "06-add-sub.md"):
    """Load a feature `f` holding siblings 01-a.md to 05-e.md, plus `name` with `text`."""
    root = tmp_path / "tickets"
    siblings = {f"f/issues/0{n}-{c}.md": f"# {c}\n" for n, c in enumerate("abcde", 1)}
    write(root, {**siblings, f"f/issues/{name}": text})
    board = tickets.load(root)
    number = int(name.split("-")[0])
    return board.find("f", number), board


def test_ac1_1_parses_ticket_files():
    root = FIXTURES / "basic"
    board = tickets.load(root)
    assert [t.id for t in board.tickets] == ["calc/01", "calc/02", "calc/03", "calc/04", "web/01"]
    by_id = {t.id: t for t in board.tickets}
    assert by_id["calc/01"].title == "Add sub"  # "# 01: Add sub", without the number
    assert by_id["calc/02"].title == "Add mul"
    assert by_id["calc/03"].title == "Add div"  # "# 03 - Add div"
    assert by_id["calc/04"].title == "docs"  # no heading: the slug
    assert by_id["web/01"].title == "Landing page"
    for ticket in board.tickets:
        assert ticket.body == ticket.path.read_text()
    mul = by_id["calc/02"]
    assert (mul.feature, mul.number, mul.slug) == ("calc", "02", "add-mul")
    assert mul.path == root / "calc" / "issues" / "02-add-mul.md"
    assert mul.seams == "- `calc.mul(a, b)`, called from `tests/test_calc.py`"
    assert "ignored basic/calc/issues/notes.md: the name isn't <NN>-<slug>.md" in board.warnings
    assert not any("README.txt" in w or "drafts" in w for w in board.warnings)


@pytest.mark.parametrize(
    ("text", "title"),
    [
        ("# 06: Add sub\n", "Add sub"),
        ("# 6) Add sub\n", "Add sub"),
        ("# 02: Other ticket\n", "02: Other ticket"),
        ("# Add sub ##\n", "Add sub"),
        ("## Not the title\n\n# The title\n", "The title"),
        ("#Not a heading\n", "add sub"),
        ("---\ntitle: x\n# not a heading\n---\nBody\n", "add sub"),
        ("```\n# in a fence\n```\n", "add sub"),
        ("Body only\n", "add sub"),
    ],
)
def test_ac1_1_titles(tmp_path, text, title):
    ticket, _ = one_ticket(tmp_path, text)
    assert ticket.title == title


@pytest.mark.parametrize(
    ("text", "blockers"),
    [
        ("**Blocked by:** 01, 02\n", ["01", "02"]),
        ("**Blocked by**: 03\n", ["03"]),
        ("Blocked by: #01 and #3\n", ["01"]),
        ("BLOCKED BY: 05\n", ["05"]),
        ("* Blocked by: 04\n", ["04"]),
        ("- **Blocked by:** [A](./01-a.md), [B](02-b.md)\n", ["01", "02"]),
        ("### BLOCKED BY\n\n- 03-c\n- 01\n", ["03", "01"]),
        ("## Blocked by 03\n", ["03"]),
        ("**Blocked by:**\n\n- 02 (B)\n- 04 (D)\n\nLater: 05\n", ["02", "04"]),
        ("**Blocked by:** 01\nand 02\n\n03\n", ["01", "02"]),
        ("**Blocked by:** 01\n**Status:** 02\n", ["01"]),
        ("## Blocked by\n01\n### Detail\n02\n## Next\n03\n", ["01", "02"]),
        ("**Blocked by:** None (can start immediately)\n", []),
        ("Blocked by: none\n", []),
        ("**Blocked by:** settled on 2026-12-05, unlike 1234\n", []),
        ("Blocked by: 1\n", []),
        ("Not blocked by: 01\n", []),
        ("```\n**Blocked by:** 01\n## Blocked by\n02\n```\n", []),
        ("---\nBlocked by: 01\n---\n", []),
        ("**Blocked by:** 01, 01-a, [A](./01-a.md), #01\n", ["01"]),
        ("**Blocked by:** 001\n", ["01"]),
    ],
)
def test_ac1_2_blocked_by_edges(tmp_path, text, blockers):
    ticket, board = one_ticket(tmp_path, text)
    assert ticket.blocked_by == tuple(f"f/{n}" for n in blockers)
    assert board.warnings == ()


def test_ac1_2_edges_in_the_fixture():
    board = tickets.load(FIXTURES / "basic")
    blocked_by = {t.id: t.blocked_by for t in board.tickets}
    assert blocked_by == {
        "calc/01": (),
        "calc/02": ("calc/01",),
        "calc/03": ("calc/01", "calc/02"),  # not 04 (fenced), 1234, the date, or 05 (next section)
        "calc/04": ("calc/09",),
        "web/01": (),
    }
    assert "calc/04 is blocked by calc/09, which doesn't exist" in board.warnings


def test_ac1_2_missing_blocker_warns_and_never_unblocks(tmp_path):
    ticket, board = one_ticket(tmp_path, "**Blocked by:** 09, 01\n")
    assert ticket.blocked_by == ("f/09", "f/01")
    assert board.warnings == ("f/06 is blocked by f/09, which doesn't exist",)
    status = tickets.derive(board, [], ["f/01", "f/09"], 2)["f/06"]
    assert (status.state, status.waiting_on) == ("blocked", ("f/09",))


def test_ac1_3_ready_rules():
    board = tickets.load(FIXTURES / "basic")
    assert states(board) == {
        "calc/01": "ready",
        "calc/02": "blocked",
        "calc/03": "blocked",
        "calc/04": "blocked",
        "web/01": "ready",
    }
    by_mark = tickets.derive(board, [], ["calc/01"], 2)
    by_merge = tickets.derive(board, [run("calc/01", "integrated")], [], 2)
    for derived in (by_mark, by_merge):
        assert derived["calc/01"].state == "done"
        assert derived["calc/02"].state == "ready"
        assert derived["calc/03"].waiting_on == ("calc/02",)
        assert derived["calc/04"].waiting_on == ("calc/09",)
        assert [t.id for t in tickets.frontier(derived)] == ["calc/02", "web/01"]


@pytest.mark.parametrize(
    ("runs", "state"),
    [
        ([], "ready"),
        ([run("calc/01", "preparing")], "active"),
        ([run("calc/01", "running")], "active"),
        ([run("calc/01", "gating")], "active"),
        ([run("calc/01", "review")], "review"),
        ([run("calc/01", "integrated")], "done"),
        ([run("calc/01", "failed", "gate_failed")], "ready"),
        (
            [run("calc/01", "failed", "gate_failed"), run("calc/01", "changes_requested", None, 2)],
            "exhausted",
        ),
        ([run("calc/01", "conflict"), run("calc/01", "failed", "stall", 2)], "exhausted"),
        (
            [
                run("calc/01", "failed", "quota"),
                run("calc/01", "failed", "auth", 2),
                run("calc/01", "failed", "supervisor_lost", 3),
                run("calc/01", "canceled", None, 4),
                run("calc/01", "failed", "worker_error", 5),
            ],
            "ready",
        ),
        ([run("calc/01", "failed", "blocked"), run("calc/01", "review", None, 2)], "review"),
        (
            [
                run("calc/01", "failed", "timeout"),
                run("calc/01", "failed", "setup_failed", 2),
                run("calc/01", "running", None, 3),
            ],
            "active",
        ),
    ],
)
def test_ac1_3_ticket_states(runs, state):
    board = tickets.load(FIXTURES / "basic")
    assert states(board, runs)["calc/01"] == state


def test_ac1_3_done_comes_before_every_other_state():
    board = tickets.load(FIXTURES / "basic")
    assert states(board, [run("calc/01", "running")], ["calc/01"])["calc/01"] == "done"


def test_frontier_sorts_by_feature_then_number(tmp_path):
    root = tmp_path / "tickets"
    write(
        root, {f"{f}/issues/{n}-x.md": "# x\n" for f in ("web", "api") for n in ("10", "02", "100")}
    )
    board = tickets.load(root)
    expected = ["api/02", "api/10", "api/100", "web/02", "web/10", "web/100"]
    assert [t.id for t in tickets.frontier(tickets.derive(board, [], [], 2))] == expected


def test_ac1_4_cycles_never_ready():
    board = tickets.load(FIXTURES / "cycle")
    # The DFS finds the first three. 07 is on none of them but reaches itself through 06, 04
    # and 05, so the shortest cycle through it is reported too.
    assert board.cycles == (
        ("loop/01", "loop/02"),
        ("loop/03",),
        ("loop/04", "loop/05", "loop/06"),
        ("loop/04", "loop/05", "loop/07", "loop/06"),
    )
    assert board.in_cycle == {f"loop/0{n}" for n in range(1, 8)}
    assert set(states(board).values()) == {"blocked"}

    derived = tickets.derive(board, [], ["loop/02", "loop/06"], 2)
    for ticket_id in ("loop/01", "loop/07"):
        assert derived[ticket_id].state == "blocked"
        assert derived[ticket_id].waiting_on == ()
        assert derived[ticket_id].in_cycle
    assert not derived["loop/08"].in_cycle
    assert derived["loop/08"].waiting_on == ("loop/01",)
    assert tickets.frontier(derived) == []


def test_ac1_4_cycles_reported_by_the_cli(tmp_path, capsys):
    repo = make_repo(tmp_path / "repo")
    shutil.copytree(FIXTURES / "cycle", repo / ".scratch")
    expected = [
        ["loop/01", "loop/02"],
        ["loop/03"],
        ["loop/04", "loop/05", "loop/06"],
        ["loop/04", "loop/05", "loop/07", "loop/06"],
    ]
    warnings = [
        f"chargehand: warning: dependency cycle: {' -> '.join([*cycle, cycle[0]])}"
        for cycle in expected
    ]
    code, out, err = run_cli(capsys, "--repo", repo, "--json", "tickets")
    assert (code, json.loads(out)["cycles"], err.splitlines()) == (0, expected, warnings)
    assert run_cli(capsys, "--repo", repo, "frontier") == (0, "", "\n".join(warnings) + "\n")
    code, out, _ = run_cli(capsys, "--repo", repo, "tickets")
    assert "loop/07  blocked  G (waiting on loop/06; in a dependency cycle)" in out.splitlines()


def test_tickets_sharing_a_number_are_skipped(tmp_path):
    root = tmp_path / "tickets"
    files = {"01-a.md": "# A\n", "001-b.md": "# B\n", "02-c.md": "**Blocked by:** 01\n"}
    write(root / "calc" / "issues", files)
    board = tickets.load(root)
    assert [t.id for t in board.tickets] == ["calc/02"]
    assert board.tickets[0].blocked_by == ("calc/01",)
    assert board.warnings == (
        "ignored tickets/calc/issues/001-b.md, tickets/calc/issues/01-a.md: "
        "they share the number 1",
        "calc/02 is blocked by calc/01, which doesn't exist",
    )


def test_bad_ticket_files_warn_instead_of_failing(tmp_path):
    root = tmp_path / "tickets"
    issues = root / "calc" / "issues"
    issues.mkdir(parents=True)
    (issues / "01-a.md").write_bytes(b"# A \xff\n\n**Blocked by:** none\n")
    (issues / "02-b.md").symlink_to(tmp_path / "missing.md")
    (issues / "03-c.md").mkdir()
    board = tickets.load(root)
    assert [(t.id, t.title) for t in board.tickets] == [("calc/01", "A �")]
    assert board.warnings == (
        "tickets/calc/issues/01-a.md isn't valid UTF-8; bad bytes were replaced",
        "ignored tickets/calc/issues/02-b.md: No such file or directory",
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads unreadable directories")
@pytest.mark.parametrize(
    ("locked", "warning"),
    [
        ("other/issues", "ignored tickets/other/issues: Permission denied"),
        ("other", "ignored tickets/other/issues: Permission denied"),
    ],
)
def test_unreadable_directories_warn_instead_of_failing(tmp_path, locked, warning):
    root = tmp_path / "tickets"
    write(root, {"ok/issues/01-a.md": "# A\n", "other/issues/01-b.md": "# B\n"})
    (root / locked).chmod(0)
    try:
        board = tickets.load(root)
        assert [t.id for t in board.tickets] == ["ok/01"]
        assert board.warnings == (warning,)
        assert tickets.load(root, "other").warnings == (warning,)
        (root / locked).chmod(0o755)
        root.chmod(0)
        assert tickets.load(root).warnings == ("ignored tickets: Permission denied",)
    finally:
        root.chmod(0o755)
        (root / locked).chmod(0o755)


def test_bad_feature_names_are_ignored_with_a_warning(tmp_path):
    root = tmp_path / "tickets"
    write(root, {"Bad Name/issues/01-a.md": "# A\n", "ok/issues/01-a.md": "# A\n"})
    board = tickets.load(root)
    assert [t.id for t in board.tickets] == ["ok/01"]
    assert board.warnings == ("ignored tickets/Bad Name: not a feature name",)


def test_one_feature_or_none(tmp_path):
    board = tickets.load(FIXTURES / "basic", "web")
    assert [t.id for t in board.tickets] == ["web/01"]
    assert board.warnings == ()
    missing = tickets.load(tmp_path / "none")
    assert missing.tickets == ()
    assert missing.warnings == (f"no tickets: {tmp_path / 'none'} is missing",)
    with pytest.raises(NotFoundError, match="no feature 'calc'"):
        tickets.load(tmp_path, "calc")
    with pytest.raises(UsageError, match="not a feature name"):
        tickets.load(tmp_path, "../etc")


def test_find_matches_numbers_by_value():
    board = tickets.load(FIXTURES / "basic")
    assert board.find("calc", 1).id == "calc/01"
    assert board.find("calc", 9) is None
    assert board.get("web/01").title == "Landing page"


@pytest.mark.parametrize(
    ("arg", "feature", "expected"),
    [
        ("calc/01", None, ("calc", 1)),
        ("calc/1", None, ("calc", 1)),
        ("03", "calc", ("calc", 3)),
        ("calc/03", "calc", ("calc", 3)),
    ],
)
def test_ticket_arguments(arg, feature, expected):
    assert tickets.parse_ticket_arg(arg, feature) == expected


@pytest.mark.parametrize(
    ("arg", "feature", "message"),
    [
        ("01", None, "name the feature"),
        ("calc/01", "web", "isn't in feature web"),
        ("calc", None, "not a ticket"),
        ("calc/01-add", None, "not a ticket"),
        ("../01", None, "not a ticket"),
    ],
)
def test_bad_ticket_arguments(arg, feature, message):
    with pytest.raises(UsageError, match=message):
        tickets.parse_ticket_arg(arg, feature)


def test_ac1_5_mark_done(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy")
    assert run_cli(capsys, "--repo", toy, "frontier") == (0, "calc/01\n", "")
    assert run_cli(capsys, "--repo", toy, "mark-done", "calc/01") == (
        0,
        "calc/01 marked done\n",
        "",
    )
    assert run_cli(capsys, "--repo", toy, "frontier") == (0, "calc/02\ncalc/03\n", "")
    done = state.load_done(Repo.discover(toy))
    assert list(done) == ["calc/01"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", done["calc/01"]["at"])
    assert run_cli(capsys, "--repo", toy, "mark-done", "1", "--feature", "calc") == (
        0,
        "calc/01 was already marked done\n",
        "",
    )
    assert run_cli(capsys, "--repo", toy, "mark-done", "calc/09") == (
        1,
        "",
        "chargehand: no ticket calc/09\n",
    )
    code, out, _ = run_cli(capsys, "--repo", toy, "--json", "tickets")
    assert code == 0
    states_by_id = {t["ticket"]: t["state"] for t in json.loads(out)["tickets"]}
    assert states_by_id == {"calc/01": "done", "calc/02": "ready", "calc/03": "ready"}


@pytest.mark.parametrize(
    ("line", "agent"),
    [
        ("Agent: codex", "codex"),
        ("**Agent:** Codex", "codex"),
        ("- agent: `claude`", "claude"),
        ("__Agent__: my-agent", "my-agent"),
        ("Agent: codex handles the parser", None),  # prose, not a label
        ("```\nAgent: codex\n```", None),
        ("## Agent: codex", None),
    ],
)
def test_ac10_2_agent_label(tmp_path, line, agent):
    root = tmp_path / ".scratch"
    write(root, {"calc/issues/01-add-sub.md": f"# 01: Add sub\n\n{line}\n\nDo it.\n"})
    assert tickets.load(root).get("calc/01").agent == agent


@pytest.mark.parametrize(
    ("line", "skill"),
    [
        ("Needs: image", "image"),
        ("**Needs:** Research", "research"),
        ("- needs: `review`", "review"),
        ("Needs: an image of the logo", None),  # prose, not a label
        ("```\nNeeds: image\n```", None),
    ],
)
def test_ac11_1_needs_label(tmp_path, line, skill):
    root = tmp_path / ".scratch"
    write(root, {"calc/issues/01-add-sub.md": f"# 01: Add sub\n\nAgent: codex\n{line}\n\nDo.\n"})
    ticket = tickets.load(root).get("calc/01")
    assert (ticket.agent, ticket.needs) == ("codex", skill)
