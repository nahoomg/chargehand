"""Watch `chargehand ui` with no agent: a simulated feature runs on four agents.

    uv run python scripts/ui_demo.py [--port N] [--speed X]

Everything lives in a temporary directory: a git repo with tickets and agent tables, and
a state root that this script fills the way supervisors and a lead would. It calls no
agent and spends no quota. Ctrl-C stops it and removes the directory.
"""

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

TICKETS = [
    ("01", "cart-model", "Cart model with line items", []),
    ("02", "price-rules", "Price rules and discounts", ["01"]),
    ("03", "tax", "Tax by region", ["01"]),
    ("04", "checkout-api", "Checkout API endpoint", ["02", "03"]),
    ("05", "receipt-pdf", "Receipt as PDF", ["04"]),
    ("06", "inventory", "Reserve inventory on checkout", ["01"]),
    ("07", "emails", "Order confirmation email", ["04"]),
    ("08", "admin-report", "Daily sales report", ["06"]),
    ("09", "product-shots", "Product images for the demo shop", []),
]
CONFIG = """\
[worker]
max_parallel = 2

[agents]
default = "agy"
max_parallel = 6

[agents.codex]
kind = "codex"
max_parallel = 2

[agents.claude]
kind = "claude"
auth = "api_key"
model = "sonnet"
max_parallel = 1

[agents.cursor]
kind = "command"
binary = "cursor-agent"
args = ["-p", "{prompt_file}", "--output-format", "stream-json"]
max_parallel = 1
skills = ["image", "code"]

# Configured but never given a ticket, so the view keeps it out of the way.
[agents.opencode]
kind = "command"
binary = "opencode"
args = ["run", "{prompt_file}"]
max_parallel = 1

[pricing]
input_per_mtok = 1.25
output_per_mtok = 10.0
"""
STEPS = {
    "agy": ("step_update", ["read_file", "edit_file", "run_command", "grep_search", "write_file"]),
    "codex": ("item.completed", ["command_execution", "file_change", "reasoning", "agent_message"]),
    "claude": ("assistant", ["Read", "Edit", "Bash", "Grep", "Write"]),
    "cursor": ("tool_use", ["read_file", "edit_file", "run_terminal_cmd", "codebase_search"]),
}
GATES = ["commits", "scope", "tests_not_weakened", "secrets", "verify", "extra"]
FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def stamp(offset: float = 0) -> str:
    return (datetime.now(UTC) + timedelta(seconds=offset)).strftime(FORMAT)


def make_repo(root: Path) -> Path:
    repo = root / "demo-shop"
    issues = repo / ".scratch" / "shop" / "issues"
    issues.mkdir(parents=True)
    for number, slug, title, blockers in TICKETS:
        body = f"# {number}: {title}\n\n"
        if blockers:
            body += f"**Blocked by:** {', '.join(blockers)}\n\n"
        if number == "09":
            body += "Agent: cursor\n\n"
        body += "## What to build\n\nA demo ticket.\n"
        (issues / f"{number}-{slug}.md").write_text(body)
    (repo / "chargehand.toml").write_text(CONFIG)
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.name=Demo", "-c", "user.email=demo@localhost", "commit", "-qm", "init"],
    ):
        subprocess.run(["git", *args], cwd=repo, check=True, env=env)
    return repo


