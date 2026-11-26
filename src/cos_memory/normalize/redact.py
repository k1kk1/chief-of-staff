"""秘匿化（Stage 0 詳細設計 §8.1）。P1 から 保存前に必ず適用する。

検出する種類（規則表は RULES 版は REDACTION_VERSION）
  private_key / auth_header / url_credential / jwt / token / secret_assignment / email
置換：[REDACTED:<種類>:<HMAC-SHA256 の先頭 8 文字>]（同じ値の出現を追跡できるが元へは戻せない）
鍵：init が作る $AI_COMPANION_HOME/redact.key（乱数 32 バイト 権限 0600 DB とは別のファイル）

規則を変えたら REDACTION_VERSION を上げる（parser_version に含まれ 再取込（replay）の対象になる §7.5）。
  版 2：左境界にログへ残ったエスケープ（リテラルの \\n \\t など）の直後を足した・Authorization の二次時間を解消した

正規表現の作り方（病的な入力でも入力長に比例する時間で終わらせる）
  - 隣り合う部分の文字クラスが重ならないようにする 重なる所は所有量指定（*+ ++ {m,}+）で後戻りを無くす
  - 検出範囲の重なりの判定は 位置順の走査 1 回で行う
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REDACTION_VERSION = "2"
MAX_HITS_PER_EVENT = 20          # これを超える検出のイベントは保存せず quarantine（redaction_overflow）へ
TAG_LENGTH = 8
OVERFLOW_TEXT = "[REDACTED:overflow]"   # 検出が上限を超えたときの本文の代わり（原文は返さない）

# 既に置換済みのタグ（再適用で入れ子にしない）
_TAG = re.compile(r"\[REDACTED:[a-z_]+:[0-9a-f]{%d}\]" % TAG_LENGTH)


def _left_boundary(word_chars: str) -> str:
    """左境界：直前が語の一部でない または ログに残ったエスケープの直後。

    ツール出力などが JSON 文字列のまま残ると 改行や空白が 2 文字のリテラル（\\n \\t \\r \\f \\v・\\uXXXX・\\xXX）になり
    直後の秘密の前が英数字（n や t）に見えて境界にならない。これを境界として扱う（版 2）。
    lookbehind は固定幅のため 幅ごとに分けて並べる。
    """
    return (
        r"(?:(?<![%s])|(?<=\\[nrtfv])|(?<=\\u[0-9a-fA-F]{4})|(?<=\\x[0-9a-fA-F]{2}))" % word_chars
    )


_LB_TOKEN = _left_boundary(r"A-Za-z0-9_\-")     # トークン・JWT：英数字と _ - の直後は語の途中
_LB_ASSIGN = _left_boundary(r"A-Za-z0-9")       # 代入値の名前：GITHUB_TOKEN のように _ の直後は名前の一部として許す
_LB_AUTH = _left_boundary(r"A-Za-z0-9_")        # Authorization：Proxy-Authorization のように - の直後は許す

# 名前の後に続く代入値の「名前」（語の末尾に現れるものだけ token_count・max_tokens などは対象にしない）
_NAME = (
    r"(?:api[_\-]?key|apikey|secret(?:[_\-]?key)?|client[_\-]?secret|access[_\-]?key"
    r"|private[_\-]?key|token|passw(?:or)?d)"
)
_NAME_CAMEL = r"(?:Token|Secret|Password|Passwd|ApiKey|AccessKey|PrivateKey|SecretKey|ClientSecret)"


@dataclass(frozen=True)
class Rule:
    kind: str
    pattern: re.Pattern[str]
    groups: tuple[str | None, ...]   # 置換する値の group 名（None は一致全体）最初に参加した group を使う
    trim: bool = False               # 値の末尾の空白を範囲から外す
    needles: tuple[str, ...] = ()    # 小文字にした本文にどれも無ければ この規則は一致しえない（正規表現を実行しない）


RULES: tuple[Rule, ...] = (
    # 1. 秘密鍵の PEM ブロック（END が無い切れ端は末尾まで）
    Rule(
        "private_key",
        re.compile(
            r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
            r"(?:.*?-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----|.*\Z)",
            re.S,
        ),
        (None,),
        needles=("-----begin",),
    ),
    # 2. Authorization ヘッダの値（同じ行の 引用符または行末まで）
    #    空白の文字クラスと値の文字クラスが重なると 空白が続く入力で二次時間になる：
    #    空白は所有量指定で食い 値は「空白でない 1 文字」から始める（末尾の空白は範囲から外す）
    Rule(
        "auth_header",
        re.compile(
            r"(?i)(?=a)" + _LB_AUTH + r"authorization[\"']?+[ \t]*+:[ \t]*+[\"']?+(?P<v>[^\s\"'`][^\r\n\"'`]*)"
        ),
        ("v",),
        trim=True,
        needles=("authorization",),
    ),
    # 3. URL に埋め込まれた資格情報（scheme://user:password@host の user:password）
    Rule(
        "url_credential",
        re.compile(r"\b[A-Za-z][A-Za-z0-9+.\-]{0,31}://(?P<v>[^\s/:@\"'<>]++:[^\s/@\"'<>]++)@"),
        ("v",),
        needles=("://",),
    ),
    # 4. JWT（eyJ で始まる 3 部構成）
    Rule(
        "jwt",
        re.compile(r"(?=eyJ)" + _LB_TOKEN + r"eyJ[A-Za-z0-9_\-]++\.[A-Za-z0-9_\-]++\.[A-Za-z0-9_\-]++"),
        (None,),
        needles=("eyj",),
    ),
    # 5. 既知の形式のトークン（sk-・ghp_ ほか・github_pat_・xox[a-z]-・AKIA）
    Rule(
        "token",
        re.compile(
            r"(?=[sgxAa])" + _LB_TOKEN + r"(?:"
            r"sk-[A-Za-z0-9_\-]{16,}+"
            r"|gh[pousr]_[A-Za-z0-9]{20,}+"
            r"|github_pat_[A-Za-z0-9_]{20,}+"
            r"|xox[a-z]-[A-Za-z0-9\-]{10,}+"
            r"|(?:AKIA|ASIA)[0-9A-Z]{12,}+"
            r")(?![A-Za-z0-9])"
        ),
        (None,),
        needles=("sk-", "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_", "xox", "akia", "asia"),
    ),
    # 6. api_key・secret・token・password などの名前に続く代入値
    Rule(
        "secret_assignment",
        re.compile(
            r"(?:(?=[aAsScCpPtT])" + _LB_ASSIGN + r"(?i:" + _NAME + r")|(?<=[a-z0-9])" + _NAME_CAMEL + r")"
            r"(?![A-Za-z0-9])"
            r"[\"'`]?+[ \t]*+(?::|=>|=)[ \t]*+"
            r"(?:(?P<q>[\"'`])(?P<v1>[^\"'`\r\n]+)(?P=q)|(?P<v2>[^\s\"'`,;&)}\]]+))"
        ),
        ("v1", "v2"),
        needles=("key", "secret", "token", "passw"),
    ),
    # 7. メールアドレス
    Rule(
        "email",
        re.compile(
            r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]++@[A-Za-z0-9\-]{1,63}"
            r"(?:\.[A-Za-z0-9\-]{1,63}){0,8}\.[A-Za-z]{2,24}"
        ),
        (None,),
        needles=("@",),
    ),
)


def load_key(path: Path | str) -> bytes:
    key = Path(path).read_bytes()
    if len(key) < 16:
        raise ValueError("redact.key が短すぎる（init で作り直す）")
    return key


class Redactor:
    """redact.key の HMAC で置換タグを作る秘匿化器。"""

    def __init__(self, key: bytes):
        if not key:
            raise ValueError("HMAC 鍵が空")
        self._key = key

    @classmethod
    def from_file(cls, path: Path | str) -> "Redactor":
        return cls(load_key(path))

    def tag(self, value: str) -> str:
        digest = hmac.new(self._key, value.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()
        return digest[:TAG_LENGTH]

    def redact_text(self, text: str, limit: int | None = None) -> tuple[str, int]:
        """文字列を秘匿化する。戻り値は (置換後の文字列, 検出数)。

        limit を超えて検出したら 原文を返さず OVERFLOW_TEXT と limit + 1 を返す。
        規則の優先順に検出し 先に採用した範囲・既存のタグと重なるものは捨てる。
        """
        if not text:
            return text, 0
        # 採用済みの範囲と保護する範囲（既存のタグ）を 開始位置順・重なりなしで持つ（kind が None はタグ）
        blocked: list[tuple[int, int, str | None]] = [(m.start(), m.end(), None) for m in _TAG.finditer(text)]
        hits = 0
        lowered = text.lower()   # 事前フィルタ用（位置には使わない）
        for rule in RULES:
            if rule.needles and not any(n in lowered for n in rule.needles):
                continue
            kept: list[tuple[int, int, str | None]] = []
            j = 0
            for m in rule.pattern.finditer(text):   # 開始位置の昇順で返る
                span = _value_span(rule, m)
                if span is None:
                    continue
                s, e = span
                if rule.trim:
                    while e > s and text[e - 1].isspace():
                        e -= 1
                if e <= s:
                    continue
                while j < len(blocked) and blocked[j][1] <= s:   # s より前で終わる範囲は 以降の候補にも無関係
                    j += 1
                if j < len(blocked) and blocked[j][0] < e:
                    continue                                    # 先に採用した範囲・タグと重なる
                kept.append((s, e, rule.kind))
                if limit is not None and hits + len(kept) > limit:
                    return OVERFLOW_TEXT, limit + 1
            if kept:
                hits += len(kept)
                blocked = sorted(blocked + kept)                # 整列済みの 2 列の併合（線形）
        if hits == 0:
            return text, 0
        parts: list[str] = []
        pos = 0
        for s, e, kind in blocked:
            if kind is None:
                continue
            parts.append(text[pos:s])
            parts.append(f"[REDACTED:{kind}:{self.tag(text[s:e])}]")
            pos = e
        parts.append(text[pos:])
        return "".join(parts), hits

    def redact_payload(self, payload: Any, limit: int | None = MAX_HITS_PER_EVENT) -> tuple[Any, int]:
        """辞書・配列の中のすべての文字列値へ適用する。戻り値は (置換後, 検出数の合計)。"""
        total = 0

        def walk(value: Any) -> Any:
            nonlocal total
            if isinstance(value, str):
                remaining = None if limit is None else max(limit - total, 0)
                new, hits = self.redact_text(value, remaining)
                total += hits
                return new
            if isinstance(value, dict):
                return {k: walk(v) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v) for v in value]
            return value

        return walk(payload), total


def _value_span(rule: Rule, m: re.Match[str]) -> tuple[int, int] | None:
    for name in rule.groups:
        if name is None:
            return m.span()
        if m.group(name) is not None:
            return m.span(name)
    return None
