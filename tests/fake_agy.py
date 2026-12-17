"""A stand-in for agy in tests (SPEC §9.2). FAKE_AGY_SCENARIO picks what it does.

It accepts the flags Chargehand passes, reads the brief from -p or from one stream-json
event on stdin, applies FAKE_AGY_PLAN's actions for the brief's ticket in its working
directory, and prints agy's output shapes (SPEC §6.3). It writes nothing into the clone
beyond those actions: its log record goes to FAKE_AGY_LOG_DIR.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

USAGE = {
    "input_tokens": 1200,
    "output_tokens": 34,
    "thinking_tokens": 5,
    "cache_read_tokens": 0,
    "total_tokens": 1234,
}
VERSION = "1.5.17"
DOCTOR_PROMPT = "Reply with the single word ok"  # `chargehand doctor --live` sends it
QUOTA_ERROR = (
    "Individual quota reached. Please upgrade your subscription to increase your limits. "
    "Resets in 1h0m0s."
)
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
)


def main() -> int:
    parser = argparse.ArgumentParser(prog="agy")
    parser.add_argument("-p", dest="prompt")
    parser.add_argument("--output-format", default="text")
    parser.add_argument("--input-format", default="text")
    parser.add_argument("--json-schema")
    parser.add_argument("--print-timeout")
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--dangerously-skip-permissions", action="store_true")
    parser.add_argument("--version", action="store_true")
    args, _ = parser.parse_known_args()
    if args.version:
        print(VERSION)
        return 0
    if args.input_format == "stream-json":
        brief, via = json.loads(sys.stdin.readline())["message"]["content"], "stream"
    else:
        brief, via = args.prompt or "", "argv"
    scenario = scripted(brief) or os.environ.get("FAKE_AGY_SCENARIO", "ok")
    if scenario not in SCENARIOS:
        print(f"fake agy: unknown scenario {scenario!r}", file=sys.stderr)
        return 2
    fake = Fake(args, scenario, brief, via)
    if brief == DOCTOR_PROMPT and scenario == "ok":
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
    def __init__(self, args: argparse.Namespace, scenario: str, brief: str, via: str) -> None:
        self.args = args
        self.scenario = scenario
        match = re.search(r"^## Ticket (\S+):", brief, re.M)
        self.ticket = match[1] if match else "none/00"
        self.record = {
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
        }
        self.log()

    def run(self) -> int:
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
                return self.done(self.apply(self.actions()))
            case "quota":
                self.init()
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
                print("authentication required", file=sys.stderr)
                return 1
            case "softdeny":
                changed = self.apply(self.actions())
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
            case _:
                return self.done(self.apply(self.actions()))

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
            print(f"fake agy: git commit failed: {committed.stderr.strip()}", file=sys.stderr)

    def first_test(self) -> Path:
        return sorted(Path("tests").glob("test_*.py"))[0]

    def init(self) -> None:
        mode = "always-proceed" if self.args.dangerously_skip_permissions else "request-review"
        init = {"cwd": str(Path.cwd()), "permission_mode": mode, "tools": ["write_file"]}
        self.emit({"event": "init", "init": init})

    def step(self, index: int, text: str) -> None:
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

    def result(self, status: str, output: dict | None = None, error: str | None = None) -> dict:
        result = {
            "conversation_id": f"fake-{os.getpid()}",
            "status": status,
            "response": json.dumps(output) if output is not None else "",
            "duration_seconds": 0.05,
            "num_turns": 1,
            "usage": dict.fromkeys(USAGE, 0) if error else dict(USAGE),
        }
        if self.args.json_schema:
            result["json_schema"] = json.loads(Path(self.args.json_schema).read_text())
            if output is not None:
                result["structured_output"] = output
        if error:
            result["error"] = error
            result["finished_reason"] = "error"
        return result

    def finish(self, result: dict) -> None:
        """The result event, or the envelope alone with --output-format json."""
        if self.args.output_format == "json":
            print(json.dumps(result), flush=True)
        else:
            self.emit({"event": "result", "result": result})

    def emit(self, event: dict) -> None:
        if self.args.output_format != "json":
            print(json.dumps(event), flush=True)

    def log(self, **updates: object) -> None:
        self.record.update(updates)
        log_dir = os.environ.get("FAKE_AGY_LOG_DIR")
        if log_dir:
            (Path(log_dir) / f"{os.getpid()}.json").write_text(json.dumps(self.record, indent=2))


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


if __name__ == "__main__":
    sys.exit(main())
