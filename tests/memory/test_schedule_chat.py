"""AIDD-122: 定期実行の全 session chat 同期を合成 HOME で確認する。"""

import json
import os
from unittest import mock

from cos_memory import cli
from test_schedule import ScheduleBase


class ScheduleChatSyncTest(ScheduleBase):
    def test_sync_runs_after_backup_before_learn_and_failure_is_recorded(self):
        self.ready()
        order = []

        def sync(_args):
            order.append("chat_sync")
            self.assertEqual(len(list((self.home / "backups").glob("auto-*.sqlite3"))), 1)
            return cli.EXIT_ERROR

        def learn(_args):
            order.append("learn")
            return cli.EXIT_OK

        with mock.patch.object(cli, "cmd_chat_sync", side_effect=sync), mock.patch.object(
                cli, "cmd_learn", side_effect=learn):
            code, _, _ = self.cli("schedule", "run", "--limit", "1")

        self.assertEqual(order, ["chat_sync", "learn"])
        self.assertEqual(code, cli.EXIT_ERROR)
        state = json.loads((self.home / "logs" / "schedule-run.json").read_text())
        self.assertEqual(state["exit_code"], cli.EXIT_ERROR)

    def test_schedule_env_overrides_are_isolated_and_parent_values_restored(self):
        self.ready()
        keys = ("HOME", "COS_HOME", "COS_MEMORY_HOME", "CODEX_HOME", "AI_COMPANION_HOME")
        sentinels = {key: f"/external/sentinel/{key}" for key in keys}
        isolated = {"HOME": str(self.fake_home), "COS_HOME": str(self.root / "cos"),
                    "COS_MEMORY_HOME": str(self.home), "CODEX_HOME": str(self.codex_root),
                    "AI_COMPANION_HOME": str(self.root / "legacy-home")}

        def assert_isolated(_args):
            self.assertEqual({key: os.environ.get(key) for key in keys}, isolated)
            return cli.EXIT_OK

        with mock.patch.dict(os.environ, sentinels, clear=False):
            with mock.patch.dict(os.environ, isolated, clear=False):
                with mock.patch.object(cli, "cmd_chat_sync", side_effect=assert_isolated), mock.patch.object(
                        cli, "cmd_learn", return_value=cli.EXIT_OK), mock.patch.object(
                        cli, "cmd_ct_sync", return_value=cli.EXIT_OK):
                    code, _, _ = self.cli("schedule", "run", "--limit", "1")
                self.assertEqual(code, cli.EXIT_OK)
            self.assertEqual({key: os.environ.get(key) for key in keys}, sentinels)

    def test_regular_chat_sync_passes_configured_projects(self):
        self.ready()
        from cos_memory.chat import ingest
        from cos_memory.config import load_config
        with mock.patch.object(ingest, "discover_sources", return_value=[]), mock.patch.object(
                ingest, "sync", return_value=[]) as sync:
            code, _, err = self.cli("chat", "sync")
        self.assertEqual(code, cli.EXIT_OK, err)
        self.assertEqual(sync.call_args.kwargs["projects"], load_config(
            self.home / "config.toml", require_projects=False).projects)

    def test_successful_sync_does_not_change_learn_result(self):
        self.ready()
        with mock.patch.object(cli, "cmd_chat_sync", return_value=cli.EXIT_OK) as sync, mock.patch.object(
                cli, "cmd_learn", return_value=cli.EXIT_BUDGET):
            code, _, _ = self.cli("schedule", "run", "--limit", "1")
        self.assertEqual(code, cli.EXIT_BUDGET)
        sync.assert_called_once()
