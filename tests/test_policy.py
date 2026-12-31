"""policy.py 的测试：本地允许、受控动作需授权、未知动作拒绝。"""

from __future__ import annotations

import unittest

from mw_test_utils import run_cli, parse_json

from magic_world import policy


class PolicyRuleTests(unittest.TestCase):
    def test_local_actions_are_allowed_without_reference(self) -> None:
        for action in (
            "local-create",
            "local-modify",
            "local-test",
            "network-read",
        ):
            with self.subTest(action=action):
                result = policy.evaluate(action)
                self.assertTrue(result["allowed"])
                self.assertEqual(result["decision"], "allowed")
                self.assertFalse(result["requires_authorization"])
                self.assertIsNone(result["authorization_ref"])
                self.assertTrue(result["rule_only"])

    def test_gated_actions_need_authorization_by_default(self) -> None:
        for action in (
            "real-money",
            "irreversible-delete",
            "secrets-export",
            "permission-expand",
            "external-publish",
            "external-commit",
            "external-account",
        ):
            with self.subTest(action=action):
                result = policy.evaluate(action)
                self.assertFalse(result["allowed"])
                self.assertEqual(result["decision"], "needs_authorization")
                self.assertTrue(result["requires_authorization"])
                self.assertIsNone(result["authorization_ref"])

    def test_non_empty_authorization_ref_allows_gated_actions(self) -> None:
        for action in policy.GATED_ACTIONS:
            with self.subTest(action=action):
                result = policy.evaluate(action, "AUTH-2026-001")
                self.assertTrue(result["allowed"])
                self.assertEqual(result["decision"], "allowed")
                self.assertEqual(result["authorization_ref"], "AUTH-2026-001")

    def test_whitespace_only_ref_is_treated_as_missing(self) -> None:
        result = policy.evaluate("real-money", "   \t ")
        self.assertFalse(result["allowed"])
        self.assertEqual(result["decision"], "needs_authorization")
        self.assertIsNone(result["authorization_ref"])

    def test_unknown_action_is_denied_even_with_reference(self) -> None:
        for action in ("launch-rocket", "", None, "LOCAL-CREATE"):
            with self.subTest(action=action):
                result = policy.evaluate(action, "AUTH-1")  # type: ignore[arg-type]
                self.assertFalse(result["allowed"])
                self.assertEqual(result["decision"], "denied")
                self.assertFalse(result["requires_authorization"])

    def test_event_rule_table_is_complete_and_disjoint(self) -> None:
        self.assertEqual(
            set(policy.LOCAL_ACTIONS) | set(policy.GATED_ACTIONS), set(policy.ACTIONS)
        )
        self.assertFalse(set(policy.LOCAL_ACTIONS) & set(policy.GATED_ACTIONS))
        for action in policy.ACTIONS:
            self.assertIn(action, policy.ACTION_DESCRIPTIONS)
        # 默认判定结果互不相同
        self.assertEqual(policy.evaluate("local-create")["decision"], "allowed")
        self.assertEqual(
            policy.evaluate("external-publish")["decision"], "needs_authorization"
        )
        self.assertEqual(policy.evaluate("bogus")["decision"], "denied")


class PolicyCliTests(unittest.TestCase):
    def test_allowed_action_exits_zero_with_json(self) -> None:
        result = run_cli("policy", "check", "local-create", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = parse_json(result)
        self.assertTrue(data["allowed"])
        self.assertEqual(data["decision"], "allowed")

    def test_gated_action_exits_two_and_ref_allows(self) -> None:
        blocked = run_cli("policy", "check", "real-money", "--json")
        self.assertEqual(blocked.returncode, 2)
        data = parse_json(blocked)
        self.assertFalse(data["allowed"])
        self.assertEqual(data["decision"], "needs_authorization")

        allowed = run_cli(
            "policy", "check", "real-money", "--authorization-ref", "USER-APPROVED-1", "--json"
        )
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        self.assertTrue(parse_json(allowed)["allowed"])
        self.assertEqual(parse_json(allowed)["authorization_ref"], "USER-APPROVED-1")

    def test_unknown_action_exits_two_denied(self) -> None:
        result = run_cli("policy", "check", "explode-world", "--authorization-ref", "X", "--json")
        self.assertEqual(result.returncode, 2)
        data = parse_json(result)
        self.assertEqual(data["decision"], "denied")
        self.assertFalse(data["allowed"])

    def test_human_output_explains_rule_only(self) -> None:
        result = run_cli("policy", "check", "external-publish")
        self.assertEqual(result.returncode, 2)
        self.assertIn("needs_authorization", result.stdout)
        self.assertIn("不执行任何外部动作", result.stdout)


if __name__ == "__main__":
    unittest.main()

