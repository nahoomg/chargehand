"""dispatch: its run, its refusals, and the user's checkout (SPEC §6.2, AC2.1 to AC2.3)."""

import json
import os
import re

import pytest
from support import (
    commit,
    copy_toyrepo,
    fake_agent,
    git,
    install_hook,
    run_cli,
    set_config,
    snapshot,
    start_run,
    wait_for,
    write,
)

from chargehand import brief, config, cooldown, gitx, paths, proc, state, workspace
from chargehand.errors import ChargehandError
from chargehand.paths import Repo

TICKET_01 = ".scratch/calc/issues/01-add-sub.md"


@pytest.fixture
def toy(tmp_path, parked):
    """The toy repo, where dispatch starts a stand-in supervisor so runs stay preparing."""
    return copy_toyrepo(tmp_path / "toy repo")


def dispatch(capsys, toy, *args):
    code, out, err = run_cli(capsys, "--repo", toy, "dispatch", *args)
    assert code == 0, err
    return out.strip()


def to_review(repo: Repo, run_id: str) -> None:
    for step in ("running", "gating", "review"):
        state.transition(repo, run_id, step)


def test_ac2_1_dispatch_creates_run(toy, capsys, parked):
    main = git(toy, "rev-parse", "main").strip()
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01") == (0, "calc-01-a1\n", "")

    repo = Repo.discover(toy)
    run_dir = repo.run_dir("calc-01-a1")
    assert (run_dir / ".chargehand-run").read_text() == "calc-01-a1\n"
    run = state.read_run(run_dir)
    assert run.state == "preparing"
    assert (run.ticket, run.feature, run.attempt, run.ticket_path) == (
        "calc/01",
        "calc",
        1,
        TICKET_01,
    )
    assert (run.base_sha, run.branch) == (main, "crew/calc-01-a1")
    assert run.integration_branch == "crew/integration/calc"
    assert run.run_ref == "refs/chargehand/runs/calc-01-a1"
    # dispatch records the sandbox mode it chose (AC7.3); the toy repo sets scoped.
    assert (run.auth, run.model, run.sandbox, run.worker_pgid) == ("account", "", "scoped", None)
    assert run.supervisor_pid == parked[0]  # started, and recorded before the lock was released
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", run.created_at)

    assert gitx.rev_parse(toy, "refs/heads/crew/integration/calc") == main
    ws = run_dir / "ws"
    assert git(ws, "symbolic-ref", "--short", "HEAD").strip() == "crew/calc-01-a1"
    assert git(ws, "rev-parse", "HEAD").strip() == main
    assert git(ws, "remote", "get-url", "--push", "origin").strip() == "DISABLED"
    assert git(ws, "config", "--local", "user.name").strip() == "Test User"
    assert git(ws, "config", "--local", "user.email").strip() == "test@example.com"

    defaults = config.parse("")
    assert (run_dir / "brief.md").read_text() == brief.render(
        ws=ws,
        ticket="calc/01",
        title="Add sub",
        ticket_body=(toy / TICKET_01).read_text(),
        seams="- `calc.sub(a, b)`, tested from `tests/test_calc.py`",
        note="",
        feedback="",
        verify_commands=["python -m pytest -q"],
        run_id="calc-01-a1",
        forbidden_paths=defaults.limits.forbidden_paths,
        max_lines=defaults.limits.max_lines,
    )
    assert json.loads((run_dir / "schema.json").read_text()) == brief.SCHEMA
    assert not (run_dir / "note.md").exists()

    code, out, _ = run_cli(capsys, "--repo", toy, "status")
    assert code == 0
    assert re.fullmatch(
        r"RUN +TICKET +AGENT +STATE +REASON +GATES +AGE\n"
        r"calc-01-a1 +calc/01 +agy +preparing +- +- +\d+s\n"
        r"\nAGENT +KIND +SKILLS +ACTIVE +FREE +COOLDOWN\n"
        r"agy +agy +code +1 +1/2 +-\n"
        r"slots_free: 1\ncooldown_until: -\n",
        out,
    )


