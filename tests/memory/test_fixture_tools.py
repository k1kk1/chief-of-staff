"""fixture の生成器・検証器・許可リスト（tests/memory/fixture_tools/）：R2-02（許可リストの保全）・R2-04（検証器の誤検出）と
tests/memory/fixtures/ が生成器の出力と一致すること。実ログは使わない（原本の代わりに 実名らしい語を含む架空の入力を使う）。"""

import contextlib
import copy
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

import helpers
from helpers import synth
import anonymize  # tests/memory/fixture_tools
import fixture_vocab
import validate

ALLOW = fixture_vocab.load_allowlist()

# 実ログに見立てた入力：実名・社名・プロジェクト名・メール・UUID・ID・パス・秘密鍵の語を含む（すべて架空）
REAL_SESSION = "7c1f2e3a-9b4d-4c5e-8f60-1a2b3c4d5e6f"
REAL_PARENT = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
ORIGINAL = [
    {"type": "user", "uuid": REAL_PARENT, "parentUuid": None, "sessionId": REAL_SESSION,
     "cwd": "/Users/alice/work/secret-project", "gitBranch": "feature/alice-login",
     "timestamp": "2026-03-05T12:34:56.789Z", "isSidechain": False, "version": "2.1.311", "origin": {"kind": "human"},
     "customTitle": "Secret Project Planning",
     "message": {"role": "user", "content": "Please fix alice@corp.example.com password bug in "
                                            "/Users/alice/work/secret-project/app.py\nsecond line of the request"}},
    {"type": "assistant", "uuid": "11111111-2222-4333-8444-555555555555", "parentUuid": REAL_PARENT,
     "sessionId": REAL_SESSION, "cwd": "/Users/alice/work/secret-project", "timestamp": "2026-03-05T12:34:58.100Z",
     "attributionSkill": "my-private-skill", "attributionAgent": "acme-custom-agent",
     "message": {"id": "msg_01ABCDEF1234567890XYZ", "model": "claude-sonnet-5-5", "stop_reason": "tool_use",
                 "usage": {"input_tokens": 10, "output_tokens": 5},
                 "content": [
                     {"type": "tool_use", "id": "toolu_01ABCDEF1234567890XYZ", "name": "Bash",
                      "input": {"command": "cat /Users/alice/.ssh/id_rsa", "description": "read the key",
                                "customKey": "customValue"}},
                     {"type": "tool_use", "id": "toolu_02ABCDEF1234567890XYZ", "name": "mcp__acme-crm__lookup",
                      "input": {"accountName": "Acme Corp"}},
                     {"type": "thinking", "thinking": "private reasoning about Acme", "signature": "c2lnbmF0dXJl"}]}},
    {"type": "user", "uuid": "22222222-3333-4444-8555-666666666666", "sessionId": REAL_SESSION,
     "timestamp": "2026-03-05T12:35:00.000Z",
     "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_01ABCDEF1234567890XYZ", "is_error": False,
                              "content": "-----BEGIN KEY----- see https://internal.acme.example/path?token=abc"}]},
     "toolUseResult": {"stdout": "line1\nline2\nline3", "stderr": "", "filePath": "/Users/alice/work/secret-project/app.py"}},
    {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": {
        "/Users/alice/work/secret-project/app.py": {"backupFileName": "abcdef@v1", "version": 1}}}},
    {"type": "attachment", "attachment": {"type": "skill_listing", "names": ["my-private-skill"], "skillCount": 1}},
    {"timestamp": "2026-03-05T12:36:00.000Z", "ordinal": 7, "type": "event_msg", "payload": {
        "type": "item_completed", "item": {"type": "CommandExecution", "cwd": "file:///Users/alice/work/secret-project",
                                           "exit_code": 0, "aggregated_output": "a\nb",
                                           "command": ["bash", "-lc", "ls"]}}},
    {"timestamp": "2026-03-05T12:36:01.000Z", "ordinal": 8, "type": "response_item", "payload": {
        "type": "function_call", "name": "shell", "call_id": "call_ABCDEF1234567890ABCDEF12",
        "arguments": "{\"cmd\":\"ls /Users/alice/work\",\"workdir\":\"/Users/alice/work/secret-project\"}"}},
]
SENSITIVE_WORDS = ("alice", "secret-project", "secretproject", "acme", "corp.example", "internal", "id_rsa",
                   "my-private-skill", "customKey", "customValue", "Secret Project", "private reasoning", "accountName",
                   REAL_SESSION, REAL_PARENT, "01ABCDEF", "ABCDEF1234567890", "feature/")


