"""Picking an agent's model and thinking level (AC13.13, docs/UI-PLAN.md §5.8)."""

import json

import pytest
from support import (
    copy_toyrepo,
    fake_agent,
    fake_env,
    fake_worker,
    merged,
    run_cli,
    set_config,
    start_run,
    wait_for,
)
from test_ui import request

from chargehand import config, models, state, ui
from chargehand.errors import UsageError
from chargehand.paths import Repo

HYDROGEN = [
    {"id": f"gemini-4-hydrogen-{level}", "name": f"Gemini 4 Hydrogen ({level.title()})"}
    for level in ("low", "medium", "high", "xhigh")
]


@pytest.fixture
def toy(tmp_path):
    return copy_toyrepo(tmp_path / "toy repo")


def cached(repo: Repo, agent: str = "agy", found=HYDROGEN) -> None:
    repo.state_root.mkdir(parents=True, exist_ok=True)
    (repo.state_root / models.CACHE).write_text(json.dumps({agent: {"at": "x", "models": found}}))


def agy(repo: Repo):
    cfg = config.load(repo.root)
    return cfg, next(a for a in cfg.agents.all if a.kind == "agy")


def test_ac13_13_parse_list_reads_agy_models_output():
    out = ["Fetching available models...", "", "gemini-4-hydrogen-high\tGemini 4 Hydrogen (High)"]
    out += ["bare-model", "not a model\tName"]
    assert models.parse_list(out) == [
        {"id": "gemini-4-hydrogen-high", "name": "Gemini 4 Hydrogen (High)"},
        {"id": "bare-model", "name": "bare-model"},
    ]


def test_ac13_13_families_group_a_model_by_its_thinking_levels():
    found = models.families([*reversed(HYDROGEN), {"id": "flash", "name": "Flash"}])
    assert [f["id"] for f in found] == ["gemini-4-hydrogen", "flash"]
    hydrogen, flash = found
    assert hydrogen["name"] == "Gemini 4 Hydrogen"
    assert [lv["level"] for lv in hydrogen["levels"]] == ["low", "medium", "high", "xhigh"]
    assert hydrogen["levels"][2]["id"] == "gemini-4-hydrogen-high"
    assert flash["levels"] == [{"level": "", "id": "flash"}]


def test_ac13_13_refresh_runs_agy_models_and_caches_the_list(toy):
    repo = Repo.discover(toy)
    cfg, agent = agy(repo)
    with fake_env("ok"):
        found = models.refresh(repo, cfg, agent)
    assert [m["id"] for m in found] == [m["id"] for m in HYDROGEN]
    assert models.listed(repo, agent) == found
    assert json.loads((repo.state_root / models.CACHE).read_text())[agent.name]["models"] == found


def test_ac13_13_check_refuses_what_an_agent_does_not_offer(toy):
    repo = Repo.discover(toy)
    _, agent = agy(repo)
    cached(repo)
    models.check(repo, agent, "gemini-4-hydrogen-high", "")
    models.check(repo, agent, "", "medium")
    for model, effort in [
        ("gemini-4-neon-high", ""),  # not listed for this account
        ("bad name!", ""),
        ("", "turbo"),  # not an agy effort
        ("gemini-4-hydrogen-high", "low"),  # the id already sets the level
    ]:
        with pytest.raises(UsageError):
            models.check(repo, agent, model, effort)


def test_ac13_13_pick_applies_to_new_runs_and_clears(toy):
    repo = Repo.discover(toy)
    cfg, agent = agy(repo)
    cached(repo)
    models.pick(repo, cfg, agent.name, "gemini-4-hydrogen-medium", "")
    using = models.apply(repo, agent)
    assert (using.model, using.effort) == ("gemini-4-hydrogen-medium", "")
    (entry,) = [o for o in models.offer(repo, cfg) if o["agent"] == agent.name]
    assert entry["pick"] == {"model": "gemini-4-hydrogen-medium", "effort": ""}
    assert entry["using"]["model"] == "gemini-4-hydrogen-medium" and entry["lists"]
    models.pick(repo, cfg, agent.name, "", "")
    assert models.picks(repo) == {}
    assert models.apply(repo, agent) == agent


def test_ac13_13_a_stale_pick_gives_way_to_the_config(toy):
    repo = Repo.discover(toy)
    cfg, agent = agy(repo)
    cached(repo)
    models.pick(repo, cfg, agent.name, "gemini-4-hydrogen-low", "")
    cached(repo, found=HYDROGEN[2:])  # the account lost the low level
    assert models.apply(repo, agent) == agent


