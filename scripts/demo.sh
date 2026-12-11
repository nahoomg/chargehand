#!/usr/bin/env bash
# SPEC §12.1's feature flow, run with the fake worker on a temporary copy of the toy repo:
# three tickets, one conflict, a second attempt, then the integration branch's graph and
# pytest on its head. The state root and git's global config live in the temporary
# directory too, so nothing outside it changes. It never calls the real agy.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/chargehand-demo.XXXXXX")
repo="$work/toy"
export XDG_STATE_HOME="$work/state"
export GIT_CONFIG_GLOBAL="$work/gitconfig" GIT_CONFIG_NOSYSTEM=1
export FAKE_AGY_PLAN="$here/tests/fixtures/calc-plan.json"
printf '[user]\n\tname = Chargehand Demo\n\temail = demo@localhost\n' >"$GIT_CONFIG_GLOBAL"

chargehand() {
  uv run --project "$here" --quiet chargehand --repo "$repo" "$@"
}

ch() {
  printf '\n$ chargehand %s\n' "$*"
  chargehand "$@"
}

approve() {
  ch review "$1" --verdict approve --notes-file "$work/notes.md"
}

cleanup() {
  # Stop any run still going, so no supervisor or worker outlives the demo.
  local active="" run
  if [ -d "$repo/.git" ]; then
    active=$(chargehand status --json 2>/dev/null |
      python3 -c 'import json, sys; print(*json.load(sys.stdin)["active"])') || true
  fi
  for run in $active; do
    chargehand cancel "$run" >/dev/null 2>&1 || true
  done
  rm -rf "$work"
}
trap cleanup EXIT

# The toy repo, committed on main, with chargehand.toml pointing at the fake worker.
uv run --project "$here" --quiet python - "$here/tests" "$repo" <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from support import copy_toyrepo

copy_toyrepo(Path(sys.argv[2]))
PY
echo "Looks right." >"$work/notes.md"

ch frontier
ch dispatch calc/01
ch wait calc-01-a1
approve calc-01-a1
ch accept calc-01-a1

ch frontier
ch dispatch calc/02
ch dispatch calc/03
ch wait --all calc-02-a1 calc-03-a1
approve calc-02-a1
ch accept calc-02-a1
approve calc-03-a1
code=0
ch accept calc-03-a1 || code=$?
if [ "$code" -ne 5 ]; then
  echo "demo: expected accept to exit 5 on the conflict, not $code" >&2
  exit 1
fi

ch frontier
ch dispatch calc/03
ch wait calc-03-a2
approve calc-03-a2
ch accept calc-03-a2

printf '\n$ git log --oneline --graph crew/integration/calc\n'
git -C "$repo" log --oneline --graph crew/integration/calc
git clone -q --branch crew/integration/calc "$repo" "$work/head"
printf '\n$ python -m pytest -q   # on the head of crew/integration/calc\n'
(cd "$work/head" && uv run --project "$here" --quiet python -m pytest -q -p no:cacheprovider)
