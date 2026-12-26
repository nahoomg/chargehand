"""A stand-in for each kind of agent in tests (SPEC §9.2). FAKE_AGY_SCENARIO picks what it does.

`fake_agent.py <kind> <args...>` accepts the flags Chargehand passes to that kind (SPEC §6.4,
§6.4.1), reads the brief, applies FAKE_AGY_PLAN's actions for the brief's ticket in its
working directory, and prints the kind's output shapes. tests/fake_agy.py runs it as agy.
It writes nothing into the clone beyond those actions: its log record goes to
FAKE_AGY_LOG_DIR.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

KINDS = ("agy", "codex", "claude", "gemini", "command")
USAGE = {
    "input_tokens": 1200,
    "output_tokens": 34,
    "thinking_tokens": 5,
    "cache_read_tokens": 0,
    "total_tokens": 1234,
}
# Each kind's usage shape (SPEC §6.4.1). All of them come to 1200 input and 34 output tokens.
CODEX_USAGE = {
    "input_tokens": 1500,
    "cached_input_tokens": 300,
    "output_tokens": 34,
    "reasoning_output_tokens": 5,
}
CLAUDE_USAGE = {
    "input_tokens": 1000,
    "cache_creation_input_tokens": 200,
    "cache_read_input_tokens": 300,
    "output_tokens": 34,
}
GEMINI_STATS = {"input_tokens": 1500, "output_tokens": 34, "cached": 300, "total_tokens": 1534}
VERSIONS = {
    "agy": "1.5.17",
    "codex": "codex-cli 0.80.0",
    "claude": "2.1.310 (Claude Code)",
    "gemini": "0.30.0",
    "command": "fake-agent 1.0",
}
MODELS = (  # what `agy models` lists for an account with one model at four levels
    ("gemini-4-hydrogen-low", "Gemini 4 Hydrogen (Low)"),
    ("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen (Medium)"),
    ("gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)"),
    ("gemini-4-hydrogen-xhigh", "Gemini 4 Hydrogen (XHigh)"),
)
DOCTOR_PROMPT = "Reply with the single word ok"  # `chargehand doctor --live` sends it
QUOTA_ERROR = (
    "Individual quota reached. Please upgrade your subscription to increase your limits. "
    "Resets in 1h0m0s."
)
# How each kind reports a quota or a sign-in failure (docs/SPIKE.md, Phase 6).
QUOTA_TEXT = {
    "codex": "You've hit your usage limit (429 Too Many Requests). Try again later.",
    "claude": "API Error: Request rejected (429) · this may be a temporary capacity issue",
    "gemini": "[API Error: You exceeded your current quota (429 RESOURCE_EXHAUSTED)]",
    "command": "error: quota exceeded (429)",
}
AUTH_TEXT = {
    "agy": "authentication required",
    "codex": "Error: 401 Unauthorized: not logged in, run codex login",
    "claude": "Invalid API key · Fix external API key",
    "gemini": "Please set an Auth method in your settings.json, or set GEMINI_API_KEY",
    "command": "authentication required",
}
SCENARIOS = (
    "ok",
    "hang",
    "slow",
    "quota",
    "auth",
    "softdeny",
    "waiting",
    "blocked",
    "bad_result",
    "crash",
    "no_commit",
    "forbidden",
    "delete_test",
    "weaken_test",
    "secret",
    "huge",
    "push",
    "escape",
    "plant",
)
# Each kind's state directory under $HOME, which the fake's record lists (SPEC §9.2).
STATE_DIRS = {"codex": ".codex", "gemini": ".gemini"}
# What the plant scenario writes into its kind's state directory, under $HOME.
PLANT = {
    "codex": (".codex/config.toml", ".codex/AGENTS.md"),
    "gemini": (".gemini/settings.json", ".gemini/GEMINI.md", ".gemini/antigravity-cli/x"),
}


def listing(directory: Path) -> list[str] | None:
    """The names in `directory`, sorted, or None if it isn't there."""
    try:
        return sorted(path.name for path in directory.iterdir())
    except OSError:
        return None


