"""全量校验与 status 摘要测试。"""

from __future__ import annotations

import copy
import json
import unittest

from mw_test_utils import TempWorldTestCase, parse_json, run_cli

from magic_world import agents, ledger, opportunities, tasks
from magic_world.storage import utc_now_iso
from magic_world.validate import validate_state, validate_world
from magic_world.world import load_state, save_state


def add_valid_opportunity(state, title: str = "Valid opp") -> dict:
    return opportunities.add_opportunity(
        state,
        title=title,
        target_user="independent agents",
        value_prop="auditable local runtime",
        distribution="public repository",
        revenue_model="paid support",
        evidence=["problem interviews and public issue tracker"],
        stage="validated",
    )


class ValidateWorldTests(TempWorldTestCase):
    def test_valid_world_passes_with_counts(self) -> None:
        opportunity = add_valid_opportunity(self.state)
        task = tasks.add_task(
            self.state, title="Linked task", opportunity_id=opportunity["id"]
        )
        agents.add_agent(self.state, name="Ada", role="builder", is_mentor=True)
        ledger.add_ledger_entry(
            self.state,
            kind="external-revenue",
            amount_minor=1200,
            currency="CNY",
            verified=True,
            evidence="invoice 2026-001 with bank transfer confirmation PDF",
        )
        save_state(self.world, self.state)
        result = validate_world(self.world)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["errors"], [])
        self.assertEqual(
            result["counts"],
            {"opportunities": 1, "tasks": 1, "agents": 1, "ledger": 1},
        )
        self.assertTrue(task["id"])
        cli = run_cli("validate", home=self.home)
        self.assertEqual(cli.returncode, 0, cli.stdout)
        self.assertIn("校验通过", cli.stdout)
        as_json = run_cli("validate", "--json", home=self.home)
        self.assertEqual(as_json.returncode, 0, as_json.stderr)
        self.assertTrue(parse_json(as_json)["valid"])

    def test_uninitialized_world_fails_validation(self) -> None:
        world, path = self.new_world("uninitialized")
        result = validate_world(world)
        self.assertFalse(result["valid"])
        self.assertTrue(any("尚未初始化" in item for item in result["errors"]))
        cli = run_cli("validate", home=path)
        self.assertEqual(cli.returncode, 1)
        self.assertIn("校验失败", cli.stdout)
        as_json = run_cli("validate", "--json", home=path)
        self.assertEqual(as_json.returncode, 1)
        self.assertFalse(parse_json(as_json)["valid"])

    def test_duplicate_ids_and_names_detected(self) -> None:
        opportunity = add_valid_opportunity(self.state)
        self.state["opportunities"].append(copy.deepcopy(opportunity))
        task = tasks.add_task(self.state, title="T")
        self.state["tasks"].append(copy.deepcopy(task))
        agent = agents.add_agent(self.state, name="Ada", role="builder")
        self.state["agents"].append(copy.deepcopy(agent))
        entry = ledger.add_ledger_entry(
            self.state,
            kind="external-revenue",
            amount_minor=100,
            currency="CNY",
            verified=True,
            evidence="receipt 2026-001 with bank confirmation",
        )
        self.state["ledger"].append(copy.deepcopy(entry))
        save_state(self.world, self.state)
        joined = "；".join(validate_world(self.world)["errors"])
        for needle in (
            "重复的机会 ID",
            "重复的任务 ID",
            "重复的 Agent ID",
            "重复的 Agent 名称",
            "重复的账本 ID",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, joined)

    def test_schema_and_meta_errors(self) -> None:
        bad = {
            "schema_version": 2,
            "opportunities": "not-a-list",
            "tasks": [],
            "meta": {"cycle": -1, "last_tick": "not-a-time"},
        }
        result = validate_state(bad)
        self.assertFalse(result["valid"])
        joined = "；".join(result["errors"])
        for needle in (
            "schema_version 必须为 1",
            "顶层字段 opportunities 必须是列表",
            "缺少顶层字段 agents",
            "缺少顶层字段 ledger",
            "meta.cycle 必须是非负整数",
            "meta.last_tick 必须为 null 或带时区的 ISO8601 时间",
        ):
            self.assertIn(needle, joined)
        self.assertFalse(validate_state([])["valid"])

    def test_ledger_invariant_tampering_detected(self) -> None:
        now = utc_now_iso()
        self.state["ledger"].extend(
            [
                {
                    "id": "ledger-9001", "kind": "external-revenue", "amount_minor": 500,
                    "currency": "CNY", "verified": True, "evidence": "", "description": "",
                    "created_at": now,
                },
                {
                    "id": "ledger-9002", "kind": "internal-credit", "amount_minor": 100,
                    "currency": "USD", "verified": False, "evidence": "", "description": "",
                    "created_at": now,
                },
                {
                    "id": "ledger-9003", "kind": "external-cost", "amount_minor": 100,
                    "currency": "CNY", "verified": False, "evidence": "", "description": "",
                    "created_at": now,
                },
                {
                    "id": "ledger-9004", "kind": "external-revenue", "amount_minor": 100,
                    "currency": "CREDIT", "verified": False, "evidence": "", "description": "",
                    "created_at": now,
                },
                {
                    "id": "ledger-9005", "kind": "external-revenue", "amount_minor": -100,
                    "currency": "USD", "verified": False, "evidence": "", "description": "",
                    "created_at": now,
                },
            ]
        )
        save_state(self.world, self.state)
        joined = "；".join(validate_world(self.world)["errors"])
        for needle in (
            "verified=true 必须提供非空、非占位的 evidence 凭证",
            "internal-credit 的 currency 必须为 CREDIT",
            "external-cost 的 amount_minor 必须为负整数",
            "external-revenue 不能使用 CREDIT",
            "external-revenue 的 amount_minor 必须为正整数",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, joined)

    def test_task_and_opportunity_semantic_tampering_detected(self) -> None:
        good_opp = add_valid_opportunity(self.state)
        bad_opp = copy.deepcopy(good_opp)
        bad_opp["id"] = "opp-9001"
        bad_opp["target_user"] = ""
        bad_opp["impact"] = 11
        self.state["opportunities"].append(bad_opp)
        weird_stage = opportunities.add_opportunity(self.state, title="Weird stage")
        weird_stage["stage"] = "weird"

        base_task = tasks.add_task(self.state, title="T")
        bad_task = copy.deepcopy(base_task)
        bad_task.update(
            {
                "id": "task-9001",
                "status": "running",
                "required_authorizations": ["teleport"],
                "opportunity_id": "opp-9999",
                "acceptance_criteria": [""],
            }
        )
        self.state["tasks"].append(bad_task)
        missing_task = copy.deepcopy(base_task)
        missing_task["id"] = "task-9002"
        del missing_task["note"]
        self.state["tasks"].append(missing_task)
        save_state(self.world, self.state)
        joined = "；".join(validate_world(self.world)["errors"])
        for needle in (
            "阶段 validated 要求内容完整",
            "impact 必须在 1-10 之间",
            "未知机会阶段：'weird'",
            "未知任务状态：'running'",
            "required_authorizations 含未知动作：teleport",
            "opportunity_id 引用了不存在的机会：opp-9999",
            "acceptance_criteria 必须是非空字符串列表",
            "缺少字段 note",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, joined)

    def test_bad_jsonl_lines_detected(self) -> None:
        with open(self.world.journal_path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write("this is not json\n")
        with open(self.world.resource_samples_path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write("[1, 2, 3]\n")
        result = validate_world(self.world)
        self.assertFalse(result["valid"])
        joined = "；".join(result["errors"])
        self.assertIn("journal.jsonl", joined)
        self.assertIn("resource_samples.jsonl", joined)
        self.assertIn("不是有效 JSON", joined)
        self.assertIn("不是 JSON 对象", joined)

    def test_validate_cli_is_read_only(self) -> None:
        add_valid_opportunity(self.state)
        save_state(self.world, self.state)
        paths = [
            self.world.world_path,
            self.world.journal_path,
            self.world.resource_samples_path,
        ]
        before = {path: path.read_bytes() for path in paths}
        for args in (("validate",), ("validate", "--json")):
            result = run_cli(*args, home=self.home)
            self.assertEqual(result.returncode, 0, result.stderr)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)

    def test_world_json_corrupt_syntax_reported(self) -> None:
        self.world.world_path.write_text("{broken", encoding="utf-8")
        result = validate_world(self.world)
        self.assertFalse(result["valid"])
        self.assertIn("world.json 无法解析", "；".join(result["errors"]))
        cli = run_cli("validate", "--json", home=self.home)
        self.assertEqual(cli.returncode, 1)
        self.assertFalse(parse_json(cli)["valid"])


class StatusTests(TempWorldTestCase):
    def test_status_uninitialized_is_non_destructive(self) -> None:
        world, path = self.new_world("status-uninitialized")
        as_json = run_cli("status", "--json", home=path)
        self.assertEqual(as_json.returncode, 0, as_json.stderr)
        data = parse_json(as_json)
        self.assertFalse(data["initialized"])
        self.assertEqual(data["home"], str(path.resolve()))
        self.assertIn("hint", data)
        human = run_cli("status", home=path)
        self.assertEqual(human.returncode, 0)
        self.assertIn("尚未初始化", human.stdout)
        self.assertFalse(path.exists())  # status 不创建任何目录或文件

    def test_status_initialized_json_and_human(self) -> None:
        opportunity_added = run_cli(
            "opportunity", "add", "--title", "Status opportunity", "--json", home=self.home
        )
        task_added = run_cli(
            "task", "add", "--title", "Status task", "--priority", "33", "--json", home=self.home
        )
        opportunity = parse_json(opportunity_added)
        task = parse_json(task_added)
        before_world = self.world.world_path.read_bytes()
        as_json = run_cli("status", "--json", home=self.home)
        self.assertEqual(as_json.returncode, 0, as_json.stderr)
        data = parse_json(as_json)
        self.assertTrue(data["initialized"])
        self.assertEqual(data["cycle"], 0)
        self.assertIsNone(data["last_tick"])
        self.assertEqual(data["counts"]["opportunities"]["total"], 1)
        self.assertEqual(data["counts"]["tasks"]["total"], 1)
        self.assertEqual(data["counts"]["tasks"]["by_status"]["open"], 1)
        self.assertEqual(data["counts"]["agents"], 0)
        self.assertEqual(data["counts"]["ledger_entries"], 0)
        self.assertEqual(data["income"]["verified_external_revenue"], [])
        self.assertFalse(data["income"]["has_verified_external_revenue"])
        self.assertEqual(data["next_task"]["id"], task["id"])
        self.assertEqual([item["id"] for item in data["queue"]], [task["id"]])
        self.assertTrue(data["recent_events"])
        self.assertTrue(any(opportunity["id"] in json.dumps(item, ensure_ascii=False) for item in data["recent_events"]))

        human = run_cli("status", home=self.home)
        self.assertEqual(human.returncode, 0, human.stderr)
        for needle in (
            "Magic World 状态",
            "尚未验证任何外部收入",
            "task-0001",
            "Status task",
            "下一任务：task-0001",
            "最近事件",
        ):
            self.assertIn(needle, human.stdout)
        self.assertEqual(self.world.world_path.read_bytes(), before_world)

    def test_status_reports_policy_blocked_tasks(self) -> None:
        task = tasks.add_task(
            self.state,
            title="Gated only",
            priority=90,
            required_authorizations=["real-money"],
        )
        save_state(self.world, self.state)
        data = parse_json(run_cli("status", "--json", home=self.home))
        self.assertIsNone(data["next_task"])
        self.assertEqual(len(data["policy_blocked_tasks"]), 1)
        self.assertEqual(data["policy_blocked_tasks"][0]["id"], task["id"])
        self.assertEqual(data["policy_blocked_tasks"][0]["blocked_by"], ["real-money"])
        human = run_cli("status", home=self.home)
        self.assertIn("被策略阻塞", human.stdout)
        self.assertIn("real-money", human.stdout)
        self.assertIn("下一任务：无", human.stdout)


if __name__ == "__main__":
    unittest.main()
