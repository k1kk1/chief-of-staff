#!/usr/bin/env bash
# ハーネス：PYTHONPATH=src を付けて compileall と unittest discover を順に実行する（詳細設計 §11・§14）
# 終了コード：0 = すべて成功 / 0 以外 = どちらかが失敗
set -euo pipefail

cd "$(dirname "$0")"

export PYTHONPATH="src${PYTHONPATH:+:${PYTHONPATH}}"

# The complete test suite must never inherit paths to a user's COS settings or data.
TEST_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/cos-check.XXXXXX")"
cleanup() {
  local status=$?
  trap - EXIT HUP INT TERM
  rm -rf -- "$TEST_ROOT"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

unset AI_COMPANION_HOME XDG_DATA_HOME CHIEF_OF_STAFF_WORKSPACE_ROOT COS_MEMORY_HOME
export HOME="$TEST_ROOT/home"
export COS_HOME="$TEST_ROOT/cos"
export COS_WORKSPACE="$TEST_ROOT/workspace"
export CODEX_HOME="$TEST_ROOT/codex"
mkdir -p "$HOME" "$COS_HOME" "$COS_WORKSPACE"

python3 -m compileall -q src
python3 -m unittest discover -s tests