def anonymize_records(records, anonymizer=None):
    anonymizer = anonymizer or anonymize.Anonymizer(ALLOW)
    lines = [json.dumps(r, ensure_ascii=False).encode() for r in records]
    rows, skipped = anonymize.anonymize_lines(lines, anonymizer)
    assert skipped == 0
    return [json.loads(r) for r in rows], anonymizer


class FixturesMatchTheGeneratorTest(unittest.TestCase):
    def test_every_committed_fixture_equals_the_generator_output(self):
        for name, data in synth.all_fixtures().items():
            self.assertEqual((helpers.FIXTURES / name).read_bytes(), data, name)

    def test_there_are_no_other_files_in_the_fixture_directory(self):
        expected = set(synth.all_fixtures())
        actual = {str(p.relative_to(helpers.FIXTURES)) for p in helpers.FIXTURES.rglob("*") if p.is_file()}
        self.assertEqual(actual, expected)

    def test_generator_output_is_deterministic(self):
        self.assertEqual(synth.all_fixtures(), synth.all_fixtures())

    def test_generator_writes_into_the_given_directory(self):
        with tempfile.TemporaryDirectory() as d:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(synth.main(d), 0)
            self.assertEqual((Path(d) / "codex_basic.jsonl").read_bytes(), synth.build_codex_basic())
            self.assertTrue((Path(d) / "rotated" / "gen2.jsonl").exists())

    def test_the_documented_samples_for_p1_exist(self):
        for name in ("codex_basic.jsonl", "claude_basic.jsonl", "partial_line.jsonl", "unknown_format.jsonl",
                     "secrets.jsonl", "codex_fix_after_error.jsonl", "claude_correction_once.jsonl",
                     "claude_cwd_change.jsonl", "codex_multi_command.jsonl", "codex_interrupted.jsonl",
                     "claude_interrupted.jsonl", "rotated/gen1.jsonl", "rotated/gen2.jsonl"):
            self.assertTrue((helpers.FIXTURES / name).is_file(), name)


