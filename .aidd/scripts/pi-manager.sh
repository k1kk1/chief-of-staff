#!/usr/bin/env bash
# Pi の Manager を Orca で起動し aidd-dev-pi スキルで再開させる（4役は Manager が Orca の worker として起動）
# 引数：Manager への指示（省略時は「再開」）
set -euo pipefail

cd "$(dirname "$0")/../.."

prompt="/skill:aidd-dev-pi ${*:-再開}"
prepared=$(python3 .aidd/scripts/pi_manager_naming.py prepare "$prompt") || {
  echo "pi-manager: could not determine a unique manager tab name; launch was not started" >&2
  exit 1
}
title=${prepared#*$'\t'}

# Keep Orca's original launch response on stdout for compatibility. If naming fails,
# report it without retrying: the session may already be running.
response=$(mktemp)
trap 'rm -f "$response"' EXIT
if ! orca agent launch --agent pi \
  --model openai/gpt-6.1-terra --effort medium \
  --worktree current --prompt "$prompt" --focus --json >"$response"; then
  cat "$response"
  echo "pi-manager: Orca launch failed; no tab rename was attempted" >&2
  exit 1
fi
cat "$response"
if ! python3 .aidd/scripts/pi_manager_naming.py rename "$response" --title "$title"; then
  exit 1
fi