def test_ac2_1_dispatch_starts_at_the_integration_head(toy, capsys):
    git(toy, "switch", "-q", "-c", "work")
    ahead = commit(toy, {"calc.py": "def add(a, b):\n    return b + a\n"}, "earlier merge")
    git(toy, "switch", "-q", "main")
    gitx.update_ref(toy, "refs/heads/crew/integration/calc", ahead, "")
    assert dispatch(capsys, toy, "calc/01") == "calc-01-a1"
    run_dir = Repo.discover(toy).run_dir("calc-01-a1")
    assert state.read_run(run_dir).base_sha == ahead
    assert git(run_dir / "ws", "rev-parse", "HEAD").strip() == ahead


def test_ac2_1_note_and_newest_feedback_reach_the_brief(toy, tmp_path, capsys):
    repo = Repo.discover(toy)
    assert dispatch(capsys, toy, "calc/01") == "calc-01-a1"
    state.transition(repo, "calc-01-a1", "failed", reason="gate_failed")
    (repo.run_dir("calc-01-a1") / "feedback.md").write_text("The scope gate failed.\n")
    note = tmp_path / "note.md"
    note.write_text("Name the function sub.\n")

    assert dispatch(capsys, toy, "01", "--feature", "calc", "--note-file", note) == "calc-01-a2"
    run_dir = repo.run_dir("calc-01-a2")
    assert (run_dir / "note.md").read_text() == "Name the function sub.\n"
    text = (run_dir / "brief.md").read_text()
    assert "## Notes from the lead\nName the function sub.\n\n" in text
    assert "## Feedback from the previous attempt\nThe scope gate failed.\n\n" in text
    assert state.read_run(run_dir).attempt == 2


def make_cycle(toy, tmp_path, capsys):
    write(
        toy / ".scratch" / "calc" / "issues",
        {"04-a.md": "**Blocked by:** 05\n", "05-b.md": "**Blocked by:** 04\n"},
    )
    return ["calc/04"], "calc/04 is blocked by calc/05 and in a dependency cycle"


def make_blocked(toy, tmp_path, capsys):
    return ["calc/02"], "calc/02 is blocked by calc/01"


def make_done(toy, tmp_path, capsys):
    assert run_cli(capsys, "--repo", toy, "mark-done", "calc/01")[0] == 0
    return ["calc/01"], "calc/01 is already done"


def make_active(toy, tmp_path, capsys):
    dispatch(capsys, toy, "calc/01")
    return ["calc/01"], "calc/01 already has an active run: calc-01-a1"


def make_review(toy, tmp_path, capsys):
    dispatch(capsys, toy, "calc/01")
    to_review(Repo.discover(toy), "calc-01-a1")
    return ["calc/01"], "calc/01 has a run waiting in review: calc-01-a1"


def make_exhausted(toy, tmp_path, capsys):
    repo = Repo.discover(toy)
    for attempt, reason in ((1, "gate_failed"), (2, "stall")):
        dispatch(capsys, toy, "calc/01")
        state.transition(repo, f"calc-01-a{attempt}", "failed", reason=reason)
    return ["calc/01"], "calc/01 has no attempts left (2 of 2)"


def make_slots_full(toy, tmp_path, capsys):
    (toy / "chargehand.toml").write_text(
        '[worker]\nmax_parallel = 1\n[verify]\ncommands = ["true"]\n'
    )
    dispatch(capsys, toy, "calc/01")
    run_cli(capsys, "--repo", toy, "mark-done", "calc/01")
    return ["calc/02"], (
        "no free slot for agy: its max_parallel is 1 and these runs of it are active: calc-01-a1"
    )


def make_overall_cap_full(toy, tmp_path, capsys):
    set_config(toy, agents={"max_parallel": 1})
    dispatch(capsys, toy, "calc/01")
    run_cli(capsys, "--repo", toy, "mark-done", "calc/01")
    return ["calc/02"], (
        "no free slot: [agents] max_parallel is 1 and these runs are active: calc-01-a1"
    )


def make_unknown_label(toy, tmp_path, capsys):
    ticket = toy / TICKET_01
    ticket.write_text(ticket.read_text() + "\n**Agent:** nosuch\n")
    return ["calc/01"], "calc/01 names agent 'nosuch', which chargehand.toml doesn't have"


