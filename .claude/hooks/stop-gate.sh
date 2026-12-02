#!/usr/bin/env bash
# Stop hook. If Python, config, docs or scripts changed since the last passing
# run, block the end of the turn while `ruff check` or the non-live tests fail.
# It gives up after 3 blocked attempts in a row, so the human can take over.
# The human (never Claude) can pause it by creating .claude/state/allow-red.
set -uo pipefail

root="${CLAUDE_PROJECT_DIR:-$(pwd)}"
cd "$root" || exit 0
[[ -f pyproject.toml ]] || exit 0

state="$root/.claude/state"
mkdir -p "$state"
[[ -f "$state/allow-red" ]] && exit 0

session="$(python3 -c 'import json, sys; print(json.load(sys.stdin).get("session_id") or "default")' 2>/dev/null || echo default)"
session="${session//[^A-Za-z0-9_-]/_}"
pass="$state/stop-gate.pass"
counter="$state/stop-gate.$session"

if [[ -f "$pass" ]]; then
  changed="$(find . \( -path ./.git -o -path ./.venv -o -path ./.claude -o -path ./spike/out -o -name __pycache__ -o -name .ruff_cache -o -name .pytest_cache \) -prune -o \
    \( -name '*.py' -o -name '*.toml' -o -name '*.json' -o -name '*.md' -o -name '*.sh' -o -name uv.lock \) -newer "$pass" -print -quit)"
  [[ -z "$changed" ]] && exit 0
fi

touch "$pass.next"
if out="$( { uv run --quiet ruff check . && uv run --quiet pytest -q -x ; } 2>&1 )"; then
  mv -f "$pass.next" "$pass"
  rm -f "$counter"
  exit 0
fi
rm -f "$pass.next"

attempts=$(( $(cat "$counter" 2>/dev/null || echo 0) + 1 ))
if (( attempts >= 3 )); then
  rm -f "$counter"
  exit 0
fi
echo "$attempts" > "$counter"
printf 'ruff check or the tests failed (attempt %d of 3). Fix this before finishing:\n%s\n' \
  "$attempts" "$(printf '%s\n' "$out" | tail -n 60)" >&2
exit 2
