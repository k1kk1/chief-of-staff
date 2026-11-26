#!/usr/bin/env python3
"""匿名化の検証器（.aidd/research/p0-findings.md §7.4）。元ログと変換後を突き合わせて 次を自動で確かめる。

  1. 構造と形式の一致：配列の長さ・辞書のキー数・型が一致し キーは「同じで許可リストにある」か「keyN」のどちらか。
     file://（PATH 系のキーだけ）・ID の接頭辞と桁数・UUID の形・時刻の書式が位置ごとに同じ
  2. 許可リスト外の文字列の残存 0：元のどこかにそのまま現れる文字列・キーは 許可リスト（閉じた一覧）にあるか
     生成プレースホルダ族（R2-04）に当たるものだけ 元との 16 文字連続の共通部分も許可リストの語で説明できるものだけ
  3. 拒否リストの残存 0：元ログから抽出した語（ユーザー名・パスの各要素・プロジェクト／スキル／エージェント／MCP サーバ名・
     ファイル名・ホスト名・タイトル・ブランチ）が変換後に無い（許可リストの語と生成プレースホルダ族は除く）
  4. 秘匿情報の走査：ホームのパス・メール・URL・既知のトークン形式 元の UUID と ID の残存 0
  5. 非 ASCII の残存 0（派生ファイルのみ 手書きの本文を足した後は --hand-written で外す）

完全な非残存の保証ではない（許可リストの語に固有名が混ざる場合など）。人の目視を併用する。
出力は件数だけ（既定）。--show は違反した語の先頭 24 文字を出す：実ログの語が混ざり得るため 出力を保存・転記しない。

使い方: python3 validate.py ORIG1.jsonl ANON1.jsonl [ORIG2.jsonl ANON2.jsonl ...] [--show] [--hand-written]
終了コード: 0 = 違反なし / 1 = 違反あり
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixture_vocab import (  # noqa: E402
    DATE_RE, DEFAULT_ALLOWLIST, HEX_RE, ISO_TS_RE, PLACEHOLDER_WORDS, PREFIXED_ID_RE, UUID_ANY, UUID_RE, Allowlist,
    is_placeholder, key_shape, load_allowlist, parse_embedded_json,
)

SHINGLE = 16
KEYN = re.compile(r"^key\d+$")
PATH_HIT = re.compile(r"(?:file://)?/Users/([A-Za-z0-9._\-]+)((?:/[^\s\"'`<>)\],;:]*)?)")
TILDE_HIT = re.compile(r"~/([^\s\"'`<>)\],;:]+)")
MCP_HIT = re.compile(r"mcp__([A-Za-z0-9_\-.]+?)__([A-Za-z0-9_\-.]+)")
URL_HIT = re.compile(r"https?://([A-Za-z0-9.\-]+)(?:/([A-Za-z0-9._\-]+)(?:/([A-Za-z0-9._\-]+))?)?")
SCANS = {
    "home_path": re.compile(r"/Users/[A-Za-z0-9._-]+"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "token_format": re.compile(r"\b(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{12,})\b"),
    "url": re.compile(r"https?://[^\s\"']+"),
}


@dataclass
class Report:
    records: int = 0
    positions: int = 0
    violations: Counter = field(default_factory=Counter)
    counts: Counter = field(default_factory=Counter)
    examples: dict = field(default_factory=dict)
    reject_tokens: int = 0
    reject_excluded: int = 0
    reject_hits: int = 0

    @property
    def ok(self) -> bool:
        return not self.violations


def _fmt_class(value: str, key: str, allow: Allowlist) -> str | None:
    """値の形式の分類。file:// は PATH 系のキーの値だけを対象にする（R2-04 自由文の file:// を誤検出しない）。"""
    if value.startswith("file://"):
        return "file-uri" if key in allow.path_keys else None
    if UUID_RE.match(value):
        return "uuid"
    match = ISO_TS_RE.match(value)
    if match:
        return "iso-ts:%d" % len(match.group(3) or "")
    if DATE_RE.match(value):
        return "date"
    if PREFIXED_ID_RE.match(value):
        return "prefixed-id:" + re.match(r"^([A-Za-z]+[_-])", value).group(1) + ":%d" % len(value)
    if HEX_RE.match(value):
        return "hex-id:%d" % len(value)
    return None


