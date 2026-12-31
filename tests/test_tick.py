"""tick 与 refresh-state 测试：自动维护任务、报告、受管区块、锁与诚实收入事实。"""

from __future__ import annotations

import json
import unittest

from mw_test_utils import (
    TempWorldTestCase,
    parse_json,
    run_cli,
    write_text,
)

from magic_world import ledger, opportunities, state_view, tasks, tick
from magic_world.errors import LockBusyError, MagicWorldError
from magic_world.resources import audit_world
from magic_world.storage import FileLock, read_jsonl_records
from magic_world.validate import validate_world
from magic_world.world import init_world, load_state, save_state


def read_exact(path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def add_verified_revenue(state, amount_minor: int = 2000) -> dict:
    return ledger.add_ledger_entry(
        state,
        kind="external-revenue",
        amount_minor=amount_minor,
        currency="CNY",
        verified=True,
        evidence="invoice 2026-001 with bank transfer confirmation (local PDF)",
    )


class TickFreshWorldTests(TempWorldTestCase):
    initialize = False

    def test_tick_on_fresh_world_creates_all_artifacts(self) -> None:
        world, path = self.new_world("fresh-world")
        self.assertFalse(world.world_path.exists())
        result = tick.run_tick(world)

        self.assertEqual(result["cycle"], 1)
        self.assertTrue(result["initialized"])
        self.assertEqual(result["policy_blocked_tasks"], [])
        self.assertEqual(result["blocked_tasks"], [])
        self.assertFalse(result["income"]["has_verified_external_revenue"])
        self.assertFalse(result["income"]["summary"]["has_verified_external_revenue"])
        self.assertEqual(result["state_update"]["mode"], "state_block")

        # 自动创建“验证真实收入渠道”任务并选中
        self.assertEqual(len(result["created_tasks"]), 1)
        created = result["created_tasks"][0]
        self.assertEqual(created["id"], "task-0001")
        self.assertEqual(created["origin"], tasks.REVENUE_TASK_ORIGIN)
        self.assertEqual(created["title"], tasks.REVENUE_TASK_TITLE)
        self.assertEqual(created["priority"], 60.0)
        self.assertEqual(created["required_authorizations"], ["network-read"])
        self.assertGreaterEqual(len(created["acceptance_criteria"]), 2)
        self.assertEqual(result["selected_task"]["id"], created["id"])
        self.assertTrue(result["selected_task_policy"]["eligible"])

        state = load_state(world)
        self.assertEqual(state["meta"]["cycle"], 1)
        self.assertEqual(state["meta"]["last_tick"], result["timestamp"])
        self.assertEqual(state["meta"]["last_audit"], result["resources"]["sampled_at"])
        self.assertEqual(len(state["tasks"]), 1)
        self.assertEqual(state["ledger"], [])  # tick 绝不虚构账目
        self.assertEqual(state["agents"], [])

        # 文件落盘
        self.assertTrue(world.world_path.is_file())
        self.assertTrue(world.next_action_path.is_file())
        self.assertFalse(world.state_path.exists())
        self.assertTrue(world.state_block_path.is_file())
        self.assertTrue(world.journal_path.is_file())
        self.assertTrue(world.resource_samples_path.is_file())

        samples, sample_errors = read_jsonl_records(world.resource_samples_path)
        self.assertEqual(sample_errors, [])
        self.assertEqual(samples, [result["resources"]])
        journal, journal_errors = read_jsonl_records(world.journal_path)
        self.assertEqual(journal_errors, [])
        events = [record["event"] for record in journal]
        self.assertEqual(events[0], "init")
        self.assertIn("audit", events)
        self.assertIn("task_created", events)
        self.assertEqual(events[-1], "tick")
        tick_record = journal[-1]
        self.assertEqual(tick_record["cycle"], 1)
        self.assertEqual(tick_record["selected_task_id"], "task-0001")
        self.assertEqual(tick_record["created_task_ids"], ["task-0001"])
        self.assertFalse(tick_record["has_verified_external_revenue"])

        report_path = path / result["report_path"]
        self.assertTrue(report_path.is_file())
        self.assertEqual(len(list((path / "var" / "reports").glob("tick-*.md"))), 1)
        self.assertTrue(result["report_path"].startswith("var/reports/tick-"))

        block = world.state_block_path.read_text(encoding="utf-8")
        self.assertIn(state_view.STATE_START, block)
        self.assertIn(state_view.STATE_END, block)
        self.assertIn("当前周期（cycle）：1", block)
        self.assertIn("尚未验证任何外部收入", block)
        self.assertIn("task-0001", block)

        self.assertTrue(validate_world(world)["valid"])


class TickFlowTests(TempWorldTestCase):
    def test_second_tick_is_safe_and_does_not_duplicate_revenue_task(self) -> None:
        first = tick.run_tick(self.world)
        second = tick.run_tick(self.world)
        self.assertEqual(first["cycle"], 1)
        self.assertEqual(second["cycle"], 2)
        self.assertEqual(len(first["created_tasks"]), 1)
        self.assertEqual(second["created_tasks"], [])
        self.assertEqual(second["selected_task"]["id"], first["selected_task"]["id"])
        state = load_state(self.world)
        self.assertEqual(len(state["tasks"]), 1)
        self.assertEqual(state["meta"]["cycle"], 2)
        self.assertEqual(state["meta"]["last_tick"], second["timestamp"])

        reports = sorted((self.home / "var" / "reports").glob("tick-*.md"))
        self.assertEqual(len(reports), 2)
        self.assertNotEqual(reports[0].name, reports[1].name)
        journal, _errors = read_jsonl_records(self.world.journal_path)
        self.assertEqual([r["event"] for r in journal].count("tick"), 2)
        self.assertEqual(
            [r["event"] for r in journal].count("task_created"), 1
        )
        # 第二次 refresh-state 覆盖为 cycle 2
        block = self.world.state_block_path.read_text(encoding="utf-8")
        self.assertIn("当前周期（cycle）：2", block)
        self.assertNotIn("当前周期（cycle）：1", block)
        self.assertEqual(len(state["ledger"]), 0)
        self.assertTrue(validate_world(self.world)["valid"])

    def test_verified_revenue_suppresses_revenue_task_and_creates_exploration(self) -> None:
        add_verified_revenue(self.state, 2000)
        save_state(self.world, self.state)
        result = tick.run_tick(self.world)
        state = load_state(self.world)
        origins = [task.get("origin") for task in state["tasks"]]
        self.assertNotIn(tasks.REVENUE_TASK_ORIGIN, origins)
        self.assertIn(tasks.EXPLORATION_TASK_ORIGIN, origins)
        self.assertEqual(len(result["created_tasks"]), 1)
        exploration = result["created_tasks"][0]
        self.assertEqual(exploration["origin"], tasks.EXPLORATION_TASK_ORIGIN)
        self.assertEqual(exploration["title"], tasks.EXPLORATION_TASK_TITLE)
        self.assertEqual(result["selected_task"]["id"], exploration["id"])
        self.assertTrue(result["income"]["has_verified_external_revenue"])

        report = (self.home / result["report_path"]).read_text(encoding="utf-8")
        self.assertNotIn("尚未验证任何外部收入", report)
        self.assertIn("已验证外部收入：CNY 20.00（1 笔）", report)
        self.assertIn("提出并验证下一个机会", report)
        self.assertIn("未验证/预测外部收入：无", report)
        self.assertIn("内部积分（CREDIT，不计入外部收入）：无", report)

    def test_blocked_policy_tasks_are_skipped_and_reported(self) -> None:
        add_verified_revenue(self.state)
        gated = tasks.add_task(
            self.state,
            title="Pay for domain",
            priority=95,
            required_authorizations=["real-money"],
        )
        save_state(self.world, self.state)
        result = tick.run_tick(self.world)
        self.assertEqual(len(result["created_tasks"]), 1)
        exploration = result["created_tasks"][0]
        self.assertEqual(exploration["origin"], tasks.EXPLORATION_TASK_ORIGIN)
        self.assertEqual(result["selected_task"]["id"], exploration["id"])
        self.assertEqual(len(result["policy_blocked_tasks"]), 1)
        skipped = result["policy_blocked_tasks"][0]
        self.assertEqual(skipped["id"], gated["id"])
        self.assertEqual(skipped["blocked_by"], ["real-money"])
        self.assertEqual(skipped["checks"][0]["decision"], "needs_authorization")
        report = (self.home / result["report_path"]).read_text(encoding="utf-8")
        self.assertIn("因策略门槛被跳过", report)
        self.assertIn(gated["id"], report)
        self.assertIn("缺少授权 real-money", report)
        self.assertIn("real-money", report)
        self.assertIn("提出并验证下一个机会", report)
        # 第二轮不再重复创建探索任务
        second = tick.run_tick(self.world)
        self.assertEqual(second["created_tasks"], [])
        self.assertEqual(second["selected_task"]["id"], exploration["id"])
        self.assertEqual(len(load_state(self.world)["tasks"]), 2)

    def test_authorization_ref_allows_gated_task_selection(self) -> None:
        add_verified_revenue(self.state)
        gated = tasks.add_task(
            self.state,
            title="Publish the report",
            priority=100,
            required_authorizations=["external-publish"],
        )
        save_state(self.world, self.state)
        result = tick.run_tick(self.world, authorization_ref="AUTH-42")
        self.assertEqual(result["selected_task"]["id"], gated["id"])
        self.assertEqual(result["created_tasks"], [])
        self.assertTrue(result["selected_task_policy"]["eligible"])
        check = result["selected_task_policy"]["checks"][0]
        self.assertEqual(check["action"], "external-publish")
        self.assertEqual(check["decision"], "allowed")
        self.assertEqual(check["authorization_ref"], "AUTH-42")
        report = (self.home / result["report_path"]).read_text(encoding="utf-8")
        self.assertIn("external-publish（allowed）", report)
        self.assertIn("已提供非空 authorization_ref", report)
        self.assertNotIn("缺少授权 external-publish", report)
        state = load_state(self.world)
        self.assertEqual([task.get("origin") for task in state["tasks"]], [None])
        self.assertEqual(result["policy_blocked_tasks"], [])

    def test_blocked_status_tasks_reported_and_trigger_exploration(self) -> None:
        add_verified_revenue(self.state)
        blocked = tasks.add_task(
            self.state, title="Blocked task", status="blocked", priority=70
        )
        save_state(self.world, self.state)
        result = tick.run_tick(self.world)
        self.assertEqual([item["id"] for item in result["blocked_tasks"]], [blocked["id"]])
        self.assertEqual(result["policy_blocked_tasks"], [])
        self.assertEqual(result["created_tasks"][0]["origin"], tasks.EXPLORATION_TASK_ORIGIN)
        report = (self.home / result["report_path"]).read_text(encoding="utf-8")
        self.assertIn("状态为 blocked 的任务：" + blocked["id"], report)
        self.assertTrue(validate_world(self.world)["valid"])


class TickReportTests(TempWorldTestCase):
    def test_report_and_next_action_are_chinese_with_required_content(self) -> None:
        result = tick.run_tick(self.world)
        report = (self.home / result["report_path"]).read_text(encoding="utf-8")
        for needle in (
            "# Magic World Tick 报告 — 第 1 轮",
            "## 资源（真实采样）",
            "CPU 逻辑核",
            "内存总量",
            "磁盘总量",
            "工作区字节数",
            "Python 版本",
            "## 收入事实（诚实账本）",
            "尚未验证任何外部收入",
            "## 被选任务",
            "验证真实收入渠道并写明授权门槛",
            "验收标准",
            "## 阻塞与待授权",
            "real-money",
            "## 本轮自动维护",
            "## 资源采样（原始记录）",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, report)
        # 原始采样 JSON 可解析，且与本次采样一致
        sample_block = report.split("## 资源采样（原始记录）", 1)[1]
        json_text = sample_block.split("```json", 1)[1].split("```", 1)[0]
        self.assertEqual(json.loads(json_text), result["resources"])
        self.assertIn(str(result["resources"]["cpu_logical"]), report)

        next_action = self.world.next_action_path.read_text(encoding="utf-8")
        for needle in (
            "# NEXT_ACTION",
            "task-0001",
            "验证真实收入渠道并写明授权门槛",
            "验收标准",
            "real-money",
            result["report_path"],
        ):
            self.assertIn(needle, next_action)

    def test_state_md_only_managed_block_changes_and_outside_text_preserved(self) -> None:
        prefix = "# 手写标题\r\n\r\n这是受保护的手写内容，不得修改。\r\n\r\n"
        suffix = "\r\n\r\n## 尾部\r\n不要改我。\r\n"
        original = (
            prefix
            + state_view.STATE_START
            + "\r\nOLD CONTENT\r\n"
            + state_view.STATE_END
            + suffix
        )
        write_text(self.world.state_path, original)
        result = tick.run_tick(self.world)
        text = read_exact(self.world.state_path)
        self.assertTrue(text.startswith(prefix))
        self.assertTrue(text.endswith(suffix))
        self.assertNotIn("OLD CONTENT", text)
        self.assertEqual(text.count(state_view.STATE_START), 1)
        self.assertEqual(text.count(state_view.STATE_END), 1)
        self.assertIn("当前周期（cycle）：1", text)
        self.assertIn("尚未验证任何外部收入", text)
        self.assertIn("task-0001", text)
        self.assertIn("当前队列", text)
        self.assertIn("最近事件", text)
        self.assertIn(result["resources"]["sampled_at"], text)
        self.assertEqual(result["state_update"]["mode"], "updated")
        self.assertEqual(result["state_update"]["target_kind"], "state_md")
        self.assertFalse(self.world.state_block_path.exists())

    def test_tick_cli_human_and_json_outputs(self) -> None:
        human = run_cli("tick", home=self.home)
        self.assertEqual(human.returncode, 0, human.stderr)
        for needle in (
            "Tick 第 1 轮完成",
            "尚未验证任何外部收入",
            "被选任务：task-0001",
            "验证真实收入渠道并写明授权门槛",
            "NEXT_ACTION.md",
            "状态区块",
            "var/reports/tick-",
        ):
            self.assertIn(needle, human.stdout)
        self.assertEqual(len(list((self.home / "var" / "reports").glob("tick-*.md"))), 1)

        json_result = run_cli("tick", "--json", home=self.home)
        self.assertEqual(json_result.returncode, 0, json_result.stderr)
        data = parse_json(json_result)
        for key in (
            "cycle",
            "timestamp",
            "initialized",
            "resources",
            "income",
            "selected_task",
            "selected_task_policy",
            "created_tasks",
            "blocked_tasks",
            "policy_blocked_tasks",
            "report_path",
            "next_action_path",
            "state_update",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["cycle"], 2)
        self.assertFalse(data["initialized"])
        self.assertEqual(data["selected_task"]["id"], "task-0001")
        self.assertEqual(data["created_tasks"], [])
        self.assertFalse(data["income"]["has_verified_external_revenue"])
        self.assertTrue((self.home / data["report_path"]).is_file())
        self.assertEqual(len(list((self.home / "var" / "reports").glob("tick-*.md"))), 2)
        validation = run_cli("validate", "--json", home=self.home)
        self.assertEqual(validation.returncode, 0, validation.stderr)
        self.assertTrue(parse_json(validation)["valid"])


class RefreshStateTests(TempWorldTestCase):
    def test_standalone_without_state_md_writes_state_block(self) -> None:
        audit_world(self.world)
        self.assertFalse(self.world.state_path.exists())
        result = state_view.refresh_state(self.world)
        self.assertEqual(result["mode"], "state_block")
        self.assertEqual(result["target_kind"], "state_block")
        self.assertEqual(result["sample_source"], "resource_samples.jsonl")
        self.assertFalse(self.world.state_path.exists())
        block = self.world.state_block_path.read_text(encoding="utf-8")
        samples, _ = read_jsonl_records(self.world.resource_samples_path)
        for needle in (
            state_view.STATE_START,
            state_view.STATE_END,
            "当前周期（cycle）：0",
            "最近一次 tick：尚无",
            "CPU 逻辑核",
            samples[0]["sampled_at"],
            "尚未验证任何外部收入",
            "当前队列",
            "（空）",
            "最近事件",
            "`audit`",
        ):
            self.assertIn(needle, block)

    def test_standalone_updates_only_block_and_keeps_text_and_world(self) -> None:
        audit_world(self.world)
        samples, _ = read_jsonl_records(self.world.resource_samples_path)
        before_world = self.world.world_path.read_bytes()
        prefix = "# Header\r\n\r\nprefix text\r\n"
        suffix = "\r\n\r\nfooter text\r\n"
        write_text(
            self.world.state_path,
            prefix + state_view.STATE_START + "\r\nold\r\n" + state_view.STATE_END + suffix,
        )
        result = state_view.refresh_state(self.world)
        self.assertEqual(result["mode"], "updated")
        text = read_exact(self.world.state_path)
        self.assertTrue(text.startswith(prefix))
        self.assertTrue(text.endswith(suffix))
        self.assertNotIn("\r\nold\r\n", text)
        self.assertIn("当前周期（cycle）：0", text)
        self.assertIn(samples[0]["sampled_at"], text)
        self.assertIn("CPU 逻辑核", text)
        self.assertEqual(self.world.world_path.read_bytes(), before_world)

    def test_no_markers_appends_block_and_preserves_original(self) -> None:
        original = "# 手写开头\r\n内容保留\r\n"
        write_text(self.world.state_path, original)
        before_world = self.world.world_path.read_bytes()
        result = state_view.refresh_state(self.world)
        self.assertEqual(result["mode"], "appended")
        text = read_exact(self.world.state_path)
        self.assertTrue(text.startswith(original))
        self.assertIn(state_view.STATE_START, text)
        self.assertIn(state_view.STATE_END, text)
        self.assertIn("当前周期（cycle）：0", text)
        self.assertEqual(text.count(state_view.STATE_START), 1)
        self.assertIn("内容保留", text)
        self.assertEqual(self.world.world_path.read_bytes(), before_world)

    def test_partial_reversed_or_duplicate_markers_fail_without_modifying(self) -> None:
        cases = {
            "only-start": "文字\n" + state_view.STATE_START + "\n只有开始标记\n",
            "only-end": "文字\n" + state_view.STATE_END + "\n只有结束标记\n",
            "reversed": "文字\n" + state_view.STATE_END + "\n中间\n" + state_view.STATE_START + "\n",
            "duplicate-start": (
                "文字\n" + state_view.STATE_START + "\n" + state_view.STATE_END + "\n"
                + state_view.STATE_START + "\n重复\n" + state_view.STATE_END + "\n"
            ),
            "duplicate-end": (
                "文字\n" + state_view.STATE_START + "\n" + state_view.STATE_END + "\n"
                + state_view.STATE_END + "\n"
            ),
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                write_text(self.world.state_path, content)
                before = self.world.state_path.read_bytes()
                with self.assertRaises(MagicWorldError):
                    state_view.refresh_state(self.world)
                self.assertEqual(self.world.state_path.read_bytes(), before)
        # CLI 同样失败且不改文件
        write_text(
            self.world.state_path, "文字\n" + state_view.STATE_START + "\n没有结束\n"
        )
        before = self.world.state_path.read_bytes()
        cli = run_cli("refresh-state", home=self.home)
        self.assertEqual(cli.returncode, 1)
        self.assertIn("受管区块标记", cli.stderr)
        self.assertEqual(self.world.state_path.read_bytes(), before)

    def test_live_sample_fallback_when_no_audit_exists(self) -> None:
        write_text(
            self.world.state_path,
            "# S\n\n" + state_view.STATE_START + "\nold\n" + state_view.STATE_END + "\n",
        )
        result = state_view.refresh_state(self.world)
        self.assertEqual(result["sample_source"], "live")
        records, _errors = read_jsonl_records(self.world.resource_samples_path)
        self.assertEqual(records, [])  # 现场采样不写入 JSONL
        text = self.world.state_path.read_text(encoding="utf-8")
        self.assertIn("CPU 逻辑核", text)
        self.assertNotIn("尚无资源采样", text)
        self.assertIn("尚未验证任何外部收入", text)
        self.assertIn("最近一次 tick：尚无", text)

    def test_block_contains_counts_queue_and_recent_events(self) -> None:
        run_cli("opportunity", "add", "--title", "Queued opp", home=self.home)
        low_added = run_cli(
            "task", "add", "--title", "Low task", "--priority", "10", "--json", home=self.home
        )
        high_added = run_cli(
            "task", "add", "--title", "High task", "--priority", "80", "--json", home=self.home
        )
        low = parse_json(low_added)
        high = parse_json(high_added)
        write_text(
            self.world.state_path,
            state_view.STATE_START + "\n" + state_view.STATE_END + "\n",
        )
        state_view.refresh_state(self.world)
        text = self.world.state_path.read_text(encoding="utf-8")
        self.assertIn("机会：共 1 个（inbox 1）", text)
        self.assertIn("任务：共 2 个（open 2）", text)
        self.assertLess(text.index(high["id"]), text.index(low["id"]))
        self.assertIn("最近事件", text)
        self.assertIn("新增任务", text)
        self.assertIn("新增机会", text)

    def test_block_never_counts_unverified_or_internal_as_external_income(self) -> None:
        ledger.add_ledger_entry(
            self.state, kind="external-revenue", amount_minor=5000, currency="CNY"
        )
        ledger.add_ledger_entry(
            self.state, kind="internal-credit", amount_minor=900, currency="CREDIT"
        )
        save_state(self.world, self.state)
        write_text(
            self.world.state_path,
            "# S\n" + state_view.STATE_START + "\n" + state_view.STATE_END + "\n",
        )
        state_view.refresh_state(self.world)
        text = self.world.state_path.read_text(encoding="utf-8")
        self.assertIn("已验证外部收入：尚未验证任何外部收入（0）", text)
        self.assertIn("未验证/预测外部收入：CNY 50.00（1 笔）", text)
        self.assertIn("内部积分（CREDIT，不计入外部收入）：900 CREDIT（1 笔）", text)

        ledger.add_ledger_entry(
            self.state,
            kind="external-revenue",
            amount_minor=200,
            currency="CNY",
            verified=True,
            evidence="invoice 2026-002 bank confirmation PDF",
        )
        save_state(self.world, self.state)
        state_view.refresh_state(self.world)
        text = self.world.state_path.read_text(encoding="utf-8")
        self.assertIn("已验证外部收入：CNY 2.00（1 笔）", text)
        self.assertNotIn("尚未验证任何外部收入", text)
        self.assertIn("未验证/预测外部收入：CNY 50.00（1 笔）", text)


class TickLockTests(TempWorldTestCase):
    def test_lock_blocks_concurrent_tick_without_side_effects(self) -> None:
        before_world = self.world.world_path.read_bytes()
        before_journal = self.world.journal_path.read_bytes()
        lock = FileLock(self.world.lock_path)
        lock.acquire(blocking=False)
        try:
            with self.assertRaises(LockBusyError):
                tick.run_tick(self.world)
            cli = run_cli("tick", home=self.home)
            self.assertNotEqual(cli.returncode, 0)
            self.assertIn("锁", cli.stderr)
            self.assertEqual(self.world.world_path.read_bytes(), before_world)
            self.assertEqual(self.world.journal_path.read_bytes(), before_journal)
            self.assertEqual(list((self.home / "var" / "reports").glob("*.md")), [])
            self.assertFalse(self.world.next_action_path.exists())
            self.assertFalse(self.world.state_block_path.exists())
            state = load_state(self.world)
            self.assertEqual(state["meta"]["cycle"], 0)
            self.assertIsNone(state["meta"]["last_tick"])
        finally:
            lock.release()
        ok = run_cli("tick", home=self.home)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(load_state(self.world)["meta"]["cycle"], 1)
        self.assertEqual(len(list((self.home / "var" / "reports").glob("tick-*.md"))), 1)
        self.assertTrue(validate_world(self.world)["valid"])

    def test_refresh_state_cli_modes(self) -> None:
        # 无 STATE.md → var/state_block.md
        first = run_cli("refresh-state", "--json", home=self.home)
        self.assertEqual(first.returncode, 0, first.stderr)
        data = parse_json(first)
        self.assertEqual(data["mode"], "state_block")
        self.assertEqual(data["cycle"], 0)
        self.assertTrue((self.home / "var" / "state_block.md").is_file())
        self.assertFalse((self.home / "STATE.md").exists())
        human_first = run_cli("refresh-state", home=self.home)
        self.assertIn("STATE.md 不存在", human_first.stdout)

        # 有 STATE.md 无标记 → 追加
        write_text(self.home / "STATE.md", "# 手写\n\n保留\n")
        human_appended = run_cli("refresh-state", home=self.home)
        self.assertIn("追加受管区块", human_appended.stdout)
        appended = run_cli("refresh-state", "--json", home=self.home)
        self.assertEqual(parse_json(appended)["mode"], "updated")  # 追加后标记已存在，后续为更新

        # 有标记 → 更新
        updated = run_cli("refresh-state", "--json", home=self.home)
        self.assertEqual(parse_json(updated)["mode"], "updated")
        human_updated = run_cli("refresh-state", home=self.home)
        self.assertIn("已更新 STATE.md 受管区块", human_updated.stdout)


if __name__ == "__main__":
    unittest.main()
