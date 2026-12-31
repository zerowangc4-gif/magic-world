"""任务模型测试：字段、更新、next 选择、策略阻塞与 CLI。"""

from __future__ import annotations

import unittest

from mw_test_utils import TempWorldTestCase, parse_json, run_cli

from magic_world import opportunities, tasks
from magic_world.errors import NotFoundError, ValidationError
from magic_world.storage import is_iso_utc


class TaskModelTests(TempWorldTestCase):
    def test_add_task_defaults_and_fields(self) -> None:
        task = tasks.add_task(self.state, title="  First task  ")
        self.assertEqual(task["id"], "task-0001")
        self.assertEqual(task["title"], "First task")
        self.assertEqual(task["description"], "")
        self.assertEqual(task["acceptance_criteria"], [])
        self.assertEqual(task["priority"], 50.0)
        self.assertEqual(task["status"], "open")
        self.assertEqual(task["owner"], "")
        self.assertEqual(task["opportunity_id"], "")
        self.assertEqual(task["risk_level"], "low")
        self.assertEqual(task["required_authorizations"], [])
        self.assertEqual(task["artifact_paths"], [])
        self.assertEqual(task["note"], "")
        self.assertIsNone(task["authorization_ref"])
        self.assertIsNone(task["origin"])
        self.assertTrue(is_iso_utc(task["created_at"]))
        self.assertTrue(is_iso_utc(task["updated_at"]))

    def test_add_task_validation_errors_do_not_mutate_state(self) -> None:
        cases = [
            {"title": "   "},
            {"title": "X", "status": "running"},
            {"title": "X", "risk_level": "extreme"},
            {"title": "X", "priority": float("inf")},
            {"title": "X", "priority": float("nan")},
            {"title": "X", "priority": True},
            {"title": "X", "required_authorizations": ["teleport"]},
            {"title": "X", "acceptance_criteria": "not a list"},
            {"title": "X", "artifact_paths": [1, 2]},
            {"title": "X", "opportunity_id": "opp-9999"},
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValidationError):
                    tasks.add_task(self.state, **kwargs)
        self.assertEqual(self.state["tasks"], [])

    def test_lists_and_priorities_are_normalized(self) -> None:
        task = tasks.add_task(
            self.state,
            title="Normalize",
            acceptance_criteria=["a", " ", "b", "a"],
            artifact_paths=["src/x.py", " tests/y.py ", "src/x.py"],
            required_authorizations=["local-test", "real-money", "local-test"],
            priority=7,
        )
        self.assertEqual(task["acceptance_criteria"], ["a", "b"])
        self.assertEqual(task["artifact_paths"], ["src/x.py", "tests/y.py"])
        self.assertEqual(task["required_authorizations"], ["local-test", "real-money"])
        self.assertEqual(task["priority"], 7.0)
        self.assertIsInstance(task["priority"], float)

    def test_opportunity_reference_must_exist(self) -> None:
        without = tasks.add_task(self.state, title="No opp")
        self.assertEqual(without["opportunity_id"], "")
        opportunity = opportunities.add_opportunity(self.state, title="Linked opp")
        linked = tasks.add_task(
            self.state, title="Linked task", opportunity_id=opportunity["id"]
        )
        self.assertEqual(linked["opportunity_id"], opportunity["id"])
        with self.assertRaises(ValidationError):
            tasks.add_task(self.state, title="Broken link", opportunity_id="opp-9999")
        with self.assertRaises(ValidationError):
            tasks.update_task(self.state, linked["id"], {"opportunity_id": "opp-9999"})
        self.assertEqual(linked["opportunity_id"], opportunity["id"])

    def test_update_task_fields_and_errors(self) -> None:
        task = tasks.add_task(self.state, title="Editable")
        updated = tasks.update_task(
            self.state,
            task["id"],
            {
                "title": "Edited",
                "description": "desc",
                "priority": 88.5,
                "status": "in_progress",
                "owner": "core",
                "risk_level": "high",
                "acceptance_criteria": ["one", "two"],
                "required_authorizations": ["local-modify"],
                "artifact_paths": ["src/a.py"],
                "note": "note text",
                "authorization_ref": "AUTH-1",
            },
        )
        self.assertIs(updated, task)
        self.assertEqual(task["title"], "Edited")
        self.assertEqual(task["status"], "in_progress")
        self.assertEqual(task["priority"], 88.5)
        self.assertEqual(task["owner"], "core")
        self.assertEqual(task["risk_level"], "high")
        self.assertEqual(task["acceptance_criteria"], ["one", "two"])
        self.assertEqual(task["required_authorizations"], ["local-modify"])
        self.assertEqual(task["artifact_paths"], ["src/a.py"])
        self.assertEqual(task["note"], "note text")
        self.assertEqual(task["authorization_ref"], "AUTH-1")
        for bad_changes in (
            {},
            {"bogus": 1},
            {"title": "  "},
            {"status": "running"},
            {"risk_level": "extreme"},
            {"priority": float("nan")},
            {"required_authorizations": ["teleport"]},
            {"acceptance_criteria": "x"},
        ):
            with self.subTest(changes=bad_changes):
                with self.assertRaises(ValidationError):
                    tasks.update_task(self.state, task["id"], bad_changes)
        self.assertEqual(task["title"], "Edited")
        self.assertEqual(task["status"], "in_progress")
        with self.assertRaises(NotFoundError):
            tasks.update_task(self.state, "task-9999", {"status": "done"})
        with self.assertRaises(NotFoundError):
            tasks.get_task(self.state, "task-9999")

    def test_next_prefers_highest_priority_eligible(self) -> None:
        low = tasks.add_task(self.state, title="A low", priority=10)
        blocked = tasks.add_task(self.state, title="B blocked", priority=50, status="blocked")
        in_progress = tasks.add_task(
            self.state, title="C in progress", priority=30, status="in_progress"
        )
        done = tasks.add_task(self.state, title="D done", priority=50, status="done")
        lower = tasks.add_task(self.state, title="E lower", priority=20)
        self.assertEqual(tasks.select_next_task(self.state)["id"], in_progress["id"])
        self.assertNotIn(
            tasks.select_next_task(self.state)["id"],
            (blocked["id"], done["id"]),
        )
        tasks.update_task(self.state, in_progress["id"], {"status": "done"})
        self.assertEqual(tasks.select_next_task(self.state)["id"], lower["id"])
        tasks.update_task(self.state, lower["id"], {"status": "blocked"})
        self.assertEqual(tasks.select_next_task(self.state)["id"], low["id"])
        tasks.update_task(self.state, low["id"], {"status": "done"})
        self.assertIsNone(tasks.select_next_task(self.state))

    def test_next_tie_breaker_is_created_at_then_id(self) -> None:
        first = tasks.add_task(self.state, title="First", priority=40)
        second = tasks.add_task(self.state, title="Second", priority=40)
        # 同一秒内 created_at 相同，按 id 升序
        self.assertEqual(tasks.select_next_task(self.state)["id"], first["id"])
        tasks.update_task(self.state, first["id"], {"status": "done"})
        self.assertEqual(tasks.select_next_task(self.state)["id"], second["id"])

    def test_policy_blocks_gated_task_until_authorized(self) -> None:
        gated = tasks.add_task(
            self.state, title="Spend money", priority=100, required_authorizations=["real-money"]
        )
        local = tasks.add_task(self.state, title="Local work", priority=10)
        analysis = tasks.analyze_next_task(self.state)
        self.assertEqual(analysis["selected"]["id"], local["id"])
        self.assertEqual(len(analysis["skipped"]), 1)
        skipped_task, skipped_eval = analysis["skipped"][0]
        self.assertEqual(skipped_task["id"], gated["id"])
        self.assertEqual(skipped_eval["blocked_by"], ["real-money"])
        self.assertFalse(skipped_eval["eligible"])

        evaluation = tasks.evaluate_task_policy(gated, "   ")
        self.assertFalse(evaluation["eligible"])
        self.assertIsNone(evaluation["effective_authorization_ref"])

        authorized = tasks.select_next_task(self.state, "USER-APPROVED-2026-001")
        self.assertEqual(authorized["id"], gated["id"])
        evaluation = tasks.evaluate_task_policy(gated, "USER-APPROVED-2026-001")
        self.assertTrue(evaluation["eligible"])
        self.assertEqual(evaluation["checks"][0]["decision"], "allowed")
        self.assertEqual(evaluation["blocked_by"], [])

    def test_stored_authorization_ref_is_used_and_can_be_cleared(self) -> None:
        task = tasks.add_task(
            self.state,
            title="Needs account",
            priority=90,
            required_authorizations=["external-account"],
            authorization_ref="AUTH-STORED-1",
        )
        self.assertEqual(tasks.select_next_task(self.state)["id"], task["id"])
        evaluation = tasks.evaluate_task_policy(task)
        self.assertTrue(evaluation["eligible"])
        self.assertEqual(evaluation["effective_authorization_ref"], "AUTH-STORED-1")

        tasks.update_task(self.state, task["id"], {"authorization_ref": ""})
        self.assertIsNone(task["authorization_ref"])
        self.assertIsNone(tasks.select_next_task(self.state))
        tasks.update_task(self.state, task["id"], {"authorization_ref": "AUTH-2"})
        self.assertEqual(task["authorization_ref"], "AUTH-2")
        self.assertEqual(tasks.select_next_task(self.state)["id"], task["id"])
        # 任务自身引用优先于调用方引用
        evaluation = tasks.evaluate_task_policy(task, "OTHER-REF")
        self.assertEqual(evaluation["effective_authorization_ref"], "AUTH-2")

    def test_unknown_action_in_task_is_never_selectable(self) -> None:
        task = tasks.add_task(self.state, title="Weird task", priority=99)
        task["required_authorizations"] = ["teleport"]  # 模拟外部篡改
        self.assertIsNone(tasks.select_next_task(self.state))
        self.assertIsNone(tasks.select_next_task(self.state, "AUTH-X"))
        evaluation = tasks.evaluate_task_policy(task, "AUTH-X")
        self.assertEqual(evaluation["blocked_by"], ["teleport"])
        self.assertEqual(evaluation["checks"][0]["decision"], "denied")

    def test_list_tasks_filters_and_sorting(self) -> None:
        first = tasks.add_task(self.state, title="A", priority=10, owner="alice")
        second = tasks.add_task(self.state, title="B", priority=30, owner="bob", status="done")
        third = tasks.add_task(self.state, title="C", priority=50, owner="alice")
        ordered = tasks.list_tasks(self.state)
        self.assertEqual([item["id"] for item in ordered], [third["id"], second["id"], first["id"]])
        self.assertEqual(
            [item["id"] for item in tasks.list_tasks(self.state, status="done")],
            [second["id"]],
        )
        self.assertEqual(
            [item["id"] for item in tasks.list_tasks(self.state, owner="alice")],
            [third["id"], first["id"]],
        )
        self.assertEqual(tasks.list_tasks(self.state, owner="nobody"), [])
        with self.assertRaises(ValidationError):
            tasks.list_tasks(self.state, status="weird")