def validate(pairs: list[tuple[list, list]], allow: Allowlist, *, show: bool = False, hand_written: bool = False) -> Report:
    """pairs は (元のレコードの配列, 変換後のレコードの配列) の並び。全ファイルの和集合で残存を検査する。"""
    report = Report()
    closed_keys, closed_values = allow.closed_keys, allow.closed_values
    orig_strings: set[str] = set()
    anon_strings: set[str] = set()
    orig_keys: set[str] = set()
    anon_keys: set[str] = set()

    def note(kind: str, detail: str = "") -> None:
        report.violations[kind] += 1
        if show and kind not in report.examples:
            report.examples[kind] = detail[:24]

    def align(o, a, key: str) -> None:
        report.positions += 1
        if isinstance(o, dict):
            if not isinstance(a, dict) or len(o) != len(a):
                note("shape-dict")
                return
            for (ok, ov), (ak, av) in zip(o.items(), a.items()):
                orig_keys.add(ok)
                anon_keys.add(ak)
                if ak == ok:
                    report.counts["keys_kept"] += 1
                    if ok not in closed_keys:
                        note("kept-key-not-in-allowlist", ok)
                else:
                    report.counts["keys_replaced"] += 1
                    if not KEYN.match(ak):
                        note("key-replaced-not-keyN", ak)
                align(ov, av, ok)
        elif isinstance(o, list):
            if not isinstance(a, list) or len(o) != len(a):
                note("shape-list")
                return
            for ov, av in zip(o, a):
                align(ov, av, key)
        elif isinstance(o, str):
            if not isinstance(a, str):
                note("type-str")
                return
            inner_o, inner_a = parse_embedded_json(o), parse_embedded_json(a)
            if inner_o is not None:
                if inner_a is None:
                    note("embedded-json-lost")
                    return
                report.counts["embedded_json"] += 1
                align(inner_o, inner_a, key)
                return
            orig_strings.add(o)
            anon_strings.add(a)
            class_o = _fmt_class(o, key, allow)
            if class_o is not None:
                report.counts["format_checked"] += 1
                class_a = _fmt_class(a, key, allow)
                if class_o == "file-uri":
                    if not a.startswith("file://"):
                        note("format-changed:file-uri", o)
                elif class_a != class_o:
                    note("format-changed:" + class_o.split(":")[0], o)
            if a == o and o != "":
                report.counts["verbatim_strings"] += 1
                if o not in closed_values and not is_placeholder(o):
                    note("verbatim-string-not-in-vocabulary", o)
        else:
            if o != a and key not in allow.epoch_keys:
                note("number-or-bool-changed")

    originals: list = []
    for orig, anon in pairs:
        if len(orig) != len(anon):
            note("record-count")
            continue
        for ra, rb in zip(orig, anon):
            report.records += 1
            originals.append(ra)
            align(ra, rb, "")

    # --- 位置を問わない完全一致 ---
    for value in anon_strings:
        if value != "" and value in orig_strings and value not in closed_values and not is_placeholder(value):
            note("global-verbatim-string-not-in-vocabulary", value)
    for key in anon_keys:
        if key in orig_keys and key not in closed_keys and not KEYN.match(key):
            note("global-verbatim-key-not-in-allowlist", key)

    # --- 16 文字連続の共通部分は 閉じた語彙で説明できるものだけ ---
    def shingles(strings) -> set[int]:
        out: set[int] = set()
        for s in strings:
            for i in range(0, len(s) - SHINGLE + 1):
                out.add(hash(s[i:i + SHINGLE]))
        return out

    orig_shingles = shingles(s for s in orig_strings | orig_keys if len(s) >= SHINGLE)
    vocabulary = shingles(s for s in (set(closed_keys) | set(closed_values)) if len(s) >= SHINGLE)
    shared = unexplained = 0
    for s in anon_strings | anon_keys:
        if len(s) < SHINGLE or is_placeholder(s):
            continue
        for i in range(0, len(s) - SHINGLE + 1):
            h = hash(s[i:i + SHINGLE])
            if h in orig_shingles:
                shared += 1
                if h not in vocabulary:
                    unexplained += 1
    report.counts["shingles_shared"] = shared
    report.counts["shingles_unexplained"] = unexplained
    if unexplained:
        report.violations["shingle-unexplained"] += unexplained

    # --- 拒否リスト（元ログから抽出した語）の残存 ---
    reject = _reject_terms(originals, allow)
    vocab_lower = {x.lower() for x in (closed_keys | closed_values)} | PLACEHOLDER_WORDS
    filtered = {t: c for t, c in reject.items() if t not in vocab_lower and not is_placeholder(t)}
    report.reject_tokens = len(filtered)
    report.reject_excluded = len(reject) - len(filtered)
    scanned = "\n".join(sorted(
        s.lower() for s in (anon_strings | anon_keys)
        if s not in closed_values and s not in closed_keys and not is_placeholder(s)))
    for token, category in filtered.items():
        if _contains_word(scanned, token):
            report.reject_hits += 1
            report.violations["reject-list-residue"] += 1
            if show and "reject-list-residue" not in report.examples:
                report.examples["reject-list-residue"] = category

    # --- 秘匿情報の走査と 元の UUID・ID の残存 ---
    raw = "\n".join(json.dumps(r, ensure_ascii=False) for _, anon in pairs for r in anon)
    for name, regex in SCANS.items():
        hits = len(regex.findall(raw))
        report.counts["scan_" + name] = hits
        if hits:
            report.violations["scan:" + name] += hits
    low = raw.lower()
    orig_uuids = {m.lower() for s in orig_strings for m in UUID_ANY.findall(s)}
    surviving_uuids = sum(1 for u in orig_uuids if u in low)
    orig_ids = {s for s in orig_strings if PREFIXED_ID_RE.match(s) or HEX_RE.match(s)}
    surviving_ids = sum(1 for u in orig_ids if u in raw)
    report.counts.update({"orig_uuids": len(orig_uuids), "orig_uuids_surviving": surviving_uuids,
                          "orig_ids": len(orig_ids), "orig_ids_surviving": surviving_ids})
    if surviving_uuids:
        report.violations["original-uuid-survives"] += surviving_uuids
    if surviving_ids:
        report.violations["original-id-survives"] += surviving_ids
    non_ascii = sum(1 for c in raw if ord(c) > 127)
    report.counts["non_ascii_chars"] = non_ascii
    if non_ascii and not hand_written:
        report.violations["non-ascii"] += non_ascii
    return report


