"""A read-only snapshot of a repository's Chargehand state, for the live views
(docs/UI-PLAN.md §2 and §6, ADR 0005).

Nothing here writes a file, takes the state-root lock, marks a run lost or starts a
process. Free text from runs goes through `Redactor`, and a worker's output text is left
out unless the caller asks for it.
"""

import getpass
import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePath

from chargehand import cooldown, lead, models, notes, paths, state, supervise, tickets, usage
from chargehand.config import Agent, Config, account_of
from chargehand.errors import ChargehandError
from chargehand.paths import Repo

SCHEMA = 1
RUN_LIMIT = 50  # finished runs kept in a snapshot, as `status` shows (SPEC §4.6)
EVENT_TAIL = 8192  # bytes read from the end of events.ndjson
LINE_MAX = 160  # characters of output text shown with show_output
TEXT_MAX = 600  # characters of a summary or detail
_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# The product an agent runs, for its icon: a named kind, or a command agent's program.
_PRODUCTS = {
    "cursor-agent": "cursor",
    "cursor": "cursor",
    "grok": "grok",
    "aider": "aider",
    "opencode": "opencode",
    "copilot": "copilot",
    "amp": "amp",
    "qwen": "qwen",
    "goose": "goose",
    "crush": "crush",
    "kiro-cli": "kiro",
    "droid": "droid",
    "cline": "cline",
}


def product_of(agent: Agent) -> str:
    """The agent's product: its kind, or for a command agent the program it runs if it's known."""
    if agent.kind != "command":
        return agent.kind
    name = PurePath(agent.binary or "").name.lower()
    return _PRODUCTS.get(name.removesuffix(".exe"), "command")


_STEP_KEYS = ("tool_name", "tool", "name", "step_type", "kind", "type", "status")
_TEXT_KEYS = ("text", "message", "content", "response", "output", "command", "delta", "summary")

_SECRETS = (
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S
    ),
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
)
_ASSIGNMENT = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD))(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|\S+)",
    re.IGNORECASE,
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_HOMES = re.compile(r"(?:/home|/Users)/[^/\s]+")
MASK = "[redacted]"


@dataclass(frozen=True)
class Redactor:
    """Hides paths that name the user and strings shaped like secrets (UI-PLAN §4.3)."""

    replacements: tuple[tuple[str, str], ...]

    @classmethod
    def for_repo(cls, repo: Repo) -> "Redactor":
        pairs: dict[str, str] = {}
        for path, label in (
            (repo.state_root, "<state>"),
            (repo.root, "<repo>"),
            (repo.common_dir, "<repo>/.git"),
            (Path.home(), "~"),
        ):
            for text in {str(path), os.path.realpath(path)}:
                if len(text) > 1:
                    pairs.setdefault(text, label)
        return cls(tuple(sorted(pairs.items(), key=lambda kv: len(kv[0]), reverse=True)))

    def __call__(self, text: str, *, one_line: bool = True, limit: int = TEXT_MAX) -> str:
        for secret in _SECRETS:
            text = secret.sub(MASK, text)
        text = _ASSIGNMENT.sub(lambda m: f"{m[1]}{m[2]}{MASK}", text)
        for old, new in self.replacements:
            text = text.replace(old, new)
        text = _HOMES.sub("~", text)
        user = _user()
        if user and len(user) > 2:
            text = re.sub(rf"\b{re.escape(user)}\b", "<user>", text)
        if one_line:
            text = " ".join(text.split())
        text = _CONTROL.sub("", text)
        return text if len(text) <= limit else text[: limit - 1] + "…"


def _user() -> str:
    try:
        return getpass.getuser()
    except (OSError, KeyError):
        return ""


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime(_FORMAT)


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _tail_line(path: Path) -> str | None:
    """The last non-empty line of a file, reading at most EVENT_TAIL bytes."""
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - EVENT_TAIL))
            raw = f.read()
    except OSError:
        return None
    for line in reversed(raw.decode("utf-8", "replace").splitlines()):
        if line.strip():
            return line.strip()
    return None


def _find(value: object, keys: tuple[str, ...], depth: int = 4) -> str | None:
    """The first non-empty string under one of `keys`, searching breadth first."""
    level = [value]
    for _ in range(depth):
        following = []
        for item in level:
            if isinstance(item, dict):
                for key in keys:
                    found = item.get(key)
                    if isinstance(found, str) and found.strip():
                        return found
                following.extend(v for v in item.values() if isinstance(v, (dict, list)))
            elif isinstance(item, list):
                following.extend(v for v in item if isinstance(v, (dict, list)))
        level = following
    return None


