"""Explicit Pi registration and default sync use synthetic sessions and temporary DBs only."""
import json
from unittest import mock

from helpers import CompanionCase


def line(value):
    return (json.dumps(value, separators=(",", ":")) + "\n").encode()


class PiRegistrationCli(CompanionCase):
    def setUp(self):
        super().setUp()
        self.init()
        self.header = {"type": "session", "version": 3, "id": "synthetic-session"}

    def session(self, name, sid=None, entries=None):
        path = self.root / name
        header = dict(self.header, id=sid or self.header["id"])
        path.write_bytes(line(header) + b"".join(line(row) for row in (entries or [
            {"type": "message", "id": "u1", "parentId": None, "timestamp": "2026-01-01T00:00:00Z",
             "message": {"role": "user", "content": "synthetic text"}}
        ])))
        return path

    def sync(self):
        with mock.patch("cos_memory.cli.cmd_ct_build", return_value=0), \
             mock.patch("cos_memory.cli.cmd_ct_view", return_value=0), \
             mock.patch("cos_memory.cli.cmd_ct_index", return_value=0):
            return self.cli("ct", "sync")

    def registered(self, path, conversation="main", leaf=None):
        argv = ["ct", "pi", "register", "--session", str(path), "--conversation", conversation]
        if leaf:
            argv.extend(("--leaf", leaf))
        return self.cli(*argv)

    def test_registered_sync_appends_once_and_ignores_unregistered(self):
        path = self.session("one.jsonl")
        unregistered = self.session("unregistered.jsonl", "unregistered")
        code, _, err = self.registered(path, "cos-orchestrator:global")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.sync()[0], 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items"), 1)
        self.assertEqual(self.scalar("SELECT conv_id FROM ct_items"), "cos-orchestrator:global")
        with path.open("ab") as f:
            f.write(line({"type": "message", "id": "a1", "parentId": "u1", "timestamp": "2026-01-01T00:00:01Z",
                          "message": {"role": "assistant", "content": "appended"}}))
        self.assertEqual(self.sync()[0], 0)
        self.assertEqual(self.sync()[0], 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items WHERE session_id='unregistered'"), 0)
        self.assertTrue(unregistered.is_file())

    def test_multiple_sessions_and_registration_errors_are_atomic(self):
        first = self.session("first.jsonl")
        second = self.session("second.jsonl", "second-session")
        self.assertEqual(self.registered(first, "main")[0], 0)
        self.assertEqual(self.registered(second, "cos-orchestrator:global")[0], 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_pi_registry"), 2)
        missing = self.root / "missing.jsonl"
        self.assertNotEqual(self.registered(missing)[0], 0)
        bad = self.root / "bad.jsonl"
        bad.write_text('{"type":"message"}\\n', encoding="utf-8")
        self.assertNotEqual(self.registered(bad)[0], 0)
        fork = self.session("fork.jsonl", entries=[
            {"type":"message","id":"root","parentId":None,"message":{"role":"user","content":"root"}},
            {"type":"message","id":"left","parentId":"root","message":{"role":"assistant","content":"left"}},
            {"type":"message","id":"right","parentId":"root","message":{"role":"assistant","content":"right"}},
        ])
        self.assertNotEqual(self.registered(fork)[0], 0)
        self.assertNotEqual(self.registered(fork, leaf="unknown")[0], 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_pi_registry"), 2)

    def test_registered_session_id_cannot_change(self):
        path = self.session("identity.jsonl")
        self.assertEqual(self.registered(path)[0], 0)
        path.write_bytes(line(dict(self.header, id="changed-session")) + line({
            "type": "message", "id": "u1", "parentId": None,
            "message": {"role": "user", "content": "synthetic text"}}))
        self.assertNotEqual(self.sync()[0], 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items"), 0)

    def test_registered_branch_cannot_switch(self):
        fork = self.session("branch.jsonl", entries=[
            {"type":"message","id":"root","parentId":None,"message":{"role":"user","content":"root"}},
            {"type":"message","id":"left","parentId":"root","message":{"role":"assistant","content":"left"}},
            {"type":"message","id":"right","parentId":"root","message":{"role":"assistant","content":"right"}},
        ])
        self.assertEqual(self.registered(fork, leaf="left")[0], 0)
        self.assertEqual(self.sync()[0], 0)
        fork.write_bytes(line(self.header) + line({"type":"message","id":"root","parentId":None,"message":{"role":"user","content":"root"}}) +
                         line({"type":"message","id":"right","parentId":"root","message":{"role":"assistant","content":"right"}}))
        self.assertNotEqual(self.sync()[0], 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM ct_items"), 2)
