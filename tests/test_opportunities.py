"""机会模型测试：校验流程、透明评分、更新与 CLI。"""

from __future__ import annotations

import unittest

from mw_test_utils import TempWorldTestCase, parse_json, run_cli

from magic_world import opportunities
from magic_world.errors import NotFoundError, ValidationError
from magic_world.storage import is_iso_utc
from magic_world.validate import validate_world


def complete_fields(**overrides: str) -> dict[str, str]:
    fields = {
        "target_user": "独立开发者与小型 Agent 团队",
        "value_prop": "用可审计的本地运行时减少重复运维工作",
        "distribution": "GitHub 仓库与公开文档",
        "revenue_model": "开源核心 + 付费托管/支持",
    }
    fields.update(overrides)
    return fields


class OpportunityModelTests(TempWorldTestCase):
    def test_add_defaults_fields_and_id(self) -> None:
        opportunity = opportunities.add_opportunity(self.state, title="  First idea  ")
        self.assertEqual(opportunity["id"], "opp-0001")
        self.assertEqual(opportunity["title"], "First idea")
        self.assertEqual(opportunity["thesis"], "")
        self.assertEqual(opportunity["target_user"], "")
        self.assertEqual(opportunity["value_prop"], "")
        self.assertEqual(opportunity["distribution"], "")
        self.assertEqual(opportunity["revenue_model"], "")
        self.assertEqual(opportunity["evidence"], [])
        self.assertEqual(
            [opportunity[name] for name in opportunities.SCORE_FIELDS], [5, 5, 5, 5, 5]
        )
        self.assertEqual(opportunity["stage"], "inbox")
        self.assertEqual(opportunity["required_authorizations"], [])
        self.assertEqual(opportunity["validation_errors"], [])
        self.assertTrue(is_iso_utc(opportunity["created_at"]))
        self.assertTrue(is_iso_utc(opportunity["updated_at"]))
        view = opportunities.opportunity_view(opportunity)
        self.assertEqual(view["value"], 5.0)
        self.assertEqual(view["priority"], 3.0)
        self.assertNotIn("value", opportunity)  # 计算值不写回存储对象
        self.assertNotIn("priority", opportunity)

    def test_score_formula_is_transparent(self) -> None:
        cases = [
            (8, 7, 6, 5, 9),
            (1, 1, 1, 10, 1),
            (10, 10, 10, 1, 10),
            (3, 8, 5, 7, 2),
            (5, 5, 5, 5, 5),
        ]
        for impact, reach, confidence, effort, fit in cases:
            with self.subTest(case=(impact, reach, confidence, effort, fit)):
                value = 0.4 * impact + 0.25 * reach + 0.2 * confidence + 0.15 * fit
                priority = round(value * (11 - effort) / 10, 2)
                score = opportunities.score_opportunity(
                    {
                        "impact": impact,
                        "reach": reach,
                        "confidence": confidence,
                        "effort": effort,
                        "fit": fit,
                    }
                )
                self.assertEqual(score["value"], value)
                self.assertEqual(score["priority"], priority)
                self.assertIn("0.4*impact", score["formulas"]["value"])
                self.assertIn("round", score["formulas"]["priority"])
        example = opportunities.score_opportunity(
            {"impact": 8, "reach": 7, "confidence": 6, "effort": 5, "fit": 9}
        )
        self.assertEqual(example["value"], 7.5)
        self.assertEqual(example["priority"], 4.5)

    def test_add_rejects_invalid_scores_without_changing_state(self) -> None:
        for field, bad in (
            ("impact", 0),
            ("impact", 11),
            ("reach", -1),
            ("confidence", 1.5),
            ("effort", True),
            ("fit", "5"),
        ):
            with self.subTest(field=field, bad=bad):
                with self.assertRaises(ValidationError):
                    opportunities.add_opportunity(
                        self.state, title="Bad score", **{field: bad}
                    )
        self.assertEqual(self.state["opportunities"], [])
        with self.assertRaises(ValidationError):
            opportunities.add_opportunity(self.state, title="   ")

    def test_validate_incomplete_opportunity_keeps_inbox(self) -> None:
        opportunity = opportunities.add_opportunity(self.state, title="Incomplete")
        result = opportunities.validate_opportunity(self.state, opportunity["id"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "inbox")
        self.assertEqual(opportunity["stage"], "inbox")
        self.assertEqual(len(result["errors"]), 5)
        self.assertEqual(opportunity["validation_errors"], result["errors"])
        text = "；".join(result["errors"])
        for keyword in ("目标用户", "价值主张", "分发方式", "收入模式", "证据"):
            self.assertIn(keyword, text)
        # 再次校验仍失败且保持 inbox
        again = opportunities.validate_opportunity(self.state, opportunity["id"])
        self.assertFalse(again["ok"])
        self.assertEqual(opportunity["stage"], "inbox")

    def test_validate_failure_demotes_non_inbox_back_to_inbox(self) -> None:
        opportunity = opportunities.add_opportunity(
            self.state, title="Manual edit", **complete_fields(), evidence=["doc"]
        )
        opportunities.validate_opportunity(self.state, opportunity["id"])
        self.assertEqual(opportunity["stage"], "validated")
        # 模拟外部手工编辑破坏了已验证内容
        opportunity["target_user"] = ""
        result = opportunities.validate_opportunity(self.state, opportunity["id"])
        self.assertFalse(result["ok"])
        self.assertEqual(opportunity["stage"], "inbox")
        self.assertTrue(any("目标用户" in item for item in result["errors"]))

    def test_validate_success_after_update(self) -> None:
        opportunity = opportunities.add_opportunity(
            self.state, title="Good idea", evidence=["https://example.org/evidence"]
        )
        first = opportunities.validate_opportunity(self.state, opportunity["id"])
        self.assertFalse(first["ok"])
        self.assertEqual(len(first["errors"]), 4)  # 已有证据，仅缺四项内容
        updated = opportunities.update_opportunity(
            self.state,
            opportunity["id"],
            {
                **complete_fields(),
                "evidence": [
                    "https://example.org/evidence",
                    "2026-12-30 用户访谈记录（本地文件 notes/interview-01.md）",
                ],
            },
        )
        self.assertEqual(updated["target_user"], complete_fields()["target_user"])
        self.assertEqual(updated["stage"], "inbox")
        result = opportunities.validate_opportunity(self.state, opportunity["id"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["stage"], "validated")
        self.assertEqual(opportunity["stage"], "validated")
        self.assertEqual(opportunity["validation_errors"], [])
        self.assertEqual(len(opportunity["evidence"]), 2)
        self.commit()
        self.assertTrue(validate_world(self.world)["valid"])

    def test_add_or_update_to_validated_stage_requires_complete_content(self) -> None:
        with self.assertRaises(ValidationError):
            opportunities.add_opportunity(self.state, title="Skip", stage="validated")
        self.assertEqual(self.state["opportunities"], [])
        complete = opportunities.add_opportunity(
            self.state, title="Complete", stage="validated", **complete_fields(), evidence=["e"]
        )
        self.assertEqual(complete["stage"], "validated")
        opportunity = opportunities.add_opportunity(self.state, title="Inbox only")
        with self.assertRaises(ValidationError):
            opportunities.update_opportunity(
                self.state, opportunity["id"], {"stage": "validated"}
            )
        self.assertEqual(opportunity["stage"], "inbox")

    def test_validated_opportunity_cannot_be_updated_to_incomplete(self) -> None:
        opportunity = opportunities.add_opportunity(
            self.state, title="Locked", **complete_fields(), evidence=["e"]
        )
        self.assertTrue(
            opportunities.validate_opportunity(self.state, opportunity["id"])["ok"]
        )
        before = dict(opportunity)
        with self.assertRaises(ValidationError):
            opportunities.update_opportunity(
                self.state, opportunity["id"], {"value_prop": "   "}
            )
        self.assertEqual(opportunity["value_prop"], before["value_prop"])
        self.assertEqual(opportunity["stage"], "validated")
        # 同时改回 inbox 与清空内容则允许
        updated = opportunities.update_opportunity(
            self.state, opportunity["id"], {"stage": "inbox", "value_prop": ""}
        )
        self.assertEqual(updated["stage"], "inbox")
        self.assertEqual(updated["value_prop"], "")

    def test_authorization_actions_validated(self) -> None:
        opportunity = opportunities.add_opportunity(
            self.state,
            title="Gated",
            required_authorizations=["real-money", "external-publish", "real-money"],
        )
        self.assertEqual(
            opportunity["required_authorizations"], ["real-money", "external-publish"]
        )
        with self.assertRaises(ValidationError):
            opportunities.add_opportunity(
                self.state, title="Unknown auth", required_authorizations=["teleport"]
            )
        with self.assertRaises(ValidationError):
            opportunities.update_opportunity(
                self.state, opportunity["id"], {"required_authorizations": "real-money"}
            )
        self.assertEqual(
            opportunity["required_authorizations"], ["real-money", "external-publish"]
        )

    def test_update_validation_and_not_found(self) -> None:
        opportunity = opportunities.add_opportunity(self.state, title="Updatable")
        with self.assertRaises(ValidationError):
            opportunities.update_opportunity(self.state, opportunity["id"], {})
        with self.assertRaises(ValidationError):
            opportunities.update_opportunity(
                self.state, opportunity["id"], {"bogus": "x"}
            )
        with self.assertRaises(ValidationError):
            opportunities.update_opportunity(
                self.state, opportunity["id"], {"title": " "}
            )
        with self.assertRaises(ValidationError):
            opportunities.update_opportunity(
                self.state, opportunity["id"], {"stage": "nowhere"}
            )
        with self.assertRaises(NotFoundError):
            opportunities.get_opportunity(self.state, "opp-9999")
        with self.assertRaises(NotFoundError):
            opportunities.validate_opportunity(self.state, "opp-9999")
        self.assertEqual(opportunity["title"], "Updatable")

    def test_list_sorting_and_stage_filter(self) -> None:
        low = opportunities.add_opportunity(self.state, title="Low")
        mid = opportunities.add_opportunity(
            self.state, title="Mid", impact=8, reach=8, confidence=8, effort=4, fit=8
        )
        high = opportunities.add_opportunity(
            self.state, title="High", impact=9, reach=9, confidence=9, effort=2, fit=9
        )
        validated = opportunities.add_opportunity(
            self.state,
            title="Validated",
            stage="validated",
            **complete_fields(),
            evidence=["doc"],
        )
        ordered = opportunities.list_opportunities(self.state)
        # 默认评分的 validated 与 low 优先级同为 3.0，按 created_at、id 升序决胜
        self.assertEqual(
            [item["id"] for item in ordered],
            [high["id"], mid["id"], low["id"], validated["id"]],
        )
        inbox = opportunities.list_opportunities(self.state, stage="inbox")
        self.assertEqual([item["id"] for item in inbox], [high["id"], mid["id"], low["id"]])
        only_validated = opportunities.list_opportunities(self.state, stage="validated")
        self.assertEqual([item["id"] for item in only_validated], [validated["id"]])
        with self.assertRaises(ValidationError):
            opportunities.list_opportunities(self.state, stage="weird")


class OpportunityCliTests(TempWorldTestCase):
    def test_cli_opportunity_full_flow(self) -> None:
        added = run_cli(
            "opportunity", "add",
            "--title", "CLI opportunity",
            "--thesis", "CLI thesis",
            "--evidence", "doc one", "--evidence", "doc two",
            "--impact", "8", "--reach", "7", "--confidence", "6", "--effort", "5", "--fit", "9",
            "--required-authorizations", "real-money,external-publish",
            "--json",
            home=self.home,
        )
        self.assertEqual(added.returncode, 0, added.stderr)
        data = parse_json(added)
        self.assertEqual(data["id"], "opp-0001")
        self.assertEqual(data["stage"], "inbox")
        self.assertEqual(data["evidence"], ["doc one", "doc two"])
        self.assertEqual(data["required_authorizations"], ["real-money", "external-publish"])
        self.assertEqual(data["value"], 7.5)
        self.assertEqual(data["priority"], 4.5)

        listed = run_cli("opportunity", "list", "--json", home=self.home)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        items = parse_json(listed)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["priority"], 4.5)

        scored = run_cli("opportunity", "score", "opp-0001", "--json", home=self.home)
        self.assertEqual(scored.returncode, 0, scored.stderr)
        score = parse_json(scored)
        self.assertEqual(score["value"], 7.5)
        self.assertEqual(score["priority"], 4.5)
        self.assertEqual(score["impact"], 8)
        self.assertIn("formulas", score)

        failed = run_cli("opportunity", "validate", "opp-0001", "--json", home=self.home)
        self.assertEqual(failed.returncode, 1)
        failure = parse_json(failed)
        self.assertFalse(failure["ok"])
        self.assertEqual(failure["stage"], "inbox")
        self.assertEqual(len(failure["errors"]), 4)

        updated = run_cli(
            "opportunity", "update", "opp-0001",
            "--target-user", "indie agents",
            "--value-prop", "save time",
            "--distribution", "GitHub",
            "--revenue-model", "subscription",
            "--json",
            home=self.home,
        )
        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertEqual(parse_json(updated)["target_user"], "indie agents")

        passed = run_cli("opportunity", "validate", "opp-0001", "--json", home=self.home)
        self.assertEqual(passed.returncode, 0, passed.stderr)
        success = parse_json(passed)
        self.assertTrue(success["ok"])
        self.assertEqual(success["stage"], "validated")
        self.assertEqual(success["errors"], [])

        filtered = run_cli(
            "opportunity", "list", "--stage", "validated", "--json", home=self.home
        )
        self.assertEqual(filtered.returncode, 0, filtered.stderr)
        self.assertEqual([item["id"] for item in parse_json(filtered)], ["opp-0001"])

        human = run_cli("opportunity", "list", home=self.home)
        self.assertIn("opp-0001", human.stdout)
        self.assertIn("validated", human.stdout)
        self.assertIn("CLI opportunity", human.stdout)

        human_score = run_cli("opportunity", "score", "opp-0001", home=self.home)
        self.assertIn("priority", human_score.stdout)
        self.assertIn("0.4*8", human_score.stdout)

    def test_cli_validate_failure_human_mentions_missing_fields(self) -> None:
        run_cli("opportunity", "add", "--title", "Needs work", home=self.home)
        result = run_cli("opportunity", "validate", "opp-0001", home=self.home)
        self.assertEqual(result.returncode, 1)
        self.assertIn("校验失败", result.stdout)
        self.assertIn("目标用户", result.stdout)

    def test_cli_invalid_inputs_exit_nonzero(self) -> None:
        bad_score = run_cli(
            "opportunity", "add", "--title", "Bad", "--impact", "11", home=self.home
        )
        self.assertEqual(bad_score.returncode, 1)
        self.assertIn("1-10", bad_score.stderr)
        bad_auth = run_cli(
            "opportunity", "add", "--title", "Bad", "--required-authorizations", "teleport",
            home=self.home,
        )
        self.assertEqual(bad_auth.returncode, 1)
        self.assertIn("未知的授权动作", bad_auth.stderr)
        missing = run_cli(
            "opportunity", "update", "opp-9999", "--title", "X", home=self.home
        )
        self.assertEqual(missing.returncode, 1)
        self.assertIn("未找到机会", missing.stderr)
        no_fields = run_cli("opportunity", "update", "opp-0001", home=self.home)
        self.assertEqual(no_fields.returncode, 1)
        self.assertIn("未提供任何要更新", no_fields.stderr)
        listed = parse_json(run_cli("opportunity", "list", "--json", home=self.home))
        self.assertEqual(listed, [])


if __name__ == "__main__":
    unittest.main()
