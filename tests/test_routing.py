import unittest

from design.router import Candidate, Request, select


class RoutingPolicyTest(unittest.TestCase):
    def setUp(self):
        self.local = Candidate("pi", frozenset({("local", "qwen")}), frozenset({"tools"}), frozenset({"read"}), True, False)
        self.remote = Candidate("claude", frozenset({("local", "qwen")}), frozenset({"tools", "vision"}), frozenset({"read", "write"}), True, True)

    def test_prefers_only_eligible_local(self):
        request = Request("local", "qwen", frozenset({"tools"}), frozenset({"read"}))
        chosen, rejected = select(request, [self.local, self.remote], ["claude", "pi"])
        self.assertEqual(chosen, "pi")
        self.assertEqual(rejected["claude"], "remote_not_allowed")

    def test_does_not_substitute_model(self):
        request = Request("local", "other", frozenset(), frozenset())
        self.assertIsNone(select(request, [self.local], ["pi"])[0])

    def test_explicit_executor_does_not_fallback(self):
        request = Request("local", "qwen", frozenset({"vision"}), frozenset({"read"}), executor="pi")
        self.assertIsNone(select(request, [self.local, self.remote], ["claude", "pi"])[0])

    def test_actions_must_be_allowed(self):
        request = Request("local", "qwen", frozenset({"tools"}), frozenset({"write"}))
        chosen, rejected = select(request, [self.local], ["pi"])
        self.assertIsNone(chosen)
        self.assertEqual(rejected["pi"], "action_not_permitted")

    def test_remote_requires_explicit_allowance(self):
        request = Request("local", "qwen", frozenset({"vision"}), frozenset({"read"}), allow_remote=True)
        self.assertEqual(select(request, [self.remote, self.local], ["claude", "pi"])[0], "claude")

    def test_effort_is_not_silently_downgraded(self):
        request = Request("local", "qwen", frozenset(), frozenset(), effort="high")
        chosen, rejected = select(request, [self.local], ["pi"])
        self.assertIsNone(chosen)
        self.assertEqual(rejected["pi"], "effort_unverified_or_unsupported")


if __name__ == "__main__":
    unittest.main()
