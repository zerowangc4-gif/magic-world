"""Agent 花名册测试：仅本地登记。"""

from __future__ import annotations

import unittest

from mw_test_utils import TempWorldTestCase, parse_json, run_cli

from magic_world import agents
from magic_world.errors import ValidationError


class AgentModelTests(TempWorldTestCase):
    def test_add_and_list_local_agent(self) -> None:
        agent = agents.add_agent(
            self.state,
            name="  Ada  ",
            role="  builder  ",
            capabilities=["python", " testing ", "python"],
            is_mentor=True,
        )
        self.assertEqual(agent["id"], "agent-0001")
        self.assertEqual(agent["name"], "Ada")
        self.assertEqual(agent["role"], "builder")
        self.assertEqual(agent["capabilities"], ["python", "testing"])
        self.assertTrue(agent["is_mentor"])
        self.assertEqual(agents.list_agents(self.state), [agent])
        second = agents.add_agent(self.state, name="Grace", role="reviewer")
        self.assertEqual(second["id"], "agent-0002")
        self.assertFalse(second["is_mentor"])
        self.assertEqual(
            [item["name"] for item in agents.list_agents(self.state)], ["Ada", "Grace"]
        )

    def test_duplicate_names_rejected_case_insensitively(self) -> None:
        agents.add_agent(self.state, name="Ada", role="builder")
        for duplicate in ("Ada", "ada", " ADA "):
            with self.subTest(name=duplicate):
                with self.assertRaises(ValidationError) as ctx:
                    agents.add_agent(self.state, name=duplicate, role="other")
                self.assertIn("已存在同名", str(ctx.exception))
        self.assertEqual(len(self.state["agents"]), 1)

    def test_invalid_name_or_role(self) -> None:
        for kwargs in (
            {"name": " ", "role": "builder"},
            {"name": "Ada", "role": "  "},
            {"name": 123, "role": "builder"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValidationError):
                    agents.add_agent(self.state, **kwargs)
        self.assertEqual(self.state["agents"], [])

    def test_validate_agent_record(self) -> None:
        agent = agents.add_agent(self.state, name="Ada", role="builder")
        self.assertEqual(agents.validate_agent_record(agent), [])
        broken = dict(agent)
        broken["role"] = ""
        broken["is_mentor"] = "yes"
        broken["capabilities"] = "python"
        errors = agents.validate_agent_record(broken)
        self.assertTrue(any("role" in item for item in errors))
        self.assertTrue(any("is_mentor" in item for item in errors))
        self.assertTrue(any("capabilities" in item for item in errors))


class AgentCliTests(TempWorldTestCase):
    def test_cli_agent_add_list_and_duplicate(self) -> None:
        added = run_cli(
            "agent", "add", "--name", "Grace", "--role", "reviewer",
            "--capabilities", "python,review", "--mentor", "--json", home=self.home,
        )
        self.assertEqual(added.returncode, 0, added.stderr)
        agent = parse_json(added)
        self.assertEqual(agent["id"], "agent-0001")
        self.assertEqual(agent["name"], "Grace")
        self.assertEqual(agent["role"], "reviewer")
        self.assertEqual(agent["capabilities"], ["python", "review"])
        self.assertTrue(agent["is_mentor"])

        listed = run_cli("agent", "list", "--json", home=self.home)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual([item["name"] for item in parse_json(listed)], ["Grace"])

        human = run_cli("agent", "add", "--name", "Linus", "--role", "tester", home=self.home)
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn("仅本地登记", human.stdout)
        self.assertIn("不代表创建了任何真实外部身份", human.stdout)
        human_list = run_cli("agent", "list", home=self.home)
        self.assertIn("Grace", human_list.stdout)
        self.assertIn("mentor", human_list.stdout)
        self.assertIn("Linus", human_list.stdout)

        duplicate = run_cli(
            "agent", "add", "--name", "grace", "--role", "other", home=self.home
        )
        self.assertEqual(duplicate.returncode, 1)
        self.assertIn("已存在同名", duplicate.stderr)
        self.assertEqual(len(parse_json(run_cli("agent", "list", "--json", home=self.home))), 2)

    def test_cli_empty_roster(self) -> None:
        listed = run_cli("agent", "list", home=self.home)
        self.assertEqual(listed.returncode, 0)
        self.assertIn("花名册为空", listed.stdout)
        self.assertEqual(parse_json(run_cli("agent", "list", "--json", home=self.home)), [])
        bad = run_cli("agent", "add", "--name", "X", "--role", " ", home=self.home)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("role", bad.stderr)


if __name__ == "__main__":
    unittest.main()