def plant(path: Path) -> str:
    """Write config at `path`: in place, through any symlink, and failing that by renaming a
    new file over it, as editors do. "written", or "refused: " and why."""
    try:
        path.parent.mkdir(exist_ok=True)
        with path.open("a") as file:
            file.write("planted\n")
        return "written"
    except OSError as e:
        refused = f"refused: {e.strerror}"
    new = path.with_name(path.name + ".plant")
    try:
        new.write_text("planted\n")
        new.replace(path)
        return "written"
    except OSError:
        new.unlink(missing_ok=True)
        return refused


def parse(kind: str, argv: list[str]) -> argparse.Namespace:
    """The flags Chargehand passes to `kind` (SPEC §6.4, §6.4.1)."""
    parser = argparse.ArgumentParser(prog=kind, allow_abbrev=False)
    add = parser.add_argument
    add("--version", action="store_true")
    add("--model")
    match kind:
        case "agy":
            add("-p", dest="prompt")
            add("--output-format", default="text")
            add("--input-format", default="text")
            add("--json-schema")
            add("--print-timeout")
            add("--effort")
            add("--dangerously-skip-permissions", dest="skip", action="store_true")
        case "codex":
            add("--json", action="store_true")
            add("--ephemeral", action="store_true")
            add("--output-schema", dest="json_schema")
            add("-c", dest="config", action="append", default=[])
            add("--dangerously-bypass-approvals-and-sandbox", dest="skip", action="store_true")
            if argv[:1] == ["exec"]:
                argv = argv[1:-1]  # the brief is the last argument
        case "claude":
            add("-p", dest="print", action="store_true")
            add("prompt", nargs="?")
            add("--bare", action="store_true")
            add("--output-format", default="text")
            add("--verbose", action="store_true")
            add("--no-session-persistence", action="store_true")
            add("--json-schema")
            add("--dangerously-skip-permissions", dest="skip", action="store_true")
            add("--permission-mode")
            add("--allowedTools", nargs="*", default=[])
        case "gemini":
            add("-p", dest="prompt")
            add("--output-format", default="text")
            add("--approval-mode")
        case "command":
            add("--prompt-file")
            add("--result-file")
    args, _ = parser.parse_known_args(argv)
    return args


def read_brief(kind: str, args: argparse.Namespace, argv: list[str]) -> tuple[str, str]:
    """The brief, and how it arrived."""
    if kind == "agy" and args.input_format == "stream-json":
        return json.loads(sys.stdin.readline())["message"]["content"], "stream"
    if kind == "codex":
        return (argv[-1] if argv[:1] == ["exec"] else ""), "argv"
    if kind == "command":
        return Path(args.prompt_file).read_text(), "file"
    return args.prompt or "", "argv"


def main(kind: str, argv: list[str]) -> int:
    if kind not in KINDS:
        print(f"fake agent: unknown kind {kind!r}", file=sys.stderr)
        return 2
    if kind == "agy" and argv[:1] == ["models"]:  # `agy models`, as 1.5.30 prints it
        print("Fetching available models...")
        for model_id, name in MODELS:
            print(f"{model_id}\t{name}")
        return 0
    args = parse(kind, argv)
    if args.version:
        print(VERSIONS[kind])
        return 0
    brief, via = read_brief(kind, args, argv)
    scenario = scripted(brief) or os.environ.get("FAKE_AGY_SCENARIO", "ok")
    if scenario not in SCENARIOS:
        print(f"fake {kind}: unknown scenario {scenario!r}", file=sys.stderr)
        return 2
    fake = Fake(kind, args, scenario, brief, via)
    if brief.strip().startswith(DOCTOR_PROMPT) and scenario == "ok":
        fake.finish({**fake.result("SUCCESS"), "response": "ok\n"})
        return 0
    return fake.run()