def make_codex_scoped(toy, tmp_path, capsys):
    set_config(toy, agents=fake_agent("codex"))
    return ["calc/01"], (
        "codex is a codex agent, which needs bwrap mode, but the mode is scoped "
        '([sandbox] mode = "scoped")'
    )


def make_cooldown(toy, tmp_path, capsys):
    ends = cooldown.start(Repo.discover(toy), "Resets in 1h0m0s")
    return ["calc/01"], f"a quota cooldown for agy runs until {ends}"


def make_checked_out(toy, tmp_path, capsys):
    main = git(toy, "rev-parse", "main").strip()
    gitx.update_ref(toy, "refs/heads/crew/integration/calc", main, "")
    git(toy, "worktree", "add", "-q", str(tmp_path / "int tree"), "crew/integration/calc")
    return ["calc/01"], (
        f"crew/integration/calc is checked out in {tmp_path / 'int tree'}; switch it away first"
    )


REFUSALS = {
    "blocked": make_blocked,
    "cycle": make_cycle,
    "done": make_done,
    "active": make_active,
    "review": make_review,
    "exhausted": make_exhausted,
    "slots_full": make_slots_full,
    "overall_cap_full": make_overall_cap_full,
    "unknown_label": make_unknown_label,
    "codex_scoped": make_codex_scoped,
    "cooldown": make_cooldown,
    "checked_out": make_checked_out,
}


@pytest.mark.parametrize("setup", REFUSALS.values(), ids=REFUSALS.keys())
def test_ac2_2_dispatch_refusals(toy, tmp_path, capsys, setup):
    args, reason = setup(toy, tmp_path, capsys)
    repo = Repo.discover(toy)
    runs_before = sorted(p.name for p in repo.runs_dir.iterdir()) if repo.runs_dir.exists() else []
    assert run_cli(capsys, "--repo", toy, "dispatch", *args) == (4, "", f"chargehand: {reason}\n")
    runs_after = sorted(p.name for p in repo.runs_dir.iterdir()) if repo.runs_dir.exists() else []
    assert runs_after == runs_before


@pytest.mark.parametrize(
    ("args", "code", "message"),
    [
        (["calc/09"], 1, "chargehand: no ticket calc/09\n"),
        (["web/01"], 1, "chargehand: no feature 'web'"),
        (["01"], 2, "chargehand: 01: name the feature, as feature/NN or with --feature\n"),
        (["calc/01", "--feature", "web"], 2, "chargehand: calc/01 isn't in feature web\n"),
        (["calc/01", "--note-file", "/nonexistent/note.md"], 1, "can't read the note file"),
    ],
)
def test_dispatch_rejects_bad_tickets(toy, capsys, args, code, message):
    result, out, err = run_cli(capsys, "--repo", toy, "dispatch", *args)
    assert (result, out) == (code, "")
    assert err.startswith(message) if message.startswith("chargehand") else message in err
    assert not Repo.discover(toy).runs_dir.exists()


def test_dispatch_failure_leaves_no_run(toy, capsys, monkeypatch):
    def broken_clone(*args, **kwargs):
        raise ChargehandError("clone failed: disk full")

    # monkeypatch.context(), not monkeypatch.undo(): undo would also drop isolated_env.
    with monkeypatch.context() as patch:
        patch.setattr(workspace, "create", broken_clone)
        assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01") == (
            1,
            "",
            "chargehand: clone failed: disk full\n",
        )
    repo = Repo.discover(toy)
    assert list(repo.runs_dir.iterdir()) == []
    assert dispatch(capsys, toy, "calc/01") == "calc-01-a1"  # no attempt was spent
    assert repo.state_root.is_relative_to(paths.state_home())


def test_dispatch_reports_a_failed_write_in_one_line(toy, capsys, monkeypatch):
    def disk_full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(state, "write_json", disk_full)
        assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01") == (
            1,
            "",
            "chargehand: No space left on device\n",
        )
    repo = Repo.discover(toy)
    assert list(repo.runs_dir.iterdir()) == []
    assert dispatch(capsys, toy, "calc/01") == "calc-01-a1"


