"""安全境界と状態分類の合成テスト。Foundation Models の実推論は行わない。"""
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "scripts" / "apple_local_model_probe.swift"


class AppleLocalModelProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_text()

    def test_public_sdk_and_availability_gate(self):
        self.assertIn("import FoundationModels", self.source)
        self.assertIn("SystemLanguageModel.default.availability", self.source)
        self.assertIn("guard case .available", self.source)
        self.assertIn("LanguageModelSession()", self.source)
        self.assertIn("respond(to: prompt)", self.source)

    def test_fail_closed_on_sdk_absence_and_errors(self):
        self.assertIn("#if canImport(FoundationModels)", self.source)
        self.assertIn("catch {", self.source)
        self.assertIn(".unavailable(unavailableMessage)", self.source)
        self.assertIn("ローカルモデルを利用できません。", self.source)

    def test_free_text_api_but_synthetic_only_driver(self):
        self.assertIn("func generate(_ prompt: String)", self.source)
        self.assertIn("let syntheticPrompt =", self.source)
        self.assertIn("no arguments, stdin, filesystem, or database access", self.source)
        self.assertNotIn("CommandLine.arguments", self.source)
        self.assertNotIn("readLine(", self.source)
        self.assertNotIn("SQLite", self.source)

    def test_network_sandbox_limit_is_documented(self):
        self.assertIn("not a production provider", self.source)
        # The source makes no claim that client sandboxing proves OS-service network isolation.
        self.assertNotIn("network access is blocked", self.source.lower())


if __name__ == "__main__":
    unittest.main()