class FixtureHygieneTest(unittest.TestCase):
    """fixture は実ログの痕跡を持たない：パス・メール・URL・ID・時刻はすべて架空の形。"""

    def lines(self):
        for path in sorted(helpers.FIXTURES.rglob("*.jsonl")):
            for line in path.read_text(encoding="utf-8").split("\n"):
                if line:
                    yield path.name, line

    def test_no_home_paths_of_a_real_user(self):
        for name, line in self.lines():
            self.assertNotRegex(line, r"/Users/|/home/(?!user)", name)

    def test_emails_and_urls_are_reserved_example_domains_only(self):
        for name, line in self.lines():
            for match in re.findall(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})", line):
                self.assertTrue(match.endswith("example.invalid"), (name, match))
            for match in re.findall(r"https?://([A-Za-z0-9.\-]+)", line):
                self.assertTrue(match.endswith("example.invalid"), (name, match))

    def test_timestamps_are_in_the_shifted_2026_01_01_range(self):
        for name, line in self.lines():
            for match in re.findall(r"\d{4}-\d{2}-\d{2}T", line):
                self.assertTrue(match.startswith("2026-01-0"), (name, match))

    def test_fixtures_only_use_allow_listed_keys(self):
        """許可リストが 13 ファイルの観測から作られるため サンプルに必要なキーが欠けないかを確認する（§13.1 の注記）。"""
        uncovered: dict[str, set] = {}

        def walk(value, key="", parent=None, mode="normal", in_list=False, name=""):
            if isinstance(value, dict):
                keys_open, child_mode, _ = fixture_vocab.classify_dict(ALLOW, None if in_list else key, parent, mode)
                for k, item in value.items():
                    if not keys_open and k not in ALLOW.key_allow:
                        uncovered.setdefault(k, set()).add(name)
                    walk(item, k, value, child_mode, False, name)
            elif isinstance(value, list):
                for item in value:
                    walk(item, key, parent, mode, True, name)

        for name, line in self.lines():
            try:
                walk(json.loads(line), name=name)
            except ValueError:
                continue
        self.assertEqual(uncovered, {})

    def test_embedded_json_keys_are_replaced_by_design_not_by_a_gap(self):
        anonymizer = anonymize.Anonymizer(ALLOW)
        record = json.loads(next(line for name, line in self.lines() if name == "codex_multi_command.jsonl" and "function_call" in line
                                 and '"arguments"' in line))
        out = anonymizer.anon(record)
        inner = json.loads(out["payload"]["arguments"])
        self.assertTrue(all(re.fullmatch(r"key\d+", k) for k in inner))

    def test_synthetic_uuids_are_not_in_the_real_range_of_the_anonymizer_inputs(self):
        text = "\n".join(line for _, line in self.lines())
        self.assertNotIn("alice", text)
        self.assertNotIn(REAL_SESSION, text)

    def test_marker_values_are_only_in_codex_fixtures_where_the_adapter_must_drop_them(self):
        for name, line in self.lines():
            for marker in synth.MARKERS:
                if marker in line:
                    self.assertTrue(name.startswith("codex_") or name == "unknown_format.jsonl", name)


class AllowlistIsPreservedTest(unittest.TestCase):
    """R2-02：許可リスト（キー名・列挙値・組込みツール名・親キー）を生成器と共にリポジトリへ保全する。"""

    def setUp(self):
        self.data = json.loads((helpers.REPO / "tests" / "memory" / "fixture_tools" / "allowlist.json").read_text(encoding="utf-8"))

    def test_sizes_match_the_p0_inventory(self):
        self.assertEqual(len(self.data["key_allow"]), 596)               # キー名 596
        self.assertEqual(len(self.data["builtin_input_keys"]), 25)       # 組込みツールの入力のキー名 25
        self.assertEqual(len(self.data["enum_values"]), 53)              # 列挙値のキー 53
        self.assertEqual(sum(len(v) for v in self.data["enum_values"].values()), 233)   # 列挙値 233
        self.assertEqual(len(self.data["builtin_tools"]), 61)            # 組込みツール名 61
        self.assertEqual(len(self.data["builtin_agent_types"]), 6)       # 組込みエージェント種別 6

    def test_parent_keys_with_data_derived_children_are_kept(self):
        parents = self.data["parent_keys"]
        for key in ("trackedFileBackups", "answers", "properties", "modelUsage"):
            self.assertIn(key, parents["shallow_open"])
        for key in ("wireToolInputs", "wireIngestContext", "tools", "top_level_tools"):
            self.assertIn(key, parents["deep_open"])
        # 親キー自体の名前は許可リストに残る（置換されるのは その子のキー）
        for key in parents["shallow_open"] + parents["deep_open"]:
            if not key.startswith("$") and key not in ("defs", "definitions"):
                self.assertIn(key, self.data["key_allow"], key)

    def test_known_names_are_present(self):
        self.assertTrue({"Bash", "Read", "Edit", "Write", "Agent", "Skill", "exec", "wait"} <= set(self.data["builtin_tools"]))
        self.assertTrue({"command", "file_path", "old_string", "new_string"} <= set(self.data["builtin_input_keys"]))
        self.assertIn("tool_use", self.data["enum_values"]["type"])
        self.assertIn("interrupted", self.data["enum_values"]["reason"])
        self.assertTrue({"cwd", "sessionId", "payload", "timestamp", "ordinal"} <= set(self.data["key_allow"]))

    def test_entries_are_closed_vocabulary_not_data(self):
        def strings(value):
            if isinstance(value, dict):
                for k, v in value.items():
                    yield k
                    yield from strings(v)
            elif isinstance(value, list):
                for v in value:
                    yield from strings(v)
            elif isinstance(value, str):
                yield value
        for text in strings({k: v for k, v in self.data.items() if k != "description"}):
            self.assertNotRegex(text, r"/Users/|/home/|@[A-Za-z0-9.-]+\.[a-z]{2,}|https?://", text)
            self.assertIsNone(fixture_vocab.UUID_ANY.search(text), text)

    def test_loader_exposes_every_set_the_tools_use(self):
        self.assertEqual(ALLOW.key_allow, frozenset(self.data["key_allow"]))
        self.assertIn("HEAD", ALLOW.closed_values)
        self.assertIn("command", ALLOW.closed_keys)
        self.assertTrue(ALLOW.path_keys >= {"cwd", "filePath", "relocatedCwd"})


