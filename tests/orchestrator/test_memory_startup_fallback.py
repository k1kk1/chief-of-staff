"""Synthetic startup prompt fallback tests; no real COS config, database, or agent is read."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from cos_orchestrator.start import memory_startup_fallback


class MemoryStartupFallbackTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.cos = self.home / ".cos"
        self.cos.mkdir()
        self.memory = self.home / ".memory"
        self.env = {"HOME": str(self.home), "COS_HOME": str(self.cos),
                    "COS_MEMORY_HOME": str(self.memory), "PATH": "/synthetic/bin"}

    def test_codex_hermes_fallback_embeds_ephemeral_scope_map_and_latest_view(self):
        (self.cos / "config.toml").write_text(
            '[memory_entry.project]\nview = true\nmap = true\ndelta = true\nmap_limit = 1\n', encoding="utf-8")
        run_calls = []
        def run(command, **kwargs):
            run_calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0, "", "")
        mcp_calls = []
        def mcp(name, args):
            mcp_calls.append((name, args))
            if name == "memory_logs":
                return [
                    {"log_id": "recent", "agent": "pi", "title": "Recent", "updated_at": "today", "total": 4},
                    {"log_id": "older", "agent": "codex", "title": "Older", "updated_at": "yesterday", "total": 2},
                ]
            return "<memory>latest view</memory>"
        prompt = memory_startup_fallback("project", "alpha", env=self.env, run=run, mcp_call=mcp)
        self.assertEqual(len(run_calls), 1)
        self.assertEqual(run_calls[0][0][-2:], ["chat", "sync"])
        self.assertEqual([name for name, _ in mcp_calls], ["memory_logs", "memory_view"])
        self.assertIn("<conversation map count=1>", prompt)
        self.assertIn("recent | pi | Recent | updated=today | T=4", prompt)
        self.assertNotIn("older", prompt)
        self.assertIn("<memory>latest view</memory>", prompt)
        self.assertIn("非永続", prompt)
        self.assertEqual(sorted(path.name for path in self.home.iterdir()), [".cos"])

    def test_print_mode_does_not_sync_or_read_memory(self):
        prompt = memory_startup_fallback("full", None, env=self.env, print_mode=True,
                                         run=lambda *_a, **_kw: self.fail("print must not sync"),
                                         mcp_call=lambda *_a: self.fail("print must not query memory"))
        self.assertIn("--print", prompt)
        self.assertFalse((self.cos / "config.toml").exists())

    def test_disabling_startup_view_and_map_omits_snapshot_but_keeps_guidance(self):
        (self.cos / "config.toml").write_text(
            '[memory_entry.global]\nview = false\nmap = false\ndelta = false\nmap_limit = 0\n', encoding="utf-8")
        mcp_calls = []
        def mcp(name, args):
            mcp_calls.append(name)
            return []
        prompt = memory_startup_fallback("full", None, env=self.env,
                                         run=lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "", ""),
                                         mcp_call=mcp)
        self.assertEqual(mcp_calls, [])
        self.assertNotIn("<conversation map", prompt)
        self.assertIn("memory_search", prompt)


if __name__ == "__main__":
    unittest.main()