def last_line(line: str | None, redact: Redactor, show_output: bool) -> dict[str, object]:
    """The kind, step and (with show_output) text of a worker's newest output line."""
    if line is None:
        return {"kind": None, "step": None, "text": None}
    try:
        event = json.loads(line)
    except ValueError:
        event = None
    if not isinstance(event, dict):
        text = redact(line, limit=LINE_MAX) if show_output else None
        return {"kind": "output", "step": None, "text": text}
    kind = next((event[k] for k in ("event", "type") if isinstance(event.get(k), str)), "event")
    payload = event.get(kind)
    if not isinstance(payload, dict):
        payload = {k: v for k, v in event.items() if k not in ("event", "type")}
    step = _find(payload, _STEP_KEYS)
    text = None
    if show_output:
        found = _find(event, _TEXT_KEYS)
        text = redact(found, limit=LINE_MAX) if found else None
    return {
        "kind": redact(kind, limit=40),
        "step": redact(step, limit=40) if step else None,
        "text": text,
    }


def _gates(run_dir: Path) -> dict[str, object] | None:
    report = _read_json(run_dir / paths.GATES)
    if not isinstance(report, dict) or not isinstance(report.get("gates"), list):
        return None
    each = [
        {"name": str(g.get("name")), "result": str(g.get("result"))}
        for g in report["gates"]
        if isinstance(g, dict)
    ]
    return {"overall": str(report.get("overall")), "each": each}


def _last_event_at(run_dir: Path) -> str | None:
    times = []
    for name in (paths.EVENTS, paths.STDERR):
        try:
            times.append((run_dir / name).stat().st_mtime)
        except OSError:
            continue
    return _iso(max(times)) if times else None


def _supervisor(run: state.Run) -> str | None:
    if run.state not in state.ACTIVE_STATES:
        return None
    return "alive" if supervise.is_alive(run) else "gone"


def _today(at: str | None, today: str) -> bool:
    return bool(at) and str(at)[:10] == today


def snapshot(
    repo: Repo,
    cfg: Config,
    *,
    show_output: bool = False,
    show_prompts: bool = False,
    now: datetime | None = None,
) -> dict[str, object]:
    """Everything the live views show, as one JSON-ready dict (UI-PLAN §6)."""
    now = now or datetime.now(UTC)
    redact = Redactor.for_repo(repo)
    warnings: list[str] = []
    all_runs, run_warnings = state.load_runs(repo)
    warnings += run_warnings

    try:
        board = tickets.load(repo.root / cfg.tickets.root)
        warnings += board.warnings
    except (ChargehandError, OSError) as e:
        board = tickets.Board((), (), frozenset(), ())
        warnings.append(str(e))
    summaries = [
        tickets.RunSummary(r.run_id, r.ticket, r.state, r.reason, r.attempt) for r in all_runs
    ]
    statuses = tickets.derive(board, summaries, state.load_done(repo), cfg.limits.max_attempts)
    titles = {t.id: t.title for t in board.tickets}

    active = [r for r in all_runs if r.state in state.ACTIVE_STATES]
    kept = [r for r in all_runs if r.state not in state.ACTIVE_STATES][:RUN_LIMIT]
    shown = sorted([*active, *kept], key=lambda r: (r.created_at, r.run_id), reverse=True)

    today = now.strftime("%Y-%m-%d")
    agents = []
    for agent in cfg.agents.all:
        own = [r for r in all_runs if (r.agent or cfg.agents.default) == agent.name]
        tokens_today = _sum_usage(r.usage for r in own if _today(r.ended_at, today))
        tokens_all = _sum_usage(r.usage for r in own)
        try:
            cooling = cooldown.until(repo, now=now, account=account_of(agent))
        except ChargehandError as e:
            cooling = None
            warnings.append(str(e))
        agents.append(
            {
                "name": agent.name,
                "kind": agent.kind,
                "product": product_of(agent),
                "default": agent.name == cfg.agents.default,
                "max_parallel": agent.max_parallel,
                "busy": sum(1 for r in active if (r.agent or cfg.agents.default) == agent.name),
                "account": account_of(agent),
                "cooldown_until": cooling,
                "skills": list(agent.skills),
                "model": agent.model or None,
                "hard_timeout_s": agent.hard_timeout,
                "stall_timeout_s": agent.stall_timeout,
                "usage_today": {
                    "total_tokens": tokens_today["total_tokens"],
                    "cost": usage.cost(tokens_today, cfg.pricing),
                },
                "usage_total": {
                    "total_tokens": tokens_all["total_tokens"],
                    "cost": usage.cost(tokens_all, cfg.pricing),
                },
            }
        )

    run_views = []
    for run in shown:
        run_dir = repo.runs_dir / run.run_id
        agent = cfg.agents.get(run.agent or cfg.agents.default)
        run_views.append(
            {
                "run": run.run_id,
                "feature": run.feature,
                "ticket": run.ticket,
                "title": redact(titles.get(run.ticket, ""), limit=120),
                "agent": run.agent or cfg.agents.default,
                "attempt": run.attempt,
                "state": run.state,
                "reason": run.reason,
                "detail": redact(run.detail) if run.detail else None,
                "sandbox": run.sandbox,
                "model": run.model or None,
                "effort": run.effort or None,
                "created_at": run.created_at,
                "started_at": run.started_at,
                "ended_at": run.ended_at,
                "hard_timeout_s": agent.hard_timeout if agent else None,
                "stall_timeout_s": agent.stall_timeout if agent else None,
                "last_event_at": _last_event_at(run_dir),
                "last_line": last_line(_tail_line(run_dir / paths.EVENTS), redact, show_output),
                "gates": _gates(run_dir),
                "review": (
                    {
                        "verdict": run.review.get("verdict"),
                        "reviewer": redact(str(run.review.get("reviewer", "")), limit=40),
                        "at": run.review.get("at"),
                    }
                    if run.review
                    else None
                ),
                "summary": redact(run.worker_summary) if run.worker_summary else None,
                "tokens": run.usage.get("total_tokens", 0),
                "integrated_sha": run.integrated_sha[:12] if run.integrated_sha else None,
                "branch": run.branch,
                "supervisor": _supervisor(run),
                "has_brief": show_prompts and (run_dir / paths.BRIEF).is_file(),
            }
        )

    ticket_views = [
        {
            "ticket": s.ticket.id,
            "feature": s.ticket.feature,
            "title": redact(s.ticket.title, limit=120),
            "state": s.state,
            "attempts": s.attempts_used,
            "waiting_on": list(s.waiting_on),
            "agent": s.ticket.agent,
        }
        for s in statuses.values()
    ]

    integration: dict[str, dict[str, object]] = {}
    for run in sorted(all_runs, key=lambda r: (r.ended_at or "", r.run_id)):
        if run.state == "integrated":
            entry = integration.setdefault(
                run.feature, {"branch": run.integration_branch, "merged": []}
            )
            entry["merged"].append(run.ticket)  # type: ignore[union-attr]

    features = sorted({t.feature for t in board.tickets} | {r.feature for r in all_runs})
    ready = sum(1 for s in statuses.values() if s.state == "ready")
    run_states = {r.run_id: r.state for r in all_runs}
    free = sum(max(0, a["max_parallel"] - a["busy"]) for a in agents)
    if cfg.agents.max_parallel:
        free = min(free, max(0, cfg.agents.max_parallel - len(active)))

    return {
        "schema": SCHEMA,
        "at": now.strftime(_FORMAT),
        "repo": repo.root.name,
        "features": features,
        "lead": lead.derive(lead.read_tail(repo.state_root), run_states, ready, now),
        "capacity": {
            "active": len(active),
            "slots_free": free,
            "max_parallel": cfg.agents.max_parallel
            or sum(agent.max_parallel for agent in cfg.agents.all),
            "ready": ready,
        },
        "agents": agents,
        "runs": run_views,
        "tickets": ticket_views,
        "integration": integration,
        "notes": [
            {
                "id": n["id"],
                "at": n.get("at"),
                "status": n["status"],
                "read_at": n.get("read_at"),
                "text": redact(n["text"], one_line=False, limit=notes.MAX_CHARS),
            }
            for n in notes.recent(repo)
        ],
        "warnings": [redact(w) for w in warnings][:20],
        "options": {"show_output": show_output, "show_prompts": show_prompts},
        "models": models.offer(repo, cfg),
    }


