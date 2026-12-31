"""world.py 的测试：初始化幂等、状态结构与 ID 生成。"""

from __future__ import annotations

import json
import unittest

from mw_test_utils import TempWorldTestCase, run_cli

from magic_world import opportunities, tasks
from magic_world.errors import MagicWorldError, NotInitializedError
from magic_world.storage import read_jsonl_records
from magic_world.world import (
    SCHEMA_VERSION,
    World,
    _init_world_unlocked,
    clean_list,
    init_world,
    load_state,
    new_state,
    next_id,
    recent_journal,
    save_state,
    state_shape_errors,
)


class WorldInitTests(TempWorldTestCase):
    initialize = False

    def test_init_creates_expected_layout_and_state(self) -> None:
        state, created = init_world(self.world)
        self.assertTrue(created)
        self.assertEqual(state["schema_version"], SCHEMA_VERSION)
        for key in ("opportunities", "tasks", "agents", "ledger"):
            self.assertEqual(state[key], [])
        self.assertEqual(state["meta"]["cycle"], 0)
        self.assertIsNone(state["meta"]["last_tick"])
        self.assertTrue(self.world.world_path.is_file())
        self.assertTrue(self.world.journal_path.is_file())
        self.assertTrue(self.world.resource_samples_path.is_file())
        self.assertTrue(self.world.reports_dir.is_dir())
        # init 不创建 NEXT_ACTION.md 或 STATE.md（由 tick / refresh-state 负责）
        self.assertFalse(self.world.next_action_path.exists())
        self.assertFalse(self.world.state_path.exists())

    def test_init_is_idempotent_and_preserves_existing_data(self) -> None:
        state, created = init_world(self.world)
        self.assertTrue(created)
        tasks.add_task(state, title="keep me", priority=77)
        opportunities.add_opportunity(state, title="keep opp", evidence=["e1"])
        save_state(self.world, state)
        before = json.loads(self.world.world_path.read_text(encoding="utf-8"))

        state2, created2 = init_world(self.world)
        self.assertFalse(created2)
        self.assertEqual(len(state2["tasks"]), 1)
        self.assertEqual(state2["tasks"][0]["title"], "keep me")
        self.assertEqual(len(state2["opportunities"]), 1)
        after = json.loads(self.world.world_path.read_text(encoding="utf-8"))
        self.assertEqual(before, after)  # 第二次 init 不改写 world.json
        journal, _errors = read_jsonl_records(self.world.journal_path)
        self.assertEqual([record["event"] for record in journal].count("init"), 1)

    def test_init_cli_is_idempotent(self) -> None:
        first = run_cli("init", "--json", home=self.home)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue(json.loads(first.stdout)["created"])
        second = run_cli("init", "--json", home=self.home)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertFalse(json.loads(second.stdout)["created"])

    def test_init_refuses_non_directory_home(self) -> None:
        path = self.base / "not-a-dir"
        path.write_text("x", encoding="utf-8")
        with self.assertRaises(MagicWorldError):
            init_world(World(path))
        result = run_cli("init", home=path)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("不是目录", result.stderr)

    def test_init_on_corrupt_world_json_fails_without_overwriting(self) -> None:
        self.world.var_dir.mkdir(parents=True, exist_ok=True)
        self.world.world_path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(MagicWorldError):
            init_world(self.world)
        self.assertEqual(self.world.world_path.read_text(encoding="utf-8"), "{not json")

    def test_init_on_wrong_schema_version_fails(self) -> None:
        self.world.var_dir.mkdir(parents=True, exist_ok=True)
        bad = new_state()
        bad["schema_version"] = 99
        self.world.world_path.write_text(json.dumps(bad), encoding="utf-8")
        with self.assertRaises(MagicWorldError) as ctx:
            init_world(self.world)
        self.assertIn("schema_version", str(ctx.exception))

    def test_init_repairs_missing_empty_jsonl_files_only(self) -> None:
        init_world(self.world)
        self.world.journal_path.unlink()
        self.world.resource_samples_path.unlink()
        state, created = init_world(self.world)
        self.assertFalse(created)
        self.assertTrue(self.world.journal_path.exists())
        self.assertTrue(self.world.resource_samples_path.exists())
        self.assertEqual(state["meta"]["cycle"], 0)


class WorldStateTests(TempWorldTestCase):
    initialize = False

    def test_load_state_before_init_raises_not_initialized(self) -> None:
        with self.assertRaises(NotInitializedError):
            load_state(self.world)
        result = run_cli("status", home=self.home)
        self.assertEqual(result.returncode, 0)
        self.assertIn("尚未初始化", result.stdout)

    def test_state_shape_and_new_state(self) -> None:
        state = new_state("2026-01-01T00:00:00Z")
        self.assertEqual(state_shape_errors(state), [])
        self.assertEqual(state["meta"]["created_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(state_shape_errors([]), ["world.json 顶层必须是 JSON 对象"])
        broken = dict(state)
        broken["schema_version"] = 2
        del broken["tasks"]
        errors = state_shape_errors(broken)
        self.assertTrue(any("schema_version" in item for item in errors))
        self.assertTrue(any("tasks" in item for item in errors))

    def test_save_state_updates_meta_timestamp(self) -> None:
        state, _created = init_world(self.world)
        state["meta"]["cycle"] = 3
        save_state(self.world, state)
        reloaded = json.loads(self.world.world_path.read_text(encoding="utf-8"))
        self.assertEqual(reloaded["meta"]["cycle"], 3)
        self.assertTrue(reloaded["meta"]["updated_at"].endswith("Z"))

    def test_journal_and_recent_journal(self) -> None:
        init_world(self.world)
        # init 事件已存在
        events = recent_journal(self.world, limit=10)
        self.assertEqual(events[-1]["event"], "init")
        self.assertIn("summary", events[-1])
        self.assertEqual(len(recent_journal(self.world, limit=0)), 0)

    def test_cli_init_does_not_write_into_real_repo(self) -> None:
        # 通过临时 home 初始化后，仓库真实目录不应出现本次测试创建的状态
        before = (self.base / "world" / "var" / "world.json").exists()
        self.assertFalse(before)
        result = run_cli("init", home=self.home)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / "var" / "world.json").exists())
        self.assertTrue(self.home.is_relative_to(self.base))


class HelperTests(unittest.TestCase):
    def test_next_id_increments_from_highest_numeric_suffix(self) -> None:
        items = [{"id": "opp-0001"}, {"id": "opp-0007"}, {"id": "other-9999"}, {"id": "opp-abc"}]
        self.assertEqual(next_id(items, "opp"), "opp-0008")
        self.assertEqual(next_id([], "task"), "task-0001")
        self.assertEqual(next_id([{"id": "x-0001"}, {"id": "x-0001"}], "x"), "x-0002")

    def test_clean_list_strips_drops_empty_and_dedupes(self) -> None:
        self.assertEqual(clean_list([" a ", "", "b", "a", None, "  "]), ["a", "b"])
        self.assertEqual(clean_list(["a", "a"], dedupe=False), ["a", "a"])
        self.assertEqual(clean_list(None), [])


if __name__ == "__main__":
    unittest.main()

