"""The command-line entry points: the version flag, usage errors and their exit codes."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from support import copy_toyrepo, git, make_repo, run_cli, write

import chargehand
from chargehand import cli, config
from chargehand.paths import Repo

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


def test_supervise_is_hidden_and_checks_its_run_id(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out, _ = capsys.readouterr()
    assert "dispatch" in out and "_supervise" not in out
    toy = copy_toyrepo(tmp_path / "toy")
    assert run_cli(capsys, "--repo", toy, "_supervise", "../x") == (
        2,
        "",
        "chargehand: not a run id: '../x'\n",
    )


def test_global_options_before_or_after_the_subcommand(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy")
    orders = [
        ["--json", "--repo", toy, "frontier"],
        ["frontier", "--json", "--repo", toy],
        ["--repo", toy, "frontier", "--json"],
        ["--json", "frontier", "--repo", toy],
    ]
    results = {run_cli(capsys, *args) for args in orders}
    assert len(results) == 1
    code, out, err = results.pop()
    assert (code, err) == (0, "")
    assert json.loads(out) == [
        {"ticket": "calc/01", "title": "Add sub", "path": ".scratch/calc/issues/01-add-sub.md"}
    ]


def test_repo_defaults_to_the_current_checkout(tmp_path, capsys, monkeypatch):
    toy = copy_toyrepo(tmp_path / "toy")
    monkeypatch.chdir(toy / "tests")
    assert run_cli(capsys, "frontier") == (0, "calc/01\n", "")


def test_init_writes_only_chargehand_toml(tmp_path, capsys):
    repo = make_repo(tmp_path / "repo")
    code, out, err = run_cli(capsys, "--repo", repo, "init")
    assert (code, err) == (0, "")
    assert out == (
        f"Wrote {repo / 'chargehand.toml'}.\n"
        "Next: set [verify] commands in chargehand.toml, then run `chargehand doctor`.\n"
    )
    assert (repo / "chargehand.toml").read_text() == config.TEMPLATE
    assert git(repo, "status", "--porcelain", "--untracked-files=all") == "?? chargehand.toml\n"
    (repo / "chargehand.toml").write_text('[verify]\ncommands = ["true"]\n')
    code, out, _ = run_cli(capsys, "--repo", repo, "init")
    assert code == 0
    assert out.startswith(f"{repo / 'chargehand.toml'} already exists; left it unchanged.\n")
    assert (repo / "chargehand.toml").read_text() == '[verify]\ncommands = ["true"]\n'


def test_tickets_prints_a_table_and_warns_on_stderr(tmp_path, capsys):
    toy = copy_toyrepo(tmp_path / "toy")
    write(toy / ".scratch" / "calc" / "issues", {"notes.md": "Not a ticket.\n"})
    assert run_cli(capsys, "--repo", toy, "tickets") == (
        0,
        "TICKET   STATE    TITLE\n"
        "calc/01  ready    Add sub\n"
        "calc/02  blocked  Add mul (waiting on calc/01)\n"
        "calc/03  blocked  Add div (waiting on calc/01)\n",
        "chargehand: warning: ignored .scratch/calc/issues/notes.md: "
        "the name isn't <NN>-<slug>.md\n",
    )


def test_errors_are_one_line_with_their_exit_code(tmp_path, capsys):
    missing = tmp_path / "missing"
    assert run_cli(capsys, "--repo", missing, "status") == (
        1,
        "",
        f"chargehand: not a directory: {missing}\n",
    )
    repo = make_repo(tmp_path / "repo")
    (repo / "chargehand.toml").write_text("[worker]\nmax_paralel = 3\n")
    code, out, err = run_cli(capsys, "--repo", repo, "status")
    assert (code, out) == (1, "")
    assert err == f"chargehand: {repo / 'chargehand.toml'}: unknown key 'max_paralel' in [worker]\n"


def test_io_errors_are_one_line_with_exit_1(tmp_path, capsys, monkeypatch):
    toy = copy_toyrepo(tmp_path / "toy")
    blocker = tmp_path / "a file"
    blocker.write_text("not a directory\n")
    monkeypatch.setenv("XDG_STATE_HOME", str(blocker))
    assert run_cli(capsys, "--repo", toy, "mark-done", "calc/01") == (
        1,
        "",
        f"chargehand: Not a directory: {Repo.discover(toy).state_root}\n",
    )
