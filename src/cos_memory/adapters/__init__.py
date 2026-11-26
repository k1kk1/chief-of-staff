"""アダプタの登録簿（C02）。agent_kind からアダプタと parser_version を引く。"""

from __future__ import annotations

from ..normalize import redact
from .base import Adapter
from .claude_code import ClaudeCodeAdapter
from .codex import CodexAdapter

ADAPTERS: dict[str, type[Adapter]] = {
    CodexAdapter.agent_kind: CodexAdapter,
    ClaudeCodeAdapter.agent_kind: ClaudeCodeAdapter,
}


def get_adapter(agent_kind: str) -> Adapter:
    """バッチごとの新しいアダプタ（状態はバッチをまたいで持ち越さない）。"""
    try:
        return ADAPTERS[agent_kind]()
    except KeyError:
        raise ValueError(f"未知の agent_kind: {agent_kind}") from None


def parser_version_for(agent_kind: str) -> str:
    """現行の parser_version：アダプタの版 + 秘匿化の版（秘匿化の規則を変えたら上がる §7.5）。"""
    return f"{get_adapter(agent_kind).parser_version}+r{redact.REDACTION_VERSION}"
