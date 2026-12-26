#!/usr/bin/env bash
# Scripted demo transcript. This is the exact sequence recorded into
# docs/demo/premerge-demo.cast: every command is echoed before it runs and
# every output line below is the real output of the installed `premerge`.
#
# Usage (from the repository root, with premerge on PATH):
#   bash demo/demo.sh
# Override the scratch directory with PREMERGE_DEMO_DIR if /tmp/premerge-demo
# is not writable.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${PREMERGE_DEMO_DIR:-/tmp/premerge-demo}"
FIXTURE="$WORK/repo"
PREMERGE_BIN="${PREMERGE:-premerge}"

cd "$REPO_ROOT"

step() {
  printf '\n$ %s\n' "$*"
}

pause() {
  sleep "${1:-2}"
}

quote() {
  case "$1" in
    *[[:space:]]*) printf '"%s"' "$1" ;;
    *) printf '%s' "$1" ;;
  esac
}

run() {
  printf '\n$'
  for arg in "$@"; do
    printf ' %s' "$(quote "$arg")"
  done
  printf '\n'
  "$@"
}

run "$PREMERGE_BIN" --version
pause 1

run bash demo/fixture/make_fixture.sh "$FIXTURE"
pause 2.5

step "cd $FIXTURE"
cd "$FIXTURE"
pause 1.5

run "$PREMERGE_BIN" init
pause 2

run "$PREMERGE_BIN" scan --base main \
  --branch agent-auth --branch agent-refresh \
  --branch agent-migrate-a --branch agent-migrate-b \
  --branch agent-deps-a --branch agent-deps-b
pause 6

printf '\n$ premerge gate; echo "exit=$?"\n'
set +e
"$PREMERGE_BIN" gate
gate_code=$?
set -e
printf 'exit=%s\n' "$gate_code"
pause 3.5

run "$PREMERGE_BIN" board --decide c5efeaab2=merge \
  --decide c72f37262=merge --note "merge both hard pairs"
pause 4

printf '\n$ premerge gate; echo "exit=$?"\n'
set +e
"$PREMERGE_BIN" gate
gate_code=$?
set -e
printf 'exit=%s\n' "$gate_code"
pause 3

run "$PREMERGE_BIN" report
pause 4.5