class Sim:
    """Plays a lead and its supervisors on the state root, one step per tick."""

    def __init__(self, repo, cfg, state, paths, lead) -> None:
        self.repo, self.cfg, self.state, self.paths, self.lead = repo, cfg, state, paths, lead
        self.repo.runs_dir.mkdir(parents=True, exist_ok=True)
        self.runs: dict[str, dict] = {}  # run id -> plan
        self.done: set[str] = set()
        self.attempts: dict[str, int] = {}
        self.cooldown_until = 0.0
        self.rng = random.Random(7)  # noqa: S311 - a demo, not a secret
        self.last_dispatch = 0.0

    def read_notes(self, now: float) -> None:
        """Play the lead's notes hook: take notes a few seconds after they're left."""
        from chargehand import notes

        waiting = [n for n in notes.read_all(self.repo) if n["status"] == "waiting"]
        if not waiting:
            return
        left = datetime.strptime(waiting[0]["at"], FORMAT).replace(tzinfo=UTC).timestamp()
        if now - left > 4:
            notes.take(self.repo)
            self.log("notes", view="take")

    def log(self, cmd: str, **kw) -> None:
        self.lead.log(self.repo, cmd, **kw)

    def write(self, run_id: str, **changes) -> None:
        run_dir = self.repo.runs_dir / run_id
        run = self.state.read_run(run_dir)
        for key, value in changes.items():
            setattr(run, key, value)
        self.state.write_json(run_dir / self.paths.RUN_JSON, run.to_json())

    def ready(self) -> list[str]:
        busy = {p["ticket"] for p in self.runs.values() if p["phase"] != "over"}
        out = []
        for number, _, _, blockers in TICKETS:
            ticket = f"shop/{number}"
            if ticket in self.done or ticket in busy or self.attempts.get(ticket, 0) >= 2:
                continue
            if all(f"shop/{b}" in self.done for b in blockers):
                out.append(ticket)
        return out

    def free_agent(self, ticket: str) -> str | None:
        active = [p["agent"] for p in self.runs.values() if p["phase"] in ("prep", "run", "gate")]
        names = ["cursor"] if ticket.endswith("09") else ["agy", "codex", "claude"]
        for name in names:
            agent = self.cfg.agents.get(name)
            if name == "codex" and time.time() < self.cooldown_until:
                continue
            if active.count(name) < agent.max_parallel:
                return name
        return None

    def dispatch(self, ticket: str, agent: str) -> None:
        number = ticket.split("/")[1]
        attempt = self.attempts.get(ticket, 0) + 1
        self.attempts[ticket] = attempt
        run_id = f"shop-{number}-a{attempt}"
        run_dir = self.repo.runs_dir / run_id
        run_dir.mkdir()
        self.paths.write_marker(run_dir, run_id)
        slug = next(s for n, s, _, _ in TICKETS if n == number)
        run = self.state.Run(
            run_id=run_id,
            feature="shop",
            ticket=ticket,
            ticket_path=f".scratch/shop/issues/{number}-{slug}.md",
            attempt=attempt,
            base_sha="0" * 40,
            branch=f"crew/{run_id}",
            integration_branch="crew/integration/shop",
            run_ref=f"refs/chargehand/runs/{run_id}",
            agent=agent,
            sandbox="bwrap",
            auth="api_key" if agent == "claude" else "account",
            model="sonnet" if agent == "claude" else "",
            created_at=stamp(),
        )
        self.state.write_json(run_dir / self.paths.RUN_JSON, run.to_json())
        (run_dir / self.paths.BRIEF).write_text(f"## Ticket {ticket}\n\nDemo brief.\n")
        fate = self.rng.choices(
            ["ok", "changes", "fail", "quota"], weights=[70, 12, 9, 9 if agent == "codex" else 0]
        )[0]
        if attempt > 1:
            fate = "ok"
        self.runs[run_id] = {
            "ticket": ticket,
            "agent": agent,
            "phase": "prep",
            "t": time.time(),
            "work": self.rng.uniform(40, 75),
            "ev": 0.0,
            "fate": fate,
        }
        self.log("dispatch", ticket=ticket)

    def event(self, run_id: str, agent: str) -> None:
        kind, steps = STEPS[agent]
        step = self.rng.choice(steps)
        if kind == "item.completed":
            line = {"type": kind, "item": {"type": step, "text": f"{step} in src/shop"}}
        elif kind == "assistant":
            line = {"type": kind, "message": {"content": [{"type": "tool_use", "name": step}]}}
        elif kind == "tool_use":
            line = {"type": kind, "tool_name": step}
        else:
            line = {"event": kind, kind: {"tool_name": step, "status": "done"}}
        with (self.repo.runs_dir / run_id / self.paths.EVENTS).open("a") as f:
            f.write(json.dumps(line) + "\n")

    def step(self) -> None:
        now = time.time()
        for run_id, plan in self.runs.items():
            age = now - plan["t"]
            agent = plan["agent"]
            if plan["phase"] == "prep" and age > 4:
                self.write(run_id, state="running", started_at=stamp())
                plan.update(phase="run", t=now)
            elif plan["phase"] == "run":
                if now - plan["ev"] > self.rng.uniform(4, 8):  # a calm, readable pace
                    self.event(run_id, agent)
                    plan["ev"] = now
                if plan["fate"] == "quota" and age > 14:
                    self.write(
                        run_id, state="failed", reason="quota", detail="429", ended_at=stamp()
                    )
                    self.cooldown_until = now + 75
                    cool = {"codex": {"until": stamp(75), "step": 0}}
                    self.state.write_json(self.repo.cooldown_file, cool)
                    plan.update(phase="over")
                elif plan["fate"] == "fail" and age > plan["work"] * 0.7:
                    self.write(run_id, state="failed", reason="stall", ended_at=stamp())
                    plan.update(phase="over")
                elif age > plan["work"]:
                    self.write(run_id, state="gating", worker_summary=f"Did {plan['ticket']}")
                    plan.update(phase="gate", t=now)
            elif plan["phase"] == "gate" and age > 9:
                gates = [
                    {"name": g, "result": "pass", "detail": "", "evidence_path": None}
                    for g in GATES
                ]
                if self.rng.random() < 0.3:
                    gates[2]["result"] = "warn"
                report = {"overall": "pass", "gates": gates}
                self.state.write_json(self.repo.runs_dir / run_id / self.paths.GATES, report)
                tokens = int(self.rng.uniform(20_000, 90_000))
                usage = {
                    "input_tokens": tokens,
                    "output_tokens": tokens // 8,
                    "thinking_tokens": 0,
                    "cache_read_tokens": 0,
                    "total_tokens": tokens + tokens // 8,
                }
                self.write(run_id, state="review", gates="pass", ended_at=stamp(), usage=usage)
                plan.update(phase="review", t=now)
            elif plan["phase"] == "review" and age > 5:
                self.log("show", run=run_id, view="diff")
                plan.update(phase="reading", t=now)
            elif plan["phase"] == "reading" and age > 10:
                verdict = "changes" if plan["fate"] == "changes" else "approve"
                review = {"verdict": verdict, "reviewer": "chargehand-reviewer", "at": stamp()}
                self.write(run_id, review=review)
                self.log("review", run=run_id)
                plan.update(phase="decide", t=now)
            elif plan["phase"] == "decide" and age > 4:
                if plan["fate"] == "changes":
                    self.write(run_id, state="changes_requested")
                    self.log("reject", run=run_id)
                else:
                    self.write(run_id, state="integrated", integrated_sha="ab12cd34ef56" + "0" * 28)
                    self.done.add(plan["ticket"])
                    self.log("accept", run=run_id)
                plan.update(phase="over")
        self.read_notes(now)
        if now - self.last_dispatch > 6:
            for ticket in self.ready():
                agent = self.free_agent(ticket)
                if agent:
                    self.log("frontier")
                    self.dispatch(ticket, agent)
                    self.last_dispatch = now
                    break
        if all(p["phase"] == "over" for p in self.runs.values()) and not self.ready() and self.runs:
            self.reset()

    def reset(self) -> None:
        time.sleep(6)
        shutil.rmtree(self.repo.runs_dir)
        self.repo.runs_dir.mkdir()
        self.repo.cooldown_file.unlink(missing_ok=True)
        self.runs.clear()
        self.done.clear()
        self.attempts.clear()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--speed", type=float, default=1.0, help="ticks per second (default 1)")
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args()
    work = Path(tempfile.mkdtemp(prefix="chargehand-ui-demo."))
    os.environ["XDG_STATE_HOME"] = str(work / "state")
    os.environ["CHARGEHAND_LEAD"] = "claude"
    from chargehand import config, lead, paths, state, ui, view

    view.supervise.is_alive = lambda run: True  # the demo has no supervisor processes
    try:
        root = make_repo(work)
        repo = paths.Repo.discover(root)
        cfg = config.load(root)
        repo.state_root.mkdir(parents=True)
        server = ui.Server(ui.App(repo, cfg), args.port)
        server.start()
        print(server.url, flush=True)
        if not args.no_open:
            import webbrowser

            webbrowser.open(server.url)
        sim = Sim(repo, cfg, state, paths, lead)
        while True:
            sim.step()
            time.sleep(1 / args.speed)
    except KeyboardInterrupt:
        return 0
    finally:
        if "server" in locals():
            server.stop()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
