"""fixture の変換器（anonymize.py）と検証器（validate.py）が共有する語彙・形式の判定（p0-findings §7）。

- 許可リスト（allowlist.json）の読込：キー名・列挙値・組込みツール名・組込みエージェント種別・親キー（R2-02 リポジトリに保全）
- 値の形式の判定：UUID・接頭辞つき ID・16 進 ID・時刻・パス
- 生成プレースホルダ族（R2-04）：変換器が置換先として作る語。検証器の「許可リスト外の文字列の残存」判定から除く
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_ALLOWLIST = HERE / "allowlist.json"

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
UUID_ANY = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# 接頭辞 + 区切り + 数字を含む 8 文字以上の英数字（item_completed などの種別名を ID と誤判定しないため数字を含む場合に限る）
PREFIXED_ID_RE = re.compile(
    r"^(call|toolu|req|msg|resp|rs|fc|ctc|agent|item|run|turn|srvtoolu)[_-](?=[A-Za-z0-9]*\d)[A-Za-z0-9]{8,}$")
HEX_RE = re.compile(r"^[0-9a-f]{16,64}$")
ISO_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(\.\d+)?Z$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TOKEN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
HOME_RE = re.compile(r"^(file://)?(/Users/[^/]+|~)(/|$)")

# 変換器が置換先として作る語の族（R2-04）。検証器は これに一致する出力を「元の文字列の残存」と見なさない
PLACEHOLDER_PATTERNS = (
    re.compile(r"^key\d+$"),                                   # データ由来の辞書キー
    re.compile(r"^dir\d+$"),                                   # パスの要素
    re.compile(r"^skill-\d+$"),                                # スキル名
    re.compile(r"^agent-\d+$"),                                # 組込み以外のエージェント名
    re.compile(r"^mcp__server\d+__tool\d+$"),                  # MCP のツール名
    re.compile(r"^sample-branch$"),                            # ブランチ名
    re.compile(r"^\[sample (short|medium|long) text\]$"),     # 自由文
    re.compile(r"^sample output line \d+(\nsample output line \d+)*$"),   # 出力（行数を保つ）
    re.compile(r"^/home/user(/dir\d+)*$"),                     # ホーム配下のパス
    re.compile(r"^(file://)?/home/user(/dir\d+)*$"),
    re.compile(r"^/(dir\d+)(/dir\d+)*$"),
    re.compile(r"^2026-01-01(T\d{2}:\d{2}:\d{2}(\.\d+)?Z)?$"),  # 平行移動した時刻
)
PLACEHOLDER_WORDS = frozenset({"sample", "short", "medium", "long", "text", "output", "line", "home", "user", "dir",
                               "key", "skill", "agent", "mcp", "server", "tool", "branch", "head"})


def is_placeholder(value: str) -> bool:
    """変換器が作る置換先の族に一致するか。"""
    return any(p.match(value) for p in PLACEHOLDER_PATTERNS)


@dataclass(frozen=True)
class Allowlist:
    key_allow: frozenset
    builtin_input_keys: frozenset
    enum_values: dict
    builtin_tools: frozenset
    builtin_agent_types: frozenset
    shallow_open: frozenset
    deep_open: frozenset
    enum_keys: tuple
    toolname_keys: frozenset
    skill_keys: frozenset
    agent_keys: frozenset
    path_keys: frozenset
    epoch_keys: frozenset
    output_keys: frozenset
    drop_to_empty: frozenset

    @property
    def closed_keys(self) -> frozenset:
        return self.key_allow | self.builtin_input_keys

    @property
    def closed_values(self) -> frozenset:
        values = set().union(*self.enum_values.values()) if self.enum_values else set()
        return frozenset(values | self.builtin_tools | self.builtin_agent_types | {"HEAD"})


def load_allowlist(path: Path | str = DEFAULT_ALLOWLIST) -> Allowlist:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    parents, values = data["parent_keys"], data["value_keys"]
    return Allowlist(
        key_allow=frozenset(data["key_allow"]),
        builtin_input_keys=frozenset(data["builtin_input_keys"]),
        enum_values={k: frozenset(v) for k, v in data["enum_values"].items()},
        builtin_tools=frozenset(data["builtin_tools"]),
        builtin_agent_types=frozenset(data["builtin_agent_types"]),
        shallow_open=frozenset(parents["shallow_open"]),
        deep_open=frozenset(parents["deep_open"]),
        enum_keys=tuple(values["enum_keys"]),
        toolname_keys=frozenset(values["toolname_keys"]),
        skill_keys=frozenset(values["skill_keys"]),
        agent_keys=frozenset(values["agent_keys"]),
        path_keys=frozenset(values["path_keys"]),
        epoch_keys=frozenset(values["epoch_keys"]),
        output_keys=frozenset(values["output_keys"]),
        drop_to_empty=frozenset(values["drop_to_empty"]),
    )


def key_shape(key: str) -> str:
    """キー名の形：id / path / ext / mcp / nontoken / long / token（token だけが許可リストの候補になる）。"""
    if UUID_RE.match(key) or PREFIXED_ID_RE.match(key) or HEX_RE.match(key):
        return "id"
    if "/" in key or "\\" in key:
        return "path"
    if re.search(r"\.[A-Za-z0-9]{1,6}$", key):
        return "ext"
    if key.startswith("mcp__"):
        return "mcp"
    if not TOKEN_RE.match(key):
        return "nontoken"
    if len(key) > 64:
        return "long"
    return "token"


def classify_dict(allow: Allowlist, key: str | None, parent: object, mode: str) -> tuple[bool, str, bool]:
    """キー key の下の辞書について (子のキーがデータ由来か, 子の値の mode, 組込みツールの input か) を返す。"""
    if mode == "deep":
        return True, "deep", False
    if key in allow.deep_open:
        return True, "deep", False
    if key in allow.shallow_open:
        return True, "normal", False
    if key == "input" and isinstance(parent, dict) and parent.get("type") == "tool_use":
        name = parent.get("name")
        builtin = isinstance(name, str) and not name.startswith("mcp__")
        return True, "deep", builtin
    return False, "normal", False


def parse_embedded_json(text: str):
    """文字列に埋め込まれた JSON（辞書または配列）を返す。そうでなければ None。"""
    stripped = text.lstrip()
    if stripped[:1] in ("{", "[") and len(stripped) < 2_000_000:
        try:
            inner = json.loads(stripped)
        except (ValueError, RecursionError):
            return None
        if isinstance(inner, (dict, list)):
            return inner
    return None