def test_ac13_13_other_kinds_take_a_typed_model_and_their_efforts(tmp_path):
    root = copy_toyrepo(tmp_path / "toy repo")
    set_config(root, **merged(fake_worker(), {"agents": fake_agent("codex")}))
    repo = Repo.discover(root)
    cfg = config.load(root)
    models.pick(repo, cfg, "codex", "gpt-5.5-codex", "high")
    codex = next(a for a in cfg.agents.all if a.name == "codex")
    assert (models.apply(repo, codex).model, models.apply(repo, codex).effort) == (
        "gpt-5.5-codex",
        "high",
    )
    with pytest.raises(UsageError):
        models.pick(repo, cfg, "codex", "", "max")  # codex has no max
    with pytest.raises(UsageError):
        models.refresh(repo, cfg, codex)  # codex has no list command


def test_ac13_13_cli_models_and_pick(toy, capsys):
    with fake_env("ok"):
        code, out, err = run_cli(capsys, "--repo", toy, "--json", "models", "--refresh")
    assert code == 0, err
    (entry,) = [a for a in json.loads(out)["agents"] if a["kind"] == "agy"]
    assert entry["families"][0]["id"] == "gemini-4-hydrogen"
    code, _, err = run_cli(capsys, "--repo", toy, "pick", entry["agent"], "--model", "nope-high")
    assert code == 2 and "doesn't list" in err
    code, _, err = run_cli(
        capsys, "--repo", toy, "pick", entry["agent"], "--model", "gemini-4-hydrogen-xhigh"
    )
    assert code == 0, err
    code, out, _ = run_cli(capsys, "--repo", toy, "models")
    assert code == 0 and "gemini-4-hydrogen-xhigh" in out
    code, _, _ = run_cli(capsys, "--repo", toy, "pick", entry["agent"], "--clear")
    assert code == 0 and models.picks(Repo.discover(toy)) == {}


def test_ac13_13_dispatch_runs_the_worker_with_the_pick(toy, capsys, tmp_path):
    repo = Repo.discover(toy)
    cfg, agent = agy(repo)
    cached(repo)
    models.pick(repo, cfg, agent.name, "", "low")
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    run_id = start_run(capsys, toy, "calc/01", log_dir=log_dir)
    run = wait_for(toy, run_id, *state.FINAL_STATES, "review")
    assert run.effort == "low"
    (record,) = [json.loads(p.read_text()) for p in log_dir.glob("*.json")]
    argv = record["argv"]
    assert argv[argv.index("--effort") + 1] == "low"


def test_ac13_13_picks_route_saves_a_pick_and_refuses_the_rest(toy):
    repo = Repo.discover(toy)
    cfg, agent = agy(repo)
    cached(repo)
    srv = ui.Server(ui.App(repo, cfg))
    srv.start()
    json_type = {"Content-Type": "application/json"}

    def post(body, **kw):
        headers = {**json_type, **kw.pop("headers", {})}
        return request(srv, "POST", "/api/picks", body=json.dumps(body), headers=headers, **kw)

    try:
        wanted = {"agent": agent.name, "model": "gemini-4-hydrogen-high", "effort": ""}
        assert post(wanted)[0] == 200
        assert models.picks(repo)[agent.name]["model"] == "gemini-4-hydrogen-high"
        snap = json.loads(request(srv, "GET", "/api/snapshot")[2])
        (entry,) = [m for m in snap["models"] if m["agent"] == agent.name]
        assert entry["using"]["model"] == "gemini-4-hydrogen-high"
        assert post({**wanted, "model": "gemini-4-neon-high"})[0] == 422
        assert post({**wanted, "agent": "nobody"})[0] == 422
        assert post({"agent": 3})[0] == 400
        assert post(wanted, token=False)[0] == 403
        assert post(wanted, headers={"Origin": "http://evil.example"})[0] == 403
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        assert request(srv, "POST", "/api/picks", body="agent=x", headers=form)[0] == 415
        assert post({**wanted, "model": "x" * 2000})[0] == 413
        assert models.picks(repo)[agent.name]["model"] == "gemini-4-hydrogen-high"
        # Refreshing the list runs the fake's `agy models`.
        with fake_env("ok"):
            status, _, data = request(
                srv,
                "POST",
                "/api/models",
                body=json.dumps({"agent": agent.name}),
                headers=json_type,
            )
        assert status == 200 and len(json.loads(data)["models"]) == 4
    finally:
        srv.stop()
