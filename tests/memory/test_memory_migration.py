from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from cos_memory.migration_v2 import (
    MIGRATION_MARKER,
    MigrationError,
    activate_staged_migration,
    prepare_migration,
    restore_backup,
)
from cos_memory.config import parse_config, resolve_paths
from cos_memory.store.migrate import ensure_schema


class MigrationStagingTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old = self.root / ".cos-memory"
        self.old.mkdir(mode=0o700)
        self.dest = self.root / ".cos"
        for name, content in {
            "config.toml": "timezone = 'UTC'\n",
            "redact.key": "synthetic-key",
            "user.txt": "keep me",
        }.items():
            (self.old / name).write_text(content)
        (self.old / "skills").mkdir()
        (self.old / "skills" / "sample.md").write_text("skill")
        (self.old / "logs").mkdir()
        (self.old / "logs" / "run.log").write_text("log")
        self.db_path = self.old / "companion.sqlite3"
        self._make_database(self.db_path)

    def _make_database(self, path: Path):
        db = sqlite3.connect(path)
        db.execute("PRAGMA journal_mode=WAL")
        db.row_factory = sqlite3.Row
        ensure_schema(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO projects VALUES ('p','[]','project','now')")
        db.execute("INSERT INTO sessions(session_id,agent_kind,native_session_id,project_id,status,first_seen_at,last_seen_at) VALUES ('sess','codex','n','p','ended','now','now')")
        db.execute("INSERT INTO log_sources(source_id,agent_kind,path,session_id,availability) VALUES ('src','codex','/synthetic/source.jsonl','sess','active')")
        db.execute("INSERT INTO logs(log_id,agent,project,title,created_at,updated_at,total) VALUES ('session:codex:n','codex','p','synthetic','now','now',2)")
        db.execute("INSERT INTO chat_sources(log_id,source_id,source_path) VALUES ('session:codex:n','chat-src','/synthetic/source.jsonl')")
        for seq, start, end in ((0,10,20),(1,20,30)):
            body_id = f'body-{seq}'
            db.execute("INSERT INTO message_bodies VALUES (?,?)", (body_id, f'message-{seq}'))
            uid = f'uid-{seq}'
            db.execute("INSERT INTO messages VALUES ('session:codex:n',?,'talk','now','chat-src',?, ?, ?, 9)",
                       (seq, str(start), uid, body_id))
            db.execute("INSERT INTO chat_message_offsets VALUES ('session:codex:n','chat-src',?,?,?)",
                       (uid,start,end))
        for event_id, start, end in (("e1", 10, 20), ("e2", 20, 30)):
            db.execute("""INSERT INTO events(event_id,session_id,source_id,generation,byte_start,byte_end,kind,occurred_at,safe_payload,redaction_hits,schema_version,parser_version)
                VALUES(?, 'sess','src',1,?,?,'assistant_message','now','{}',0,'1','test')""", (event_id,start,end))
        db.execute("""INSERT INTO digests VALUES ('d-mapped','sess','p','e1','e2',0.5,'[]','{}','test','now')""")
        db.execute("""INSERT INTO digests VALUES ('d-unmapped','sess','p','missing-a','missing-b',0.2,'[]','{}','test','later')""")
        db.execute("INSERT INTO review_jobs(job_id,idempotency_key,digest_id,tier,priority,state,attempt,result,error,created_at,updated_at,lease_token) VALUES (1,'key1','d-mapped','review',1,'completed',1,'secret-result','secret-error','now','now',NULL)")
        db.execute("INSERT INTO review_jobs(job_id,idempotency_key,digest_id,tier,priority,state,attempt,result,error,created_at,updated_at,lease_token) VALUES (2,'key2','d-unmapped','judge',2,'queued',0,'pending-result','pending-error','now','now',NULL)")
        db.execute("INSERT INTO memory_entries VALUES ('k1',1,'p','published knowledge','published','now')")
        db.execute("INSERT INTO memory_entries VALUES ('k1',2,'p','updated knowledge','superseded','later')")
        db.execute("INSERT INTO knowledge_origins(knowledge_id,version,origin,author,note,created_at) VALUES ('k1',1,'auto','worker',NULL,'now')")
        db.execute("INSERT INTO skills VALUES ('s1','sample','p',0,NULL)")
        for version,status in ((1,'superseded'),(2,'published')):
            content=f'skill-v{version}'
            db.execute("INSERT INTO skill_versions VALUES (?,?,?,?,?,?)", ('s1',version,content,hashlib.sha256(content.encode()).hexdigest(),status,'now'))
        db.execute("INSERT INTO knowledge_proposals VALUES ('pr1',1,'memory','k1',NULL,'p','summary','candidate','{}','[]','approved','now')")
        db.execute("INSERT INTO approvals(proposal_id,action,knowledge_id,from_version,to_version,actor,note,decided_at) VALUES ('pr1','approve','k1',NULL,1,'person','kept','now')")
        db.execute("INSERT INTO provenance VALUES ('k1',1,'d-mapped','candidate')")
        db.execute("INSERT INTO provenance VALUES ('k1',2,'d-unmapped','rollback:candidate')")
        # A legacy conversation must not be migrated into the v2 log tree.
        db.execute("INSERT INTO ct_conversations VALUES ('main','now')")
        db.commit()
        db.close()
        # Keep an active WAL connection so the online backup must capture its committed row.
        self.wal_conn = sqlite3.connect(path)
        self.wal_conn.execute("PRAGMA journal_mode=WAL")
        self.wal_conn.execute("INSERT INTO memory_entries VALUES ('wal-k',1,'p','wal knowledge','published','now')")
        self.wal_conn.commit()

    def tearDown(self):
        self.wal_conn.close()
        self.temp.cleanup()

    def test_backup_and_migration_preserve_audit_and_remove_legacy_bodies(self):
        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertTrue(staged.schema_transformed)
        self.assertTrue(staged.backup.is_dir())
        self.assertTrue(self.old.exists())
        self.assertEqual((staged.staging / "user.txt").read_text(), "keep me")
        self.assertEqual((staged.staging / "redact.key").stat().st_mode & 0o777, 0o600)
        self.assertTrue((staged.staging / "skills/sample.md").exists())
        backup = sqlite3.connect(staged.backup / "companion.sqlite3")
        self.assertEqual(backup.execute("SELECT COUNT(*) FROM memory_entries").fetchone(), (3,))
        self.assertEqual(backup.execute("SELECT COUNT(*) FROM digests").fetchone(), (2,))
        backup.close()
        restored = self.root / "restored-home"
        restore_backup(staged.backup, restored)
        restored_conn = sqlite3.connect(restored / "companion.sqlite3")
        self.assertEqual(restored_conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        self.assertEqual(restored_conn.execute("SELECT COUNT(*) FROM knowledge_proposals").fetchone(), (1,))
        restored_conn.close()
        with self.assertRaises(MigrationError):
            restore_backup(staged.backup, restored)

        conn = sqlite3.connect(staged.staging / "cos.sqlite3")
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(conn.execute("SELECT value FROM meta WHERE key=?", (MIGRATION_MARKER,)).fetchone(), ("1",))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM memory_entries").fetchone(), (3,))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM skill_versions").fetchone(), (2,))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM approvals").fetchone(), (1,))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM knowledge_proposals").fetchone(), (1,))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM provenance").fetchone(), (2,))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM knowledge_origins").fetchone(), (1,))
        origins = conn.execute("SELECT digest_id,evidence_kind,mapping_status FROM legacy_digest_origins ORDER BY digest_id").fetchall()
        self.assertEqual(origins, [("d-mapped","candidate","mapped"), ("d-unmapped","rollback:candidate","unmapped")])
        self.assertEqual(conn.execute("SELECT log_id,start_seq,end_seq FROM chat_knowledge_origins").fetchall(),
                         [("session:codex:n",0,1)])
        self.assertEqual(conn.execute("SELECT result,error FROM review_jobs WHERE job_id=1").fetchone(), (None,None))
        self.assertEqual(conn.execute("SELECT digest_id,state,result,error FROM review_jobs WHERE job_id=2").fetchone(),
                         ("d-unmapped","quarantined",None,None))
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("digests", tables)
        self.assertNotIn("ct_items", tables)
        conn.close()
        from cos_memory.migration_v2 import transform_database
        transform_database(staged.staging / "cos.sqlite3")

    def test_wal_lifecycle_metadata_does_not_change_the_logical_database(self):
        from cos_memory import migration_v2
        real_copy = migration_v2._copy_sqlite
        calls = 0
        def copy_and_touch(source, destination):
            nonlocal calls
            real_copy(source, destination)
            calls += 1
            if calls == 1:
                info = self.db_path.stat()
                os.utime(self.db_path, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000))
                wal = Path(str(self.db_path) + "-wal")
                if wal.exists():
                    wal_info = wal.stat()
                    os.utime(wal, ns=(wal_info.st_atime_ns, wal_info.st_mtime_ns + 1_000_000))
        with mock.patch("cos_memory.migration_v2._copy_sqlite", side_effect=copy_and_touch):
            staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertTrue(staged.staging.is_dir())
        self.assertTrue(staged.backup.is_dir())

    def test_committed_database_write_while_staging_is_rejected(self):
        from cos_memory import migration_v2
        real_copy = migration_v2._copy_sqlite
        calls = 0
        def copy_then_write(source, destination):
            nonlocal calls
            real_copy(source, destination)
            calls += 1
            if calls == 1:
                conn = sqlite3.connect(self.db_path)
                conn.execute("INSERT INTO memory_entries VALUES ('parallel',1,'p','parallel write','published','now')")
                conn.commit()
                conn.close()
        with mock.patch("cos_memory.migration_v2._copy_sqlite", side_effect=copy_then_write):
            with self.assertRaisesRegex(MigrationError, "database content changed"):
                prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertTrue(self.db_path.is_file())
        self.assertFalse((self.root / ".cos-memory.backup").exists())
        self.assertFalse(self.dest.exists())

    def test_external_source_change_while_staging_is_rejected(self):
        from cos_memory import migration_v2
        real_copy = migration_v2._copy_sqlite
        calls = 0
        def copy_then_append(source, destination):
            nonlocal calls
            real_copy(source, destination)
            calls += 1
            if calls == 1:
                with (self.old / "logs" / "run.log").open("a") as stream:
                    stream.write("concurrent log entry\\n")
        with mock.patch("cos_memory.migration_v2._copy_sqlite", side_effect=copy_then_append):
            with self.assertRaisesRegex(MigrationError, "legacy home changed"):
                prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertEqual((self.old / "logs" / "run.log").read_text(), "logconcurrent log entry\\n")
        self.assertFalse((self.root / ".cos-memory.backup").exists())

    def test_database_write_after_staging_blocks_activation(self):
        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        conn = sqlite3.connect(self.db_path)
        conn.execute("INSERT INTO memory_entries VALUES ('late',1,'p','late write','published','now')")
        conn.commit()
        conn.close()
        with self.assertRaisesRegex(MigrationError, "legacy database changed after staging"):
            activate_staged_migration(staged)
        self.assertFalse(self.dest.exists())
        self.assertTrue(staged.staging.is_dir())

    def test_active_sqlite_writer_blocks_activation(self):
        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        self.wal_conn.execute("INSERT INTO memory_entries VALUES ('uncommitted',1,'p','pending','published','now')")
        with self.assertRaises(sqlite3.OperationalError):
            activate_staged_migration(staged)
        self.assertFalse(self.dest.exists())
        self.assertTrue(staged.staging.is_dir())
        self.wal_conn.rollback()

    def test_source_change_after_staging_blocks_activation(self):
        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        (self.old / "user.txt").write_text("changed after staging")
        with self.assertRaisesRegex(MigrationError, "legacy home changed after staging"):
            activate_staged_migration(staged)
        self.assertFalse(self.dest.exists())
        self.assertTrue(staged.staging.is_dir())

    def test_symlink_legacy_home_collision_and_existing_backup_are_refused(self):
        link = self.root / "old-link"
        link.symlink_to(self.old, target_is_directory=True)
        with self.assertRaises(MigrationError):
            prepare_migration(legacy_home=link, destination=self.dest)
        self.dest.mkdir()
        (self.dest / "memory.toml").write_text("preexisting user data")
        with self.assertRaises(MigrationError):
            prepare_migration(legacy_home=self.old, destination=self.dest)
        (self.dest / "memory.toml").unlink()
        (self.dest / "cos.sqlite3").write_bytes(b"preexisting database")
        with self.assertRaises(MigrationError):
            prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertEqual((self.dest / "cos.sqlite3").read_bytes(), b"preexisting database")
        (self.dest / "cos.sqlite3").unlink()
        self.dest.rmdir()
        (self.root / ".cos-memory.backup").mkdir()
        with self.assertRaises(MigrationError):
            prepare_migration(legacy_home=self.old, destination=self.dest)

    def test_repository_cos_relative_links_migrate_with_common_rules_readable(self):
        source = self.root / "repository" / "template"
        source.mkdir(parents=True)
        home_source = source.parent / "src" / "cos_orchestrator" / "home"
        external_links = ("AGENTS.md", "CLAUDE.md", "config.example.toml", "skills/cos-setup/SKILL.md")
        for name in external_links:
            target = home_source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f"legacy template content: {name}\n")
            link = source / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(os.path.relpath(target, link.parent))
        (source / ".hermes.md").symlink_to("AGENTS.md")
        relative_links = [".hermes.md", *external_links]
        originals = {name: os.readlink(source / name) for name in relative_links}
        # Avoid a deliberate same-name conflict with the fixture's legacy skills tree.
        (self.old / "skills" / "sample.md").unlink()
        (self.old / "skills").rmdir()
        home = self.root / "synthetic-home"
        home.mkdir()
        destination = home / ".cos"
        destination.symlink_to(source, target_is_directory=True)

        staged = prepare_migration(legacy_home=self.old, destination=destination)
        for name in ("AGENTS.md", "CLAUDE.md", "config.example.toml", "skills/cos-setup/SKILL.md"):
            self.assertFalse((staged.staging / name).is_symlink(), name)
            self.assertEqual((staged.staging / name).read_bytes(), (source / name).resolve().read_bytes())
        self.assertTrue((staged.staging / ".hermes.md").is_symlink())
        self.assertEqual(os.readlink(staged.staging / ".hermes.md"), "AGENTS.md")
        self.assertEqual((staged.staging / ".hermes.md").read_bytes(), (source / "AGENTS.md").resolve().read_bytes())
        self.assertEqual({name: os.readlink(source / name) for name in relative_links}, originals)

        activate_staged_migration(staged)
        self.assertFalse(destination.is_symlink())
        self.assertTrue((home / ".cos.pre-v2").is_symlink())
        self.assertEqual({name: os.readlink(source / name) for name in relative_links}, originals)
        self.assertEqual((destination / "AGENTS.md").read_bytes(), (source / "AGENTS.md").resolve().read_bytes())

    def test_relative_symlink_policy_preserves_internal_and_materializes_external(self):
        self.dest.mkdir()
        external = self.root / "repository" / "src" / "common.md"
        external.parent.mkdir(parents=True)
        external.write_text("shared common rules")
        (self.dest / "common-link.md").symlink_to("../repository/src/common.md")
        (self.dest / "local.md").write_text("local target")
        (self.dest / "local-link.md").symlink_to("local.md")

        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertFalse((staged.staging / "common-link.md").is_symlink())
        self.assertEqual((staged.staging / "common-link.md").read_text(), "shared common rules")
        self.assertTrue((staged.staging / "local-link.md").is_symlink())
        self.assertEqual(os.readlink(staged.staging / "local-link.md"), "local.md")
        self.assertEqual((staged.staging / "local-link.md").read_text(), "local target")
        self.assertEqual(os.readlink(self.dest / "common-link.md"), "../repository/src/common.md")
        self.assertEqual(os.readlink(self.dest / "local-link.md"), "local.md")

        activate_staged_migration(staged)
        self.assertEqual((self.dest / "common-link.md").read_text(), "shared common rules")
        self.assertTrue((self.dest / "local-link.md").is_symlink())
        self.assertEqual((self.dest / "local-link.md").read_text(), "local target")
        self.assertEqual(os.readlink(self.root / ".cos.pre-v2" / "common-link.md"), "../repository/src/common.md")

    def test_broken_or_special_external_relative_symlink_is_refused(self):
        self.dest.mkdir()
        (self.dest / "broken.md").symlink_to("../missing.md")
        with self.assertRaisesRegex(MigrationError, "broken or cyclic symlink"):
            prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertTrue((self.dest / "broken.md").is_symlink())
        self.assertFalse((self.root / ".cos-memory.backup").exists())
        (self.dest / "broken.md").unlink()

        fifo = self.root / "unsupported"
        os.mkfifo(fifo)
        (self.dest / "special.md").symlink_to("../unsupported")
        with self.assertRaisesRegex(MigrationError, "symlink target is not a regular file or directory"):
            prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertTrue((self.dest / "special.md").is_symlink())
        self.assertFalse((self.root / ".cos-memory.backup").exists())
        (self.dest / "special.md").unlink()
        external_dir = self.root / "repository-dir"
        external_dir.mkdir()
        (external_dir / "child.md").write_text("child")
        (self.dest / "directory-link").symlink_to("../repository-dir", target_is_directory=True)
        with self.assertRaisesRegex(MigrationError, "external relative symlink target must be a regular file"):
            prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertTrue((self.dest / "directory-link").is_symlink())
        self.assertFalse((self.root / ".cos-memory.backup").exists())

    def test_existing_user_file_collision_with_common_rule_is_refused(self):
        source = self.root / "synthetic-cos-target"
        source.mkdir()
        (source / "AGENTS.md").write_text("existing common rule")
        (source / "config.toml").write_text("existing user configuration")
        self.dest.symlink_to(source, target_is_directory=True)
        (self.old / "AGENTS.md").write_text("user-owned file")
        with self.assertRaisesRegex(MigrationError, "destination collision"):
            prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertTrue(self.dest.is_symlink())
        self.assertEqual(self.dest.resolve(), source.resolve())
        self.assertEqual((source / "AGENTS.md").read_text(), "existing common rule")
        self.assertEqual((source / "config.toml").read_text(), "existing user configuration")
        self.assertEqual((self.old / "AGENTS.md").read_text(), "user-owned file")
        self.assertEqual((self.old / "user.txt").read_text(), "keep me")
        self.assertEqual((self.old / "config.toml").read_text(), "timezone = 'UTC'\n")
        self.assertTrue(self.db_path.is_file())
        self.assertFalse((self.root / ".cos-memory.backup").exists())

    def test_destination_symlink_is_staged_and_retained_for_rollback(self):
        target = self.root / "cos-target"
        target.mkdir()
        (target / "config.toml").write_text("orchestrator-config")
        (target / "AGENTS.local.md").write_text("local rules")
        self.dest.symlink_to(target, target_is_directory=True)
        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertTrue(self.dest.is_symlink())
        self.assertEqual((staged.staging / "config.toml").read_text(), "orchestrator-config")
        self.assertEqual((staged.staging / "memory.toml").read_text(), "timezone = 'UTC'\n")
        activate_staged_migration(staged)
        self.assertTrue(self.dest.is_dir())
        self.assertTrue((self.root / ".cos.pre-v2").is_symlink())
        self.assertEqual((target / "config.toml").read_text(), "orchestrator-config")

    def test_existing_ordinary_destination_is_preserved_as_rollback_directory(self):
        self.dest.mkdir()
        (self.dest / "config.toml").write_text("orchestrator-config")
        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        activate_staged_migration(staged)
        self.assertEqual((self.dest / "config.toml").read_text(), "orchestrator-config")
        self.assertTrue((self.root / ".cos.pre-v2").is_dir())
        self.assertEqual(((self.root / ".cos.pre-v2") / "config.toml").read_text(), "orchestrator-config")

    def test_non_directory_legacy_source_is_refused(self):
        with self.assertRaises(MigrationError):
            prepare_migration(legacy_home=self.root / "missing", destination=self.dest)

    def test_backup_failure_cleans_partial_outputs_without_touching_source(self):
        self.db_path.write_bytes(b"not sqlite")
        with self.assertRaises(Exception):
            prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertEqual(self.db_path.read_bytes(), b"not sqlite")
        self.assertFalse((self.root / ".cos-memory.backup").exists())
        self.assertFalse(self.dest.exists())

    def test_transform_failure_rolls_back_staging_and_keeps_original(self):
        with mock.patch("cos_memory.migration_v2.transform_database", side_effect=MigrationError("synthetic migration failure")):
            with self.assertRaises(MigrationError):
                prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertTrue(self.db_path.is_file())
        self.assertTrue(self.old.is_dir())
        self.assertFalse((self.root / ".cos-memory.backup").exists())
        self.assertFalse(self.dest.exists())

    def test_activation_failure_restores_existing_destination(self):
        self.dest.mkdir()
        (self.dest / "config.toml").write_text("old target")
        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        real_replace = os.replace
        calls = 0
        def fail_install(source, target):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("synthetic rename failure")
            return real_replace(source, target)
        with mock.patch("cos_memory.migration_v2.os.replace", side_effect=fail_install):
            with self.assertRaises(OSError):
                activate_staged_migration(staged)
        self.assertEqual((self.dest / "config.toml").read_text(), "old target")
        self.assertTrue(staged.staging.is_dir())
        self.assertTrue(self.old.is_dir())

    def test_setup_migrates_only_default_home_and_cli_paths_keep_legacy_override(self):
        from cos_command.setup import _migrate_legacy_memory
        target = self.root / ".cos"
        target.mkdir()
        (target / "config.toml").write_text("orchestrator")
        old = self.root / ".cos-memory"
        self.old.rename(old)
        with (mock.patch("pathlib.Path.home", return_value=self.root),
              mock.patch.dict(os.environ, {"HOME": str(self.root)}, clear=False)):
            for key in ("COS_MEMORY_HOME", "AI_COMPANION_HOME", "COS_HOME"):
                os.environ.pop(key, None)
            _migrate_legacy_memory()
            _migrate_legacy_memory()
        self.assertTrue((target / "cos.sqlite3").is_file())
        self.assertEqual((target / "config.toml").read_text(), "orchestrator")
        self.assertEqual(resolve_paths({"COS_MEMORY_HOME": str(old)}).db.name, "companion.sqlite3")

    def test_setup_holds_memory_writer_lock_through_staging_and_cutover(self):
        from cos_command.setup import _migrate_legacy_memory
        from cos_memory.migration_v2 import prepare_migration as real_prepare
        from cos_memory.store.db import LockBusy, WriterLock
        target = self.root / ".cos"
        old = self.old
        with (mock.patch("pathlib.Path.home", return_value=self.root),
              mock.patch.dict(os.environ, {"HOME": str(self.root)}, clear=False),
              mock.patch("cos_memory.migration_v2.prepare_migration") as prepare):
            for key in ("COS_MEMORY_HOME", "AI_COMPANION_HOME", "COS_HOME"):
                os.environ.pop(key, None)
            def assert_lock_held(**kwargs):
                with self.assertRaises(LockBusy):
                    with WriterLock(old / "lock"):
                        pass
                return real_prepare(**kwargs)
            prepare.side_effect = assert_lock_held
            _migrate_legacy_memory()
        self.assertTrue((target / "cos.sqlite3").is_file())

    def test_v2_triage_command_does_not_recreate_legacy_digest_jobs(self):
        from argparse import Namespace
        from cos_memory.cli import cmd_triage
        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        from cos_memory.config import Paths
        paths = Paths(home=staged.staging, config=staged.staging / "memory.toml",
                      db=staged.staging / "cos.sqlite3", lock=staged.staging / "lock",
                      redact_key=staged.staging / "redact.key", logs=staged.staging / "logs",
                      projection=staged.staging / "projection", backups=staged.staging / "backups")
        cfg = parse_config({"projects":[{"id":"p","paths":[str(self.root)]}]})
        with (mock.patch("cos_memory.cli.resolve_paths", return_value=paths),
              mock.patch("cos_memory.cli.load_config", return_value=cfg),
              mock.patch("cos_memory.cli.triage_events", side_effect=AssertionError("legacy triage called"))):
            self.assertEqual(cmd_triage(Namespace()), 0)

    def test_copy_permission_failure_cleans_staging_and_preserves_original(self):
        with mock.patch("cos_memory.migration_v2.shutil.copy2", side_effect=PermissionError("synthetic")):
            with self.assertRaises(PermissionError):
                prepare_migration(legacy_home=self.old, destination=self.dest)
        self.assertTrue(self.db_path.is_file())
        self.assertFalse((self.root / ".cos-memory.backup").exists())
        self.assertFalse(self.dest.exists())

    def test_fresh_default_init_marks_the_new_database_v2(self):
        from argparse import Namespace
        from cos_memory.cli import cmd_init
        fresh_home = self.root / "fresh-home"
        fresh_home.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(fresh_home)}, clear=False):
            for key in ("COS_MEMORY_HOME", "AI_COMPANION_HOME"):
                os.environ.pop(key, None)
            self.assertEqual(cmd_init(Namespace()), 0)
        fresh_db = fresh_home / ".cos" / "cos.sqlite3"
        conn = sqlite3.connect(fresh_db)
        try:
            self.assertEqual(conn.execute("SELECT value FROM meta WHERE key=?", (MIGRATION_MARKER,)).fetchone(), ("1",))
        finally:
            conn.close()

    def test_v2_marker_makes_empty_chat_learn_idle_without_legacy_triage(self):
        from cos_memory.cli import _run_chat_learn_cli
        from cos_memory.config import Paths
        staged = prepare_migration(legacy_home=self.old, destination=self.dest)
        cfg = parse_config({"projects":[{"id":"p","paths":[str(self.root)]}]})
        paths = Paths(home=staged.staging, config=staged.staging / "memory.toml",
                      db=staged.staging / "cos.sqlite3", lock=staged.staging / "lock",
                      redact_key=staged.staging / "redact.key", logs=staged.staging / "logs",
                      projection=staged.staging / "projection", backups=staged.staging / "backups")
        db = sqlite3.connect(paths.db)
        db.executescript("DELETE FROM chat_message_offsets; DELETE FROM messages; DELETE FROM message_bodies; DELETE FROM chat_sources; DELETE FROM logs;")
        db.close()
        with (mock.patch("cos_memory.chat.ingest.discover_sources", return_value=[]),
              mock.patch("cos_memory.chat.ingest.sync"),
              mock.patch("cos_memory.cli.discover", side_effect=AssertionError("legacy discovery called"))):
            report = _run_chat_learn_cli(paths, cfg, None, None, 10)
        self.assertEqual(report.stopped, "idle")
        from cos_memory.diagnostics import collect_status
        status_conn = sqlite3.connect(paths.db)
        status_conn.row_factory = sqlite3.Row
        try:
            status = collect_status(status_conn, cfg)
        finally:
            status_conn.close()
        self.assertIn("sessions", status)


if __name__ == "__main__":
    unittest.main()
