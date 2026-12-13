"""The command-line entry points: the version flag, usage errors and their exit codes."""

import subprocess
import sys
from pathlib import Path

import pytest

import chargehand
from chargehand import cli

ENTRY_POINTS = {
    "script": [str(Path(sys.executable).with_name("chargehand"))],
    "module": [sys.executable, "-m", "chargehand"],
}


@pytest.mark.parametrize("entry", ENTRY_POINTS.values(), ids=ENTRY_POINTS.keys())
def test_cli_version(entry):
    result = subprocess.run(
        [*entry, "--version"], capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0
    assert result.stdout == f"chargehand {chargehand.__version__}\n"
    assert result.stderr == ""


def test_cli_unknown_command_exits_2(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["nosuch"])
    assert exc.value.code == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("usage: chargehand")
    assert "invalid choice: 'nosuch'" in err


def test_cli_no_command_exits_2(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("usage: chargehand")
