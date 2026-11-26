#!/usr/bin/env python3
"""実ログの匿名化（許可リスト方式 既定は置換 .aidd/research/p0-findings.md §7）。

許可リスト（allowlist.json）にあるキー名・列挙値・組込みツール名・数値だけを残し それ以外の文字列と辞書キーは置換する。
構造（キー名・型・入れ子・順序）と値の形式（UUID・ID の接頭辞と桁数・時刻の書式・file://）は写す。
自由文（発話・応答・ツール引数・出力・タイトルなど）は固定の架空文にする。本文は手書きの架空の短文へ人が差し替える。

使い方（実ログの原本と中間ファイルは tests/memory/fixtures/・リポジトリ・チケットに置かない 出力先は一時ディレクトリ）
  python3 anonymize.py --out-dir /tmp/anon IN1.jsonl [IN2.jsonl ...]    # 複数ファイルは対応づけを共有する（sessionId の等値など）
  python3 anonymize.py IN.jsonl OUT.jsonl
  python3 anonymize.py --candidates IN.jsonl ...                          # 許可リストへの追加候補（人が判断する）
出力ファイル名は元のファイル名を使わない（anon-NN.jsonl）。標準出力は件数だけ（本文を出さない）。
変換後は validate.py で検証し 人の目視で実物の痕跡がないことを確認してから tests/memory/fixtures/ へ置く。
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import sys
import uuid
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixture_vocab import (  # noqa: E402
    DATE_RE, DEFAULT_ALLOWLIST, HEX_RE, HOME_RE, ISO_TS_RE, PREFIXED_ID_RE, UUID_RE, Allowlist, classify_dict,
    key_shape, load_allowlist, parse_embedded_json,
)

_NS = uuid.UUID("12345678-1234-5678-1234-567812345678")
_EPOCH_S, _EPOCH_MS = 1767225600, 1767225600000     # 2026-01-01T00:00:00Z


class Anonymizer:
    """1 回の実行（複数ファイル可）の中では 同じ元は同じ偽の値へ写す。"""

    def __init__(self, allow: Allowlist):
        self.allow = allow
        self.uuid_map: dict[str, str] = {}
        self.id_map: dict[str, str] = {}
        self.seg_map: dict[str, str] = {}
        self.key_map: dict[str, str] = {}
        self.mcp_map: dict[str, str] = {}
        self.skill_map: dict[str, str] = {}
        self.agent_map: dict[str, str] = {}
        self.first_ts: datetime.datetime | None = None
        self.base_ts = datetime.datetime(2026, 1, 1, 0, 0, 0)
        self.counts: Counter = Counter()

    # --- 形式を保つ偽の値 -----------------------------------------------------------------
    def fake_uuid(self, value: str) -> str:
        key = value.lower()
        if key not in self.uuid_map:
            self.uuid_map[key] = str(uuid.uuid5(_NS, "u%d" % len(self.uuid_map)))
        return self.uuid_map[key]

    def fake_id(self, value: str) -> str:
        """接頭辞と桁数を保ち 本体を決定的なハッシュに置換する。"""
        if value not in self.id_map:
            match = re.match(r"^([A-Za-z]+[_-])", value)
            prefix = match.group(1) if match else ""
            body = len(value) - len(prefix)
            digest = hashlib.sha256(("id%d" % len(self.id_map)).encode()).hexdigest() * 3
            self.id_map[value] = prefix + digest[:body]
        return self.id_map[value]

    def fake_path(self, value: str) -> str:
        """/Users/<名前> を /home/user へ 各要素を dirN へ（前方一致の関係を保つ）file:// は残す。"""
        scheme = ""
        if value.startswith("file://"):
            scheme, value = "file://", value[len("file://"):]
        match = HOME_RE.match(value)
        if match:
            head, rest = "/home/user", value[match.end():]
        elif value.startswith("/"):
            head, rest = "", value.lstrip("/")
        else:
            head, rest = "", value
        out = []
        for segment in (s for s in rest.split("/") if s != ""):
            if segment not in self.seg_map:
                self.seg_map[segment] = "dir%d" % len(self.seg_map)
            out.append(self.seg_map[segment])
        body = "/".join(out)
        if head:
            return scheme + head + ("/" + body if body else "")
        return scheme + ("/" if value.startswith("/") else "") + body

    def shift_ts(self, value: str) -> str:
        """先頭を 2026-01-01T00:00:00Z へ平行移動（間隔と小数桁を保つ）。"""
        match = ISO_TS_RE.match(value)
        t = datetime.datetime.strptime(match.group(1) + "T" + match.group(2), "%Y-%m-%dT%H:%M:%S")
        if self.first_ts is None:
            self.first_ts = t
        shifted = self.base_ts + (t - self.first_ts)
        return shifted.strftime("%Y-%m-%dT%H:%M:%S") + (match.group(3) or "") + "Z"

    @staticmethod
    def _mapped(table: dict, prefix: str, value: str) -> str:
        if value not in table:
            table[value] = "%s%d" % (prefix, len(table) + 1)
        return table[value]

    def keyn(self, key: str) -> str:
        if key not in self.key_map:
            self.key_map[key] = "key%d" % len(self.key_map)
        return self.key_map[key]

    def fake_mcp(self, value: str) -> str:
        if value not in self.mcp_map:
            n = len(self.mcp_map) + 1
            self.mcp_map[value] = "mcp__server%d__tool%d" % (n, n)
        return self.mcp_map[value]

    def synth(self, key: str, value: str) -> str:
        """自由文は固定の架空文（短・中・長）出力系は行数を保つ。"""
        self.counts["text_replaced"] += 1
        if key in self.allow.output_keys:
            lines = value.count("\n") + 1
            return "\n".join("sample output line %d" % (i + 1) for i in range(min(lines, 200)))
        n = len(value)
        return "[sample %s text]" % ("short" if n <= 80 else "medium" if n <= 600 else "long")

    # --- 走査 ----------------------------------------------------------------------------
    def anon(self, value, key: str = "", parent=None, mode: str = "normal", in_list: bool = False):
        allow = self.allow
        if isinstance(value, dict):
            keys_open, child_mode, input_builtin = classify_dict(allow, None if in_list else key, parent, mode)
            out = {}
            for k, item in value.items():
                if keys_open:
                    new_key = k if (input_builtin and k in allow.builtin_input_keys) else self.keyn(k)
                else:
                    new_key = k if k in allow.key_allow else self.keyn(k)
                if new_key != k:
                    self.counts["key_replaced"] += 1
                out[new_key] = self.anon(item, k, value, child_mode)
            return out
        if isinstance(value, list):
            return [self.anon(item, key, parent, mode, True) for item in value]
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            if key in allow.epoch_keys and value > 10 ** 8:
                self.counts["epoch_shifted"] += 1
                if value < 10 ** 11:
                    return type(value)(_EPOCH_S + (value % 100000))
                return type(value)(_EPOCH_MS + (value % 100000000))
            return value
        return self.leaf(value, key, mode)

    def leaf(self, value: str, key: str, mode: str):
        allow = self.allow
        if key in allow.drop_to_empty:
            self.counts["dropped"] += 1
            return ""
        if ISO_TS_RE.match(value):
            return self.shift_ts(value)
        if DATE_RE.match(value):
            return "2026-01-01"
        if UUID_RE.match(value):
            self.counts["uuid_mapped"] += 1
            return self.fake_uuid(value)
        if PREFIXED_ID_RE.match(value) or HEX_RE.match(value):
            self.counts["id_mapped"] += 1
            return self.fake_id(value)
        inner = parse_embedded_json(value)
        if inner is not None:                         # 文字列に埋め込まれた JSON：中身を同じ規則で変換して再び文字列化
            self.counts["embedded_json"] += 1
            return json.dumps(self.anon(inner, key, None, "deep"), ensure_ascii=False, separators=(",", ":"))
        if (key in allow.path_keys or HOME_RE.match(value)) and "\n" not in value and len(value) < 1000:
            self.counts["path_mapped"] += 1
            return self.fake_path(value)
        if mode == "deep":
            return self.synth(key, value)
        if key in allow.toolname_keys:
            if value in allow.builtin_tools:
                return value
            if value.startswith("mcp__"):
                self.counts["mcp_replaced"] += 1
                return self.fake_mcp(value)
            return self.synth(key, value)
        if key in allow.skill_keys:
            return self._mapped(self.skill_map, "skill-", value)
        if key in allow.agent_keys:
            return value if value in allow.builtin_agent_types else self._mapped(self.agent_map, "agent-", value)
        if key in ("gitBranch", "branch"):
            return value if value == "HEAD" else "sample-branch"
        values = allow.enum_values.get(key)
        if values is not None and value in values:
            self.counts["kept_enum"] += 1
            return value
        return self.synth(key, value)


