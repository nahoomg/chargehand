#!/usr/bin/env bash
# PostToolUse hook for Edit and Write. Formats and lints an edited Python file
# with ruff, checks shell scripts with `bash -n`, and checks that JSON parses.
# Fixture files are test data and are never touched. Exit 2 shows the problems
# to Claude; exit 0 reports nothing.
set -euo pipefail

file="$(python3 -c 'import json, sys; print((json.load(sys.stdin).get("tool_input") or {}).get("file_path", ""))' 2>/dev/null || true)"

root="${CLAUDE_PROJECT_DIR:-$(pwd)}"
[[ -n "$file" && -f "$file" ]] || exit 0
[[ "$file" == "$root"/* && "$file" != "$root"/tests/fixtures/* ]] || exit 0
cd "$root"

case "$file" in
  *.py)
    [[ -f pyproject.toml ]] || exit 0
    if ! out="$(uv run --quiet ruff format "$file" 2>&1)"; then
      printf 'ruff format failed on %s:\n%s\n' "$file" "$(printf '%s\n' "$out" | tail -n 40)" >&2
      exit 2
    fi
    if ! out="$(uv run --quiet ruff check "$file" 2>&1)"; then
      printf 'ruff check reported problems in %s:\n%s\n' "$file" "$(printf '%s\n' "$out" | tail -n 40)" >&2
      exit 2
    fi
    ;;
  *.sh)
    if ! out="$(bash -n "$file" 2>&1)"; then
      printf 'bash -n found a syntax error in %s:\n%s\n' "$file" "$out" >&2
      exit 2
    fi
    ;;
  *.json)
    if ! out="$(python3 -m json.tool "$file" 2>&1 >/dev/null)"; then
      printf '%s is not valid JSON:\n%s\n' "$file" "$out" >&2
      exit 2
    fi
    ;;
esac
exit 0
