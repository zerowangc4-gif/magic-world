"""诚实账本测试：不变量、占位凭证拒绝、口径分离与 CLI。"""

from __future__ import annotations

import unittest

from mw_test_utils import TempWorldTestCase, parse_json, run_cli

from magic_world import ledger
from magic_world.errors import ValidationError
from magic_world.validate import validate_world


class LedgerRuleTests(TempWorldTestCase):
    def add(self, **overrides):
        values = {"kind": "external-revenue", "amount_minor": 1000, "currency": "CNY"}
        values.update(overrides)
        return ledger.add_ledger_entry(self.state, **values)

    def test_unverified_revenue_is_not_counted_as_verified(self) -> None:
        entry = self.add()
        self.assertFalse(entry["verified"])
        self.assertEqual(entry["id"], "ledger-0001")
        self.assertEqual(entry["evidence"], "")
        summary = ledger.ledger_summary(self.state["ledger"])
        self.assertEqual(summary["verified_external_revenue"], [])
        self.assertFalse(summary["has_verified_external_revenue"])
        self.assertEqual(
            summary["unverified_external_revenue"],
            [{"currency": "CNY", "amount_minor": 1000, "entry_count": 1}],
        )
        self.assertFalse(ledger.has_verified_external_revenue(self.state["ledger"]))

    def test_verified_revenue_requires_non_placeholder_evidence(self) -> None:
        placeholders = [
            "",
            "   ",
            "TODO",
            "todo: add later",
            "none",
            "N/A",
            "null",
            "pending",
            "placeholder",
            "待补充",
            "暂无凭证",
            "???",
            "xxx",
            "<placeholder>",
            "tbd",
        ]
        for evidence in placeholders:
            with self.subTest(evidence=evidence):
                with self.assertRaises(ValidationError) as ctx:
                    self.add(verified=True, evidence=evidence)
                self.assertIn("evidence", str(ctx.exception))
        self.assertEqual(self.state["ledger"], [])
        # 即使未验证，占位凭证也被拒绝
        with self.assertRaises(ValidationError):
            self.add(verified=False, evidence="TODO")
        self.assertEqual(self.state["ledger"], [])

    def test_real_evidence_verifies_revenue(self) -> None:
        entry = self.add(
            verified=True,
            evidence="bank transfer receipt #2026-001 archived at docs/receipts/2026-001.pdf",
            description="first paid support contract",
        )
        self.assertTrue(entry["verified"])
        self.assertEqual(entry["description"], "first paid support contract")
        summary = ledger.ledger_summary(self.state["ledger"])
        self.assertTrue(summary["has_verified_external_revenue"])
        self.assertEqual(
            summary["verified_external_revenue"],
            [{"currency": "CNY", "amount_minor": 1000, "entry_count": 1}],
        )
        self.assertEqual(summary["unverified_external_revenue"], [])
        self.assertEqual(summary["verified_external_cost"], [])
        self.assertTrue(ledger.has_verified_external_revenue(self.state["ledger"]))
        self.commit()
        self.assertTrue(validate_world(self.world)["valid"])

    def test_cost_must_be_negative_and_verified_cost_needs_evidence(self) -> None:
        for bad_amount in (100, 0):
            with self.subTest(amount=bad_amount):
                with self.assertRaises(ValidationError):
                    self.add(kind="external-cost", amount_minor=bad_amount)
        with self.assertRaises(ValidationError):
            self.add(kind="external-cost", amount_minor=-500, verified=True, evidence="")
        cost = self.add(kind="external-cost", amount_minor=-2500, description="cloud")
        self.assertEqual(cost["amount_minor"], -2500)
        verified_cost = self.add(
            kind="external-cost",
            amount_minor=-500,
            verified=True,
            evidence="cloud invoice 2026-01 paid, PDF #INV-202601",
        )
        self.assertTrue(verified_cost["verified"])
        summary = ledger.ledger_summary(self.state["ledger"])
        self.assertEqual(
            summary["unverified_external_cost"],
            [{"currency": "CNY", "amount_minor": -2500, "entry_count": 1}],
        )
        self.assertEqual(
            summary["verified_external_cost"],
            [{"currency": "CNY", "amount_minor": -500, "entry_count": 1}],
        )
        self.assertEqual(summary["verified_external_revenue"], [])
        self.assertFalse(summary["has_verified_external_revenue"])

    def test_internal_credit_requires_credit_currency(self) -> None:
        for kwargs in (
            {"kind": "internal-credit", "amount_minor": 100, "currency": "USD"},
            {"kind": "internal-credit", "amount_minor": 100, "currency": "CNY"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValidationError):
                    self.add(**kwargs)
        positive = self.add(kind="internal-credit", amount_minor=700, currency="CREDIT")
        negative = self.add(kind="internal-credit", amount_minor=-200, currency="CREDIT")
        zero = self.add(kind="internal-credit", amount_minor=0, currency="CREDIT")
        self.assertEqual(positive["currency"], "CREDIT")
        self.assertEqual(negative["amount_minor"], -200)
        self.assertEqual(zero["amount_minor"], 0)
        summary = ledger.ledger_summary(self.state["ledger"])
        self.assertEqual(
            summary["internal_credits"],
            [{"currency": "CREDIT", "amount_minor": 500, "entry_count": 3}],
        )
        self.assertEqual(summary["verified_external_revenue"], [])
        self.assertEqual(summary["unverified_external_revenue"], [])
        self.assertFalse(summary["has_verified_external_revenue"])
        self.assertFalse(ledger.has_verified_external_revenue(self.state["ledger"]))

    def test_verified_internal_credit_never_becomes_external_revenue(self) -> None:
        entry = self.add(
            kind="internal-credit",
            amount_minor=500,
            currency="CREDIT",
            verified=True,
            evidence="internal credit grant log #7",
        )
        self.assertTrue(entry["verified"])
        summary = ledger.ledger_summary(self.state["ledger"])
        self.assertEqual(summary["verified_external_revenue"], [])
        self.assertEqual(summary["unverified_external_revenue"], [])
        self.assertFalse(summary["has_verified_external_revenue"])
        self.assertEqual(
            summary["internal_credits"],
            [{"currency": "CREDIT", "amount_minor": 500, "entry_count": 1}],
        )

    def test_revenue_sign_and_currency_rules(self) -> None:
        for bad_amount in (0, -100):
            with self.subTest(amount=bad_amount):
                with self.assertRaises(ValidationError):
                    self.add(amount_minor=bad_amount)
        with self.assertRaises(ValidationError):
            self.add(currency="CREDIT")
        with self.assertRaises(ValidationError):
            self.add(kind="external-cost", amount_minor=-100, currency="CREDIT")
        for bad_amount in ("1000", 10.5, True, None):
            with self.subTest(amount=bad_amount):
                with self.assertRaises(ValidationError):
                    self.add(amount_minor=bad_amount)
        self.assertEqual(self.state["ledger"], [])

    def test_currency_is_normalized_and_invalid_values_rejected(self) -> None:
        entry = self.add(currency=" usd ")
        self.assertEqual(entry["currency"], "USD")
        for bad_currency in ("人民币", "X", "", "US$", None):
            with self.subTest(currency=bad_currency):
                with self.assertRaises(ValidationError):
                    self.add(currency=bad_currency)

    def test_summary_separates_all_buckets_multi_currency(self) -> None:
        self.add(amount_minor=1000, verified=True, evidence="invoice 2026-001 PDF")
        self.add(amount_minor=500, verified=True, evidence="invoice 2026-002 PDF")
        self.add(amount_minor=300, currency="USD")
        self.add(
            kind="external-cost",
            amount_minor=-200,
            verified=True,
            evidence="cloud invoice 2026-01 PDF",
        )
        self.add(kind="external-cost", amount_minor=-100, currency="USD")
        self.add(kind="internal-credit", amount_minor=700, currency="CREDIT")
        self.add(
            kind="internal-credit",
            amount_minor=100,
            currency="CREDIT",
            verified=True,
            evidence="internal grant log #8",
        )
        summary = ledger.ledger_summary(self.state["ledger"])
        self.assertEqual(
            summary["verified_external_revenue"],
            [{"currency": "CNY", "amount_minor": 1500, "entry_count": 2}],
        )
        self.assertEqual(
            summary["unverified_external_revenue"],
            [{"currency": "USD", "amount_minor": 300, "entry_count": 1}],
        )
        self.assertEqual(
            summary["verified_external_cost"],
            [{"currency": "CNY", "amount_minor": -200, "entry_count": 1}],
        )
        self.assertEqual(
            summary["unverified_external_cost"],
            [{"currency": "USD", "amount_minor": -100, "entry_count": 1}],
        )
        self.assertEqual(
            summary["internal_credits"],
            [{"currency": "CREDIT", "amount_minor": 800, "entry_count": 2}],
        )
        self.assertTrue(summary["has_verified_external_revenue"])
        self.assertEqual(summary["entry_count"], 7)
        for key in (
            "verified_external_revenue",
            "unverified_external_revenue",
            "verified_external_cost",
            "unverified_external_cost",
        ):
            for bucket in summary[key]:
                self.assertNotEqual(bucket["currency"], "CREDIT")
        self.assertIn("绝不计入外部收入", summary["note"])

    def test_list_ledger_filter(self) -> None:
        revenue = self.add()
        credit = self.add(kind="internal-credit", amount_minor=10, currency="CREDIT")
        self.assertEqual(ledger.list_ledger(self.state["ledger"]), [revenue, credit])
        self.assertEqual(
            [entry["id"] for entry in ledger.list_ledger(self.state["ledger"], kind="internal-credit")],
            [credit["id"]],
        )
        with self.assertRaises(ValidationError):
            ledger.list_ledger(self.state["ledger"], kind="bogus")


class LedgerCliTests(TempWorldTestCase):
    def test_cli_ledger_honest_summary_flow(self) -> None:
        empty = run_cli("ledger", "summary", "--json", home=self.home)
        self.assertEqual(empty.returncode, 0, empty.stderr)
        data = parse_json(empty)
        self.assertEqual(data["verified_external_revenue"], [])
        self.assertFalse(data["has_verified_external_revenue"])
        self.assertEqual(data["entry_count"], 0)
        human_empty = run_cli("ledger", "summary", home=self.home)
        self.assertIn("尚未验证任何外部收入", human_empty.stdout)

        unverified = run_cli(
            "ledger", "add", "--kind", "external-revenue", "--amount-minor", "2500",
            "--currency", "CNY", "--json", home=self.home,
        )
        self.assertEqual(unverified.returncode, 0, unverified.stderr)
        self.assertFalse(parse_json(unverified)["verified"])

        rejected = run_cli(
            "ledger", "add", "--kind", "external-revenue", "--amount-minor", "500",
            "--currency", "CNY", "--verified", home=self.home,
        )
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("evidence", rejected.stderr)

        placeholder = run_cli(
            "ledger", "add", "--kind", "external-revenue", "--amount-minor", "500",
            "--currency", "CNY", "--verified", "--evidence", "TODO", home=self.home,
        )
        self.assertEqual(placeholder.returncode, 1)
        self.assertIn("占位", placeholder.stderr)

        verified = run_cli(
            "ledger", "add", "--kind", "external-revenue", "--amount-minor", "500",
            "--currency", "CNY", "--verified",
            "--evidence", "bank statement 2026-12-30 line 4 (PDF archived locally)",
            "--json", home=self.home,
        )
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertTrue(parse_json(verified)["verified"])

        summary = parse_json(run_cli("ledger", "summary", "--json", home=self.home))
        self.assertEqual(
            summary["verified_external_revenue"],
            [{"currency": "CNY", "amount_minor": 500, "entry_count": 1}],
        )
        self.assertEqual(
            summary["unverified_external_revenue"],
            [{"currency": "CNY", "amount_minor": 2500, "entry_count": 1}],
        )
        self.assertTrue(summary["has_verified_external_revenue"])

        credit = run_cli(
            "ledger", "add", "--kind", "internal-credit", "--amount-minor", "100",
            "--currency", "CREDIT", "--json", home=self.home,
        )
        self.assertEqual(credit.returncode, 0, credit.stderr)
        summary = parse_json(run_cli("ledger", "summary", "--json", home=self.home))
        self.assertEqual(
            summary["internal_credits"],
            [{"currency": "CREDIT", "amount_minor": 100, "entry_count": 1}],
        )
        self.assertEqual(
            summary["verified_external_revenue"],
            [{"currency": "CNY", "amount_minor": 500, "entry_count": 1}],
        )

        human = run_cli("ledger", "summary", home=self.home)
        self.assertEqual(human.returncode, 0)
        self.assertIn("已验证外部收入：CNY 5.00（1 笔）", human.stdout)
        self.assertIn("未验证/预测外部收入：CNY 25.00（1 笔）", human.stdout)
        self.assertIn("内部积分（CREDIT，不计入外部收入）：100 CREDIT（1 笔）", human.stdout)
        self.assertNotIn("尚未验证任何外部收入", human.stdout)

        listed = run_cli("ledger", "list", "--kind", "external-revenue", "--json", home=self.home)
        entries = parse_json(listed)
        self.assertEqual(len(entries), 2)
        human_list = run_cli("ledger", "list", home=self.home)
        self.assertIn("已验证", human_list.stdout)
        self.assertIn("未验证", human_list.stdout)
        self.assertIn("bank statement", human_list.stdout)

        self.assertTrue(validate_world(self.world)["valid"])

    def test_cli_cost_and_credit_rules(self) -> None:
        positive_cost = run_cli(
            "ledger", "add", "--kind", "external-cost", "--amount-minor", "100",
            "--currency", "CNY", home=self.home,
        )
        self.assertEqual(positive_cost.returncode, 1)
        self.assertIn("负整数", positive_cost.stderr)
        usd_credit = run_cli(
            "ledger", "add", "--kind", "internal-credit", "--amount-minor", "100",
            "--currency", "USD", home=self.home,
        )
        self.assertEqual(usd_credit.returncode, 1)
        self.assertIn("CREDIT", usd_credit.stderr)
        credit = run_cli(
            "ledger", "add", "--kind", "internal-credit", "--amount-minor", "-50",
            "--currency", "CREDIT", "--json", home=self.home,
        )
        self.assertEqual(credit.returncode, 0, credit.stderr)
        summary = parse_json(run_cli("ledger", "summary", "--json", home=self.home))
        self.assertEqual(summary["verified_external_revenue"], [])
        self.assertEqual(
            summary["internal_credits"],
            [{"currency": "CREDIT", "amount_minor": -50, "entry_count": 1}],
        )

    def test_tick_does_not_create_any_ledger_entry(self) -> None:
        tick_result = run_cli("tick", home=self.home)
        self.assertEqual(tick_result.returncode, 0, tick_result.stderr)
        summary = parse_json(run_cli("ledger", "summary", "--json", home=self.home))
        self.assertEqual(summary["entry_count"], 0)
        self.assertEqual(summary["verified_external_revenue"], [])
        listed = parse_json(run_cli("ledger", "list", "--json", home=self.home))
        self.assertEqual(listed, [])


if __name__ == "__main__":
    unittest.main()
