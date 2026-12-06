"""接続・PRAGMA・書き込みトランザクション・書き手のロック（詳細設計 §6・§7.3）。

DB への書き込みはこのモジュールの write_transaction 経由だけ。
"""

from __future__ import annotations

import fcntl
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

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
    """書き手のロック（fcntl.flock の排他・非ブロッキング）。取得できなければ LockBusy。

    wait 秒（既定 0＝即時）だけ非ブロッキングの取得を短い間隔で再試行する。上限付きなので
    長く保持する書き手（learn など）がいても呼び出し側が無期限に止まらない。
    """

    _RETRY_INTERVAL = 0.05

    def __init__(self, lock_path: Path | str, *, wait: float = 0.0):
        self.lock_path = Path(lock_path)
        self.wait = max(0.0, float(wait))
        self._fd: int | None = None

    def __enter__(self) -> "WriterLock":
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        deadline = time.monotonic() + self.wait
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise LockBusy(str(self.lock_path)) from None
                    time.sleep(min(self._RETRY_INTERVAL, remaining))
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        return self

    def __exit__(self, *exc_info) -> None:
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None
