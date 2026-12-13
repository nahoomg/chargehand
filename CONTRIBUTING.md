# Contributing

Chargehand is built in phases, listed in [docs/PLAN.md](docs/PLAN.md). Each phase gets one branch and one pull request.

## Set up
- Linux, Python 3.12 or later, git 2.38 or later, and [uv](https://docs.astral.sh/uv/).
- `uv sync` installs the package and the dev tools (pytest and ruff).

## Before every commit
- `make check` runs the ruff format check, ruff lint and every non-live test. It must pass.
- `make fmt` formats the code and applies safe lint fixes.

## Rules
- Runtime code uses the Python standard library only. Ask before adding a dependency.
- Commits follow [Conventional Commits](https://www.conventionalcommits.org/): one logical change per commit, with a subject of at most 72 characters.
- Branches are named `phase-<N>-<slug>`. Pull requests are merged with a merge commit.
- Every acceptance criterion in [docs/SPEC.md](docs/SPEC.md) has a test named after it, such as `test_ac3_3_stall_kills_whole_group`.
- Tests use the fake worker `tests/fake_agy.py` and never call the real `agy`. The exception is tests marked `live`: they spend quota, never run in CI, and run with `CHARGEHAND_LIVE=1 uv run pytest -q -m live`.
- Never weaken, skip or delete a test to make it pass. If a test is wrong, fix it in its own `test:` commit that explains why.
- Never commit secrets or `.env` files.

## Records
- Design: [docs/SPEC.md](docs/SPEC.md)
- Decisions: [docs/adr/](docs/adr/)
- Session log: [docs/PROGRESS.md](docs/PROGRESS.md)
