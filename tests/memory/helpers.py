"""テスト共通の道具：一時ディレクトリの COS_MEMORY_HOME とログのルートを作る基底クラス。

実データの ~/.cos-memory やユーザーのログには触れない。herdr は試験で一切呼ばない。
PYTHONPATH=src が無くても動くよう src と fixture_tools を sys.path へ足す。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
for extra in (REPO / "src", REPO / "tests" / "memory" / "fixture_tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import build_synthetic as synth  # noqa: E402  fixture_tools の合成 fixture 生成器
from cos_memory import cli, util  # noqa: E402
from cos_memory.trigger import herdr  # noqa: E402

REAL_RUN_AGENT_LIST = herdr.run_agent_list   # 差し替える前の実関数（subprocess の引数の検査に使う）

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

PROJECT_A = synth.PROJECT_A      # /home/user/dir1
PROJECT_B = synth.PROJECT_B      # /home/user/dir2


def read_fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def encode_cwd(cwd: str) -> str:
    """Claude Code のプロジェクトのディレクトリ名：cwd の英数字以外を - へ置換する。"""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def first_value(data: bytes, *path: str) -> str | None:
    """JSONL の最初のレコードから入れ子の値を取り出す（ID の取得に使う）。"""
    for line in data.split(b"\n"):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        cur = obj
        for key in path:
            cur = cur.get(key) if isinstance(cur, dict) else None
        if isinstance(cur, str):
            return cur
    return None


class CompanionCase(unittest.TestCase):
    """一時ディレクトリで CLI を実行する試験の基底クラス。"""

    default_projects = {"proj-a": [PROJECT_A]}

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.codex_root = self.root / "codex"
        self.claude_root = self.root / "claude"
        patcher = mock.patch.dict(os.environ, {"COS_MEMORY_HOME": str(self.home), "COS_HOME": str(self.root / "cos")})
        patcher.start()
        self.addCleanup(patcher.stop)
        # herdr は試験で呼ばない（実機に herdr があっても触れない）
        guard = mock.patch.object(herdr, "run_agent_list", side_effect=OSError("herdr は試験で呼ばない"))
        self.herdr_call = guard.start()
        self.addCleanup(guard.stop)

    # --- 設定 ---------------------------------------------------------------------------------

    def write_config(self, projects: dict | None = None, *, herdr_enabled: bool = False, ingest: dict | None = None,
                     codex: bool = True, claude: bool = True, extra: str = "") -> None:
        projects = self.default_projects if projects is None else projects
        lines = ["[general]", 'timezone = "UTC"', ""]
        for pid, paths in projects.items():
            lines += ["[[projects]]", f"id = {json.dumps(pid)}",
                      "paths = [" + ", ".join(json.dumps(p) for p in paths) + "]", 'scope = "project"', ""]
        lines += ["[sources.codex]", f"enabled = {str(codex).lower()}", f"root = {json.dumps(str(self.codex_root))}",
                  'globs = ["**/rollout-*.jsonl"]', "",
                  "[sources.claude_code]", f"enabled = {str(claude).lower()}",
                  f"root = {json.dumps(str(self.claude_root))}",
                  'globs = ["*/*.jsonl", "*/*/subagents/agent-*.jsonl"]', ""]
        if ingest:
            lines += ["[ingest]"] + [f"{k} = {v}" for k, v in ingest.items()] + [""]
        lines += ["[herdr]", f"enabled = {str(herdr_enabled).lower()}", 'command = "herdr"', ""]
        (self.home / "config.toml").write_text("\n".join(lines) + "\n" + extra, encoding="utf-8")

    def init(self, projects: dict | None = None, **kwargs) -> None:
        code, _, err = self.cli("init")
        self.assertEqual(code, 0, err)
        self.write_config(projects, **kwargs)

    # --- CLI ----------------------------------------------------------------------------------

    def cli(self, *argv: str) -> tuple[int, str, str]:
        if getattr(self, "force_legacy_learn", True) and argv and argv[0] == "learn" and "--legacy-digest" not in argv:
            argv = ("learn", "--legacy-digest", *argv[1:])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv))
            except SystemExit as exc:  # argparse の使い方の誤り
                code = exc.code if isinstance(exc.code, int) else 1
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv: str) -> str:
        code, out, err = self.cli(*argv)
        self.assertEqual(code, 0, f"{argv}: {err}")
        return out

    # --- ログの配置 --------------------------------------------------------------------------------

    def stage_codex(self, fixture: str | bytes, *, date: str = "2026/01/01", session: str | None = None,
                    replace: dict[str, str] | None = None, name: str | None = None) -> Path:
        """Codex の実際の命名で複製する：YYYY/MM/DD/rollout-<日時>-<UUID>.jsonl"""
        data = read_fixture(fixture) if isinstance(fixture, str) else fixture
        for old, new in (replace or {}).items():
            data = data.replace(old.encode(), new.encode())
        session = session or first_value(data, "payload", "id") or synth.fake_uuid("staged-codex")
        path = self.codex_root / date / (name or f"rollout-{date.replace('/', '-')}T00-00-00-{session}.jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def stage_claude(self, fixture: str | bytes, *, cwd: str = PROJECT_A, session: str | None = None,
                     subagent: str | None = None, replace: dict[str, str] | None = None,
                     name: str | None = None) -> Path:
        """Claude Code の実際の命名で複製する：<符号化した cwd>/<sessionId>.jsonl とサブエージェントの subagents/agent-<hex>.jsonl"""
        data = read_fixture(fixture) if isinstance(fixture, str) else fixture
        for old, new in (replace or {}).items():
            data = data.replace(old.encode(), new.encode())
        session = session or first_value(data, "sessionId") or synth.fake_uuid("staged-claude")
        project_dir = self.claude_root / encode_cwd(cwd)
        if subagent:
            path = project_dir / session / "subagents" / f"agent-{subagent}.jsonl"
        else:
            path = project_dir / (name or f"{session}.jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    # --- DB ---------------------------------------------------------------------------------------------

    def db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.home / "companion.sqlite3")
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        return conn

    def q(self, sql: str, *args) -> list[sqlite3.Row]:
        return self.db().execute(sql, args).fetchall()

    def scalar(self, sql: str, *args):
        row = self.db().execute(sql, args).fetchone()
        return None if row is None else row[0]

    def source_id(self, path: Path) -> str:
        return self.scalar("SELECT source_id FROM log_sources WHERE path = ?", str(path))

    def event_kinds(self) -> dict[str, int]:
        return {r["kind"]: r["n"] for r in self.q("SELECT kind, COUNT(*) AS n FROM events GROUP BY kind")}

    def counts(self) -> dict[str, int]:
        """取込の冪等性の確認に使う件数。"""
        return {
            "events": self.scalar("SELECT COUNT(*) FROM events"),
            "quarantine": self.scalar("SELECT COUNT(*) FROM quarantine"),
            "ingest_stats": self.scalar("SELECT COALESCE(SUM(count), 0) FROM ingest_stats"),
            "watermarks": self.scalar("SELECT COUNT(*) FROM watermarks"),
        }

    def payloads(self, kind: str | None = None, **where) -> list[dict]:
        sql = "SELECT safe_payload FROM events"
        args: list = []
        clauses = []
        if kind:
            clauses.append("kind = ?")
            args.append(kind)
        for key, value in where.items():
            clauses.append(f"{key} = ?")
            args.append(value)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        return [json.loads(r["safe_payload"]) for r in self.q(sql + " ORDER BY byte_start, event_id", *args)]


def line_offsets(data: bytes) -> list[tuple[int, int]]:
    """各行の (開始, 末尾の次) のバイト位置。"""
    out, pos = [], 0
    for chunk in data.split(b"\n")[:-1]:
        out.append((pos, pos + len(chunk) + 1))
        pos += len(chunk) + 1
    return out


def codex_record(rtype: str, payload: dict, ordinal: int = 0, ts: float = 0.0) -> dict:
    return {"timestamp": util.to_utc_iso(synth.stamp(ts)), "ordinal": ordinal, "type": rtype, "payload": payload}
