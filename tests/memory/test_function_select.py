"""AIDD-092：learn / ct_summary の実行役選択（~/.cos 明示 > 旧 [review] > 既定）。実モデルは呼ばない。"""

import unittest

import helpers
from cos_memory.config import ConfigError, load_config
from cos_memory.function_select import select_function


class FunctionSelectTest(helpers.CompanionCase):
    def cfg(self, review: str = ""):
        self.home.mkdir(parents=True, exist_ok=True)
        self.write_config(extra=review)
        return load_config(self.home / "config.toml")

    def cos(self, body: str | None):
        path = self.root / "cos.toml"
        if body is not None:  # cos 設定の読み込みは [default] 表を要しない
            prefix = "" if "[default]" in body else '[default]\nagent = "pi"\n'
            path.write_text(prefix + body, encoding="utf-8")
        return path

    def pick(self, function, cfg, cos_body, **kw):
        return select_function(function, cfg, cos_config_path=self.cos(cos_body), **kw)

    def test_builtin_default_without_cos_config(self):
        sel = self.pick("learn", self.cfg(), None)
        self.assertEqual(sel.provider, "none")  # 旧 [review] 未設定は従来どおり起動しない

    def test_legacy_review_kept_when_cos_silent(self):
        cfg = self.cfg('[review]\nprovider = "claude"\neffort = "high"\n[review.models]\nreview = "m-legacy"\n')
        sel = self.pick("learn", cfg, '[default]\nagent = "pi"\n')
        self.assertEqual((sel.provider, sel.model, sel.effort, sel.source), ("claude", "m-legacy", "high", "review"))

    def test_legacy_pi_default_model(self):
        sel = self.pick("learn", self.cfg('[review]\nprovider = "pi"\n'), None)
        self.assertEqual((sel.provider, sel.model, sel.source), ("pi", "openai/gpt-6-luna", "review"))

    def test_review_model_not_applied_to_other_agent(self):
        cfg = self.cfg('[review]\nprovider = "pi"\n[review.models]\nreview = "m-legacy"\n')
        sel = self.pick("learn", cfg, '[functions.learn]\nagent = "codex"\n')
        self.assertEqual((sel.provider, sel.model), ("codex", None))

    def test_explicit_function_wins_over_review(self):
        sel = self.pick("learn", self.cfg(), '[functions.learn]\nagent = "codex"\neffort = "low"\n')
        self.assertEqual((sel.provider, sel.effort, sel.source), ("codex", "low", "functions"))

    def test_common_agent_wins_over_review_none(self):
        sel = self.pick("learn", self.cfg(), '[functions.default]\nagent = "claude"\n')
        self.assertEqual((sel.provider, sel.source), ("claude", "default"))

    def test_cli_provider_override(self):
        sel = self.pick("learn", self.cfg(), '[functions.learn]\nagent = "codex"\n', provider="claude")
        self.assertEqual((sel.provider, sel.source), ("claude", "override"))

    def test_ct_summary_default_and_explicit(self):
        cfg = self.cfg()
        self.assertEqual(self.pick("ct_summary", cfg, None).provider, "apple-fm")
        self.assertEqual(self.pick("ct_summary", cfg, '[default]\nagent = "pi"\n').provider, "apple-fm")
        sel = self.pick("ct_summary", cfg, '[functions.ct_summary]\nagent = "pi"\nmodel = "openai/x"\n')
        self.assertEqual((sel.provider, sel.model), ("pi", "openai/x"))

    def test_bad_cos_config_is_config_error(self):
        with self.assertRaises(ConfigError):
            self.pick("learn", self.cfg(), '[functions.learn]\nagent = "hermes"\n')

    def test_unknown_common_agent_is_config_error(self):
        with self.assertRaises(ConfigError):
            self.pick("learn", self.cfg(), '[functions.default]\nagent = "unknown-agent"\n')

    def test_known_but_unsupported_common_agent_is_skipped(self):
        cfg = self.cfg('[review]\nprovider = "claude"\n')
        sel = self.pick("learn", cfg, '[functions.default]\nagent = "hermes"\n')
        self.assertEqual((sel.provider, sel.source), ("claude", "review"))

    def test_functions_only_cos_config_without_default_table(self):
        path = self.root / "cos.toml"
        path.write_text('[functions.learn]\nagent = "codex"\n', encoding="utf-8")
        sel = select_function("learn", self.cfg(), cos_config_path=path)
        self.assertEqual((sel.provider, sel.source), ("codex", "functions"))
        self.assertEqual(select_function("ct_summary", self.cfg(), cos_config_path=path).provider, "apple-fm")

    def test_unsupported_function(self):
        with self.assertRaises(ValueError):
            self.pick("delegate", self.cfg(), None)


if __name__ == "__main__":
    unittest.main()
