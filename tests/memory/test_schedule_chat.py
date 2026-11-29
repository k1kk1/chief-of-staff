"""AIDD-122: 定期実行の全 session chat 同期を合成 HOME で確認する。"""

from unittest import mock

from cos_memory import cli
from test_schedule import ScheduleBase


class ScheduleChatSyncTest(ScheduleBase):
    def test_sync_runs_after_backup_before_learn_and_failure_is_recorded(self):
        self.ready()
        order = []

        def sync(_args):
            order.append("chat_sync")
            # The schedule backup must already exist before chat sync begins.
            self.assertEqual(len(list((self.home / "backups").glob("auto-*.sqlite3"))), 1)
            return cli.EXIT_ERROR

        def learn(_args):
            order.append("learn")
            return cli.EXIT_OK

        with mock.patch.object(cli, "cmd_chat_sync", side_effect=sync), mock.patch.object(
                cli, "cmd_learn", side_effect=learn):
            code, out, _ = self.cli("schedule", "run", "--limit", "1")

        self.assertEqual(order, ["chat_sync", "learn"])
        self.assertEqual(code, cli.EXIT_ERROR)
        state = __import__("json").loads((self.home / "logs" / "schedule-run.json").read_text())
        self.assertEqual(state["exit_code"], cli.EXIT_ERROR)

    def test_successful_sync_does_not_change_learn_result(self):
        self.ready()
        with mock.patch.object(cli, "cmd_chat_sync", return_value=cli.EXIT_OK) as sync, mock.patch.object(
                cli, "cmd_learn", return_value=cli.EXIT_BUDGET):
            code, _, _ = self.cli("schedule", "run", "--limit", "1")
        self.assertEqual(code, cli.EXIT_BUDGET)
        sync.assert_called_once()