def test_dispatch_refuses_a_bwrap_whose_probe_fails(toy, capsys, tmp_path, monkeypatch):
    # Phase 4 replaced Phase 2's blanket refusal: bwrap runs, but never without its sandbox.
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "bwrap").write_text("#!/bin/sh\necho 'no user namespaces' >&2\nexit 1\n")
    (broken / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", f"{broken}{os.pathsep}{os.environ['PATH']}")
    set_config(toy, sandbox={"mode": "bwrap"})
    code, out, err = run_cli(capsys, "--repo", toy, "dispatch", "calc/01")
    assert (code, out) == (1, "")
    assert err.startswith(
        'chargehand: [sandbox] mode = "bwrap", but its probe failed: `true` exited 1'
    )
    assert "no user namespaces" in err
    assert not Repo.discover(toy).runs_dir.exists()


def test_dispatch_kills_the_supervisor_when_its_pid_cant_be_recorded(toy, capsys, parked):
    def broken_record(*args, **kwargs):
        raise OSError(28, "No space left on device")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(state, "record", broken_record)
        assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01") == (
            1,
            "",
            "chargehand: No space left on device\n",
        )
    assert len(parked) == 1
    assert not proc.alive(parked[0])
    assert list(Repo.discover(toy).runs_dir.iterdir()) == []


def test_ac2_3_user_checkout_untouched(tmp_path, capsys, checkout_snapshot):
    # Real supervisors here: their fetch back writes a run ref in this repository.
    toy = copy_toyrepo(tmp_path / "toy repo")
    # A busy checkout: a stash, a hook, local config, more refs, and staged, unstaged
    # and untracked changes.
    git(toy, "config", "--local", "chargehand.test", "kept")
    git(toy, "branch", "feature-x")
    git(toy, "tag", "v0")
    (toy / "calc.py").write_text("def add(a, b):\n    return a + b  # stashed\n")
    git(toy, "stash", "-q")
    install_hook(toy / ".git" / "hooks", "reference-transaction", tmp_path / "hook-ran")
    (toy / "tests" / "test_calc.py").write_text("# staged\n")
    git(toy, "add", "tests/test_calc.py")
    (toy / "calc.py").write_text("# unstaged\n")
    (toy / "scratch.txt").write_text("untracked\n")
    note = tmp_path / "note.md"
    note.write_text("A note.\n")
    before = checkout_snapshot(toy)

    for args in (["tickets"], ["tickets", "--json"], ["frontier"], ["status"]):
        code, _, err = run_cli(capsys, "--repo", toy, *args)
        assert code == 0, (args, err)
    # calc-01-a1 ends failed with nothing to fetch; calc-02-a1 reaches review with a commit.
    assert start_run(capsys, toy, "calc/01", scenario="crash") == "calc-01-a1"
    wait_for(toy, "calc-01-a1", "failed")
    for args in (["mark-done", "calc/01"], ["status", "--json"]):
        code, _, err = run_cli(capsys, "--repo", toy, *args)
        assert code == 0, (args, err)
    assert start_run(capsys, toy, "calc/02", "--note-file", note) == "calc-02-a1"
    wait_for(toy, "calc-02-a1", "review")
    assert gitx.rev_parse(toy, "refs/chargehand/runs/calc-02-a1")
    for args in (
        ["status", "--json"],
        ["wait", "--all", "calc-01-a1", "calc-02-a1"],
        ["show", "calc-02-a1", "--diff"],
        ["show", "calc-02-a1", "--gates"],
        ["usage"],
        ["clean"],
        ["clean", "--run", "calc-01-a1", "--purge"],
    ):
        code, _, err = run_cli(capsys, "--repo", toy, *args)
        assert code == 0, (args, err)
    assert start_run(capsys, toy, "calc/03", scenario="hang") == "calc-03-a1"
    wait_for(toy, "calc-03-a1", "running", worker_pgid=...)
    assert run_cli(capsys, "--repo", toy, "cancel", "calc-03-a1")[0] == 0

    assert snapshot(toy) == before
    assert not (tmp_path / "hook-ran").exists()
    assert (
        gitx.rev_parse(toy, "refs/heads/crew/integration/calc")
        == git(toy, "rev-parse", "main").strip()
    )


