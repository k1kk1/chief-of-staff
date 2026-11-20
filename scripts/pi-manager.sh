#!/usr/bin/env bash
# Pi の Manager を Orca で起動し aidd-dev-pi スキルで再開させる（4役は Manager が Orca の worker として起動）
# 引数：Manager への指示（省略時は「再開」）
set -euo pipefail

cd "$(dirname "$0")/.."

orca agent launch --agent pi \
  --model openai-codex/gpt-6.1-terra --effort medium \
  --worktree current --prompt "/skill:aidd-dev-pi ${*:-再開}" --focus --json
