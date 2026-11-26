"""接続・PRAGMA・書き込みトランザクション・書き手のロック・hint の追記専用の経路（詳細設計 §6・§7.3）。

DB への書き込みはこのモジュールの write_transaction 経由だけ（hint の追記を除く 専用の短いトランザクション）。
"""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ..util import now_iso

PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=5000",
    "PRAGMA synchronous=NORMAL",
)


class LockBusy(Exception):
    """他のプロセスが書き手のロックを持っている（終了コード 3）。"""


class DatabaseMissing(Exception):
    """DB がまだ無い（init が要る）。"""


def connect(path: Path | str, *, query_only: bool = False, create: bool = True) -> sqlite3.Connection:
    """PRAGMA を設定した接続を返す。明示的に BEGIN する（isolation_level=None）。

    query_only=True は読み取り専用の接続（status 用 書き込みは SQLite が拒否する）。
    """
    path = Path(path)
    existed = path.exists()
    if not existed and not create:
        raise DatabaseMissing(str(path))
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    for pragma in PRAGMAS:
        conn.execute(pragma)
    if not existed:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    if query_only:
        conn.execute("PRAGMA query_only=ON")
    return conn


@contextmanager
def write_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE … COMMIT。例外ならすべて戻す（確定 BD-03）。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    else:
        try:
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


class WriterLock:
    """書き手のロック（fcntl.flock の排他・非ブロッキング）。取得できなければ LockBusy。"""

    def __init__(self, lock_path: Path | str):
        self.lock_path = Path(lock_path)
        self._fd: int | None = None

    def __enter__(self) -> "WriterLock":
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise LockBusy(str(self.lock_path)) from None
        self._fd = fd
        return self

    def __exit__(self, *exc_info) -> None:
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None


def append_hint(db_path: Path | str, origin: str, name: str, detail: dict | None = None) -> int:
    """hints へ追記するだけの専用経路（ロックを取らない 短いトランザクション busy_timeout 内で待つ 他の表は更新しない）。"""
    conn = connect(db_path, create=False)
    try:
        detail_json = None if detail is None else json.dumps(detail, ensure_ascii=False, sort_keys=True)
        with write_transaction(conn):
            cur = conn.execute(
                "INSERT INTO hints (origin, name, detail, received_at) VALUES (?, ?, ?, ?)",
                (origin, name, detail_json, now_iso()),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()