def agents_toy(toy, monkeypatch, **agents):
    """The toy with a claude agent and a command agent besides agy, claude's key set."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")
    table = {
        "claude": {**fake_agent("claude")["claude"]},
        "mine": {**fake_agent("command")["command"]},
    }
    set_config(toy, agents={**table, **agents})


def test_ac10_2_dispatch_picks_the_agent(toy, capsys, monkeypatch):
    agents_toy(toy, monkeypatch)
    ticket = toy / ".scratch/calc/issues/02-add-mul.md"
    ticket.write_text(ticket.read_text() + "\n- Agent: `mine`\n")
    repo = Repo.discover(toy)
    assert dispatch(capsys, toy, "calc/01") == "calc-01-a1"  # no label: the default, agy
    run_cli(capsys, "--repo", toy, "mark-done", "calc/01")
    dispatch(capsys, toy, "calc/02")  # its label
    dispatch(capsys, toy, "calc/03", "--agent", "claude")
    assert [state.read_run(repo.run_dir(r)).agent for r in ("calc-01-a1", "calc-02-a1")] == [
        "agy",
        "mine",
    ]
    run = state.read_run(repo.run_dir("calc-03-a1"))
    assert (run.agent, run.auth) == ("claude", "api_key")
    assert (
        "out/result.json as one JSON object"
        in (repo.run_dir("calc-02-a1") / "brief.md").read_text()
    )
    code, out, err = run_cli(capsys, "--repo", toy, "dispatch", "calc/03", "--agent", "nosuch")
    assert (code, out) == (2, "")
    assert "no agent 'nosuch' in chargehand.toml; its agents: agy, claude, mine" in err


def test_ac10_3_each_agent_has_its_own_slots(toy, capsys, monkeypatch):
    set_config(toy, worker={"max_parallel": 1})
    agents_toy(toy, monkeypatch, claude={**fake_agent("claude")["claude"], "max_parallel": 1})
    dispatch(capsys, toy, "calc/01")
    run_cli(capsys, "--repo", toy, "mark-done", "calc/01")

    def slots():
        _, out, _ = run_cli(capsys, "--repo", toy, "--json", "status")
        return json.loads(out)["slots_free"]

    assert slots() == 1 + 2  # claude's one and mine's two; agy's one is taken
    code, _, err = run_cli(capsys, "--repo", toy, "dispatch", "calc/02", "--agent", "agy")
    assert (code, err) == (
        4,
        "chargehand: no free slot for agy: its max_parallel is 1 and these runs of it are "
        "active: calc-01-a1\n",
    )
    dispatch(capsys, toy, "calc/02", "--agent", "claude")
    assert slots() == 2  # only mine's two are left


def test_ac10_5_dispatch_refuses_a_missing_key(toy, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    set_config(toy, agents=fake_agent("claude"))
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01") == (
        4,
        "",
        "chargehand: claude signs in with an API key, but ANTHROPIC_API_KEY isn't set\n",
    )


@pytest.mark.parametrize("kind", ["codex", "gemini"])
def test_ac10_6_codex_and_gemini_need_bwrap(toy, capsys, kind):
    set_config(toy, agents=fake_agent(kind))
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01") == (
        4,
        "",
        f"chargehand: {kind} is a {kind} agent, which needs bwrap mode, but the mode is "
        '"scoped" ([sandbox] mode = "scoped")\n'.replace('"scoped" (', "scoped ("),
    )


def label(toy, number: str, line: str) -> None:
    """Add a label line to one of the toy's tickets."""
    ticket = next((toy / ".scratch/calc/issues").glob(f"{number}-*.md"))
    ticket.write_text(ticket.read_text() + f"\n{line}\n")


def run_agent(toy, run_id: str) -> str | None:
    return state.read_run(Repo.discover(toy).run_dir(run_id)).agent