def _contains_word(text: str, token: str) -> bool:
    start = 0
    while True:
        i = text.find(token, start)
        if i < 0:
            return False
        before = text[i - 1] if i > 0 else " "
        after = text[i + len(token)] if i + len(token) < len(text) else " "
        if not before.isalnum() and not after.isalnum():
            return True
        start = i + 1


def _reject_terms(records: list, allow: Allowlist) -> dict[str, str]:
    """元ログから拒否リストの語（ユーザー名・パスの要素・プロジェクト名など）を抽出する。"""
    reject: dict[str, str] = {}

    def add(token: str, category: str) -> None:
        t = token.strip().strip("./-_").lower()
        if len(t) >= 4 and not t.isdigit():
            reject.setdefault(t, category)
            if "." in t:  # ファイル名の語幹
                stem = t.rsplit(".", 1)[0]
                if len(stem) >= 4:
                    reject.setdefault(stem, category)

    def harvest_text(text: str) -> None:
        for m in PATH_HIT.finditer(text):
            add(m.group(1), "user")
            for segment in m.group(2).split("/"):
                if segment:
                    add(segment, "path-segment")
        for m in TILDE_HIT.finditer(text):
            for segment in m.group(1).split("/"):
                if segment:
                    add(segment, "path-segment")
        for m in MCP_HIT.finditer(text):
            add(m.group(1), "mcp-server")
            add(m.group(2), "mcp-tool")
        for m in URL_HIT.finditer(text):
            for group in m.groups():
                if group:
                    add(group, "url-part")

    def harvest(obj, key: str, parent) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if key_shape(k) in ("path", "ext"):
                    harvest_text(k if k.startswith("/") else "/Users/x/" + k)
                    for segment in k.split("/"):
                        add(segment, "path-segment")
                if k.startswith("mcp__"):
                    harvest_text(k)
                harvest(v, k, obj)
        elif isinstance(obj, list):
            for item in obj:
                harvest(item, key, parent)
        elif isinstance(obj, str):
            inner = parse_embedded_json(obj)
            if inner is not None:
                harvest(inner, key, parent)
                return
            harvest_text(obj)
            if key in ("gitBranch", "branch") and obj != "HEAD":
                add(obj, "branch")
            if key in allow.skill_keys:
                add(obj, "skill")
            if key in allow.agent_keys and obj not in allow.builtin_agent_types:
                add(obj, "agent")
            if key in ("attributionMcpServer", "attributionMcpTool"):
                add(obj, "mcp")
            if key in allow.path_keys:
                for segment in obj.replace("file://", "").split("/"):
                    if segment:
                        add(segment, "path-segment")
            if key in ("slug", "host", "repository_url", "remote"):
                add(obj, "name")
            if key == "names" and isinstance(parent, dict) and parent.get("type") == "skill_listing":
                add(obj, "skill")
            if key == "querySource" and obj.startswith("agent:custom:"):
                add(obj.split(":", 2)[2], "agent")
            if key == "name" and isinstance(parent, dict) \
                    and parent.get("type") in ("tool_use", "function_call", "custom_tool_call") \
                    and not obj.startswith("mcp__") and obj not in allow.builtin_tools:
                add(obj, "tool-name")
            if key in ("customTitle", "aiTitle", "agentName", "lastPrompt") and len(obj) <= 80:
                add(obj, "title")

    for record in records:
        harvest(record, "", None)
    return reject


