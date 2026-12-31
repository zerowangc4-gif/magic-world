"""CLI 集成测试：help、--home / MAGIC_WORLD_HOME / 默认 cwd、--json 位置、入口与错误处理。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from mw_test_utils import (
    ROOT,
    SCRIPT,
    TempWorldTestCase,
    clean_env,
    parse_json,
    run_cli,
    write_text,
)

from magic_world import state_view


class HelpAndPackagingTests(TempWorldTestCase):
    initialize = False

    def test_help_lists_all_commands_and_groups(self) -> None:
        result = run_cli("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        for command in (
            "init", "audit", "tick", "status", "validate", "refresh-state",
            "policy", "opportunity", "task", "ledger", "skills", "agent", "next",
        ):
            self.assertIn(command, result.stdout)
        self.assertIn("--home", result.stdout)
        self.assertIn("MAGIC_WORLD_HOME", result.stdout)
        self.assertIn("不执行任何外部动作", result.stdout)

        groups = {
            "opportunity": ["add", "list", "validate", "score", "update"],
            "task": ["add", "list", "update", "next"],
            "ledger": ["add", "list", "summary"],
            "skills": ["validate", "list"],
            "agent": ["add", "list"],
            "policy": ["check"],
        }
        for group, subcommands in groups.items():
            with self.subTest(group=group):
                help_result = run_cli(group, "--help")
                self.assertEqual(help_result.returncode, 0, help_result.stderr)
                for subcommand in subcommands:
                    self.assertIn(subcommand, help_result.stdout)

    def test_version(self) -> None:
        result = run_cli("--version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("magic-world 0.1.0", result.stdout)

    def test_pyproject_metadata(self) -> None:
        import tomllib

        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["requires-python"], ">=3.11")
        self.assertEqual(data["project"]["dependencies"], [])
        self.assertEqual(data["project"]["scripts"]["magic-world"], "magic_world.cli:main")
        self.assertEqual(data["build-system"]["build-backend"], "setuptools.build_meta")
        self.assertEqual(data["tool"]["setuptools"]["packages"]["find"]["where"], ["src"])

    def test_scripts_entry_and_package_entry_exist(self) -> None:
        self.assertTrue(SCRIPT.is_file())
        script_text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("sys.path", script_text)
        self.assertIn("magic_world.cli", script_text)
        self.assertTrue((ROOT / "src" / "magic_world" / "__main__.py").is_file())
        self.assertTrue((ROOT / "src" / "magic_world" / "cli.py").is_file())


class HomeResolutionTests(TempWorldTestCase):
    initialize = False

    def test_home_option_before_and_after_subcommands(self) -> None:
        first = self.base / "home-one"
        second = self.base / "home-two"
        r1 = run_cli("--home", str(first), "init")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertTrue((first / "var" / "world.json").is_file())
        r2 = run_cli("init", "--home", str(second))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertTrue((second / "var" / "world.json").is_file())
        r3 = run_cli("status", "--home", str(first), "--json")
        data = parse_json(r3)
        self.assertEqual(data["home"], str(first.resolve()))
        self.assertTrue(data["initialized"])
        r4 = run_cli("task", "--home", str(first), "list", "--json")
        self.assertEqual(parse_json(r4), [])
        r5 = run_cli("opportunity", "list", "--home", str(first), "--json")
        self.assertEqual(parse_json(r5), [])

    def test_env_home_and_cli_home_precedence(self) -> None:
        env_home = self.base / "env-home"
        cli_home = self.base / "cli-home"
        r1 = run_cli("init", "--json", env_extra={"MAGIC_WORLD_HOME": str(env_home)})
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(parse_json(r1)["home"], str(env_home.resolve()))
        self.assertTrue((env_home / "var" / "world.json").is_file())

        r2 = run_cli(
            "init", "--json", home=cli_home, env_extra={"MAGIC_WORLD_HOME": str(env_home)}
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(parse_json(r2)["home"], str(cli_home.resolve()))
        self.assertTrue((cli_home / "var" / "world.json").is_file())

        r3 = run_cli(
            "status", "--json", home=cli_home, env_extra={"MAGIC_WORLD_HOME": str(env_home)}
        )
        self.assertEqual(parse_json(r3)["home"], str(cli_home.resolve()))
        r4 = run_cli("status", "--json", env_extra={"MAGIC_WORLD_HOME": str(env_home)})
        self.assertEqual(parse_json(r4)["home"], str(env_home.resolve()))

    def test_default_home_is_current_working_directory(self) -> None:
        cwd_home = self.base / "cwd-home"
        cwd_home.mkdir()
        result = run_cli("init", "--json", cwd=cwd_home)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = parse_json(result)
        self.assertTrue(data["created"])
        self.assertEqual(data["home"], str(cwd_home.resolve()))
        self.assertTrue((cwd_home / "var" / "world.json").is_file())
        status = run_cli("status", "--json", cwd=cwd_home)
        self.assertEqual(parse_json(status)["home"], str(cwd_home.resolve()))

    def test_json_flag_positions(self) -> None:
        run_cli("init", home=self.home)
        for args in (
            ("--json", "status"),
            ("status", "--json"),
        ):
            result = run_cli(*args, home=self.home)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(parse_json(result)["initialized"])
        for args in (
            ("task", "--json", "list"),
            ("task", "list", "--json"),
            ("--json", "task", "list"),
        ):
            result = run_cli(*args, home=self.home)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(parse_json(result), [])

    def test_module_and_script_entry_points_work_without_installation(self) -> None:
        module_help = run_cli("--help", use_module=True)
        self.assertEqual(module_help.returncode, 0, module_help.stderr)
        self.assertIn("magic-world", module_help.stdout)
        module_world = self.base / "module-world"
        created = run_cli("init", "--json", home=module_world, use_module=True)
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertTrue(parse_json(created)["created"])
        self.assertTrue((module_world / "var" / "world.json").is_file())

        script_world = self.base / "script-world"
        work = self.base / "script-cwd"
        work.mkdir()
        result = run_cli(
            "init", "--json", home=script_world, cwd=work,
            env_extra={"PYTHONPATH": None}, use_src_pythonpath=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(parse_json(result)["created"])
        self.assertTrue((script_world / "var" / "world.json").is_file())
        # 默认 cwd 下不应产生任何文件（因为显式给了 --home）
        self.assertEqual(list(work.iterdir()), [])


class ErrorHandlingTests(TempWorldTestCase):
    def test_bad_usage_exits_two(self) -> None:
        cases = [
            ("bogus",),
            ("policy", "check"),
            ("task", "add"),
            (
                "ledger", "add", "--kind", "external-revenue",
                "--amount-minor", "not-an-int", "--currency", "CNY",
            ),
        ]
        for args in cases:
            with self.subTest(args=args):
                result = run_cli(*args)
                self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))

    def test_user_facing_errors_exit_one_on_stderr_without_touching_state(self) -> None:
        cases = [
            (("opportunity", "update", "opp-9999", "--title", "X"), "未找到机会"),
            (("task", "update", "task-9999", "--status", "done"), "未找到任务"),
            (
                ("ledger", "add", "--kind", "external-revenue", "--amount-minor", "-5", "--currency", "CNY"),
                "必须为正整数",
            ),
            (
                ("task", "add", "--title", "T", "--opportunity-id", "opp-9999"),
                "opportunity_id 不存在",
            ),
            (("opportunity", "add", "--title", "X", "--impact", "11"), "1-10"),
            (
                ("ledger", "add", "--kind", "external-revenue", "--amount-minor", "100", "--currency", "CNY", "--verified"),
                "evidence",
            ),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                result = run_cli(*args, home=self.home)
                self.assertEqual(result.returncode, 1, (result.stdout, result.stderr))
                self.assertIn(expected, result.stderr)
                self.assertEqual(result.stdout.strip(), "")
        checked = run_cli("validate", "--json", home=self.home)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        data = parse_json(checked)
        self.assertTrue(data["valid"], data["errors"])
        self.assertEqual(
            data["counts"],
            {"opportunities": 0, "tasks": 0, "agents": 0, "ledger": 0},
        )

    def test_uninitialized_write_commands_fail_cleanly(self) -> None:
        world, path = self.new_world("never-initialized")
        for args in (
            ("audit",),
            ("opportunity", "add", "--title", "X"),
            ("task", "add", "--title", "X"),
            ("ledger", "summary", "--json"),
            ("agent", "add", "--name", "A", "--role", "r"),
            ("refresh-state",),
        ):
            with self.subTest(args=args):
                result = run_cli(*args, home=path)
                self.assertEqual(result.returncode, 1, (result.stdout, result.stderr))
                self.assertIn("尚未初始化", result.stderr)
        self.assertFalse(world.world_path.exists())
        self.assertFalse(world.var_dir.exists())
        # 只读校验类命令给出非零/明确结果但不落盘
        validate_result = run_cli("validate", "--json", home=path)
        self.assertEqual(validate_result.returncode, 1)
        self.assertFalse(parse_json(validate_result)["valid"])
        self.assertFalse(world.var_dir.exists())

    def test_cli_home_pointing_to_file_is_clean_error(self) -> None:
        file_home = self.base / "file-home"
        file_home.write_text("x", encoding="utf-8")
        result = run_cli("init", home=file_home)
        self.assertEqual(result.returncode, 1)
        self.assertIn("不是目录", result.stderr)
        self.assertEqual(file_home.read_text(encoding="utf-8"), "x")


class RefreshStateCliTests(TempWorldTestCase):
    def test_refresh_state_cli_json_contract(self) -> None:
        write_text(
            self.home / "STATE.md",
            "# 手写\n\n保留\r\n"
            + state_view.STATE_START
            + "\r\nold\r\n"
            + state_view.STATE_END
            + "\r\n\r\n尾部保留\n",
        )
        result = run_cli("refresh-state", "--json", home=self.home)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = parse_json(result)
        self.assertEqual(data["mode"], "updated")
        self.assertEqual(data["target_kind"], "state_md")
        self.assertEqual(data["cycle"], 0)
        self.assertEqual(data["sample_source"], "live")
        self.assertIn("STATE.md", data["target"])
        text = (self.home / "STATE.md").read_text(encoding="utf-8")
        self.assertIn("# 手写", text)
        self.assertIn("尾部保留", text)
        self.assertNotIn("old", text)
        self.assertIn("尚未验证任何外部收入", text)


if __name__ == "__main__":
    unittest.main()
