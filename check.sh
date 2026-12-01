#!/usr/bin/env bash
# ハーネス：PYTHONPATH=src を付けて compileall と unittest discover を実行する
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH="src${PYTHONPATH:+:${PYTHONPATH}}"

TEST_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/cos-check.XXXXXX")"
cleanup() { local s=$?; trap - EXIT HUP INT TERM; rm -rf -- "$TEST_ROOT"; exit "$s"; }
trap cleanup EXIT
trap 'exit 129' HUP; trap 'exit 130' INT; trap 'exit 143' TERM

unset COS_MEMORY_HOME
export HOME="$TEST_ROOT/home" COS_HOME="$TEST_ROOT/cos" COS_WORKSPACE="$TEST_ROOT/workspace" CODEX_HOME="$TEST_ROOT/codex"
mkdir -p "$HOME" "$COS_HOME" "$COS_WORKSPACE"

python3 -m compileall -q src
python3 -m unittest discover -s tests