class AnonymizerTest(unittest.TestCase):
    def setUp(self):
        self.anon, self.anonymizer = anonymize_records(ORIGINAL)
        self.text = json.dumps(self.anon, ensure_ascii=False)

    def test_nothing_sensitive_survives(self):
        for word in SENSITIVE_WORDS:
            self.assertNotIn(word.lower(), self.text.lower(), word)

    def test_structure_is_copied(self):
        def shape(o):
            if isinstance(o, dict):
                return [type(o).__name__, len(o), [shape(v) for v in o.values()]]
            if isinstance(o, list):
                return [type(o).__name__, len(o), [shape(v) for v in o]]
            return type(o).__name__
        self.assertEqual(shape(self.anon), shape(ORIGINAL))
        self.assertEqual(len(self.anon), len(ORIGINAL))

    def test_allow_listed_keys_and_enum_values_and_numbers_stay(self):
        user, assistant = self.anon[0], self.anon[1]
        self.assertEqual((user["type"], user["isSidechain"], user["version"]), ("user", False, "2.1.311"))
        self.assertEqual(user["origin"], {"kind": "human"})
        self.assertEqual(assistant["message"]["usage"], {"input_tokens": 10, "output_tokens": 5})
        self.assertEqual(assistant["message"]["stop_reason"], "tool_use")
        self.assertEqual(assistant["message"]["model"], "claude-sonnet-5-5")
        self.assertEqual(self.anon[5]["payload"]["item"]["exit_code"], 0)
        self.assertEqual(self.anon[5]["payload"]["type"], "item_completed")
        self.assertEqual(self.anon[5]["timestamp"][:4], "2026")

    def test_free_text_becomes_a_fixed_fictional_sentence_and_output_keeps_its_line_count(self):
        self.assertEqual(self.anon[0]["message"]["content"], "[sample medium text]" if len(ORIGINAL[0]["message"]["content"]) > 80
                         else "[sample short text]")
        self.assertEqual(self.anon[0]["customTitle"], "[sample short text]")
        self.assertEqual(self.anon[2]["toolUseResult"]["stdout"], "sample output line 1\nsample output line 2\nsample output line 3")
        self.assertEqual(self.anon[5]["payload"]["item"]["aggregated_output"], "sample output line 1\nsample output line 2")

    def test_paths_are_mapped_consistently_and_the_file_scheme_is_kept(self):
        self.assertTrue(self.anon[0]["cwd"].startswith("/home/user/"))
        self.assertEqual(self.anon[0]["cwd"], self.anon[1]["cwd"])
        self.assertRegex(self.anon[0]["cwd"], r"^/home/user(/dir\d+)+$")
        self.assertEqual(self.anon[5]["payload"]["item"]["cwd"], "file://" + self.anon[0]["cwd"])   # 同じ元は同じ偽の値
        self.assertEqual(self.anon[2]["toolUseResult"]["filePath"].rsplit("/", 1)[0], self.anon[0]["cwd"])   # 前方一致の関係

    def test_ids_keep_their_form_and_equalities(self):
        user, assistant, result = self.anon[0], self.anon[1], self.anon[2]
        self.assertRegex(user["uuid"], r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
        self.assertEqual(user["sessionId"], assistant["sessionId"])                                  # sessionId の等値
        self.assertEqual(assistant["parentUuid"], user["uuid"])                                     # parentUuid ＝ uuid
        call_id = assistant["message"]["content"][0]["id"]
        self.assertEqual(result["message"]["content"][0]["tool_use_id"], call_id)                   # tool_use_id ＝ id
        self.assertRegex(call_id, r"^toolu_[0-9a-f]{%d}$" % (len("toolu_01ABCDEF1234567890XYZ") - 6))   # 接頭辞と桁数
        self.assertRegex(assistant["message"]["id"], r"^msg_[0-9a-f]+$")
        self.assertRegex(self.anon[6]["payload"]["call_id"], r"^call_[0-9a-f]{%d}$" % (len("call_ABCDEF1234567890ABCDEF12") - 5))
        self.assertNotIn("01ABCDEF", self.text)

    def test_timestamps_are_shifted_keeping_intervals_and_format(self):
        times = [self.anon[i]["timestamp"] for i in range(3)]
        # 先頭の秒を 2026-01-01T00:00:00 に合わせて平行移動し 小数部と間隔を保つ
        self.assertEqual(times, ["2026-01-01T00:00:00.789Z", "2026-01-01T00:00:02.100Z", "2026-01-01T00:00:04.000Z"])
        from datetime import datetime

        def parse(text):
            return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ")

        original = [parse(r["timestamp"]) for r in ORIGINAL[:3]]
        shifted = [parse(t) for t in times]
        self.assertEqual([b - a for a, b in zip(shifted, shifted[1:])], [b - a for a, b in zip(original, original[1:])])

    def test_thinking_and_signature_are_emptied(self):
        block = self.anon[1]["message"]["content"][2]
        self.assertEqual((block["thinking"], block["signature"]), ("", ""))

    def test_tool_input_keeps_only_builtin_argument_names(self):
        bash = self.anon[1]["message"]["content"][0]
        self.assertEqual(bash["name"], "Bash")
        self.assertEqual(set(bash["input"]) - {"command", "description"}, {next(k for k in bash["input"] if k.startswith("key"))})
        self.assertEqual(bash["input"]["command"], "[sample short text]")
        mcp = self.anon[1]["message"]["content"][1]
        self.assertEqual(mcp["name"], "mcp__server1__tool1")                                       # mcp__ 形は置換
        self.assertTrue(all(re.fullmatch(r"key\d+", k) for k in mcp["input"]))                       # 組込み以外は全部 keyN

    def test_data_derived_dictionary_keys_are_replaced(self):
        backups = self.anon[3]["snapshot"]["trackedFileBackups"]
        self.assertTrue(all(re.fullmatch(r"key\d+", k) for k in backups))
        self.assertEqual(len(backups), 1)

    def test_skill_agent_and_branch_names_are_replaced(self):
        self.assertEqual(self.anon[1]["attributionSkill"], "skill-1")
        self.assertEqual(self.anon[1]["attributionAgent"], "agent-1")
        self.assertEqual(self.anon[4]["attachment"]["names"], ["[sample short text]"])
        self.assertEqual(self.anon[0]["gitBranch"], "sample-branch")

    def test_embedded_json_is_parsed_transformed_and_serialized_again(self):
        arguments = self.anon[6]["payload"]["arguments"]
        inner = json.loads(arguments)
        self.assertEqual(len(inner), 2)
        self.assertTrue(all(re.fullmatch(r"key\d+", k) for k in inner))      # キーはすべて keyN
        self.assertNotIn("alice", arguments)

    def test_unlisted_keys_are_replaced_by_default(self):
        anon, anonymizer = anonymize_records([{"type": "user", "brandNewKey": "x", "nested": {"alsoNew": 1}}])
        self.assertTrue(all(re.fullmatch(r"key\d+", k) or k == "type" for k in anon[0]))
        self.assertEqual(anonymizer.counts["key_replaced"], 3)
        self.assertEqual(anon[0]["type"], "user")

    def test_unlisted_enum_values_are_replaced(self):
        anon, _ = anonymize_records([{"type": "brand-new-type", "role": "wizard", "level": "info"}])
        self.assertEqual(anon[0]["type"], "[sample short text]")
        self.assertEqual(anon[0]["role"], "[sample short text]")
        self.assertEqual(anon[0]["level"], "info")

    def test_mapping_is_shared_across_files_in_one_run(self):
        first, anonymizer = anonymize_records(ORIGINAL[:1])
        second, _ = anonymize_records([{"type": "assistant", "sessionId": REAL_SESSION, "cwd": "/Users/alice/work/secret-project"}],
                                      anonymizer)
        self.assertEqual(first[0]["sessionId"], second[0]["sessionId"])
        self.assertEqual(first[0]["cwd"], second[0]["cwd"])

    def test_candidates_report_new_names_for_a_human_to_decide(self):
        lines = [json.dumps({"type": "user", "brandNewKey": 1, "role": "wizard", "name": "NewTool", "known": 1}).encode()]
        found = anonymize.find_candidates(lines, ALLOW)
        self.assertEqual(set(found["keys"]), {"brandNewKey", "known"})
        self.assertEqual(found["enum_values"], {"role": {"wizard": 1}})
        self.assertEqual(found["tool_names"], {"NewTool": 1})


class ValidatorTest(unittest.TestCase):
    def setUp(self):
        self.anon, _ = anonymize_records(ORIGINAL)

    def run_validate(self, anon=None, **kwargs):
        return validate.validate([(ORIGINAL, anon if anon is not None else self.anon)], ALLOW, **kwargs)

    def test_a_correct_anonymization_has_no_violations(self):
        report = self.run_validate()
        self.assertTrue(report.ok, report.violations)
        self.assertEqual(report.reject_hits, 0)
        self.assertGreater(report.reject_tokens, 5)
        self.assertEqual(report.counts["orig_uuids_surviving"], 0)
        self.assertEqual(report.counts["orig_ids_surviving"], 0)
        self.assertEqual(report.counts["non_ascii_chars"], 0)

    def mutate(self, edit):
        anon = copy.deepcopy(self.anon)
        edit(anon)
        return self.run_validate(anon)

    def test_a_real_name_left_in_the_text_is_detected(self):
        report = self.mutate(lambda a: a[0].__setitem__("customTitle", "notes for alice"))
        self.assertIn("reject-list-residue", report.violations)

    def test_a_key_outside_the_allow_list_left_in_place_is_detected(self):
        def edit(a):
            block = a[1]["message"]["content"][0]["input"]
            block["customKey"] = block.pop(next(k for k in block if k.startswith("key")))
        report = self.mutate(edit)
        self.assertIn("kept-key-not-in-allowlist", report.violations)
        self.assertIn("global-verbatim-key-not-in-allowlist", report.violations)

    def test_original_uuid_and_id_left_in_place_are_detected(self):
        report = self.mutate(lambda a: a[0].__setitem__("sessionId", REAL_SESSION))
        self.assertIn("original-uuid-survives", report.violations)
        self.assertIn("verbatim-string-not-in-vocabulary", report.violations)
        report = self.mutate(lambda a: a[1]["message"].__setitem__("id", "msg_01ABCDEF1234567890XYZ"))
        self.assertIn("original-id-survives", report.violations)

    def test_scans_find_email_url_token_and_home_path(self):
        report = self.mutate(lambda a: a[0].__setitem__("customTitle", "mail someone@other.example.invalid"))
        self.assertIn("scan:email", report.violations)
        report = self.mutate(lambda a: a[0].__setitem__("customTitle", "see https://other.example.invalid/x"))
        self.assertIn("scan:url", report.violations)
        report = self.mutate(lambda a: a[0].__setitem__("customTitle", "token " + "sk-" + "Z" * 24))
        self.assertIn("scan:token_format", report.violations)
        report = self.mutate(lambda a: a[0].__setitem__("customTitle", "in /Users/bob/x"))
        self.assertIn("scan:home_path", report.violations)

    def test_structure_and_format_changes_are_detected(self):
        self.assertIn("shape-dict", self.mutate(lambda a: a[0].pop("origin")).violations)
        self.assertIn("shape-list", self.mutate(lambda a: a[1]["message"]["content"].pop()).violations)
        self.assertIn("type-str", self.mutate(lambda a: a[0].__setitem__("cwd", 12)).violations)
        self.assertIn("number-or-bool-changed", self.mutate(lambda a: a[1]["message"]["usage"].__setitem__("input_tokens", 11)).violations)
        self.assertIn("format-changed:iso-ts", self.mutate(lambda a: a[0].__setitem__("timestamp", "2026-01-01T00:00:00Z")).violations)
        self.assertIn("format-changed:prefixed-id", self.mutate(
            lambda a: a[1]["message"]["content"][0].__setitem__("id", "tool_" + "0" * 24)).violations)
        self.assertIn("format-changed:file-uri", self.mutate(
            lambda a: a[5]["payload"]["item"].__setitem__("cwd", "/home/user/dir1")).violations)
        self.assertIn("record-count", validate.validate([(ORIGINAL, self.anon[:-1])], ALLOW).violations)

    def test_a_long_fragment_of_the_original_is_detected(self):
        fragment = "Please fix alice"      # 16 文字連続の共通部分
        report = self.mutate(lambda a: a[0].__setitem__("customTitle", fragment + " later"))
        self.assertTrue({"shingle-unexplained", "reject-list-residue"} & set(report.violations))

    def test_non_ascii_is_a_violation_only_for_derived_files(self):
        report = self.mutate(lambda a: a[0].__setitem__("customTitle", "日本語の本文"))
        self.assertIn("non-ascii", report.violations)
        anon = copy.deepcopy(self.anon)
        anon[0]["customTitle"] = "日本語の本文"
        self.assertNotIn("non-ascii", self.run_validate(anon, hand_written=True).violations)

    def test_show_gives_short_examples_only_when_asked(self):
        anon = copy.deepcopy(self.anon)
        anon[0]["customTitle"] = "notes for alice"
        self.assertEqual(self.run_validate(anon).examples, {})
        shown = self.run_validate(anon, show=True)
        self.assertTrue(all(len(v) <= 24 for v in shown.examples.values()))


class ValidatorFalsePositivesTest(unittest.TestCase):
    """R2-04：生成プレースホルダ族を除外し file:// の検査を PATH 系キーに限る（誤検出を出さない）。"""

    def check(self, original, extra_anon_edit=None):
        anon, _ = anonymize_records(original)
        if extra_anon_edit:
            extra_anon_edit(anon)
        return validate.validate([(original, anon)], ALLOW)

    def test_placeholder_families_are_recognized(self):
        for value in ("key12", "dir3", "skill-2", "agent-10", "mcp__server7__tool7", "sample-branch", "[sample short text]",
                      "[sample long text]", "sample output line 1\nsample output line 2", "/home/user/dir1/dir2",
                      "file:///home/user/dir4", "2026-01-01T00:00:03.000Z", "/home/user"):
            self.assertTrue(fixture_vocab.is_placeholder(value), value)
        for value in ("key", "dirty", "skill-x", "agent-", "mcp__server__tool", "/Users/alice", "sample text",
                      "keyboard", "dir1x", "/home/user/work", "2025-01-01"):
            self.assertFalse(fixture_vocab.is_placeholder(value), value)

    def test_original_text_that_looks_like_a_placeholder_does_not_trigger_residue(self):
        original = [
            {"type": "user", "cwd": "/Users/bob/dir1/key2/app", "gitBranch": "sample-branch",
             "message": {"content": "dir1 and key2 and skill-1 and agent-1 mention mcp__server12__tool12 here"},
             "customTitle": "dir1", "attributionSkill": "skill-1", "attributionAgent": "agent-1",
             "slug": "[sample short text]"},
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "toolu_01ABCDEF1234567890XYZ", "name": "mcp__server12__tool12", "input": {"key3": "dir2"}}]}},
        ]
        report = self.check(original)
        self.assertTrue(report.ok, report.violations)
        self.assertGreater(report.reject_excluded, 0)            # dir1・key2 などは拒否リストから除かれた

    def test_a_placeholder_shaped_string_kept_in_place_is_not_a_residue(self):
        original = [{"type": "user", "cwd": "/home/user/dir1", "message": {"content": "mcp__server12__tool12"}}]
        anon, _ = anonymize_records(original)
        self.assertTrue(validate.validate([(original, anon)], ALLOW).ok)

    def test_free_text_starting_with_file_scheme_is_not_a_format_violation(self):
        original = [{"type": "user", "message": {"content": "file:///Users/bob/notes.txt is the file"},
                     "customTitle": "file://opaque"}]
        report = self.check(original)
        self.assertTrue(report.ok, report.violations)
        self.assertNotIn("format-changed:file-uri", report.violations)

    def test_file_scheme_is_still_checked_for_path_keys(self):
        original = [{"timestamp": "2026-03-05T12:36:00.000Z", "type": "event_msg", "payload": {
            "type": "item_completed", "item": {"cwd": "file:///Users/bob/work"}}}]
        good = self.check(original)
        self.assertTrue(good.ok, good.violations)
        broken = self.check(original, lambda a: a[0]["payload"]["item"].__setitem__("cwd", "/home/user/dir1"))
        self.assertIn("format-changed:file-uri", broken.violations)

    def test_real_content_is_still_detected_next_to_placeholder_shaped_text(self):
        original = [{"type": "user", "cwd": "/Users/robert/dir1/app", "message": {"content": "dir1 note"}}]
        report = self.check(original, lambda a: a[0].__setitem__("message", {"content": "robert wrote dir1"}))
        self.assertIn("reject-list-residue", report.violations)


