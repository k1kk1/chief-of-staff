"""Tests for read-only `cos status` overview across COS_HOME and COS_WORKSPACE."""
from __future__ import annotations

import contextlib
import io
import os
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cos_command import attach, dispatcher, state
from cos_memory.function_select import Selection
from cos_orchestrator import projects, status

CONFIG = """[default]
agent = "pi"

[agents.pi]
model = "provider/big"
effort = "medium"
"""


class StatusTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.home = self.tmp / "cos"
        self.workspace = self.tmp / "workspace"
        self.home.mkdir(mode=0o700)
        (self.workspace / "projects" / "alpha").mkdir(parents=True)
        (self.workspace / "projects" / "beta").mkdir(parents=True)
        (self.home / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.repo = self.tmp / "alpha"
        self.repo.mkdir()
        (self.workspace / "projects" / "alpha" / "project.md").write_text(
            f"# Alpha\n- ルート: {self.repo}\n", encoding="utf-8")
        (self.workspace / "projects" / "beta" / "project.md").write_text(
            f"# Beta\n- ルート: {self.tmp / 'beta'}\n", encoding="utf-8")
        self.env = {"HOME": str(self.tmp), "COS_HOME": str(self.home), "COS_WORKSPACE": str(self.workspace)}
        projects.place_rules(self.workspace, self.home)
        projects.relink_all(self.workspace, self.home)
        self.allowed = [("alpha", (str(self.repo),)), ("beta", (str(self.tmp / "beta"),))]
        self.memory = {
            "learn": Selection("learn", "pi", "provider/small", None, "review"),
            "ct_summary": Selection("ct_summary", "apple-fm", "fm/system", "off", "builtin"),
            "_memory_config": str(self.home / "memory.toml"),
        }
        self.schedule = [
            "schedule: plist=あり time=07:00 limit=10",
            "schedule: launchd=登録あり",
            "自動 schedule run: at=2026-11-28 07:00:00 JST exit_code=0",
        ]

    def probes(self, **kw):
        base = dict(
            memory=lambda path, env: self.memory,
            schedule=lambda env: self.schedule,
            which=lambda cmd: f"/bin/{cmd}",
            exists=lambda path: True,
            port_open=lambda host, port: False,
            cwd=self.repo,
            memory_projects=lambda env: self.allowed,
            sessions=lambda: [],
        )
        base.update(kw)
        return status.Probes(**base)

    def show(self, **kw) -> str:
        before_home = {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        before_ws = {p: p.read_bytes() for p in self.workspace.rglob("*") if p.is_file()}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(status.main([], env=self.env, probes=self.probes(**kw)), 0)
        self.assertEqual(before_home, {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()})
        self.assertEqual(before_ws, {p: p.read_bytes() for p in self.workspace.rglob("*") if p.is_file()})
        return out.getvalue()

    def test_home_permissions_are_reported_without_changing_them(self):
        self.home.chmod(0o755)
        text = self.show()
        self.assertIn("group/other 権限がある", text)
        self.assertIn("0700", text)
        self.assertEqual(self.home.stat().st_mode & 0o777, 0o755)
        self.home.chmod(0o700)
        self.assertNotIn("group/other 権限がある", self.show())

    def test_functions_show_sources_and_doc_fixes_without_cos_setup(self):
        text = self.show()
        self.assertIn("pi provider/big effort medium ← [default] agent + [agents.pi]", text)
        self.assertIn("pi provider/small ← COS Memory 設定 [review]", text)
        self.assertIn("未設定（既定 apple-fm fm/system effort off）", text)
        self.assertIn(f"直し方: {self.home / 'config.toml'} に [functions.ct_summary]", text)
        self.assertNotIn("cos setup", text)

    def test_missing_orchestrator_config_and_memory_toml_point_to_source_files_and_docs(self):
        (self.home / "config.toml").unlink()
        (self.workspace / "AGENTS.md").unlink()
        self.allowed = [("alpha", (str(self.repo),))]
        text = self.show(port_open=lambda host, port: True, memory_projects=lambda env: None)
        self.assertIn("config.toml が無い", text)
        self.assertIn("docs/orchestrator/cos-orchestrator-setup.md", text)
        self.assertIn(f"個別ルール {self.workspace / 'AGENTS.md'} が無い", text)
        self.assertIn("COS Memory の設定", text)
        self.assertNotIn("cos setup", text)

    def test_product_rule_links_are_checked_for_global_and_every_project(self):
        missing_section = lambda text: text.split("足りないもの\n", 1)[1]
        self.assertNotIn("製品ルール", missing_section(self.show()))
        alpha = self.workspace / "projects" / "alpha"
        beta = self.workspace / "projects" / "beta"
        glob = self.workspace / "AGENTS.global.md"
        # Copy with the original's content, an edited copy, a dangling link, a link elsewhere, a gap.
        glob.unlink()
        glob.write_bytes((self.home / "AGENTS.global.md").read_bytes())
        (alpha / "AGENTS.project.md").unlink()
        (alpha / "AGENTS.project.md").write_text("# old product rules\n", encoding="utf-8")
        (alpha / "AGENTS.common.md").unlink()
        (alpha / "AGENTS.common.md").symlink_to(self.tmp / "gone.md")
        other = self.tmp / "other.md"
        other.write_text("x", encoding="utf-8")
        (beta / "AGENTS.project.md").unlink()
        (beta / "AGENTS.project.md").symlink_to(other)
        (beta / "AGENTS.common.md").unlink()
        text = missing_section(self.show())
        self.assertIn(f"製品ルール {glob} がリンクでなく実ファイルのコピー（内容は原本と同じ）", text)
        self.assertIn(f"製品ルール {alpha / 'AGENTS.project.md'} がリンクでなく原本と内容が異なる実ファイル", text)
        self.assertIn("AGENTS.project.md.bak（既にあれば .bak.N）に控えてから", text)
        self.assertIn(f"製品ルール {alpha / 'AGENTS.common.md'} がリンク切れ", text)
        self.assertIn(f"製品ルール {beta / 'AGENTS.project.md'} が原本でない場所を指すリンク（→ {other}）", text)
        self.assertIn(f"製品ルール {beta / 'AGENTS.common.md'} が無い", text)
        self.assertIn(f"cos start で {self.home / 'AGENTS.global.md'} へのリンクに張り直される", text)
        self.assertNotIn("製品ルールの原本", text)

        (self.home / "AGENTS.common.md").unlink()
        text = missing_section(self.show())
        self.assertIn(f"製品ルールの原本 {self.home / 'AGENTS.common.md'} が無い", text)
        # Status itself repaired nothing (show() also asserts no file changed).
        self.assertTrue((alpha / "AGENTS.common.md").is_symlink())
        projects.relink_all(self.workspace, self.home)
        self.assertNotIn("製品ルール", missing_section(self.show()))

    def test_status_writes_nothing_including_links(self):
        alpha = self.workspace / "projects" / "alpha"
        (alpha / "AGENTS.project.md").unlink()
        (alpha / "AGENTS.project.md").write_text("old copy", encoding="utf-8")
        (alpha / "AGENTS.common.md").unlink()
        (alpha / "AGENTS.common.md").symlink_to(self.tmp / "gone.md")
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "project.md").write_text(f"# Gamma\n- ルート: {self.repo}\n", encoding="utf-8")
        (self.workspace / "projects" / "gamma").symlink_to(outside)

        def snapshot():
            return {path: (os.readlink(path) if path.is_symlink() else
                           path.read_bytes() if path.is_file() else None, path.lstat().st_mtime_ns)
                    for path in sorted(self.tmp.rglob("*"))}
        before = snapshot()
        text = self.show()
        self.assertEqual(snapshot(), before)
        self.assertIn(f"プロジェクトの作業場所 {self.workspace / 'projects' / 'gamma'} が", text)
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["project.md"])

    def test_layout_projects_last_launch_schedule_and_missing_memory_project(self):
        record = state.begin(self.home, agent="pi", command=["pi"], scope="project", project="alpha",
                             now=datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc))
        state.finish(record, result=state.STARTED)
        self.allowed = [("alpha", (str(self.repo),))]
        text = self.show(port_open=lambda host, port: True)
        self.assertIn(f"COS_HOME={self.home} / COS_WORKSPACE={self.workspace}", text)
        self.assertIn("全体  前回起動 起動記録なし", text)
        self.assertRegex(text, rf"alpha  {self.repo}  前回起動 2026-11-2\d \d\d:\d\d（.*時間前） pi 結果 started  ← 今のフォルダ")
        self.assertIn("beta  " + str(self.tmp / "beta") + "  前回起動 起動記録なし", text)
        self.assertIn("schedule: launchd=登録あり", text)
        self.assertIn("beta が", text)
        self.assertIn("memory.toml の [[projects]] に無い", text)

        self.allowed = [("alpha", (str(self.repo),)), ("beta", (str(self.tmp / "beta"),))]
        self.assertIn("足りないもの\n  なし", self.show(port_open=lambda host, port: True))

    def test_running_scope_shown_while_its_lock_is_held(self):
        with state.ScopeLock(self.home, scope="project", project="beta", agent="claude"):
            text = self.show(port_open=lambda host, port: True)
        self.assertIn("全体  前回起動 起動記録なし", text)
        self.assertIn(f"beta  {self.tmp / 'beta'}  前回起動 稼働中（pid={os.getpid()} agent=claude、情報は参考） 起動記録なし", text)
        self.assertNotIn("alpha  " + str(self.repo) + "  前回起動 範囲ロック使用中", text)
        self.assertNotIn("alpha  " + str(self.repo) + "  前回起動 稼働中", text)
        with state.ScopeLock(self.home, scope="global", agent="pi"):
            self.assertIn("全体  前回起動 稼働中（pid=", self.show(port_open=lambda host, port: True))
        unlocked = self.show(port_open=lambda host, port: True)
        self.assertNotIn("範囲ロック使用中", unlocked)
        self.assertNotIn("稼働中（pid=", unlocked)
        for mode in ("attach", "release"):
            with state.ScopeLock(self.home, scope="global", agent="orca", mode=mode):
                self.assertIn("範囲ロック使用中（起動または登録操作）", self.show(port_open=lambda host, port: True))

    def test_registration_and_corruption_through_status_main(self):
        with patch.object(attach.procinfo, "SUPPORTED", True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(attach.register(home=self.home, workspace=self.workspace, project=None, source="orca",
                                             session_id="chat", clock=lambda: datetime.now(timezone.utc)), 0)
        self.assertIn("登録中 orca:chat", self.show())
        attach.registration_path(self.home, "global", None).write_text("{")
        self.assertIn("要確認: 登録記録を読めない", self.show())

    def test_missing_binaries_fm_and_role_memory_entry_displayed(self):
        (self.home / "config.toml").write_text(
            '[default]\nagent = "codex"\n'
            '[memory_entry.worker]\nview = true\nmap = true\ndelta = false\nmap_limit = 5\n',
            encoding="utf-8",
        )
        self.schedule = ["schedule: plist=なし path=/x", "schedule: launchd=登録なし"]
        self.memory["learn"] = Selection("learn", "pi", "fm/system", None, "functions")
        text = self.show(exists=lambda path: False, which=lambda cmd: None)
        self.assertIn("作業エージェント: view=on map=on delta=off map_limit=5", text)
        self.assertNotIn("stale_tab", text)
        self.assertIn("未登録（任意: cos schedule install で毎朝の自動学習）", text)
        self.assertIn("/usr/bin/fm が無い", text)
        self.assertIn("fm serve が起動していない", text)
        self.assertIn("学習（learn）の pi が PATH に無い", text)
        self.assertIn("オーケストレーターの codex が PATH に無い", text)

    def test_status_never_asks_orca_and_reports_removed_keys(self):
        def no_orca(command, *args, **kwargs):
            self.assertNotEqual(command[0], "orca")
            return subprocess.CompletedProcess(command, 1, "", "")
        (self.home / "config.toml").write_text(
            '[default]\nagent = "pi"\nhost = "here"\n[orca]\nstale_tab = "x"\n', encoding="utf-8")
        with patch("subprocess.run", side_effect=no_orca):
            text = self.show(port_open=lambda host, port: True)
        self.assertIn("[orca] was removed", text)
        self.assertIn("delete the [orca] table", text)
        self.assertNotIn("orca_session_id", text)

    def test_dispatcher_status_routes_and_rejects_legacy_ingest_flag(self):
        with patch("cos_orchestrator.status.main", return_value=0) as overview:
            self.assertEqual(dispatcher.main(["status"]), 0)
        overview.assert_called_once_with([])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            dispatcher.main(["status", "--ingest"])
        self.assertEqual(caught.exception.code, 2)

    def test_antigravity_orchestrator_is_supported_and_keeps_memory_choices(self):
        (self.home / "config.toml").write_text('[functions.default]\nagent = "antigravity"\n', encoding="utf-8")
        (self.home / "memory.toml").write_text(
            f'[[projects]]\nid = "alpha"\npaths = ["{self.repo}"]\nscope = "project"\n'
            f'[[projects]]\nid = "beta"\npaths = ["{self.tmp / "beta"}"]\nscope = "project"\n',
            encoding="utf-8",
        )
        text = self.show(memory=None, port_open=lambda host, port: True)
        self.assertIn("antigravity モデル既定 ← [functions.default]", text)
        self.assertNotIn("確認不能", text)
        self.assertNotIn("cos start 非対応", text)


if __name__ == "__main__":
    unittest.main()
