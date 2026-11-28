import unittest

from cos_command import functions as fn


class FunctionDefaultsTests(unittest.TestCase):
    def test_builtin_defaults(self):
        got = fn.resolve_all()
        self.assertEqual((got["learn"].agent, got["learn"].model), ("pi", "openai/gpt-6-luna"))
        self.assertEqual(got["ct_summary"].agent, "apple-fm")
        self.assertEqual(got["orchestrator"].agent, "pi")
        self.assertEqual(got["delegate"].agent, "pi")
        self.assertTrue(all(c.source == "builtin" for c in got.values()))

    def test_function_beats_common_default(self):
        functions = {"learn": {"agent": "codex", "model": "m", "effort": "low"}}
        c = fn.resolve("learn", functions=functions, common_agent="claude")
        self.assertEqual((c.agent, c.model, c.effort, c.source), ("codex", "m", "low", "functions"))
        self.assertEqual(fn.resolve("delegate", functions=functions, common_agent="claude").agent, "claude")

    def test_common_default_and_inapplicable_skip(self):
        self.assertEqual(fn.resolve("orchestrator", common_agent="codex").agent, "codex")
        # hermes cannot run learn/ct_summary: skipped, built-in kept
        self.assertEqual(fn.resolve("learn", common_agent="hermes").agent, "pi")
        self.assertEqual(fn.resolve("ct_summary", common_agent="hermes").agent, "apple-fm")

    def test_legacy_review_kept_but_cos_wins(self):
        review = {"provider": "codex", "model": "gpt-x", "effort": "low"}
        c = fn.resolve("learn", review=review)
        self.assertEqual((c.agent, c.model, c.effort, c.source), ("codex", "gpt-x", "low", "review"))
        c = fn.resolve("learn", review=review, common_agent="claude")
        self.assertEqual((c.agent, c.source), ("claude", "default"))
        self.assertIsNone(c.model)
        c = fn.resolve("learn", review=review, functions={"learn": {"agent": "pi"}})
        self.assertEqual((c.agent, c.model, c.source), ("pi", "openai/gpt-6-luna", "functions"))
        self.assertEqual(fn.resolve("delegate", review=review).agent, "pi")  # review is learn-only

    def test_effort_only_entry_keeps_lower_agent(self):
        c = fn.resolve("learn", functions={"learn": {"effort": "high"}}, review={"provider": "codex"})
        self.assertEqual((c.agent, c.effort), ("codex", "high"))

    def test_legacy_agents_table_for_orchestrator_and_delegate_only(self):
        agents = {"pi": {"model": "openai/gpt-6.1-terra", "effort": "medium"}}
        c = fn.resolve("delegate", agents=agents)
        self.assertEqual((c.model, c.effort), ("openai/gpt-6.1-terra", "medium"))
        c = fn.resolve("delegate", agents=agents, functions={"delegate": {"model": "x"}})
        self.assertEqual((c.model, c.effort), ("x", "medium"))
        self.assertEqual(fn.resolve("learn", agents=agents).model, "openai/gpt-6-luna")

    def test_override_wins_and_is_checked(self):
        c = fn.resolve("learn", override={"agent": "claude", "model": "m"},
                       functions={"learn": {"agent": "codex"}})
        self.assertEqual((c.agent, c.model, c.source), ("claude", "m", "override"))
        with self.assertRaises(ValueError):
            fn.resolve("learn", override={"agent": "hermes"})

    def test_invalid_input_rejected(self):
        for bad in ({"nope": {}}, {"learn": {"host": "x"}}, {"learn": {"agent": "hermes"}},
                    {"delegate": {"agent": "apple-fm"}}, {"learn": {"model": ""}}, {"learn": "pi"}, []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fn.validate(bad)
        with self.assertRaises(ValueError):
            fn.resolve("start")

    def test_inputs_not_mutated(self):
        functions = {"learn": {"agent": "pi"}}
        override = {"model": "m"}
        fn.resolve("learn", functions=functions, override=override)
        self.assertEqual(functions, {"learn": {"agent": "pi"}})
        self.assertEqual(override, {"model": "m"})


class CommonFunctionsDefaultTests(unittest.TestCase):
    def test_explicit_common_applies_to_all_functions_it_can_run(self):
        f = {"default": {"agent": "claude"}}
        self.assertEqual({n: fn.resolve(n, functions=f).agent for n in fn.FUNCTIONS},
                         {n: "claude" for n in fn.FUNCTIONS})
        self.assertEqual(fn.resolve("learn", functions=f).source, "default")
        self.assertIsNone(fn.resolve("learn", functions=f).model)

    def test_order_function_then_common_then_legacy_then_review_then_builtin(self):
        f = {"default": {"agent": "codex"}, "delegate": {"agent": "claude"}}
        self.assertEqual(fn.resolve("delegate", functions=f, common_agent="pi").agent, "claude")
        self.assertEqual(fn.resolve("orchestrator", functions=f, common_agent="pi").agent, "codex")
        self.assertEqual(fn.resolve("orchestrator", common_agent="pi", agents={}).agent, "pi")
        self.assertEqual(fn.resolve("learn", functions=f, review={"provider": "pi"}).agent, "codex")
        self.assertEqual(fn.resolve("learn", review={"provider": "claude"}).agent, "claude")

    def test_common_agent_unsupported_by_function_falls_through(self):
        f = {"default": {"agent": "hermes"}}
        self.assertEqual(fn.resolve("learn", functions=f).agent, "pi")
        self.assertEqual(fn.resolve("ct_summary", functions=f).agent, "apple-fm")
        self.assertEqual(fn.resolve("delegate", functions=f).agent, "hermes")
        f = {"default": {"agent": "apple-fm"}}
        self.assertEqual(fn.resolve("delegate", functions=f, common_agent="codex").agent, "codex")

    def test_common_default_validation(self):
        for bad in ({"default": {"agent": "x"}}, {"default": {"model": "m"}},
                    {"default": {"agent": "pi", "model": "m"}}, {"default": "pi"}):
            with self.assertRaises(ValueError):
                fn.validate(bad)


if __name__ == "__main__":
    unittest.main()


class LegacyOpenAgentIdTests(unittest.TestCase):
    """Orchestrator/delegate keep accepting any valid Orca agent ID from CLI, project and [default]."""

    def test_override_default_accept_any_id_for_orchestration(self):
        for function in ("orchestrator", "delegate"):
            c = fn.resolve(function, override={"agent": "gemini"})
            self.assertEqual((c.agent, c.source), ("gemini", "override"))
            c = fn.resolve(function, common_agent="gemini")
            self.assertEqual((c.agent, c.source), ("gemini", "default"))

    def test_functions_table_still_validated(self):
        with self.assertRaises(ValueError):
            fn.resolve("orchestrator", functions={"orchestrator": {"agent": "gemini"}})
        with self.assertRaises(ValueError):
            fn.validate({"default": {"agent": "gemini"}})

    def test_learn_and_summary_do_not_accept_arbitrary_ids(self):
        with self.assertRaises(ValueError):
            fn.resolve("learn", override={"agent": "gemini"})
        self.assertEqual(fn.resolve("learn", common_agent="gemini").agent, "pi")
