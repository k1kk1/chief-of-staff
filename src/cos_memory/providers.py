"""learn の実行役の名前・既定モデル・既定 effort・許可 effort の表。実行役の実装（review/）は import しない。"""

from __future__ import annotations

PROVIDER_NAMES = ("pi", "codex", "claude", "apple-fm")
DEFAULT_MODELS = {"pi": "openai/gpt-6-luna", "codex": "gpt-6-luna", "claude": "claude-sonnet-5-5", "apple-fm": "fm/system"}
DEFAULT_EFFORTS = {"pi": "medium", "codex": "low", "claude": None, "apple-fm": "off"}
EFFORTS = {"pi": ("off", "minimal", "low", "medium", "high", "xhigh", "max"),
           "codex": ("minimal", "low", "medium", "high", "xhigh"),
           "claude": ("low", "medium", "high", "xhigh", "max"),
           "apple-fm": ("off",)}


def resolve_selection(name: str, model: str | None, effort: str | None) -> tuple[str, str | None]:
    """実行役ごとの既定を補い effort を検証する。不正は ValueError（設定エラーとして扱う）。"""
    if name not in PROVIDER_NAMES:
        raise ValueError("未知の実行役: 利用できるのは " + " / ".join(PROVIDER_NAMES))
    model = (model or "").strip() or DEFAULT_MODELS[name]
    effort = (effort or "").strip() or DEFAULT_EFFORTS[name]
    if effort is not None and effort not in EFFORTS[name]:
        raise ValueError(f"{name} の effort は {' / '.join(EFFORTS[name])} のいずれか")
    return model, effort