class TaskCliTests(TempWorldTestCase):
    def test_cli_task_add_list_update_next_and_policy(self) -> None:
        added = run_cli(
            "task", "add",
            "--title", "Write tests",
            "--description", "desc",
            "--acceptance-criteria", "tests pass|docs updated",
            "--acceptance-criteria", "reviewed",
            "--priority", "75",
            "--owner", "core",
            "--risk-level", "medium",
            "--required-authorizations", "local-test,real-money",
            "--artifact-paths", "tests/a.py,scripts/mw.py",
            "--note", "hello",
            "--json",
            home=self.home,
        )
        self.assertEqual(added.returncode, 0, added.stderr)
        task = parse_json(added)
        self.assertEqual(task["id"], "task-0001")
        self.assertEqual(
            task["acceptance_criteria"], ["tests pass", "docs updated", "reviewed"]
        )
        self.assertEqual(task["priority"], 75.0)
        self.assertEqual(task["owner"], "core")
        self.assertEqual(task["risk_level"], "medium")
        self.assertEqual(task["required_authorizations"], ["local-test", "real-money"])
        self.assertEqual(task["artifact_paths"], ["tests/a.py", "scripts/mw.py"])
        self.assertEqual(task["note"], "hello")

        local = run_cli(
            "task", "add", "--title", "Local task", "--priority", "10", "--json", home=self.home
        )
        self.assertEqual(local.returncode, 0, local.stderr)
        local_task = parse_json(local)
        self.assertEqual(local_task["id"], "task-0002")

        listed = run_cli("task", "list", "--json", home=self.home)
        items = parse_json(listed)
        self.assertEqual([item["id"] for item in items], ["task-0001", "task-0002"])

        next_blocked = run_cli("task", "next", "--json", home=self.home)
        self.assertEqual(next_blocked.returncode, 0, next_blocked.stderr)
        self.assertEqual(parse_json(next_blocked)["id"], "task-0002")

        next_authorized = run_cli(
            "task", "next", "--authorization-ref", "AUTH-42", "--json", home=self.home
        )
        self.assertEqual(next_authorized.returncode, 0, next_authorized.stderr)
        authorized_task = parse_json(next_authorized)
        self.assertEqual(authorized_task["id"], "task-0001")
        self.assertEqual(authorized_task["priority"], 75.0)

        top_next = run_cli("next", "--authorization-ref", "AUTH-42", "--json", home=self.home)
        self.assertEqual(parse_json(top_next)["id"], "task-0001")

        next_blank_ref = run_cli(
            "task", "next", "--authorization-ref", "   ", "--json", home=self.home
        )
        self.assertEqual(parse_json(next_blank_ref)["id"], "task-0002")

        human_next = run_cli("task", "next", home=self.home)
        self.assertEqual(human_next.returncode, 0, human_next.stderr)
        self.assertIn("下一任务：task-0002", human_next.stdout)
        self.assertIn("被策略门槛跳过的任务", human_next.stdout)
        self.assertIn("real-money", human_next.stdout)

        updated = run_cli(
            "task", "update", "task-0002", "--status", "done", "--owner", "tester",
            "--json", home=self.home,
        )
        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertEqual(parse_json(updated)["status"], "done")
        self.assertEqual(parse_json(updated)["owner"], "tester")
        done_only = run_cli("task", "list", "--status", "done", "--json", home=self.home)
        self.assertEqual([item["id"] for item in parse_json(done_only)], ["task-0002"])

        run_cli("task", "update", "task-0001", "--status", "done", home=self.home)
        none_json = run_cli("task", "next", "--json", home=self.home)
        self.assertEqual(none_json.returncode, 0, none_json.stderr)
        self.assertIsNone(parse_json(none_json))
        none_human = run_cli("task", "next", home=self.home)
        self.assertEqual(none_human.returncode, 0)
        self.assertIn("没有可执行的下一任务", none_human.stdout)

    def test_cli_task_update_acceptance_criteria_clear_and_policy_storage(self) -> None:
        run_cli("task", "add", "--title", "T", "--json", home=self.home)
        updated = run_cli(
            "task", "update", "task-0001",
            "--acceptance-criteria", "one", "--acceptance-criteria", "two|three",
            "--required-authorizations", "external-publish",
            "--authorization-ref", "AUTH-9",
            "--json",
            home=self.home,
        )
        self.assertEqual(updated.returncode, 0, updated.stderr)
        data = parse_json(updated)
        self.assertEqual(data["acceptance_criteria"], ["one", "two", "three"])
        self.assertEqual(data["required_authorizations"], ["external-publish"])
        self.assertEqual(data["authorization_ref"], "AUTH-9")
        cleared = run_cli(
            "task", "update", "task-0001",
            "--acceptance-criteria", "",
            "--required-authorizations", "",
            "--authorization-ref", "",
            "--json",
            home=self.home,
        )
        self.assertEqual(cleared.returncode, 0, cleared.stderr)
        data = parse_json(cleared)
        self.assertEqual(data["acceptance_criteria"], [])
        self.assertEqual(data["required_authorizations"], [])
        self.assertIsNone(data["authorization_ref"])

    def test_cli_task_errors_exit_nonzero(self) -> None:
        no_fields = run_cli("task", "update", "task-0001", home=self.home)
        self.assertEqual(no_fields.returncode, 1)
        self.assertIn("未提供任何要更新的字段", no_fields.stderr)
        missing = run_cli(
            "task", "add", "--title", "T", "--opportunity-id", "opp-9999", home=self.home
        )
        self.assertEqual(missing.returncode, 1)
        self.assertIn("opportunity_id 不存在", missing.stderr)
        bad_priority = run_cli(
            "task", "add", "--title", "T", "--priority", "nan", home=self.home
        )
        self.assertEqual(bad_priority.returncode, 1)
        self.assertIn("有限数字", bad_priority.stderr)
        bad_auth = run_cli(
            "task", "add", "--title", "T", "--required-authorizations", "teleport",
            home=self.home,
        )
        self.assertEqual(bad_auth.returncode, 1)
        self.assertIn("未知的授权动作", bad_auth.stderr)
        self.assertEqual(parse_json(run_cli("task", "list", "--json", home=self.home)), [])


if __name__ == "__main__":
    unittest.main()

