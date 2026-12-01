"""共通の小さな道具：時刻・ハッシュ・ID・パスの正規化（外部依存なし）。"""

from __future__ import annotations

import hashlib
import os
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

def installed_script(name: str = "cos") -> str | None:
    """導入済み（uv tool / pipx / pip）の cos コマンドの絶対パス。PYTHONPATH で src から動いている開発時は None。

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
