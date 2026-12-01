"""COS-019: cos registers the folder it runs in (a marker in the root), and cos project list/remove undo it.

Temporary HOME, COS_HOME and COS_MEMORY_HOME with synthetic Git repositories; no agent is started.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from cos_command import dispatcher, start
from cos_orchestrator import projects, status, start as orchestrator_start
from .test_cos_start import FakeAdapter

GIT_ENV = {"GIT_AUTHOR_NAME": "Synthetic", "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
           "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid"}


class AutoRegisterTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        home_patch = patch.dict(os.environ, {"HOME": str(self.tmp)})
        home_patch.start()
        self.addCleanup(home_patch.stop)
        self.home = self.tmp / "cos"
        self.home.mkdir()
        (self.home / "config.toml").write_text('[default]\nagent = "pi"\n', encoding="utf-8")
        self.memory = self.tmp / "mem"
        self.memory.mkdir(mode=0o700)
        (self.memory / "config.toml").write_text('[general]\ntimezone = "UTC"\n', encoding="utf-8")
        self.env = {"HOME": str(self.tmp), "COS_HOME": str(self.home), "COS_MEMORY_HOME": str(self.memory),
                    "CHIEF_OF_STAFF_WORKSPACE_ROOT": str(self.tmp / "ws"), "PATH": os.environ["PATH"], **GIT_ENV}
        self.repo = self.repository(self.tmp / "src" / "alpha")

    def repository(self, path: Path, **files) -> Path:
        (path / "pkg").mkdir(parents=True)
        for name, text in files.items():
            (path / name.replace("__", "/")).parent.mkdir(parents=True, exist_ok=True)
            (path / name.replace("__", "/")).write_text(text, encoding="utf-8")
        self.git(path, "init", "-q")
        self.git(path, "add", "-A")
        self.git(path, "commit", "-q", "--allow-empty", "-m", "init")
        return path

    def git(self, repo: Path, *args) -> str:
        return subprocess.run(["git", "-C", str(repo), *args], check=True, env=self.env, capture_output=True,
                              text=True).stdout

    def run_cos(self, cwd: Path, *argv):
        adapter = FakeAdapter()
        err = io.StringIO()
        with (patch.dict(os.environ, self.env, clear=True),
              contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err)):
            code = start.main(list(argv), env=self.env, adapter_for=lambda host: adapter, sessions=lambda: {},
                              orca_folder=lambda path: None, cwd=cwd)
        return code, adapter, err.getvalue()

    def cos(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with (patch.dict(os.environ, self.env, clear=True),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            code = dispatcher.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def exclude(self, repo: Path) -> list[str]:
        return (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8").splitlines()

    def memory_text(self) -> str:
        return (self.memory / "config.toml").read_text(encoding="utf-8")

    def test_subfolder_registers_the_root_marks_it_and_opens_the_project_once(self):
        code, adapter, err = self.run_cos(self.repo / "pkg")
        self.assertEqual((code, adapter.renamed), (0, ["COS Orchestrator | alpha"]), err)
        self.assertIn("cos project remove alpha", err)
        self.assertEqual(projects.read_marker(self.repo), "alpha")
        self.assertIn(".cos/", self.exclude(self.repo))
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")  # the marker stays out of Git
        self.assertEqual(projects.load(self.home, "alpha").root, self.repo)
        self.assertIn('id = "alpha"', self.memory_text())
        before = (sorted(p.name for p in (self.home / "projects").glob("*.md")), self.memory_text(),
                  self.exclude(self.repo))
        code, adapter, err = self.run_cos(self.repo)
        self.assertEqual((code, adapter.renamed), (0, ["COS Orchestrator | alpha"]), err)
        self.assertNotIn("登録（", err)
        self.assertEqual((sorted(p.name for p in (self.home / "projects").glob("*.md")), self.memory_text(),
                          self.exclude(self.repo)), before)

    def test_portable_registration_and_context_across_homes(self):
        self.assertEqual(self.run_cos(self.repo)[0], 0)
        registration = self.home / 'projects/alpha.md'
        self.assertIn('- ルート: ~/src/alpha\n', registration.read_text())
        marker = self.repo / '.cos/project.toml'
        original = marker.read_text()
        self.assertIn('# path = "relative/to/project/SKILL.md"', original)
        self.assertIn('Memory ID: 登録と一致', projects.project_context_state(projects.load(self.home, 'alpha'), self.env))
        old = original.replace('root = "."', f'root = "{self.repo}"')
        marker.write_text(old)
        self.assertIn('Memory ID: 登録と一致', projects.project_context_state(projects.load(self.home, 'alpha'), self.env))
        marker.write_text(original.replace('root = "."', 'root = "../other"'))
        self.assertIn('確認不能', projects.project_context_state(projects.load(self.home, 'alpha'), self.env))
        marker.write_text(original)
        other_home = self.tmp / 'other-home'
        other_repo = other_home / 'src/alpha'
        other_repo.mkdir(parents=True)
        (other_repo / '.cos').mkdir()
        (other_repo / '.cos/project.toml').write_text(original)
        with patch.dict(os.environ, {'HOME': str(other_home)}):
            project = projects.load(self.home, 'alpha')
            self.assertEqual(project.root, other_repo)
            self.assertEqual(projects.find_for_path(self.home, other_repo)[0], 'project')
            self.assertNotIn('欠落・破損', projects.project_context_state(project, self.env))
        registration.write_text(f'# Alpha\n- ルート: {self.repo}\n# keep\n')
        self.assertEqual(projects.load(self.home, 'alpha').root, self.repo)
        self.assertIn('# keep', registration.read_text())

    def test_moved_home_memory_path_requires_explicit_migration_before_removal(self):
        self.assertEqual(self.run_cos(self.repo)[0], 0)
        old_config = self.memory_text()
        old_marker = (self.repo / '.cos/project.toml').read_text()
        new_home = self.tmp / 'moved-home'
        new_repo = new_home / 'src/alpha'
        new_repo.mkdir(parents=True)
        (new_repo / '.cos').mkdir()
        (new_repo / '.cos/project.toml').write_text(old_marker)
        new_cos = new_home / 'custom-cos'
        (new_cos / 'projects').mkdir(parents=True)
        (new_cos / 'projects/alpha.md').write_text((self.home / 'projects/alpha.md').read_text())
        env = {**self.env, 'HOME': str(new_home), 'COS_HOME': str(new_cos)}
        with patch.dict(os.environ, env, clear=True):
            project = projects.load(new_cos, 'alpha')
            self.assertEqual(project.root, new_repo)
            self.assertIsNone(orchestrator_start.memory_project_id(project, env))
            self.assertIn('Memory ID: 確認不能', projects.project_context_state(project, env))
            self.assertIn('は無い', projects.remove_memory(project, env))
            self.assertEqual(self.memory_text(), old_config)
            migrated = old_config.replace(str(self.repo), '~/src/alpha')
            self.assertNotEqual(migrated, old_config)
            (self.memory / 'config.toml').write_text(migrated)
            self.assertEqual(orchestrator_start.memory_project_id(project, env), 'alpha')
            self.assertIn('Memory ID: 登録と一致', projects.project_context_state(project, env))
            notes = projects.unregister(new_cos, 'alpha', env)
            self.assertTrue(any('[[projects]] から alpha を消した' in note for note in notes))
            self.assertNotIn('id = "alpha"', self.memory_text())
            self.assertEqual((new_repo / '.cos/project.toml').read_text(), old_marker)

    def test_home_external_registration_remains_absolute(self):
        with tempfile.TemporaryDirectory() as outside:
            project = projects.register(self.home, Path(outside).resolve(), 'external')
            self.assertIn(f'- ルート: {project.root}\n', project.registration.read_text())
            self.assertEqual(projects.load(self.home, 'external').root, project.root)

    def test_worktree_registers_the_main_repository(self):
        tree = self.tmp / "trees" / "alpha-feature"
        self.git(self.repo, "worktree", "add", "-q", "-b", "feature", str(tree))
        code, adapter, err = self.run_cos(tree)
        self.assertEqual((code, adapter.renamed), (0, ["COS Orchestrator | alpha"]), err)
        self.assertEqual(projects.load(self.home, "alpha").root, self.repo)
        self.assertEqual((projects.read_marker(self.repo), (tree / ".cos").exists()), ("alpha", False))

    def test_tracked_cos_folder_gets_only_the_marker(self):
        repo = self.repository(self.tmp / "src" / "own", **{".cos__AGENTS.md": "# rules\n"})
        code, _, err = self.run_cos(repo)
        self.assertEqual(code, 0, err)
        self.assertEqual((repo / ".cos" / "AGENTS.md").read_text(encoding="utf-8"), "# rules\n")
        self.assertIn(".cos/project.toml", self.exclude(repo))
        self.assertNotIn(".cos/", self.exclude(repo))
        self.assertEqual(self.git(repo, "status", "--porcelain"), "")

    def test_folder_outside_git_and_a_taken_slug(self):
        folder = self.tmp / "notes" / "alpha"
        folder.mkdir(parents=True)
        (self.home / "projects").mkdir()
        (self.home / "projects" / "alpha.md").write_text(f"# Alpha\n- ルート: {self.repo}\n", encoding="utf-8")
        code, adapter, err = self.run_cos(folder)
        self.assertEqual((code, adapter.renamed), (0, ["COS Orchestrator | alpha-2"]), err)
        self.assertEqual((projects.load(self.home, "alpha-2").root, projects.read_marker(folder)), (folder, "alpha-2"))

    def test_home_temporary_folder_and_root_open_global_without_registering(self):
        with tempfile.TemporaryDirectory() as other:
            for cwd in (self.tmp, Path(other).resolve()):
                code, adapter, err = self.run_cos(cwd)
                self.assertEqual((code, adapter.renamed), (0, ["COS Orchestrator | 全体"]), err)
                self.assertIn("登録しない", err)
            self.assertFalse((self.home / "projects").exists())
            self.assertFalse((Path(other) / ".cos").exists() or (self.tmp / ".cos").exists())
        self.assertEqual(projects.not_registrable(self.home, Path("/"), self.env), "ルート /")

    def test_print_does_not_register(self):
        code, adapter, err = self.run_cos(self.repo, "--print")
        self.assertEqual((code, adapter.started), (2, []), err)
        self.assertFalse((self.home / "projects").exists() or (self.repo / ".cos").exists())

    def test_existing_registration_without_marker_shows_in_status_until_cos_runs_there(self):
        (self.home / "projects").mkdir()
        (self.home / "projects" / "alpha.md").write_text(f"# Alpha\n- ルート: {self.repo}\n", encoding="utf-8")
        (self.memory / 'config.toml').write_text(
            f'[[projects]]\nid = "alpha"\npaths = ["{self.repo}"]\nscope = "project"\n')
        probes = status.Probes(cwd=self.repo, sessions=lambda: {}, installed=lambda: ["pi"],
                               memory=lambda path, env: {}, memory_projects=lambda env: [],
                               schedule=lambda env: [])
        text = status.render(status.collect(self.home, self.env, probes))
        self.assertIn("食い違い: 目印なし", text)
        code, _, err = self.run_cos(self.repo)
        self.assertEqual(code, 0, err)
        self.assertIn("目印", err)
        self.assertNotIn("食い違い", status.render(status.collect(self.home, self.env, probes)))

    def test_marker_without_registration_shows_in_status_and_keeps_its_slug(self):
        (self.repo / ".cos").mkdir()
        (self.repo / ".cos" / "project.toml").write_text('slug = "renamed"\n', encoding="utf-8")
        probes = status.Probes(cwd=self.repo, sessions=lambda: {}, installed=lambda: ["pi"],
                               memory=lambda path, env: {}, memory_projects=lambda env: [],
                               schedule=lambda env: [])
        self.assertIn("目印 renamed があるが登録に無い", status.render(status.collect(self.home, self.env, probes)))
        code, adapter, err = self.run_cos(self.repo)
        self.assertEqual((code, adapter.renamed), (0, ["COS Orchestrator | renamed"]), err)

    def test_list_and_remove_undo_the_registration_but_keep_knowledge(self):
        self.assertEqual(self.run_cos(self.repo)[0], 0)
        (self.memory / "memory.db").write_bytes(b"synthetic knowledge")
        digest = hashlib.sha256((self.memory / "memory.db").read_bytes()).hexdigest()
        code, out, _ = self.cos("project", "list")
        self.assertEqual(code, 0)
        self.assertIn(f"alpha  {self.repo}  目印あり  [[projects]] alpha", out)
        code, out, err = self.cos("project", "remove", "alpha")
        self.assertEqual(code, 0, err)
        self.assertIn("知識と取り込んだ会話の記録は残す", out)
        self.assertTrue((self.repo / ".cos" / "project.toml").exists())
        self.assertIn(".cos/", self.exclude(self.repo))
        self.assertEqual(len(list((self.home / "projects" / ".removed").glob("alpha-*.md"))), 1)
        code, adapter, err = self.run_cos(self.repo)
        self.assertEqual((code, adapter.renamed), (0, ["COS Orchestrator | 全体"]), err)
        self.assertIn("自動登録しない", err)
        self.assertFalse((self.home / "projects" / "alpha.md").exists())
        self.assertNotIn('id = "alpha"', self.memory_text())
        self.assertEqual(hashlib.sha256((self.memory / "memory.db").read_bytes()).hexdigest(), digest)
        self.assertEqual(self.cos("project", "remove", "alpha")[0], 2)
        self.assertEqual(self.run_cos(self.repo, "--register")[0], 0)

    def test_remove_keeps_other_files_in_cos_folder_and_memory_only_entries(self):
        repo = self.repository(self.tmp / "src" / "own", **{".cos__AGENTS.md": "# rules\n"})
        self.assertEqual(self.run_cos(repo)[0], 0)
        self.assertEqual(self.cos("project", "remove", "own")[0], 0)
        self.assertEqual(sorted(p.name for p in (repo / ".cos").iterdir()), ["AGENTS.md", "project.toml"])
        self.assertIn(".cos/project.toml", self.exclude(repo))
        self.assertEqual(self.cos("project", "add", "solo", str(self.tmp / "solo"))[0], 0)  # COS Memory's add
        code, out, _ = self.cos("project", "list")
        self.assertIn("solo  paths=", out)
        code, out, _ = self.cos("project", "remove", "solo")
        self.assertEqual(code, 0, out)
        self.assertNotIn('id = "solo"', self.memory_text())

    def test_project_context_generated_and_existing_user_content_preserved(self):
        code, adapter, err = self.run_cos(self.repo)
        self.assertEqual(code, 0, err)
        marker = self.repo / '.cos' / 'project.toml'
        data = tomllib.loads(marker.read_text())
        self.assertEqual((data['slug'], data['root'], data['description']), ('alpha', '.', ''))
        self.assertEqual(data['memory']['project_id'], 'alpha')
        self.assertEqual(data['memory']['entry'], '')
        custom = marker.read_text() + '\n# keep\n[[skills]]\npath = "../outside/SKILL.md"\nusage = "read"\nunknown = "keep"\n'
        marker.write_text(custom)
        registration = self.home / 'projects' / 'alpha.md'
        registration.write_text(registration.read_text() + '- 個人: keep\n')
        self.assertIn('skills: 確認不能', projects.project_context_state(projects.load(self.home, 'alpha'), self.env))
        prompt = adapter.started[0].prompt
        self.assertIn(str(marker), prompt)
        self.assertIn('共有skillsへ登録・コピーしない', prompt)
        self.assertEqual(self.run_cos(self.repo)[0], 0)
        self.assertEqual(marker.read_text(), custom)
        self.assertEqual(self.cos('project', 'remove', 'alpha')[0], 0)
        self.assertEqual(marker.read_text(), custom)
        backup = next((self.home / 'projects' / '.removed').glob('alpha-*.md'))
        self.assertIn('- 個人: keep', backup.read_text())

    def test_existing_old_and_corrupt_toml_never_overwritten(self):
        marker = self.repo / '.cos' / 'project.toml'
        marker.parent.mkdir()
        for content in ('slug = "old"\n# private\nextra = "keep"\n', 'bad = [\n'):
            marker.write_text(content)
            project = projects.Project('different', 'test', self.repo, self.home / 'projects' / 'different.md')
            projects.mark(self.repo, 'different')
            self.assertEqual(marker.read_text(), content)
            self.assertIn('確認不能', projects.project_context_state(project))
            self.assertIn('確認不能', projects.scope_prompt(self.home, project, self.env))

    def test_existing_project_file_cannot_grant_memory_scope(self):
        marker = self.repo / '.cos' / 'project.toml'
        marker.parent.mkdir()
        content = ('slug = "alpha"\nroot = ' + '"' + str(self.repo) + '"\n'
                   'description = "private"\n[memory]\nproject_id = "outside"\nentry = "/outside"\n'
                   '[[skills]]\npath = "local/SKILL.md"\nusage = "read"\n')
        marker.write_text(content)
        code, adapter, err = self.run_cos(self.repo)
        self.assertEqual(code, 0, err)
        self.assertEqual(marker.read_text(), content)
        self.assertIn('id = "alpha"', self.memory_text())
        self.assertNotIn('id = "outside"', self.memory_text())
        self.assertIn('[[projects]] が正本', adapter.started[0].prompt)
        code, _, err = self.run_cos(self.repo, '--print')
        self.assertEqual(code, 0, err)
        self.assertEqual(marker.read_text(), content)

    def test_skill_references_and_memory_registration_are_checked(self):
        self.assertEqual(self.run_cos(self.repo)[0], 0)
        marker = self.repo / '.cos/project.toml'
        base = marker.read_text()
        project = projects.load(self.home, 'alpha')
        inside = self.repo / 'skill.md'
        inside.write_text('instructions')
        outside = self.tmp / 'outside.md'
        outside.write_text('outside')
        (self.repo / 'inside-link').symlink_to(inside)
        (self.repo / 'outside-link').symlink_to(outside)
        (self.repo / 'broken-link').symlink_to(self.tmp / 'missing')
        for path, ok in [('skill.md', True), (str(inside), True), ('inside-link', True),
                         ('outside-link', False), (str(outside), False), ('broken-link', False),
                         ('missing', False), ('.', False)]:
            with self.subTest(path=path):
                marker.write_text(base + f'\n[[skills]]\npath = "{path}"\nusage = "read"\n')
                state = projects.project_context_state(project, self.env)
                self.assertIn('skills: 範囲内の通常ファイル' if ok else 'skills: 確認不能', state)
                self.assertIn('Memory ID: 登録と一致', state)
                self.assertIn('ファイル入口: 確認不能', state)
        marker.write_text(base)
        (self.memory / 'config.toml').write_text('')
        self.assertIn('Memory ID: 確認不能', projects.project_context_state(project, self.env))
        self.assertIsNone(orchestrator_start.memory_project_id(project, self.env))
        workdir = self.tmp / 'no-mcp'
        state = orchestrator_start.managed_memory_config(workdir, 'pi', project='alpha', memory_project=None,
                                                          install=True, env=self.env)
        self.assertFalse(state.enabled)
        self.assertFalse(workdir.exists())

    def test_alias_memory_id_and_missing_config(self):
        (self.memory / 'config.toml').write_text(
            f'[[projects]]\nid = "outer"\npaths = ["{self.tmp}"]\nscope = "project"\n'
            f'[[projects]]\nid = "alias"\npaths = ["{self.repo}"]\nscope = "project"\n')
        code, _, err = self.run_cos(self.repo)
        self.assertEqual(code, 0, err)
        data = tomllib.loads((self.repo / '.cos/project.toml').read_text())
        self.assertEqual(data['memory'], {'project_id': 'alias', 'entry': ''})
        project = projects.load(self.home, 'alpha')
        self.assertIn('Memory ID: 登録と一致', projects.project_context_state(project, self.env))
        (self.memory / 'config.toml').unlink()
        self.assertIn('Memory ID: 確認不能', projects.project_context_state(project, self.env))

    def test_failed_memory_registration_starts_without_managed_memory(self):
        (self.memory / 'config.toml').unlink()
        code, adapter, err = self.run_cos(self.repo)
        self.assertEqual(code, 0, err)
        self.assertIn('未登録', err)
        self.assertIn('MCPの利用可否は確認不能', adapter.started[0].prompt)
        data = tomllib.loads((self.repo / '.cos/project.toml').read_text())
        self.assertEqual(data['memory']['project_id'], '')
        self.assertFalse((self.home / 'projects/alpha/.pi/mcp.json').exists())
        self.assertFalse((self.memory / 'config.toml').exists())

    def test_unregistered_memory_all_agents_start_without_touching_unrelated_settings(self):
        projects.register(self.home, self.repo, 'alpha')
        (self.memory / 'config.toml').unlink()
        workspace = self.home / 'projects/alpha'
        files = {'.pi/settings.json': '{"extensions": ["/unrelated/extension.ts"]}',
                 '.pi/mcp.json': '{"mcpServers": {"other": {"command": "custom"}}}',
                 '.claude/settings.json': '{"hooks": {"SessionStart": []}}',
                 '.mcp.json': '{"mcpServers": {"other": {"command": "custom"}}}',
                 '.codex/config.toml': '[mcp_servers.other]\ncommand = "custom"\n',
                 '.codex/hooks.json': '{"hooks": {"SessionStart": []}}'}
        for name, text in files.items():
            path = workspace / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        for agent in ('pi', 'claude', 'codex', 'hermes'):
            with self.subTest(agent=agent):
                code, adapter, err = self.run_cos(self.repo, '--agent', agent)
                self.assertEqual(code, 0, err)
                self.assertIn('MCPの利用可否は確認不能', adapter.started[0].prompt)
                self.assertEqual(self.run_cos(self.repo, '--agent', agent, '--print')[0], 0)
                for name, text in files.items():
                    self.assertEqual((workspace / name).read_text(), text)
        self.assertFalse((self.memory / 'config.toml').exists())

    def test_old_agent_specific_scope_refuses_without_registration(self):
        workspace = self.home / 'projects/alpha'
        cases = {
            'pi': ('.pi/settings.json', '{"extensions":["/opt/cos_memory/chat/cos-memory.ts"]}'),
            'claude': ('.claude/settings.json', '{"hooks":{"x":[{"command":"python -m cos_memory.chat.entry"}]}}'),
            'codex': ('.codex/config.toml', '[mcp_servers.old]\nargs = ["-m", "cos_memory.chat.scope_mcp", "--scope", "project", "--project", "old"]\n'),
        }
        for agent, (name, text) in cases.items():
            with self.subTest(agent=agent):
                path = workspace / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                with self.assertRaises(orchestrator_start.MemoryScopeError):
                    orchestrator_start.verify_project_memory(workspace, agent, None, self.env)
                if agent != 'pi':
                    with self.assertRaises(orchestrator_start.MemoryScopeError):
                        orchestrator_start.verify_project_memory(workspace, agent, 'alpha', self.env)
                self.assertEqual(path.read_text(), text)
                path.unlink()

    def test_named_memory_wrapper_blocks_unknown_or_unverified_scope(self):
        projects.register(self.home, self.repo, 'alpha')
        (self.memory / 'config.toml').unlink()
        workspace = self.home / 'projects/alpha'
        cases = {
            'pi': ('.pi/mcp.json', '{"mcpServers":{"cos-memory":{"command":"cos-memory","args":["--scope","project","--project","old"]}}}'),
            'claude': ('.mcp.json', '{"mcpServers":{"cos-memory":{"command":"cos-memory","args":["--scope","project","--project","old"]}}}'),
            'codex': ('.codex/config.toml', '[mcp_servers.cos-memory]\ncommand = "cos-memory"\nargs = ["--scope", "project", "--project", "old"]\n'),
        }
        for agent, (name, text) in cases.items():
            with self.subTest(agent=agent):
                path = workspace / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                for args in (('--agent', agent), ('--agent', agent, '--print')):
                    code, adapter, err = self.run_cos(self.repo, *args)
                    self.assertEqual(code, 1, err)
                    self.assertEqual(adapter.started, [])
                    self.assertIn('scope が一致しない', err)
                    self.assertEqual(path.read_text(), text)
                with self.assertRaises(orchestrator_start.MemoryScopeError):
                    orchestrator_start.verify_project_memory(workspace, agent, 'alpha', self.env)
                self.assertEqual(path.read_text(), text)
                path.unlink()

    def test_ambiguous_longest_registration_blocks_without_mutation(self):
        config = self.memory / 'config.toml'
        alias = self.tmp / 'repo-link'
        alias.symlink_to(self.repo, target_is_directory=True)
        text = (f'[[projects]]\nid = "outer"\npaths = ["{self.tmp}"]\nscope = "project"\n'
                f'[[projects]]\nid = "a"\npaths = ["{self.repo}"]\nscope = "project"\n'
                f'[[projects]]\nid = "b"\npaths = ["{alias}"]\nscope = "project"\n')
        config.write_text(text)
        project, notes = projects.adopt(self.home, self.repo, env=self.env)
        self.assertIsNone(projects.in_memory(project, projects.memory_projects(self.env)))
        self.assertEqual(tomllib.loads((self.repo / '.cos/project.toml').read_text())['memory']['project_id'], '')
        self.assertEqual(config.read_text(), text)
        self.assertIn('曖昧', '\n'.join(notes))
        code, adapter, err = self.run_cos(self.repo)
        self.assertEqual(code, 0, err)
        self.assertIn('確認不能', adapter.started[0].prompt)
        self.assertEqual(config.read_text(), text)
        self.assertFalse((self.home / 'projects/alpha/.pi/mcp.json').exists())

    def test_removed_or_changed_memory_registration_blocks_old_workspace(self):
        self.assertEqual(self.run_cos(self.repo)[0], 0)
        workdir = self.home / 'projects/alpha'
        config = self.memory / 'config.toml'
        mcp = workdir / '.pi/mcp.json'
        original = mcp.read_bytes()
        db = self.memory / 'memory.db'
        db.write_bytes(b'synthetic database')
        config.write_text('')
        for args in ((), ('--print',)):
            code, adapter, err = self.run_cos(self.repo, *args)
            self.assertEqual(code, 1, err)
            self.assertEqual(adapter.started, [])
            self.assertIn('scope が一致しない', err)
            self.assertEqual(mcp.read_bytes(), original)
            self.assertEqual(db.read_bytes(), b'synthetic database')
        config.write_text(f'[[projects]]\nid = "other"\npaths = ["{self.repo}"]\nscope = "project"\n')
        code, adapter, err = self.run_cos(self.repo)
        self.assertEqual(code, 1, err)
        self.assertEqual(adapter.started, [])
        self.assertIn('scope が一致しない', err)
        self.assertEqual(mcp.read_bytes(), original)
        config.write_text(f'[[projects]]\nid = "alpha"\npaths = ["{self.repo}"]\nscope = "project"\n')
        self.assertEqual(self.run_cos(self.repo)[0], 0)
        self.assertEqual(mcp.read_bytes(), original)
        self.assertEqual(db.read_bytes(), b'synthetic database')

    def test_existing_user_hook_wrong_project_is_not_overwritten(self):
        self.assertEqual(self.run_cos(self.repo)[0], 0)
        settings = self.home / 'projects/alpha/.pi/settings.json'
        raw = settings.read_text()
        # A user-owned command mentioning the Memory entry must not be trusted or replaced.
        data = __import__('json').loads(raw)
        data['user_hook'] = 'python -m cos_memory.chat.entry --memory-scope project --memory-project other'
        settings.write_text(__import__('json').dumps(data))
        before = settings.read_bytes()
        for args in ((), ('--print',)):
            code, adapter, err = self.run_cos(self.repo, *args)
            self.assertEqual(code, 1, err)
            self.assertEqual(adapter.started, [])
            self.assertIn('scope が一致しない', err)
            self.assertEqual(settings.read_bytes(), before)

    def test_default_v2_memory_home_and_legacy_override(self):
        default = self.tmp / '.cos'
        default.mkdir()
        (default / 'memory.toml').write_text(
            f'[[projects]]\nid = "v2"\npaths = ["{self.repo}"]\nscope = "project"\n')
        project = projects.Project('alpha', 'Alpha', self.repo, self.home / 'projects/alpha.md')
        env = {key: value for key, value in self.env.items() if key != 'COS_MEMORY_HOME'}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(orchestrator_start.memory_project_id(project, env), 'v2')
        (self.memory / 'config.toml').write_text(
            f'[[projects]]\nid = "legacy"\npaths = ["{self.repo}"]\nscope = "project"\n')
        self.assertEqual(orchestrator_start.memory_project_id(project, self.env), 'legacy')

    def test_register_keeps_unrelated_outer_home_memory_sentinel_unchanged(self):
        original = self.tmp / "original-home" / ".cos" / "memory.toml"
        original.parent.mkdir(parents=True)
        sentinel = '[[projects]]\nid = "protected"\npaths = ["/protected"]\nscope = "project"\n'
        original.write_text(sentinel, encoding="utf-8")
        self.assertEqual(self.run_cos(self.repo)[0], 0)
        self.assertEqual(original.read_text(encoding="utf-8"), sentinel)


if __name__ == "__main__":
    unittest.main()
