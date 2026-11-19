"""util：時刻・ID・パスの正規化・切り詰め。"""

import os
import unittest
from unittest import mock

import helpers  # noqa: F401  sys.path の設定
from ai_companion import util


class TimeAndIdTest(unittest.TestCase):
    def test_to_utc_iso_normalizes_to_milliseconds_z(self):
        self.assertEqual(util.to_utc_iso("2026-11-19T01:02:03.456Z"), "2026-11-19T01:02:03.456Z")
        self.assertEqual(util.to_utc_iso("2026-11-19T01:02:03Z"), "2026-11-19T01:02:03.000Z")
        self.assertEqual(util.to_utc_iso("2026-11-19T10:02:03.5+09:00"), "2026-11-19T01:02:03.500Z")
        self.assertEqual(util.to_utc_iso("2026-11-19T01:02:03.456789Z"), "2026-11-19T01:02:03.456Z")

    def test_to_utc_iso_returns_none_for_unparsable_or_naive(self):
        for value in ("", "yesterday", "2026-11-19", "2026-11-19T01:02:03", None, 12345, ["x"]):
            self.assertIsNone(util.to_utc_iso(value), value)

    def test_ids_are_deterministic_and_prefixed(self):
        self.assertEqual(util.make_source_id("codex", "/a/b"), util.make_source_id("codex", "/a/b"))
        self.assertNotEqual(util.make_source_id("codex", "/a/b"), util.make_source_id("claude_code", "/a/b"))
        self.assertTrue(util.make_source_id("codex", "/a").startswith("src:"))
        self.assertEqual(len(util.make_source_id("codex", "/a")), 4 + 16)
        self.assertEqual(len(util.make_session_id("codex", "x")), 5 + 16)
        event_id = util.make_event_id("src:1", 1, 0, 10, "pv", 0)
        self.assertTrue(event_id.startswith("evt:"))
        self.assertEqual(len(event_id), 4 + 24)
        self.assertNotEqual(event_id, util.make_event_id("src:1", 1, 0, 10, "pv", 1))   # ordinal
        self.assertNotEqual(event_id, util.make_event_id("src:1", 1, 0, 10, "pv2", 0))  # parser_version
        self.assertNotEqual(event_id, util.make_event_id("src:1", 2, 0, 10, "pv", 0))   # generation

    def test_source_level_item_key_uses_empty_positions(self):
        key = util.make_item_key("src:1", None, None, None, "unresolved_project")
        self.assertTrue(key.startswith("q:"))
        self.assertEqual(len(key), 2 + 16)
        self.assertNotEqual(key, util.make_item_key("src:1", 1, 0, 5, "unresolved_project"))
        self.assertEqual(key, util.make_item_key("src:1", None, None, None, "unresolved_project"))

    def test_ref_form(self):
        self.assertEqual(util.make_ref("src:abc", 2, 10, 20), "src:abc#2:10-20")


class StringTest(unittest.TestCase):
    def test_truncate_bytes_keeps_utf8_character_boundary(self):
        text = "あいうえお"  # 各 3 バイト
        self.assertEqual(util.truncate_bytes(text, 100), (text, False))
        self.assertEqual(util.truncate_bytes(text, 9), ("あいう", True))
        self.assertEqual(util.truncate_bytes(text, 10), ("あいう", True))   # 文字の途中では切らない
        self.assertEqual(util.truncate_bytes(text, 2), ("", True))

    def test_truncate_chars(self):
        self.assertEqual(util.truncate_chars("abcdef", 3), ("abc", True))
        self.assertEqual(util.truncate_chars("abc", 3), ("abc", False))

    def test_clean_str_replaces_lone_surrogates(self):
        cleaned = util.clean_str("a\ud800b")
        cleaned.encode("utf-8")   # 例外にならない
        self.assertTrue(cleaned.startswith("a") and cleaned.endswith("b"))
        self.assertEqual(util.clean_str("通常"), "通常")

    def test_safe_name_only_passes_identifier_shapes(self):
        self.assertEqual(util.safe_name("response_item/message"), "response_item/message")
        self.assertEqual(util.safe_name("has space"), "<invalid>")
        self.assertEqual(util.safe_name("/home/user/x y"), "<invalid>")
        self.assertEqual(util.safe_name(None), "<invalid>")
        self.assertEqual(util.safe_name("x" * 65), "<invalid>")


class PathTest(unittest.TestCase):
    def test_normalize_path_expands_tilde_and_cleans_dots(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/tester"}):
            self.assertEqual(util.normalize_path("~/src/app/"), "/home/tester/src/app")
        self.assertEqual(util.normalize_path("/a/b/../c/./d//"), "/a/c/d")
        self.assertEqual(util.normalize_path("//a/b"), "/a/b")
        self.assertEqual(util.normalize_path("/"), "/")

    def test_normalize_path_rejects_relative(self):
        with self.assertRaises(ValueError):
            util.normalize_path("src/app")

    def test_path_within_is_element_wise_prefix(self):
        self.assertTrue(util.path_within("/a/b", "/a/b"))
        self.assertTrue(util.path_within("/a/b/c", "/a/b"))
        self.assertFalse(util.path_within("/a/bc", "/a/b"))     # /a/b は /a/bc に一致しない
        self.assertFalse(util.path_within("/p-x", "/p"))        # 兄弟ディレクトリ
        self.assertFalse(util.path_within("/a", "/a/b"))
        self.assertTrue(util.path_within("/anything", "/"))

    def test_strip_file_uri_removes_scheme_and_decodes_percent(self):
        self.assertEqual(util.strip_file_uri("file:///home/user/dir1"), "/home/user/dir1")
        self.assertEqual(util.strip_file_uri("file:///home/user/my%20dir"), "/home/user/my dir")
        self.assertEqual(util.strip_file_uri("/home/user/dir1"), "/home/user/dir1")   # 素のパスはそのまま
        self.assertEqual(util.strip_file_uri("/home/user/100%25"), "/home/user/100%25")  # 素のパスは復号しない

    def test_normalize_cwd(self):
        self.assertEqual(util.normalize_cwd("file:///home/user/dir1/"), "/home/user/dir1")
        self.assertEqual(util.normalize_cwd("/home/user/../user/dir1"), "/home/user/dir1")
        self.assertIsNone(util.normalize_cwd("relative/path"))
        self.assertIsNone(util.normalize_cwd(""))
        self.assertIsNone(util.normalize_cwd(None))
        self.assertIsNone(util.normalize_cwd(["/a"]))
        # 大文字小文字と symlink は正規化しない（§7.5）
        self.assertNotEqual(util.normalize_cwd("/Home/User"), util.normalize_cwd("/home/user"))


if __name__ == "__main__":
    unittest.main()
