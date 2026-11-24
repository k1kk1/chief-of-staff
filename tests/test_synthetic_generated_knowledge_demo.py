import unittest
from unittest.mock import patch

from scripts import synthetic_generated_knowledge_demo as demo


class SyntheticGeneratedKnowledgeDemoTests(unittest.TestCase):
    def test_same_digest_is_used_for_model_proposal_provenance_and_reader(self):
        result = demo._run(lambda _digest_id, _digest_json: "架空CLI設定後は再起動の要否を確認する。")
        input_id = next(line.split(" ", 1)[1] for line in result.splitlines() if line.startswith("MODEL_INPUT_DIGEST "))
        saved_id = next(line.split(" ", 1)[1] for line in result.splitlines() if line.startswith("SAVED_PROVENANCE_DIGEST "))
        reader_id = next(line.split(" ", 1)[1] for line in result.splitlines() if line.startswith("PROVENANCE_DIGEST "))
        self.assertEqual(input_id, saved_id)
        self.assertEqual(input_id, reader_id)
        self.assertIn("架空CLI設定後は再起動の要否を確認する。", result)

    def test_invalid_model_candidate_fails_before_proposal_persistence(self):
        with self.assertRaisesRegex(ValueError, "不正"):
            demo._run(lambda _digest_id, _digest_json: '{"scope":"global","candidate":"unsafe"}')

    def test_model_unavailable_is_not_reported_as_generated(self):
        with patch.object(demo.sys, "platform", "linux"):
            with self.assertRaisesRegex(RuntimeError, "非対応"):
                demo._model_generate("digest:synthetic", "{}")


if __name__ == "__main__":
    unittest.main()