def anonymize_lines(lines, anonymizer: Anonymizer) -> tuple[list[str], int]:
    """JSONL の行（bytes）を変換する。戻り値は (変換後の行, 解析できずに飛ばした行数)。"""
    out: list[str] = []
    skipped = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            skipped += 1
            continue
        out.append(json.dumps(anonymizer.anon(record), ensure_ascii=False, separators=(",", ":")))
    return out, skipped


def find_candidates(lines, allow: Allowlist) -> dict:
    """許可リストへの追加候補（観測したが許可リストに無いキー名・列挙値・組込みらしいツール名）。追加は人が判断する。"""
    keys: Counter = Counter()
    enums: dict[str, Counter] = {}
    tools: Counter = Counter()

    def walk(value, key, parent, mode, in_list=False):
        if isinstance(value, dict):
            keys_open, child_mode, _ = classify_dict(allow, None if in_list else key, parent, mode)
            for k, item in value.items():
                if not keys_open and key_shape(k) == "token" and k not in allow.key_allow:
                    keys[k] += 1
                walk(item, k, value, child_mode)
        elif isinstance(value, list):
            for item in value:
                walk(item, key, parent, mode, True)
        elif isinstance(value, str):
            inner = parse_embedded_json(value)
            if inner is not None:
                walk(inner, key, None, "deep")
                return
            if mode == "deep":
                return
            if key in allow.enum_keys and re.fullmatch(r"[A-Za-z0-9_.:\-/]{1,40}", value):
                if value not in allow.enum_values.get(key, ()):
                    enums.setdefault(key, Counter())[value] += 1
            if key in allow.toolname_keys and not value.startswith("mcp__") and value not in allow.builtin_tools \
                    and re.fullmatch(r"[A-Za-z0-9_]{1,40}", value):
                tools[value] += 1

    for line in lines:
        try:
            walk(json.loads(line), "", None, "normal")
        except (ValueError, RecursionError):
            continue
    return {"keys": dict(keys), "enum_values": {k: dict(v) for k, v in enums.items()}, "tool_names": dict(tools)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="実ログを許可リスト方式で匿名化する（件数だけを出力）")
    parser.add_argument("inputs", nargs="+", help="入力の JSONL（--out-dir なら複数可 そうでなければ IN OUT）")
    parser.add_argument("--out-dir", help="出力先の一時ディレクトリ（anon-NN.jsonl を作る）")
    parser.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST))
    parser.add_argument("--candidates", action="store_true", help="許可リストへの追加候補を表示する（変換はしない）")
    args = parser.parse_args(argv)
    allow = load_allowlist(args.allowlist)

    if args.candidates:
        lines = [line for path in args.inputs for line in Path(path).read_bytes().split(b"\n")]
        found = find_candidates(lines, allow)
        print("keys:", " ".join(sorted(found["keys"])) or "(none)")
        for key, values in sorted(found["enum_values"].items()):
            print(f"enum {key}:", " ".join(sorted(values)))
        print("tool_names:", " ".join(sorted(found["tool_names"])) or "(none)")
        return 0

    if args.out_dir:
        out_paths = [Path(args.out_dir) / f"anon-{i + 1:02d}.jsonl" for i in range(len(args.inputs))]
        in_paths = [Path(p) for p in args.inputs]
        out_paths[0].parent.mkdir(parents=True, exist_ok=True)
    else:
        if len(args.inputs) != 2:
            parser.error("--out-dir を使わないときは IN OUT の 2 つを指定する")
        in_paths, out_paths = [Path(args.inputs[0])], [Path(args.inputs[1])]

    anonymizer = Anonymizer(allow)
    for src, dst in zip(in_paths, out_paths):
        rows, skipped = anonymize_lines(src.read_bytes().split(b"\n"), anonymizer)
        dst.write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
        print(f"{dst.name}: records={len(rows)} skipped={skipped}")
    print("counts:", dict(anonymizer.counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
