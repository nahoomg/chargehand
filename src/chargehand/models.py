"""The models and thinking levels each agent offers, and the human's picks (UI-PLAN §5.8).

`chargehand.toml` sets each agent's model and effort. The human may pick others from the
live view or with `chargehand pick`, without editing the file the lead may not touch:
a pick lives in `<state root>/picks.json` and applies to runs dispatched after it. Each
run records the model and effort it ran with.

agy lists its models with `agy models`, the unmodified binary run through `proc`. Its
answer is cached in `<state root>/models.json`, so the view never waits on it. Other kinds
offer no list without a prompt, so the human types a model name, with known aliases as
suggestions.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from chargehand import adapter, proc
from chargehand.config import WORKER_AGENT, Agent, Config
from chargehand.errors import ChargehandError, UsageError
from chargehand.paths import Repo

PICKS = "picks.json"
CACHE = "models.json"
LIST_TIMEOUT = 60.0  # seconds `agy models` may take
# Each kind's effort values, in the flag its adapter passes; kinds missing here take none.
EFFORTS: dict[str, tuple[str, ...]] = {
    "agy": ("none", "low", "medium", "high", "xhigh", "max"),
    "codex": ("minimal", "low", "medium", "high", "xhigh"),
}
# Names each kind's CLI documents, offered as suggestions where it has no list command.
SUGGESTED: dict[str, tuple[str, ...]] = {
    "claude": ("sonnet", "opus", "haiku"),
}
LISTS = frozenset({"agy"})  # kinds with a command that lists their models
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,79}")
# A thinking level at the end of a model id, as agy's `gemini-4-hydrogen-high`.
LEVEL = re.compile(r"(.+)-(none|minimal|low|medium|high|xhigh|max)")
LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_NAME_LEVEL = re.compile(r"\s*\((none|minimal|low|medium|high|xhigh|max)\)\s*$", re.I)
_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _write(path: Path, value: object) -> None:
    """Write JSON atomically, readable by the user only."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, indent=2)
            f.write("\n")
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def listed(repo: Repo, agent: Agent) -> list[dict[str, str]]:
    """The models cached for `agent`, each with an id and a display name."""
    entry = _read(repo.state_root / CACHE).get(agent.name)
    models = entry.get("models") if isinstance(entry, dict) else None
    found = []
    for model in models if isinstance(models, list) else ():
        if isinstance(model, dict) and MODEL.fullmatch(str(model.get("id", ""))):
            found.append({"id": str(model["id"]), "name": str(model.get("name") or model["id"])})
    return found


def parse_list(lines: list[str]) -> list[dict[str, str]]:
    """`agy models` output: one `<id><tab><name>` line per model, after a status line."""
    found = []
    for line in lines:
        model_id, _, name = line.strip().partition("\t")
        if MODEL.fullmatch(model_id) and (name or " " not in line.strip()):
            found.append({"id": model_id, "name": name.strip() or model_id})
    return found


def refresh(repo: Repo, cfg: Config, agent: Agent, stop: proc.Stop | None = None) -> list[dict]:
    """Ask `agent`'s CLI for its models and cache them. Only kinds in LISTS have a list."""
    if agent.kind not in LISTS:
        raise UsageError(f"{agent.kind} has no command that lists its models; type one instead")
    where = "[worker]" if agent.name == WORKER_AGENT else f"[agents.{agent.name}]"
    prefix, _ = adapter.resolve_binary(agent.binary, where)
    out: list[str] = []
    err: list[str] = []
    with tempfile.TemporaryDirectory(prefix="chargehand-models-") as tmp:
        finished = proc.run_streaming(
            [*prefix, "models"],
            cwd=Path(tmp),
            env=adapter.worker_env(cfg, "models", agent),
            on_stdout=out.append,
            on_stderr=err.append,
            hard_timeout=LIST_TIMEOUT,
            canceled=stop,
        )
    found = parse_list(out)
    if finished.killed or finished.returncode != 0 or not found:
        said = " ".join((err or out)[-1:]).strip() or "no models listed"
        raise ChargehandError(f"`{agent.binary} models` failed: {said[:200]}")
    repo.state_root.mkdir(parents=True, exist_ok=True)
    cache = _read(repo.state_root / CACHE)
    cache[agent.name] = {"at": datetime.now(UTC).strftime(_FORMAT), "models": found}
    _write(repo.state_root / CACHE, cache)
    return found