def test_ac11_2_dispatch_routes_by_skill_then_free_slot(toy, capsys, monkeypatch):
    set_config(toy, worker={"max_parallel": 1})
    agents_toy(
        toy,
        monkeypatch,
        claude={**fake_agent("claude")["claude"], "skills": ["code", "review"]},
        mine={**fake_agent("command")["command"], "skills": ["image"]},
    )
    assert dispatch(capsys, toy, "calc/01") == "calc-01-a1"
    assert run_agent(toy, "calc-01-a1") == "agy"  # the default agent comes first
    run_cli(capsys, "--repo", toy, "mark-done", "calc/01")
    dispatch(capsys, toy, "calc/02")
    assert run_agent(toy, "calc-02-a1") == "claude"  # agy's one slot is taken
    label(toy, "03", "**Needs:** image")
    dispatch(capsys, toy, "calc/03")
    assert run_agent(toy, "calc-03-a1") == "mine"  # the only agent with the skill


def test_ac11_2_dispatch_refuses_a_skill_no_agent_has(toy, capsys, monkeypatch):
    agents_toy(toy, monkeypatch)
    label(toy, "01", "Needs: research")
    assert run_cli(capsys, "--repo", toy, "dispatch", "calc/01") == (
        4,
        "",
        "chargehand: calc/01 needs the skill 'research', which no agent in chargehand.toml has\n",
    )
    dispatch(capsys, toy, "calc/01", "--agent", "claude")  # --agent still decides


def test_ac11_2_routing_skips_a_cooling_account(toy, capsys, monkeypatch):
    agents_toy(toy, monkeypatch)
    cooldown.start(Repo.discover(toy), "Resets in 1h0m0s", account="agy")
    dispatch(capsys, toy, "calc/01")
    assert run_agent(toy, "calc-01-a1") == "claude"  # agy is free but cooling down


def test_ac11_2_every_agent_with_the_skill_full_refuses(toy, capsys, monkeypatch):
    set_config(toy, worker={"max_parallel": 1})
    agents_toy(
        toy,
        monkeypatch,
        claude={**fake_agent("claude")["claude"], "skills": ["review"]},
        mine={**fake_agent("command")["command"], "skills": ["image"]},
    )
    dispatch(capsys, toy, "calc/01")
    run_cli(capsys, "--repo", toy, "mark-done", "calc/01")
    code, _, err = run_cli(capsys, "--repo", toy, "dispatch", "calc/02")
    assert (code, err) == (
        4,
        "chargehand: no free slot for agy: its max_parallel is 1 and these runs of it are "
        "active: calc-01-a1\n",
    )


def test_ac11_3_status_lists_each_agent(toy, capsys, monkeypatch):
    set_config(toy, worker={"max_parallel": 1})
    agents_toy(toy, monkeypatch, mine={**fake_agent("command")["command"], "skills": ["image"]})
    dispatch(capsys, toy, "calc/01")
    ends = cooldown.start(Repo.discover(toy), "Resets in 1h0m0s", account="claude")
    code, out, _ = run_cli(capsys, "--repo", toy, "--json", "status")
    assert code == 0
    assert json.loads(out)["agents"] == [
        {
            "name": "agy",
            "kind": "agy",
            "skills": ["code"],
            "active": 1,
            "max_parallel": 1,
            "slots_free": 0,
            "cooldown_until": None,
        },
        {
            "name": "claude",
            "kind": "claude",
            "skills": ["code"],
            "active": 0,
            "max_parallel": 2,
            "slots_free": 2,
            "cooldown_until": ends,
        },
        {
            "name": "mine",
            "kind": "command",
            "skills": ["image"],
            "active": 0,
            "max_parallel": 2,
            "slots_free": 2,
            "cooldown_until": None,
        },
    ]
    _, out, _ = run_cli(capsys, "--repo", toy, "status")
    assert re.search(r"AGENT +KIND +SKILLS +ACTIVE +FREE +COOLDOWN\n", out)
    assert re.search(r"agy +agy +code +1 +0/1 +-\n", out)
    assert re.search(rf"claude +claude +code +0 +2/2 +{re.escape(ends)}\n", out)
    assert re.search(r"mine +command +image +0 +2/2 +-\n", out)
