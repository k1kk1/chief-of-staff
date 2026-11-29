"""COS-008: `cos status` and the setup fix lines; every machine probe is replaced, nothing is written."""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cos_command import dispatcher
from cos_memory.function_select import Selection
from cos_orchestrator import projects
from cos_orchestrator import setup as orchestrator_setup
from cos_orchestrator import status

CONFIG = """[default]
agent = "pi"

[agents.pi]
model = "provider/big"
effort = "medium"

# [functions.learn]
# agent = "<agent ID>"
"""


class StatusTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.home = self.tmp / "cos"
        (self.home / "projects").mkdir(parents=True)
        (self.home / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.repo = self.tmp / "alpha"
        self.repo.mkdir()
        (self.home / "projects" / "alpha.md").write_text(f"# Alpha\n- ルート: {self.repo}\n", encoding="utf-8")
        (self.home / "projects" / "beta.md").write_text(f"# Beta\n- ルート: {self.tmp / 'beta'}\n", encoding="utf-8")
        self.env = {"HOME": str(self.tmp), "COS_HOME": str(self.home)}
        projects.place_rules(self.home)
        self.allowed = [("alpha", (str(self.repo),)), ("beta", (str(self.tmp / "beta"),))]
        self.memory = {"learn": Selection("learn", "pi", "provider/small", None, "review"),
                       "ct_summary": Selection("ct_summary", "apple-fm", "fm/system", "off", "builtin"),
                       "_memory_config": "/mem/config.toml"}
        self.schedule = ["schedule: plist=あり time=07:00 limit=10", "schedule: launchd=登録あり",
                         "自動 schedule run: at=2026-11-28 07:00:00 JST exit_code=0"]

    def probes(self, **kw):
        base = dict(sessions=lambda: {"COS Orchestrator | alpha": {"state": "idle", "orcaSessionId": "s-1"}},
                    installed=lambda: ["claude", "pi"], memory=lambda path, env: self.memory,
                    schedule=lambda env: self.schedule, which=lambda cmd: f"/bin/{cmd}",
                    exists=lambda path: True, port_open=lambda host, port: False, cwd=self.repo,
                    memory_projects=lambda env: self.allowed)
        base.update(kw)
        return status.Probes(**base)

    def show(self, **kw):
        before = {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(status.main([], env=self.env, probes=self.probes(**kw)), 0)
        self.assertEqual(before, {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()})  # read only
        return out.getvalue()

    def test_functions_show_llm_and_where_it_is_set(self):
        text = self.show()
        self.assertIn("オーケストレーター", text)
        self.assertIn("pi provider/big effort medium ← [default] agent + [agents.pi]", text)
        self.assertIn("pi provider/small ← COS Memory の互換設定 [review]（/mem/config.toml）", text)
        self.assertIn("未設定（既定 apple-fm fm/system effort off）", text)
        self.assertIn("直し方: cos setup --ct-summary-agent <apple-fm|claude|codex|pi>", text)

    def test_function_table_wins_and_missing_agent_is_unset_with_fix(self):
        (self.home / "config.toml").write_text('[functions.delegate]\nagent = "codex"\nmodel = "m1"\n',
                                               encoding="utf-8")
        text = self.show()
        self.assertIn("codex m1 ← [functions.delegate]", text)
        self.assertIn("未設定（既定 なし）", text)
        self.assertIn("cos setup --orchestrator-agent <ID>", text)
        self.assertIn("委任の codex が orca agent installed に無い", text)

    def test_role_memory_entry_settings_are_visible(self):
        (self.home / "config.toml").write_text(
            '[memory_entry.worker]\nview = true\nmap = true\ndelta = false\nmap_limit = 5\n',
            encoding="utf-8")
        text = self.show()
        self.assertIn("作業エージェント: view=on map=on delta=off map_limit=5", text)
        self.assertIn("全体: view=on map=on delta=on map_limit=20", text)

    def test_stale_tab_setting_is_shown(self):
        self.assertIn("未設定（付け替えなし）", self.show())
        with (self.home / "config.toml").open("a", encoding="utf-8") as out:
            out.write('\n[orca]\nstale_tab = "旧 | {title} {until}まで"\n')
        self.assertIn('[orca] stale_tab = "旧 | {title} {until}まで"', self.show())

    def test_projects_sessions_and_schedule(self):
        text = self.show()
        self.assertIn("全体  未起動", text)
        self.assertIn(f"alpha  {self.repo}  起動中（idle orca_session_id:s-1）  ← 今のフォルダ", text)
        self.assertIn("beta  ", text)
        self.assertIn("schedule: launchd=登録あり", text)
        self.assertIn("exit_code=0", text)
        self.assertIn("全体  確認不能", self.show(sessions=lambda: None))

    def test_missing_items(self):
        self.schedule = ["schedule: plist=なし path=/x", "schedule: launchd=登録なし"]
        self.memory["learn"] = Selection("learn", "pi", "fm/system", None, "functions")
        text = self.show(exists=lambda path: False, which=lambda cmd: None)
        self.assertIn("未登録（任意: cos schedule install で毎朝の自動学習）", text)
        self.assertNotIn("定期実行が登録されていない", text)
        self.assertNotIn(f"{self.home / 'local'}", text)  # optional: never missing
        self.assertIn("/usr/bin/fm が無い", text)
        self.assertIn("fm serve が起動していない", text)
        self.assertIn("学習（learn）の pi が PATH に無い", text)
        self.schedule = ["schedule: plist=あり", "schedule: launchd=登録あり"]
        self.memory["learn"] = Selection("learn", "pi", "provider/small", None, "review")
        self.assertIn("足りないもの\n  なし", self.show(port_open=lambda host, port: True))

    def test_rules_and_memory_projects_are_missing_until_setup_places_them(self):
        (self.home / "AGENTS.md").unlink()
        self.allowed = [("alpha", (str(self.repo),))]
        text = self.show(port_open=lambda host, port: True)
        self.assertIn(f"共通ルール {self.home / 'AGENTS.md'} が無い → cos setup", text)
        self.assertIn("beta が COS Memory の [[projects]] に無い → cos setup", text)
        self.allowed = []
        self.assertIn("COS Memory の [[projects]] が無い", self.show(port_open=lambda host, port: True))
        self.assertIn("COS Memory の設定を読めない → cos setup",
                      self.show(memory_projects=lambda env: None, port_open=lambda host, port: True))

    def test_dispatcher_routes_bare_status_to_overview_and_ingest_to_memory(self):
        with patch("cos_orchestrator.status.main", return_value=0) as overview:
            self.assertEqual(dispatcher.main(["status"]), 0)
        overview.assert_called_once_with([])
        with patch("cos_memory.cli.main", return_value=0) as memory:
            dispatcher.main(["status", "--ingest", "--project", "x"])
        memory.assert_called_once_with(["status", "--project", "x"], prog="cos")


class SetupFunctionsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "config.toml"
        self.path.write_text(CONFIG + '\n[start]\nhost = "orca"\n', encoding="utf-8")

    def test_update_rewrites_only_named_tables(self):
        orchestrator_setup.update_functions(self.path, {"ct_summary": {"agent": "pi", "model": "m"}})
        orchestrator_setup.update_functions(self.path, {"ct_summary": {"effort": "low"}, "learn": {"agent": "codex"}})
        text = self.path.read_text(encoding="utf-8")
        self.assertIn('[agents.pi]\nmodel = "provider/big"', text)
        self.assertIn('[start]\nhost = "orca"', text)
        self.assertEqual(text.count("[functions.ct_summary]"), 1)
        self.assertNotIn("# [functions.learn]", text)
        loaded = orchestrator_setup.config.load(self.path)["functions"]
        self.assertEqual(loaded, {"ct_summary": {"agent": "pi", "model": "m", "effort": "low"},
                                  "learn": {"agent": "codex"}})
        orchestrator_setup.update_functions(self.path, {"ct_summary": {"agent": "apple-fm"}})  # new agent
        self.assertEqual(orchestrator_setup.config.load(self.path)["functions"]["ct_summary"], {"agent": "apple-fm"})

    def test_invalid_agent_leaves_file_unchanged(self):
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            orchestrator_setup.update_functions(self.path, {"learn": {"agent": "hermes"}})
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["config.toml"])

    def test_cos_setup_fix_line_applies_to_existing_config(self):
        root = self.path.parent
        env = {"HOME": str(root), "COS_HOME": str(root), "COS_MEMORY_HOME": str(root / "mem")}
        with patch.dict(os.environ, env), patch("cos_memory.cli.main", return_value=0), \
                contextlib.redirect_stdout(io.StringIO()):
            code = dispatcher.main(["setup", "--yes", "--ct-summary-agent", "codex"])
        self.assertEqual(code, 0)
        self.assertEqual(orchestrator_setup.config.load(self.path)["functions"], {"ct_summary": {"agent": "codex"}})


if __name__ == "__main__":
    unittest.main()
