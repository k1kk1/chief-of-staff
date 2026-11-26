"""Persist and reload log templates (§8.3) idempotently."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping
from typing import Any

from ..compress.template import aggregate_tool_results
from .db import write_transaction


def save_templates(conn: sqlite3.Connection, templates: Iterable[Mapping[str, Any]]) -> int:
    """Upsert aggregated templates by signature. Caller owns WriterLock.

    Occurrences are replaced, not added: each input is a full aggregation of its
    source, so re-saving the same input is a no-op (§8.3 states no accumulation).
    """
    count = 0
    with write_transaction(conn):
        for row in templates:
            conn.execute(
                """INSERT INTO log_templates (template_id,signature,example_safe,occurrences,protected_variants)
                VALUES (?,?,?,?,?) ON CONFLICT(signature) DO UPDATE SET
                example_safe=excluded.example_safe, occurrences=excluded.occurrences,
                protected_variants=excluded.protected_variants""",
                (row["template_id"], row["signature"], row["example_safe"], row["occurrences"],
                 json.dumps(sorted(row["protected_variants"]), ensure_ascii=False)))
            count += 1
    return count


def save_tool_results(conn: sqlite3.Connection, tool_results: Iterable[Mapping[str, Any]]) -> int:
    """Aggregate tool_result payloads and save the resulting templates."""
    return save_templates(conn, aggregate_tool_results(tool_results))


def load_templates(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Read templates in the same shape aggregate_tool_results returns."""
    rows = conn.execute("""SELECT template_id,signature,example_safe,occurrences,protected_variants
                           FROM log_templates ORDER BY template_id""").fetchall()
    return [{"template_id": r["template_id"], "signature": r["signature"], "example_safe": r["example_safe"],
             "occurrences": r["occurrences"], "protected_variants": json.loads(r["protected_variants"])}
            for r in rows]
