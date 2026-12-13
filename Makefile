.PHONY: check fmt test live
check:
	uv run ruff format --check .
	uv run ruff check .
	uv run pytest -q
fmt:
	uv run ruff format .
	uv run ruff check --fix .
test:
	uv run pytest -q
live:
	CHARGEHAND_LIVE=1 uv run pytest -q -m live