def _load(path: str) -> list:
    return [json.loads(line) for line in Path(path).read_bytes().split(b"\n") if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="匿名化の検証（件数だけを出力 違反があれば終了コード 1）")
    parser.add_argument("files", nargs="+", help="ORIG1 ANON1 [ORIG2 ANON2 ...]")
    parser.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST))
    parser.add_argument("--show", action="store_true", help="違反した語の先頭 24 文字を表示する（実ログの語が混ざり得る）")
    parser.add_argument("--hand-written", action="store_true", help="手書きの本文を足したファイル（非 ASCII の検査を外す）")
    args = parser.parse_args(argv)
    if len(args.files) % 2:
        parser.error("ORIG と ANON を対にして指定する")
    pairs = [(_load(args.files[i]), _load(args.files[i + 1])) for i in range(0, len(args.files), 2)]
    report = validate(pairs, load_allowlist(args.allowlist), show=args.show, hand_written=args.hand_written)
    print(f"records={report.records} positions={report.positions} {dict(report.counts)}")
    print(f"reject_tokens={report.reject_tokens} (excluded as vocabulary or placeholder={report.reject_excluded}) "
          f"hits={report.reject_hits}")
    print("violations:", dict(report.violations) if report.violations else "none")
    if args.show and report.examples:
        print("examples (do not save or paste):", report.examples)
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