def picks(repo: Repo) -> dict[str, dict[str, str]]:
    """Each agent's picked model and effort; an empty value keeps chargehand.toml's."""
    found = {}
    for name, pick in _read(repo.state_root / PICKS).items():
        if isinstance(pick, dict):
            model, effort = pick.get("model", ""), pick.get("effort", "")
            if isinstance(model, str) and isinstance(effort, str):
                found[str(name)] = {"model": model, "effort": effort}
    return found


def check(repo: Repo, agent: Agent, model: str, effort: str) -> None:
    """Refuse a model or effort that `agent` doesn't offer (UsageError)."""
    if agent.kind == "command":
        raise UsageError("a command agent has no model to pick; its args say what it runs")
    if model and not MODEL.fullmatch(model):
        raise UsageError(f"{model!r} isn't a model name")
    known = [m["id"] for m in listed(repo, agent)]
    if model and agent.kind in LISTS and known and model not in known:
        raise UsageError(f"{agent.name} doesn't list {model!r}; refresh its models first")
    efforts = EFFORTS.get(agent.kind, ())
    if effort and effort not in efforts:
        allowed = ", ".join(efforts) or "none"
        raise UsageError(f"{agent.kind} takes no effort {effort!r} (allowed: {allowed})")
    if effort and model and agent.kind == "agy" and LEVEL.fullmatch(model):
        raise UsageError(f"{model!r} sets its own thinking level; leave the effort empty")


def pick(repo: Repo, cfg: Config, name: str, model: str, effort: str) -> dict[str, str]:
    """Use `model` and `effort` for `name`'s next runs. Empty values keep the config's."""
    agent = adapter.agent_named(cfg, name)
    check(repo, agent, model, effort)
    found = _read(repo.state_root / PICKS)
    if model or effort:
        found[name] = {"model": model, "effort": effort}
    else:
        found.pop(name, None)
    repo.state_root.mkdir(parents=True, exist_ok=True)
    _write(repo.state_root / PICKS, found)
    return {"model": model, "effort": effort}


def apply(repo: Repo, agent: Agent) -> Agent:
    """`agent` with the human's pick, if it still holds for it; otherwise unchanged."""
    chosen = picks(repo).get(agent.name)
    if not chosen:
        return agent
    try:
        check(repo, agent, chosen["model"], chosen["effort"])
    except UsageError:
        return agent  # the config changed under the pick: the config wins
    if chosen["model"] and chosen["model"] != agent.model:
        # A model with its level in its name drops a configured effort, which would clash.
        effort = chosen["effort"] or ("" if LEVEL.fullmatch(chosen["model"]) else agent.effort)
        return replace(agent, model=chosen["model"], effort=effort)
    return replace(agent, effort=chosen["effort"] or agent.effort)


def families(models: list[dict[str, str]]) -> list[dict[str, object]]:
    """Models grouped by the name without a level, with the levels each comes in, so a
    view can offer `gemini-4-hydrogen` and its thinking levels as two choices. A model
    with no level in its name is a family of its own, with the level ""."""
    names: dict[str, str] = {}
    levels: dict[str, dict[str, str]] = {}
    for model in models:
        match = LEVEL.fullmatch(model["id"])
        base, level = (match[1], match[2]) if match else (model["id"], "")
        names.setdefault(base, _NAME_LEVEL.sub("", model["name"]))
        levels.setdefault(base, {})[level] = model["id"]
    order = {level: n for n, level in enumerate(("", *LEVELS))}
    return [
        {
            "id": base,
            "name": names[base],
            "levels": [
                {"level": level, "id": found[level]}
                for level in sorted(found, key=lambda level: order.get(level, len(order)))
            ],
        }
        for base, found in levels.items()
    ]


def offer(repo: Repo, cfg: Config) -> list[dict[str, object]]:
    """What the view shows for each agent: its configured model and effort, the pick, and
    what it can pick from."""
    chosen = picks(repo)
    cache = _read(repo.state_root / CACHE)
    offered = []
    for agent in cfg.agents.all:
        models = listed(repo, agent)
        entry = cache.get(agent.name)
        using = apply(repo, agent)
        offered.append(
            {
                "agent": agent.name,
                "kind": agent.kind,
                "configured": {"model": agent.model, "effort": agent.effort},
                "pick": chosen.get(agent.name),
                "using": {"model": using.model, "effort": using.effort},
                "lists": agent.kind in LISTS,
                "listed_at": entry.get("at") if isinstance(entry, dict) else None,
                "families": families(models),
                "suggested": list(SUGGESTED.get(agent.kind, ())),
                "efforts": list(EFFORTS.get(agent.kind, ())),
            }
        )
    return offered