class CommandLineToolsTest(unittest.TestCase):
    def test_anonymize_and_validate_scripts_print_counts_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = root / "alice-real-session.jsonl"
            source.write_text("\n".join(json.dumps(r) for r in ORIGINAL) + "\n", encoding="utf-8")
            out_dir = root / "out"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(anonymize.main(["--out-dir", str(out_dir), str(source)]), 0)
            printed = stdout.getvalue()
            for word in SENSITIVE_WORDS:
                self.assertNotIn(word.lower(), printed.lower())
            self.assertEqual([p.name for p in out_dir.iterdir()], ["anon-01.jsonl"])        # 元のファイル名を使わない
            self.assertIn("records=7", printed)

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = validate.main([str(source), str(out_dir / "anon-01.jsonl")])
            self.assertEqual(code, 0)
            self.assertIn("violations: none", stdout.getvalue())

            tampered = root / "tampered.jsonl"
            rows = [json.loads(l) for l in (out_dir / "anon-01.jsonl").read_text().splitlines()]
            rows[0]["customTitle"] = "notes for alice"
            tampered.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = validate.main([str(source), str(tampered)])
            self.assertEqual(code, 1)
            self.assertIn("reject-list-residue", stdout.getvalue())
            self.assertNotIn("alice", stdout.getvalue())                                    # 既定では語を出さない

    def test_single_file_form_and_skipped_lines(self):
        with tempfile.TemporaryDirectory() as d:
            source, target = Path(d) / "in.jsonl", Path(d) / "out.jsonl"
            source.write_text(json.dumps(ORIGINAL[0]) + "\n{broken\n\n" + json.dumps(ORIGINAL[1]) + "\n")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(anonymize.main([str(source), str(target)]), 0)
            self.assertIn("records=2 skipped=1", stdout.getvalue())
            self.assertEqual(len(target.read_text().splitlines()), 2)

    def test_scripts_run_in_isolated_mode(self):
        import subprocess
        import sys
        for script in ("anonymize.py", "validate.py"):
            proc = subprocess.run([sys.executable, "-I", str(helpers.REPO / "tests" / "memory" / "fixture_tools" / script), "--help"],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
