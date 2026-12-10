"""DB のスキーマ。版は 1 つだけで、新しい DB を作るか、同じ版かを確かめるかのどちらかをする。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .db import write_transaction

SCHEMA_VERSION = 16
SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class SchemaError(Exception):
    """DB の版がこのコードと違う、または COS Memory の DB でない（終了コード 1）。"""


def _statements(sql_text: str):
    """1 文ずつに分ける（executescript はトランザクションを暗黙に COMMIT するため使わない）。"""
    buf = ""
    for line in sql_text.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            yield buf.strip()
            buf = ""


def create_schema(conn: sqlite3.Connection) -> None:
    """空の DB に schema.sql の表を作る。"""
    with write_transaction(conn):
        for statement in _statements(SCHEMA_PATH.read_text(encoding="utf-8")):
            conn.execute(statement)
        conn.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))


def check_schema(path: Path | str) -> bool:
    """同じ版の DB なら True、まだ表の無い DB なら False。それ以外は SchemaError。読み取りだけで何も変えない。"""
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5.0)
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not tables:
            return False
        row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() if "meta" in tables else None
    finally:
        conn.close()
    if row is None or row[0] != str(SCHEMA_VERSION):
        found = "なし" if row is None else row[0]
        raise SchemaError(f"{path} の版（schema_version {found}）が この cos の版（{SCHEMA_VERSION}）と違う。DB は変えていない")
    return True
