import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock
from pathlib import Path

from cos_memory import hook_install
from cos_memory.hook_install import (CODEX_CONTEXT_LIMIT, CODEX_SESSION_MATCHERS,
                                     ConcurrentUpdateError, InstallError, inspect_hook, inspect_mcp,
                                     install, install_codex_mcp, install_mcp, status,
                                     status_codex_mcp, status_mcp, uninstall, uninstall_codex_mcp,
                                     uninstall_mcp)


class HookInstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.project = Path(self.tmp.name) / "project"
        self.project.mkdir()
        self.asset = Path(self.tmp.name) / "cos-extension.ts"
        self.asset.touch()

    def test_claude_roundtrip_is_idempotent_and_preserves_other_settings(self):
        path = self.project / ".claude/settings.local.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"model": "keep", "hooks": {"Stop": [{"hooks": []}],
            "SessionStart": [{"matcher": "x", "hooks": [{"type": "command", "command": "echo user"}]}]}}))
        path.chmod(0o640)
        for _ in range(2):
            self.assertEqual(install("claude", home=self.home, project_dir=self.project), path.resolve())
        self.assertTrue(status("claude", home=self.home, project_dir=self.project))
        data = json.loads(path.read_text())
        self.assertEqual(data["model"], "keep")
        self.assertEqual(data["hooks"]["Stop"], [{"hooks": []}])
        self.assertEqual(len(data["hooks"]["SessionStart"]), 6)
        self.assertEqual(set(data["hooks"]), {"Stop", "SessionStart", "UserPromptSubmit", "PreCompact"})
        for event in ("SessionStart", "UserPromptSubmit", "PreCompact"):
            ours = [item for item in data["hooks"][event] if hook_install.MARKER in json.dumps(item)]
            self.assertTrue(ours)
            self.assertIn("--hook", ours[0]["hooks"][0]["command"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertTrue(uninstall("claude", home=self.home, project_dir=self.project))
        self.assertFalse(status("claude", home=self.home, project_dir=self.project))
        self.assertEqual(json.loads(path.read_text()), {"model": "keep", "hooks": {"Stop": [{"hooks": []}],
            "SessionStart": [{"matcher": "x", "hooks": [{"type": "command", "command": "echo user"}]}]}})

    def test_pi_asset_required_and_roundtrip(self):
        with self.assertRaises(InstallError):
            install("pi", home=self.home)
        install("pi", home=self.home, pi_asset=self.asset)
        install("pi", home=self.home, pi_asset=self.asset)
        path = self.home / ".pi/agent/settings.json"
        self.assertTrue(status("pi", home=self.home, pi_asset=self.asset))
        self.assertEqual(json.loads(path.read_text())["extensions"], [str(self.asset)])
        self.assertTrue(uninstall("pi", home=self.home, pi_asset=self.asset))
        self.assertFalse(status("pi", home=self.home, pi_asset=self.asset))

    def test_codex_project_hooks_merge_idempotently_and_preserve_existing_handlers(self):
        path = self.project / ".codex/hooks.json"
        path.parent.mkdir()
        user_hook = {"type": "command", "command": "echo user"}
        path.write_text(json.dumps({"hooks": {
            "UserPromptSubmit": [{"hooks": [user_hook]}],
            "OtherEvent": [{"hooks": [user_hook]}],
        }, "preserve": True}), encoding="utf-8")
        command = ["/synthetic/python", "-m", "cos_memory.chat.entry", "--hook", "--agent", "codex"]
        for _ in range(2):
            self.assertEqual(install("codex", home=self.home, project_dir=self.project,
                                     hook_command=command), path.resolve())
        self.assertTrue(status("codex", home=self.home, project_dir=self.project, hook_command=command))
        data = json.loads(path.read_text())
        self.assertTrue(data["preserve"])
        self.assertEqual(data["hooks"]["OtherEvent"], [{"hooks": [user_hook]}])
        self.assertEqual(data["hooks"]["UserPromptSubmit"][0]["hooks"][0], user_hook)
        for matcher in CODEX_SESSION_MATCHERS:
            [group] = [item for item in data["hooks"]["SessionStart"] if item.get("matcher") == matcher]
            [handler] = [item for item in group["hooks"] if hook_install.MARKER in item.get("command", "")]
            self.assertEqual(handler["type"], "command")
            self.assertEqual(handler["additionalContextLimit"], CODEX_CONTEXT_LIMIT)
            self.assertFalse(handler["async"])
        self.assertTrue(uninstall("codex", home=self.home, project_dir=self.project))
        self.assertFalse(status("codex", home=self.home, project_dir=self.project, hook_command=command))
        self.assertEqual(json.loads(path.read_text())["hooks"]["OtherEvent"], [{"hooks": [user_hook]}])

    def test_codex_mcp_uninstall_preserves_unmarked_or_user_edited_tables(self):
        command, args = "/synthetic/python", ["-m", "cos_memory.chat.scope_mcp", "--scope", "full"]
        env = {"COS_MEMORY_HOME": "/synthetic/memory"}
        preexisting = Path(self.tmp.name) / "preexisting"
        preexisting.mkdir()
        config = preexisting / ".codex/config.toml"
        config.parent.mkdir()
        config.write_text('[mcp_servers."cos-memory"]\ncommand = "/synthetic/python"\n'
                          'args = ["-m", "cos_memory.chat.scope_mcp", "--scope", "full"]\n'
                          'env = { COS_MEMORY_HOME = "/synthetic/memory" }\n', encoding="utf-8")
        install_codex_mcp(preexisting, command=command, args=args, env=env, managed=True)
        self.assertNotIn(hook_install.MARKER, config.read_text())
        self.assertFalse(uninstall_codex_mcp(preexisting, command=command, args=args, env=env))
        self.assertEqual(config.read_text().count("[mcp_servers."), 1)

        edited = Path(self.tmp.name) / "edited"
        edited.mkdir()
        install_codex_mcp(edited, command=command, args=args, env=env, managed=True)
        edited_config = edited / ".codex/config.toml"
        with edited_config.open("a", encoding="utf-8") as stream:
            stream.write('user_note = "preserve"\n')
        self.assertFalse(uninstall_codex_mcp(edited, command=command, args=args, env=env))
        self.assertIn('user_note = "preserve"', edited_config.read_text())
        self.assertIn(hook_install.MARKER, edited_config.read_text())

    def test_codex_global_symlinked_settings_parent_is_refused_without_touching_target(self):
        external = Path(self.tmp.name) / "external-codex"
        external.mkdir()
        (self.home / ".codex").symlink_to(external, target_is_directory=True)
        for operation in (install, status, uninstall):
            with self.subTest(operation=operation.__name__), self.assertRaises(InstallError):
                operation("codex", home=self.home)
        with self.assertRaises(InstallError):
            install_codex_mcp(home=self.home, command="python3", args=["-m", "cos_memory.chat.scope_mcp", "--scope", "full"],
                              env={"COS_MEMORY_HOME": "/synthetic"})
        self.assertEqual(list(external.iterdir()), [])

    def test_codex_project_mcp_toml_is_appended_and_conflicts_are_rejected(self):
        path = self.project / ".codex/config.toml"
        path.parent.mkdir()
        original = '# user config\nmodel = "keep"\n[mcp_servers.user]\ncommand = "stay"\nargs = []\n'
        path.write_text(original, encoding="utf-8")
        command, args = "/synthetic/🐟/python", ["-m", "cos_memory.chat.scope_mcp", "--scope", "project",
                                                     "--project", "alpha"]
        env = {"COS_HOME": "/synthetic/cos", "COS_MEMORY_HOME": "/synthetic/🐟/memory"}
        for _ in range(2):
            self.assertEqual(install_codex_mcp(self.project, command=command, args=args, env=env), path.resolve())
        self.assertTrue(status_codex_mcp(self.project, command=command, args=args, env=env))
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(original))
        self.assertIn('[mcp_servers."cos-memory"]', text)
        self.assertFalse((self.home / ".codex/config.toml").exists())

        collision = self.project / "collision"
        collision.mkdir()
        (collision / ".codex").mkdir()
        config = collision / ".codex/config.toml"
        config.write_text('[mcp_servers."cos-memory"]\ncommand = "user"\nargs = []\n')
        with self.assertRaises(InstallError):
            install_codex_mcp(collision, command=command, args=args, env=env)
        self.assertIn('command = "user"', config.read_text())

    def test_codex_global_hooks_and_managed_mcp_are_reversible(self):
        config = self.home / ".codex/config.toml"
        config.parent.mkdir()
        original = '# user config\nmodel = "keep"\n[mcp_servers.user]\ncommand = "stay"\nargs = []\n'
        config.write_text(original, encoding="utf-8")
        command = ["/synthetic/python", "-m", "cos_memory.chat.entry", "--hook", "--agent", "codex"]
        mcp_args = ["-m", "cos_memory.chat.scope_mcp", "--scope", "full"]
        env = {"COS_MEMORY_HOME": "/synthetic/memory"}
        self.assertEqual(install("codex", home=self.home, hook_command=command),
                         (self.home / ".codex/hooks.json").resolve())
        self.assertEqual(install_codex_mcp(home=self.home, command="/synthetic/python", args=mcp_args,
                                           env=env, managed=True), config.resolve())
        install_codex_mcp(home=self.home, command="/synthetic/python", args=mcp_args, env=env, managed=True)
        self.assertTrue(status("codex", home=self.home, hook_command=command))
        self.assertTrue(status_codex_mcp(home=self.home, command="/synthetic/python", args=mcp_args, env=env))
        installed_text = config.read_text(encoding="utf-8")
        self.assertTrue(installed_text.startswith(original))
        self.assertIn(f'[mcp_servers."cos-memory"] # {hook_install.MARKER}', installed_text)
        with config.open("a", encoding="utf-8") as stream:
            stream.write("\n[other]\nkeep = true\n")
        self.assertTrue(uninstall_codex_mcp(home=self.home, command="/synthetic/python", args=mcp_args, env=env))
        self.assertTrue(uninstall("codex", home=self.home))
        restored = config.read_text(encoding="utf-8")
        self.assertIn('model = "keep"', restored)
        self.assertIn('[mcp_servers.user]', restored)
        self.assertIn('[other]', restored)
        self.assertIn("keep = true", restored)
        self.assertNotIn(hook_install.MARKER, restored)
        self.assertEqual(json.loads((self.home / ".codex/hooks.json").read_text()), {})

    def test_rejects_codex_malformed_settings_and_symlink_without_mutation(self):
        hooks_path = self.project / ".codex/hooks.json"
        hooks_path.parent.mkdir(parents=True)
        duplicate = '{"hooks":{"SessionStart":[],"SessionStart":[]}}'
        hooks_path.write_text(duplicate, encoding="utf-8")
        with self.assertRaises(InstallError):
            install("codex", home=self.home, project_dir=self.project)
        self.assertEqual(hooks_path.read_text(encoding="utf-8"), duplicate)
        hooks_path.unlink()
        target = self.project / ".claude/settings.local.json"
        target.parent.mkdir()
        for content in ("{bad", "[]", '{"hooks": []}'):
            target.write_text(content)
            with self.assertRaises(InstallError):
                install("claude", home=self.home, project_dir=self.project)
            self.assertEqual(target.read_text(), content)
        actual = self.project / "actual.json"
        actual.write_text("{}")
        target.unlink()
        target.symlink_to(actual)
        with self.assertRaises(InstallError):
            install("claude", home=self.home, project_dir=self.project)
        self.assertEqual(actual.read_text(), "{}")

    def test_failed_atomic_replace_leaves_original_settings_unchanged(self):
        path = self.project / ".claude/settings.local.json"
        path.parent.mkdir()
        original = '{"model": "keep"}'
        path.write_text(original)
        with mock.patch("cos_memory.hook_install.os.replace", side_effect=OSError("injected failure")):
            with self.assertRaises(OSError):
                install("claude", home=self.home, project_dir=self.project)
        self.assertEqual(path.read_text(), original)
        self.assertEqual(list(path.parent.glob(".cos-hook-*")), [])

    def test_symlinked_missing_parent_is_refused_in_install_status_and_uninstall(self):
        external = Path(self.tmp.name) / "external"
        external.mkdir()
        (self.home / ".pi").symlink_to(external, target_is_directory=True)
        for operation in (install, status, uninstall):
            with self.subTest(operation=operation.__name__):
                with self.assertRaises(InstallError):
                    operation("pi", home=self.home, pi_asset=self.asset)
        self.assertEqual(list(external.iterdir()), [])

    def test_selected_home_symlink_is_trusted_boundary_but_descendants_are_checked(self):
        real_home = Path(self.tmp.name) / "real-home"
        real_home.mkdir()
        home_link = Path(self.tmp.name) / "home-link"
        home_link.symlink_to(real_home, target_is_directory=True)
        install("pi", home=home_link, pi_asset=self.asset)
        self.assertTrue(status("pi", home=home_link, pi_asset=self.asset))
        self.assertTrue((real_home / ".pi/agent/settings.json").exists())

    def test_project_scope_symlink_parent_is_refused(self):
        external = Path(self.tmp.name) / "external-project-settings"
        external.mkdir()
        (self.project / ".pi").symlink_to(external, target_is_directory=True)
        for operation in (install, status, uninstall):
            with self.subTest(operation=operation.__name__):
                with self.assertRaises(InstallError):
                    operation("pi", home=self.home, project_dir=self.project, pi_asset=self.asset)
        self.assertEqual(list(external.iterdir()), [])

    def test_missing_and_existing_parent_paths_work_for_all_operations(self):
        asset = self.asset
        install("pi", home=self.home, pi_asset=asset)
        self.assertTrue(status("pi", home=self.home, pi_asset=asset))
        self.assertTrue(uninstall("pi", home=self.home, pi_asset=asset))
        settings = self.home / ".pi/agent/settings.json"
        self.assertFalse(status("pi", home=self.home, pi_asset=asset))
        # Existing safe parents still support project-scoped file creation.
        (self.project / ".pi").mkdir()
        install("pi", home=self.home, project_dir=self.project, pi_asset=asset)
        self.assertTrue(status("pi", home=self.home, project_dir=self.project, pi_asset=asset))
        self.assertTrue(uninstall("pi", home=self.home, project_dir=self.project, pi_asset=asset))
        self.assertTrue(settings.parent.is_dir())

    def test_external_edit_after_load_aborts_install_and_uninstall_without_overwrite(self):
        path = self.home / ".pi/agent/settings.json"
        install("pi", home=self.home, pi_asset=self.asset)
        real_load = hook_install._load

        for operation in (install, uninstall):
            with self.subTest(operation=operation.__name__):
                changed = json.dumps({"externally": "changed", "extensions": [str(self.asset)]}) + "\n"

                def load_then_external_edit(*args):
                    result = real_load(*args)
                    path.write_text(changed)
                    return result

                with mock.patch("cos_memory.hook_install._load", side_effect=load_then_external_edit):
                    with self.assertRaises(ConcurrentUpdateError):
                        operation("pi", home=self.home, pi_asset=self.asset)
                self.assertEqual(path.read_text(), changed)
                # Restore a valid installed document for the next operation.
                install("pi", home=self.home, pi_asset=self.asset)

    def test_concurrent_cos_installers_preserve_both_registrations(self):
        asset_a = Path(self.tmp.name) / "a.ts"
        asset_b = Path(self.tmp.name) / "b.ts"
        asset_a.touch()
        asset_b.touch()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda asset: install("pi", home=self.home, pi_asset=asset),
                                    (asset_a, asset_b)))
        data = json.loads(results[0].read_text())
        self.assertEqual(set(data["extensions"]), {str(asset_a), str(asset_b)})

    def test_project_mcp_merge_is_idempotent_scoped_and_preserves_other_servers(self):
        path = self.project / ".mcp.json"
        path.write_text(json.dumps({"mcpServers": {"user-server": {"command": "keep", "args": []}},
                                   "other": "preserve"}), encoding="utf-8")
        command, args = "/synthetic/python", ["-m", "cos_memory.chat.scope_mcp", "--scope", "project",
                                                   "--project", "alpha"]
        env = {"COS_MEMORY_HOME": "/synthetic/memory"}
        for _ in range(2):
            self.assertEqual(install_mcp(self.project, command=command, args=args, env=env), path.resolve())
        self.assertTrue(status_mcp(self.project, command=command, args=args, env=env))
        data = json.loads(path.read_text())
        self.assertEqual(data["other"], "preserve")
        self.assertEqual(data["mcpServers"]["user-server"], {"command": "keep", "args": []})
        self.assertEqual(data["mcpServers"]["cos-memory"], {"type": "stdio", "command": command,
                                                                "args": args, "env": env})
        self.assertFalse((self.home / ".mcp.json").exists())

    def test_project_mcp_collision_and_symlink_are_non_destructive(self):
        path = self.project / ".mcp.json"
        original = '{"mcpServers":{"cos-memory":{"command":"user","args":[]}}}'
        path.write_text(original)
        with self.assertRaises(InstallError):
            install_mcp(self.project, command="python3", args=["-m", "cos_memory.chat.scope_mcp", "--scope", "full"])
        self.assertEqual(path.read_text(), original)
        path.unlink()
        outside = self.project / "outside.json"
        outside.write_text("{}")
        path.symlink_to(outside)
        with self.assertRaises(InstallError):
            install_mcp(self.project, command="python3", args=["-m", "cos_memory.chat.scope_mcp", "--scope", "full"])
        self.assertEqual(outside.read_text(), "{}")

    def test_project_scope_does_not_touch_global_settings(self):
        global_path = self.home / ".claude/settings.json"
        global_path.parent.mkdir(parents=True)
        global_path.write_text('{"global": true}')
        install("claude", home=self.home, project_dir=self.project)
        self.assertEqual(global_path.read_text(), '{"global": true}')

    def test_claude_global_mcp_roundtrip_preserves_user_fields_and_rejects_collisions_and_symlinks(self):
        path = self.home / ".claude.json"
        path.write_text(json.dumps({
            "userID": "u-123",
            "mcpServers": {"user-server": {"type": "stdio", "command": "keep", "args": []}},
        }), encoding="utf-8")
        command, args = "/synthetic/python", ["-m", "cos_memory.chat.scope_mcp", "--scope", "cwd"]
        env = {"COS_MEMORY_HOME": "/synthetic/cos"}
        install_mcp(self.home, command=command, args=args, env=env, mcp_path=".claude.json")
        self.assertTrue(status_mcp(self.home, command=command, args=args, env=env, mcp_path=".claude.json"))
        installed = json.loads(path.read_text())
        self.assertEqual(installed["userID"], "u-123")
        self.assertEqual(installed["mcpServers"]["user-server"]["command"], "keep")
        self.assertEqual(installed["mcpServers"]["cos-memory"]["args"], args)

        # Updating env strips stale COS_HOME if omitted while preserving user env keys.
        install_mcp(self.home, command=command, args=args, env={"COS_MEMORY_HOME": "/new/cos"}, mcp_path=".claude.json")
        self.assertTrue(uninstall_mcp(self.home, mcp_path=".claude.json"))
        after = json.loads(path.read_text())
        self.assertEqual(after["userID"], "u-123")
        self.assertEqual(list(after["mcpServers"]), ["user-server"])

        # Foreign cos-memory collision and symlinked ~/.claude.json are refused non-destructively.
        collision = self.root_collision = Path(self.tmp.name) / "home-collision"
        collision.mkdir()
        (collision / ".claude.json").write_text('{"mcpServers":{"cos-memory":{"command":"user","args":[]}}}')
        with self.assertRaises(InstallError):
            install_mcp(collision, command=command, args=args, mcp_path=".claude.json")
        self.assertFalse(uninstall_mcp(collision, mcp_path=".claude.json"))

        sym_home = Path(self.tmp.name) / "home-symlink"
        sym_home.mkdir()
        outside = Path(self.tmp.name) / "outside-claude.json"
        outside.write_text("{}")
        (sym_home / ".claude.json").symlink_to(outside)
        with self.assertRaises(InstallError):
            install_mcp(sym_home, command=command, args=args, mcp_path=".claude.json")
        self.assertEqual(outside.read_text(), "{}")

    def test_pi_global_mcp_and_stale_extension_path_upgrade_and_uninstall(self):
        old_ext = Path(self.tmp.name) / "old-venv/lib/cos_memory/chat/cos-memory.ts"
        old_ext.parent.mkdir(parents=True)
        old_ext.touch()
        new_ext = Path(self.tmp.name) / "new-venv/lib/cos_memory/chat/cos-memory.ts"
        new_ext.parent.mkdir(parents=True)
        new_ext.touch()
        user_ext = Path(self.tmp.name) / "user-ext.ts"
        user_ext.touch()

        settings_path = self.home / ".pi/agent/settings.json"
        settings_path.parent.mkdir(parents=True)
        settings_path.write_text(json.dumps({"extensions": [str(user_ext), str(old_ext)]}))
        install("pi", home=self.home, pi_asset=new_ext)
        self.assertEqual(json.loads(settings_path.read_text())["extensions"], [str(user_ext), str(new_ext)])

        command, args = "/synthetic/python", ["-m", "cos_memory.chat.scope_mcp", "--scope", "cwd"]
        install_mcp(self.home, command=command, args=args, env={"COS_MEMORY_HOME": "/mem"}, mcp_path=".pi/agent/mcp.json")
        self.assertTrue(status_mcp(self.home, command=command, args=args, env={"COS_MEMORY_HOME": "/mem"},
                                   mcp_path=".pi/agent/mcp.json"))
        self.assertTrue(uninstall_mcp(self.home, mcp_path=".pi/agent/mcp.json"))
        self.assertTrue(uninstall("pi", home=self.home, pi_asset=new_ext))
        self.assertEqual(json.loads(settings_path.read_text())["extensions"], [str(user_ext)])

    def test_codex_managed_mcp_upgrades_and_uninstalls_across_exe_change(self):
        cfg = self.home / ".codex/config.toml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text('model = "keep"\n', encoding="utf-8")
        install_codex_mcp(home=self.home, command="/old/python",
                          args=["-m", "cos_memory.chat.scope_mcp", "--scope", "full"],
                          env={"COS_MEMORY_HOME": "/old"}, managed=True)
        with cfg.open("a", encoding="utf-8") as fh:
            fh.write('\n[after]\nkeep = 1\n')
        install_codex_mcp(home=self.home, command="/new/python",
                          args=["-m", "cos_memory.chat.scope_mcp", "--scope", "cwd"],
                          env={"COS_MEMORY_HOME": "/new"}, managed=True)
        text = cfg.read_text(encoding="utf-8")
        self.assertIn("--scope\", \"cwd\"", text)
        self.assertIn("/new/python", text)
        self.assertIn("[after]\nkeep = 1", text)
        self.assertTrue(uninstall_codex_mcp(home=self.home))
        restored = cfg.read_text(encoding="utf-8")
        self.assertIn('model = "keep"', restored)
        self.assertIn('[after]\nkeep = 1', restored)
        self.assertNotIn("cos-memory", restored)

    def test_inspect_hook_and_mcp_detect_broken_executables_and_scope(self):
        hook_cmd = ["env", "COS_MEMORY_HOME=/mem", "/nonexistent/python", "-m",
                    "cos_memory.chat.entry", "--hook", "--agent", "claude_code",
                    "--entry-role", "worker", "--memory-scope", "cwd", "--global-hook"]
        install("claude", home=self.home, hook_command=hook_cmd)
        install_mcp(self.home, command="/nonexistent/python",
                    args=["-m", "cos_memory.chat.scope_mcp", "--scope", "cwd"],
                    env={"COS_MEMORY_HOME": "/mem"}, mcp_path=".claude.json")
        h_info = inspect_hook("claude", home=self.home)
        m_info = inspect_mcp("claude", home=self.home)
        self.assertTrue(h_info["installed"])
        self.assertEqual(h_info["scope"], "cwd")
        self.assertEqual(h_info["missing_executables"], ["/nonexistent/python"])
        self.assertTrue(m_info["installed"])
        self.assertEqual(m_info["scope"], "cwd")
        self.assertEqual(m_info["missing_executables"], ["/nonexistent/python"])


if __name__ == "__main__":
    unittest.main()
