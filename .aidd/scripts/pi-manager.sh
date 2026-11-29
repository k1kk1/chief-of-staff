#!/usr/bin/env bash
# Pi の Manager を Orca で起動し、AIDD 原本とプロジェクト設定を読み込ませる。
# 引数：Manager への指示（省略時は「再開」）
set -euo pipefail

cd "$(dirname "$0")/../.."
repo_root=$PWD
aidd_skill="${HOME:?}/.claude/skills/aidd-dev/SKILL.md"
adapter="${HOME:?}/.claude/skills/aidd-setup/references/adapters.md"
agent_config="$repo_root/.aidd/config/agents"
for source in "$aidd_skill" "$adapter" "$repo_root/AGENTS.md" \
  "$agent_config/README.md" "$agent_config/pi/settings.json" \
  "$agent_config/pi/aidd_dev_mid.json" "$agent_config/pi/aidd_dev_junior.json" \
  "$agent_config/pi/aidd_designer.json" "$agent_config/pi/aidd_reviewer.json"; do
  if [[ ! -f "$source" || ! -r "$source" ]]; then
    echo "pi-manager: required AIDD source is missing or unreadable: $source; launch was not started" >&2
    exit 1
  fi
done

model=openai/gpt-6.1-terra
model_label=
if [[ ${1-} == --model ]]; then
  if (( $# < 2 )); then
    echo 'pi-manager: --model requires provider/model; launch was not started' >&2
    exit 1
  fi
  model=$2
  shift 2
  if [[ ! $model =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*(/[a-zA-Z0-9][a-zA-Z0-9._-]*)+$ ]]; then
    echo 'pi-manager: invalid model; expected provider/model; launch was not started' >&2
    exit 1
  fi
  model_label=${model#*/}
fi
if [[ ${1-} == -- ]]; then
  shift
elif [[ ${1-} == -* ]]; then
  echo 'pi-manager: unknown option; use -- before an instruction beginning with -; launch was not started' >&2
  exit 1
fi
user_prompt=${*:-再開}
prompt="AIDD の Pi + Orca Manager として作業する。最初に汎用 AIDD 手順 $aidd_skill、Pi + Orca 実行環境アダプター $adapter、このリポジトリの規則 $repo_root/AGENTS.md、設定の案内 $agent_config/README.md、Pi のモデル・役割設定 $agent_config/pi/settings.json と $agent_config/pi/aidd_dev_mid.json $agent_config/pi/aidd_dev_junior.json $agent_config/pi/aidd_designer.json $agent_config/pi/aidd_reviewer.json を必ず読み、内容に従うこと。その後、次のユーザー指示を実行する: $user_prompt"
prepared=$(python3 .aidd/scripts/pi_manager_naming.py prepare --model-label "$model_label" -- "$user_prompt") || {
  echo "pi-manager: could not determine a unique manager tab name; launch was not started" >&2
  exit 1
}
title=${prepared#*$'\t'}

# Keep Orca's original launch response on stdout for compatibility. If naming fails,
# report it without retrying: the session may already be running.
response=$(mktemp)
trap 'rm -f "$response"' EXIT
if ! orca agent launch --agent pi \
  --model "$model" --effort medium \
  --worktree current --prompt "$prompt" --focus --json >"$response"; then
  cat "$response"
  echo "pi-manager: Orca launch failed; no tab rename was attempted" >&2
  exit 1
fi
cat "$response"
if ! python3 .aidd/scripts/pi_manager_naming.py rename "$response" --title "$title"; then
  exit 1
fi
