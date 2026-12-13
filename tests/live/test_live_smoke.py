"""SPEC §12.2: one real agy run on a copy of the toy repo. It spends quota, so it runs
only with CHARGEHAND_LIVE=1 and never in CI.
"""

import json
import os
import time
from pathlib import Path

import pytest
from support import copy_toyrepo, run_cli, wait_for

from chargehand import config, sandbox, state
from chargehand.paths import Repo

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("CHARGEHAND_LIVE") != "1", reason="set CHARGEHAND_LIVE=1 to spend agy quota"
    ),
]

CHECKOUT = Path(__file__).resolve().parents[2]
WAIT = 45 * 60  # seconds: the default hard timeout


def test_live_smoke_one_ticket(real_env, tmp_path, capsys):
    # The sandbox mode doctor would choose. In bwrap the verify command's Python lives in
    # this checkout, which the sandbox's empty home would hide (SPEC §6.4).
    mode = sandbox.choose(config.parse("").sandbox).mode
    ro_paths = [*map(str, config.parse("").sandbox.ro_paths), str(CHECKOUT)]
    toy = copy_toyrepo(
        tmp_path / "toy",
        worker={"binary": "agy", "max_parallel": 1},
        sandbox={"mode": mode, "ro_paths": ro_paths},
    )
    started = time.monotonic()
    code, out, err = run_cli(capsys, "--repo", toy, "dispatch", "calc/01")
    assert code == 0, err
    run_id = out.strip()
    run = wait_for(toy, run_id, "review", *state.FINAL_STATES, timeout=WAIT)
    seconds = round(time.monotonic() - started)
    summary = {
        "run": run_id,
        "sandbox": run.sandbox,
        "state": run.state,
        "reason": run.reason,
        "detail": run.detail,
        "gates": run.gates,
        "seconds": seconds,
        "usage": run.usage,
    }
    with capsys.disabled():
        print(f"\nlive smoke: {json.dumps(summary)}")
    if run.reason in ("quota", "auth"):
        pytest.skip(f"agy reported {run.reason}: {run.detail}")  # the environment, not the code
    log = (Repo.discover(toy).run_dir(run_id) / "supervisor.log").read_text()
    assert (run.state, run.gates) == ("review", "pass"), log