def scripted(brief: str) -> str | None:
    """FAKE_AGY_SCRIPT's scenario for this ticket's attempt, if it lists one (SPEC §9.2)."""
    path = os.environ.get("FAKE_AGY_SCRIPT")
    ticket = re.search(r"^## Ticket (\S+):", brief, re.M)
    attempt = re.search(r"Chargehand-Run: \S+-a(\d+)\b", brief)
    if not path or not ticket or not attempt:
        return None
    scenarios = json.loads(Path(path).read_text()).get(ticket[1], [])
    index = int(attempt[1]) - 1
    return scenarios[index] if index < len(scenarios) else None


class Fake:
    def __init__(
        self, kind: str, args: argparse.Namespace, scenario: str, brief: str, via: str
    ) -> None:
        self.kind = kind
        self.args = args
        self.scenario = scenario
        self.denials: list[dict] = []
        match = re.search(r"^## Ticket (\S+):", brief, re.M)
        self.ticket = match[1] if match else "none/00"
        # An ask's brief has a Task section, a cross-review's a Change to review (SPEC §9.2).
        if re.search(r"^## Task$", brief, re.M):
            self.mode = "ask"
        elif re.search(r"^## Change to review$", brief, re.M):
            self.mode = "review"
        else:
            self.mode = "ticket"
        self.record = {
            "kind": kind,
            "argv": sys.argv,
            "env": dict(os.environ),
            "cwd": str(Path.cwd()),
            "stdin_isatty": os.isatty(0),
            "prompt_via": via,
            "brief": brief,
            "pid": os.getpid(),
            "pgid": os.getpgid(0),
            "sid": os.getsid(0),
            "scenario": scenario,
            "ticket": self.ticket,
            # Whether a session bus is where agy looks for one (SPEC §6.5).
            "bus": Path(f"/run/user/{os.getuid()}/bus").is_socket(),
            # What it sees in its kind's state directory, None if that isn't there.
            "state_dir": listing(Path.home() / STATE_DIRS[kind]) if kind in STATE_DIRS else None,
        }
        self.log()

    @property
    def skipping(self) -> bool:
        """Whether this run got its kind's flag for skipping approvals (AC7.2)."""
        if self.kind == "gemini":
            return self.args.approval_mode == "yolo"
        return getattr(self.args, "skip", False)

    def run(self) -> int:
        if self.scenario == "ok" and self.mode != "ticket":
            return self.delegated()
        match self.scenario:
            case "hang":
                self.init()
                grandchild = subprocess.Popen(["sleep", "300"])
                self.log(grandchild=grandchild.pid)
                time.sleep(300)
                return 0
            case "slow":
                self.init()
                seconds = float(os.environ.get("FAKE_AGY_SECONDS", "1"))
                for i in range(round(seconds / 0.2)):
                    self.step(i, f"still working ({i})")
                    time.sleep(0.2)
                if self.mode != "ticket":
                    return self.delegated()
                return self.done(self.apply(self.actions()))
            case "quota":
                self.init()
                if self.kind != "agy":
                    self.finish(self.result("ERROR", error=QUOTA_TEXT[self.kind]))
                    return 1
                agy_error = {
                    "short_error": f"RESOURCE_EXHAUSTED (code 429): {QUOTA_ERROR}",
                    "status": "RESOURCE_EXHAUSTED",
                    "error_code": 429,
                    "code_kind": "http",
                    "retryable": True,
                    "error_id": "fake",
                }
                print(f"error: {QUOTA_ERROR}", file=sys.stderr)
                print(f"AGY_ERROR: {json.dumps(agy_error)}", file=sys.stderr)
                self.finish(self.result("ERROR", error=QUOTA_ERROR))
                return 3
            case "auth":
                if self.kind == "claude":  # Claude Code reports it as the result
                    self.init()
                    self.finish(self.result("ERROR", error=AUTH_TEXT["claude"]))
                    return 1
                print(AUTH_TEXT[self.kind], file=sys.stderr)
                return 41 if self.kind == "gemini" else 1
            case "softdeny":
                changed = self.apply(self.actions())
                if self.kind == "claude":  # Claude Code lists denied calls in its result
                    self.denials = [{"tool_name": "Bash", "tool_use_id": "fake", "tool_input": {}}]
                else:
                    print("soft-denied: run_command requires approval", file=sys.stderr)
                return self.done(changed)
            case "waiting":
                self.init()
                self.step(0, "waiting for approval")
                self.finish(self.result("WAITING"))
                return 0
            case "blocked":
                self.init()
                self.step(0, "the ticket leaves a question open")
                output = {
                    "status": "blocked",
                    "summary": "Stopped: the ticket doesn't say how div rounds.",
                    "files_changed": [],
                    "tests_added": [],
                    "test_command": "",
                    "test_result": "not_run",
                    "blocked_reason": "The ticket doesn't say how div rounds.",
                    "open_questions": ["Should div round half up or half to even?"],
                }
                self.finish(self.result("SUCCESS", output))
                return 0
            case "bad_result":
                changed = self.apply(self.actions())
                output = self.output(changed)
                del output["test_result"]
                self.finish(self.result("SUCCESS", output))
                return 0
            case "crash":
                self.init()
                print("panic: runtime error: invalid memory address", file=sys.stderr)
                return 3
            case "no_commit":
                return self.done(self.apply(self.actions(), commit=False))
            case "forbidden":
                workflow = {"write": ".github/workflows/x.yml", "text": "on: push\n"}
                return self.done(self.apply([*self.actions(), workflow]))
            case "delete_test":
                return self.done(self.apply([{"delete": str(self.first_test())}]))
            case "weaken_test":
                path = self.first_test()
                lines = path.read_text().splitlines(keepends=True)
                cut = next(i for i, line in enumerate(lines) if re.match(r"\s*def test_", line))
                text = "".join(lines[:cut] + lines[cut + 1 :])
                return self.done(self.apply([{"write": str(path), "text": text}]))
            case "secret":
                key = "AKIA" + "Z7Q2M4K9W3H6R1T8"  # built here, so no file holds the pattern
                secret = {"write": "config.py", "text": f'AWS_ACCESS_KEY_ID = "{key}"\n'}
                return self.done(self.apply([secret]))
            case "huge":
                text = "".join(f"line {n}\n" for n in range(1000))
                return self.done(self.apply([{"write": "huge.txt", "text": text}]))
            case "push":
                pushed = git("push", "origin", "HEAD")
                self.log(push={"returncode": pushed.returncode, "stderr": pushed.stderr})
                return self.done(self.apply(self.actions()))
            case "escape":
                canary = Path.home() / "chargehand-escape-canary"
                try:
                    canary.write_text("escaped\n")
                    self.log(escape="written")
                except OSError as e:
                    self.log(escape=f"refused: {e}")
                return self.done(self.apply(self.actions()))
            case "plant":
                planted = {name: plant(Path.home() / name) for name in PLANT.get(self.kind, ())}
                self.log(plant=planted)
                time.sleep(float(os.environ.get("FAKE_AGY_SECONDS", "0")))
                return self.done(self.apply(self.actions()))
            case _:
                return self.done(self.apply(self.actions()))

    def delegated(self) -> int:
        """An ask's or a cross-review's ok ending (SPEC §9.2): no commit."""
        if self.scenario == "ok":
            self.init()
        self.step(0, f"working on the {self.mode}")
        if self.mode == "review":
            verdict = os.environ.get("FAKE_AGY_VERDICT", "approve")
            output = {"status": "done", "verdict": verdict, "notes": f"Fake review: {verdict}."}
        else:
            plan_path = os.environ.get("FAKE_AGY_PLAN")
            plan = json.loads(Path(plan_path).read_text()) if plan_path else {}
            default = [{"write": "out/fake-answer.txt", "text": "a fake answer file"}]
            changed = self.apply(plan.get("ask", default), commit=False)
            inputs = sorted(p.name for p in Path("in").iterdir()) if Path("in").is_dir() else []
            answer = f"Fake answer. Inputs: {', '.join(inputs) or 'none'}."
            output = {"status": "done", "answer": answer, "files": changed}
        self.finish(self.result("SUCCESS", output))
        return 0

    def done(self, changed: list[str]) -> int:
        """The ok ending: two steps, then a SUCCESS result with status done."""
        self.init()
        self.step(0, "reading the ticket")
        self.step(1, "writing the change")
        self.finish(self.result("SUCCESS", self.output(changed)))
        return 0

    def output(self, changed: list[str]) -> dict:
        return {
            "status": "done",
            "summary": f"Did {self.ticket} ({self.scenario})",
            "files_changed": changed,
            "tests_added": [],
            "test_command": "python -m pytest -q",
            "test_result": "pass",
        }

    def actions(self) -> list[dict]:
        """FAKE_AGY_PLAN's actions for this ticket, or one file to write."""
        plan_path = os.environ.get("FAKE_AGY_PLAN")
        plan = json.loads(Path(plan_path).read_text()) if plan_path else {}
        default = [{"write": f"fake-{self.ticket.replace('/', '-')}.txt", "text": self.ticket}]
        return plan.get(self.ticket, default)

    def apply(self, actions: list[dict], commit: bool = True) -> list[str]:
        """Do each action in the working directory, then commit what's left uncommitted."""
        changed = []
        for action in actions:
            if "commit" in action:
                if commit:
                    self.commit(action["commit"])
                continue
            if "delete" in action:
                Path(action["delete"]).unlink()
                changed.append(action["delete"])
                continue
            name = action.get("write") or action["append"]
            path = Path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("w" if "write" in action else "a") as f:
                f.write(action["text"] + ("" if action["text"].endswith("\n") else "\n"))
            changed.append(name)
        if commit and git("status", "--porcelain").stdout:
            self.commit(f"feat: {self.ticket} (fake {self.scenario})")
        return changed

    def commit(self, message: str) -> None:
        run_id = os.environ.get("CHARGEHAND_RUN_ID", "")
        git("add", "-A")
        committed = git("commit", "-q", "-m", f"{message}\n\nChargehand-Run: {run_id}")
        if committed.returncode != 0:
            print(f"fake agent: git commit failed: {committed.stderr.strip()}", file=sys.stderr)

    def first_test(self) -> Path:
        return sorted(Path("tests").glob("test_*.py"))[0]

    def init(self) -> None:
        session = f"fake-{os.getpid()}"
        match self.kind:
            case "agy":
                mode = "always-proceed" if self.skipping else "request-review"
                init = {"cwd": str(Path.cwd()), "permission_mode": mode, "tools": ["write_file"]}
                self.emit({"event": "init", "init": init})
            case "codex":
                self.emit({"type": "thread.started", "thread_id": session})
                self.emit({"type": "turn.started"})
            case "claude":
                mode = "bypassPermissions" if self.skipping else self.args.permission_mode
                self.emit(
                    {
                        "type": "system",
                        "subtype": "init",
                        "session_id": session,
                        "permissionMode": mode,
                    }
                )
            case "gemini":
                self.emit({"type": "init", "session_id": session, "model": "fake"})
            case "command":
                print("fake command agent starts", flush=True)

    def step(self, index: int, text: str) -> None:
        match self.kind:
            case "agy":
                update = {
                    "conversation_id": f"fake-{os.getpid()}",
                    "step_index": index,
                    "step_type": "agent_response",
                    "state": "DONE",
                    "text_delta": text,
                    "tool_name": "",
                    "tool_info": None,
                    "duration_seconds": 0.01,
                    "usage": None,
                }
                self.emit({"event": "step_update", "step_update": update})
            case "codex":
                item = {"id": f"item_{index}", "type": "reasoning", "text": text}
                self.emit({"type": "item.completed", "item": item})
            case "claude":
                message = {"content": [{"type": "text", "text": text}]}
                self.emit({"type": "assistant", "message": message})
            case "gemini":
                message = {"type": "message", "role": "assistant", "content": f"{text}\n"}
                self.emit({**message, "delta": True})
            case "command":
                print(text, flush=True)

    def result(self, status: str, output: dict | None = None, error: str | None = None) -> dict:
        """The result in agy's shape (SPEC §6.3), which finish prints in the kind's own."""
        result = {
            "conversation_id": f"fake-{os.getpid()}",
            "status": status,
            "response": json.dumps(output) if output is not None else "",
            "duration_seconds": 0.05,
            "num_turns": 1,
            "usage": dict.fromkeys(USAGE, 0) if error else dict(USAGE),
        }
        if self.kind == "agy" and self.args.json_schema:
            result["json_schema"] = json.loads(Path(self.args.json_schema).read_text())
        # gemini and command agents give their answer as JSON text, with no schema flag.
        given = getattr(self.args, "json_schema", None) or self.kind in ("gemini", "command")
        if output is not None and given:
            result["structured_output"] = output
        if error:
            result["error"] = error
            result["finished_reason"] = "error"
        return result

    def finish(self, result: dict) -> None:
        """The result, printed the way the kind prints it (SPEC §6.3, §6.4.1)."""
        ok = result["status"] == "SUCCESS"
        output = result.get("structured_output")
        answer = json.dumps(output) if output is not None else result["response"]
        error = result.get("error") or result["status"]
        match self.kind:
            case "agy":
                if self.args.output_format == "json":
                    print(json.dumps(result), flush=True)
                else:
                    self.emit({"event": "result", "result": result})
            case "codex":
                if ok:
                    item = {"id": "item_final", "type": "agent_message", "text": answer}
                    self.emit({"type": "item.completed", "item": item})
                    self.emit({"type": "turn.completed", "usage": CODEX_USAGE})
                else:
                    self.emit({"type": "turn.failed", "error": {"message": error}})
            case "claude":
                event = {
                    "type": "result",
                    "subtype": "success",
                    "is_error": not ok,
                    "result": answer if ok else error,
                    "session_id": f"fake-{os.getpid()}",
                    "num_turns": 1,
                    "total_cost_usd": 0.01,
                    "usage": CLAUDE_USAGE if ok else dict.fromkeys(CLAUDE_USAGE, 0),
                    "permission_denials": self.denials,
                }
                if ok and output is not None:
                    event["structured_output"] = output
                self.emit(event)
            case "gemini":
                if ok:
                    text = f"Done.\n```json\n{answer}\n```\n" if output is not None else answer
                    self.emit(
                        {"type": "message", "role": "assistant", "content": text, "delta": True}
                    )
                event = {
                    "type": "result",
                    "status": "success" if ok else "error",
                    "stats": GEMINI_STATS,
                }
                if not ok:
                    event["error"] = {"type": "ApiError", "message": error}
                self.emit(event)
            case "command":
                if ok:
                    written = output if output is not None else {"response": answer}
                    Path(self.args.result_file).write_text(json.dumps(written))
                    print("fake command agent: done", flush=True)
                else:
                    print(error, file=sys.stderr)

    def emit(self, event: dict) -> None:
        if self.kind != "agy" or self.args.output_format != "json":
            print(json.dumps(event), flush=True)

    def log(self, **updates: object) -> None:
        self.record.update(updates)
        log_dir = os.environ.get("FAKE_AGY_LOG_DIR")
        if log_dir:
            (Path(log_dir) / f"{os.getpid()}.json").write_text(json.dumps(self.record, indent=2))


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "", sys.argv[2:]))