def _sum_usage(records: Iterable[dict[str, int]]) -> dict[str, int]:
    total: dict[str, int] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        for key, value in record.items():
            if isinstance(value, int):
                total[key] = total.get(key, 0) + value
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        total.setdefault(key, 0)
    return total


def brief(repo: Repo, run_id: str) -> str | None:
    """The run's brief and note, redacted, for `ui --show-prompts`. None when there's none."""
    run_dir = repo.runs_dir / run_id
    if not repo.is_run_dir(run_dir, run_id):
        return None
    redact = Redactor.for_repo(repo)
    parts = []
    for name in (paths.BRIEF, paths.NOTE):
        try:
            text = (run_dir / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        parts.append(f"=== {name} ===\n{redact(text, one_line=False, limit=60000)}")
    return "\n\n".join(parts) if parts else None


def fingerprint(repo: Repo, cfg: Config) -> tuple:
    """A cheap value that changes whenever a file the snapshot reads changes."""
    marks: list[tuple] = []

    def mark(path: Path) -> None:
        try:
            st = path.stat()
        except OSError:
            marks.append((str(path), None))
            return
        marks.append((str(path), st.st_mtime_ns, st.st_size))

    for path in (
        repo.cooldown_file,
        repo.done_file,
        repo.state_root / lead.LOG,
        repo.root / "chargehand.toml",
        repo.state_root / models.PICKS,
        repo.state_root / models.CACHE,
    ):
        mark(path)
    marks.append(("notes", notes.fingerprint(repo)))
    try:
        run_dirs = sorted(repo.runs_dir.iterdir())
    except OSError:
        run_dirs = []
    for run_dir in run_dirs:
        for name in (paths.RUN_JSON, paths.GATES, paths.EVENTS, paths.STDERR, paths.REVIEW):
            mark(run_dir / name)
    root = repo.root / cfg.tickets.root
    try:
        for directory, _, files in os.walk(root):
            mark(Path(directory))
            for name in files:
                if name.endswith(".md"):
                    mark(Path(directory) / name)
    except OSError:
        pass
    return tuple(marks)
