"""共通の小さな道具：時刻・ハッシュ・ID・パスの正規化（外部依存なし）。"""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from typing import Callable
from urllib.parse import unquote, urlsplit


# --- 時刻 ------------------------------------------------------------------

def utc_now() -> str:
    """現在時刻を UTC の ISO 8601（ミリ秒・Z）で返す。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


# テストで差し替える（時計の固定）。本番では utc_now のまま。
CLOCK: Callable[[], str] = utc_now


def now_iso() -> str:
    return CLOCK()


def to_utc_iso(value: object) -> str | None:
    """ログの timestamp を UTC の ISO 8601（YYYY-MM-DDTHH:MM:SS.mmmZ）へ。解析できない値・時差のない値は None。"""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    try:
        dt = dt.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def local_day_start_utc(timezone_name: str, now_utc: str) -> str:
    """now_utc（UTC の ISO）が属する timezone の日の 0:00 を UTC の ISO で返す。解釈できない timezone はマシンのローカル時刻。"""
    now = datetime.strptime(now_utc[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        midnight = now.astimezone(ZoneInfo(timezone_name)).replace(hour=0, minute=0, second=0, microsecond=0)
    except Exception:  # noqa: BLE001 不正な名前・tzdata が無い環境
        midnight = now.astimezone().replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0).astimezone()
    return midnight.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


# --- ハッシュと ID（詳細設計 §6.1・§7.3） ------------------------------------------

def sha256_hex(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8", "surrogatepass")
    return hashlib.sha256(data).hexdigest()


def make_source_id(agent_kind: str, path: str) -> str:
    return "src:" + sha256_hex(f"{agent_kind}|{path}")[:16]


def make_session_id(agent_kind: str, native_session_id: str) -> str:
    return "sess:" + sha256_hex(f"{agent_kind}|{native_session_id}")[:16]


def make_event_id(source_id: str, generation: int, byte_start: int, byte_end: int,
                  parser_version: str, ordinal: int) -> str:
    key = f"{source_id}|{generation}|{byte_start}|{byte_end}|{parser_version}|{ordinal}"
    return "evt:" + sha256_hex(key)[:24]


def make_item_key(source_id: str, generation: int | None, byte_start: int | None,
                  byte_end: int | None, reason: str) -> str:
    """quarantine.item_key。ソース単位の隔離は generation・byte_start・byte_end を空にして作る。"""
    def part(v: int | None) -> str:
        return "" if v is None else str(v)

    key = f"{source_id}|{part(generation)}|{part(byte_start)}|{part(byte_end)}|{reason}"
    return "q:" + sha256_hex(key)[:16]


def make_ref(source_id: str, generation: int, byte_start: int, byte_end: int) -> str:
    """原ログへの参照（詳細設計 §8.2 の形）。"""
    return f"{source_id}#{generation}:{byte_start}-{byte_end}"


# --- 文字列の安全化 ----------------------------------------------------------------

_SAFE_NAME = re.compile(r"[A-Za-z0-9_.:/\-]{1,64}")


def safe_name(value: object, default: str = "<invalid>") -> str:
    """隔離項目の safe_meta へ入れる種別名。識別子の形だけを通し 任意の文字列は入れない。"""
    if isinstance(value, str) and _SAFE_NAME.fullmatch(value):
        return value
    return default


_SAFE_ID = re.compile(r"[A-Za-z0-9_.:\-]{1,128}")


def safe_id(value: object) -> str | None:
    """保存する識別子（format_version・native_session_id）。安全な識別子形式だけ通し それ以外は None。"""
    return value if isinstance(value, str) and _SAFE_ID.fullmatch(value) else None


def clean_str(s: str) -> str:
    """孤立サロゲートなど UTF-8 にできない文字を置換する（SQLite へ保存できる形にする）。"""
    try:
        s.encode("utf-8")
        return s
    except UnicodeEncodeError:
        return s.encode("utf-8", "surrogatepass").decode("utf-8", "replace")


def truncate_bytes(text: str, max_bytes: int) -> tuple[str, bool]:
    """UTF-8 の文字境界で max_bytes 以内へ切り詰める。戻り値は (本文, 切り詰めたか)。"""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text, False
    return raw[:max_bytes].decode("utf-8", "ignore"), True


def truncate_chars(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


# --- パス --------------------------------------------------------------------------

def normalize_path(raw: str) -> str:
    """`~` を展開し 絶対パスへ正規化する（末尾の `/`・`.`・`..` を整理）。相対パスは ValueError。"""
    expanded = os.path.expanduser(raw)
    if not os.path.isabs(expanded):
        raise ValueError(f"絶対パスではない: {raw!r}")
    norm = os.path.normpath(expanded)
    if norm.startswith("//"):  # POSIX は先頭の // を残す
        norm = "/" + norm.lstrip("/")
    return norm


def path_within(path: str, root: str) -> bool:
    """パス要素単位の前方一致（/a/b は /a/b と /a/b/c に一致し /a/bc には一致しない）。"""
    if root == "/":
        return path.startswith("/")
    return path == root or path.startswith(root + "/")


def strip_file_uri(value: str) -> str:
    """file:// URI は file:// を外し 百分率エンコードを復号する。それ以外はそのまま（§7.5）。"""
    if value.startswith("file://"):
        try:
            return unquote(urlsplit(value).path)
        except ValueError:  # 例：file://[ （不正な IPv6 のホスト）
            return value
    return value


def normalize_cwd(value: object) -> str | None:
    """ログの cwd を照合用に正規化する。絶対パスでなければ None（大文字小文字・symlink は扱わない §7.5）。"""
    if not isinstance(value, str) or not value:
        return None
    path = strip_file_uri(value)
    if not path.startswith("/") or "\0" in path:
        return None
    try:
        path.encode("utf-8")   # 孤立サロゲートなど保存できない cwd は扱わない
    except UnicodeEncodeError:
        return None
    norm = os.path.normpath(path)
    if norm.startswith("//"):
        norm = "/" + norm.lstrip("/")
    return norm


# --- 起動コマンド（COS-009）------------------------------------------------------

def installed_script(name: str = "cos-memory") -> str | None:
    """導入済み（uv tool / pipx / pip）のコマンドの絶対パス。PYTHONPATH で src から動いている開発時は None。

    launchd・hook へ登録する起動コマンドを PYTHONPATH なしにするために使う。
    """
    import sys
    import sysconfig
    pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pythonpath = [os.path.abspath(p) for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]
    if pkg_parent in pythonpath:
        return None
    dirs = [os.path.dirname(sys.executable), sysconfig.get_path("scripts")]
    try:
        dirs.append(sysconfig.get_path("scripts", f"{os.name}_user"))
    except KeyError:
        pass
    for d in dirs:
        path = os.path.join(d, name)
        if d and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None
