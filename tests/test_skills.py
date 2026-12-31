"""技能校验测试：skill.json 字段、目录约束、SKILL.md、entry 与 CLI。"""

from __future__ import annotations

import shutil
import unittest
from pathlib import Path

from mw_test_utils import TempWorldTestCase, parse_json, run_cli, write_json, write_text

from magic_world import skills
from magic_world.skills import validate_skills


def manifest(name: str, **overrides):
    data = {
        "name": name,
        "version": "1.0.0",
        "description": "A useful local skill",
        "triggers": ["when the user asks for this task"],
        "permissions": [],
        "risk": "low",
        "entry": "run.py",
    }
    data.update(overrides)
    return data


def make_skill(
    home: Path,
    dirname: str,
    manifest_data,
    *,
    skill_md: str | None = "说明正文",
    entry_files: tuple[str, ...] = ("run.py",),
) -> Path:
    directory = home / "skills" / dirname
    directory.mkdir(parents=True, exist_ok=True)
    if isinstance(manifest_data, str):
        write_text(directory / "skill.json", manifest_data)
    else:
        write_json(directory / "skill.json", manifest_data)
    if skill_md is not None:
        write_text(directory / "SKILL.md", skill_md)
    for relative in entry_files:
        write_text(directory / relative, "# entry\n")
    return directory


class SkillValidationTests(TempWorldTestCase):
    initialize = False

    def test_missing_skills_directory_reports_zero_without_error(self) -> None:
        result = validate_skills(self.home)
        self.assertFalse(result["exists"])
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["passed"], 0)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["valid"], [])

    def test_valid_skill_passes_and_is_summarized(self) -> None:
        make_skill(
            self.home,
            "demo",
            manifest(
                "demo",
                version="1.2.0-beta.1",
                triggers=["trigger one", "trigger two"],
                permissions=["local-read"],
                risk="medium",
            ),
        )
        result = validate_skills(self.home)
        self.assertTrue(result["exists"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["passed"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["errors"], [])
        summary = result["valid"][0]
        self.assertEqual(summary["name"], "demo")
        self.assertEqual(summary["version"], "1.2.0-beta.1")
        self.assertEqual(summary["risk"], "medium")
        self.assertEqual(summary["permissions"], ["local-read"])
        self.assertEqual(summary["path"], "skills/demo")

    def test_invalid_skills_are_reported_with_errors(self) -> None:
        make_skill(self.home, "good", manifest("good"))
        make_skill(self.home, "bad-version", manifest("bad-version", version="1.0"))
        make_skill(self.home, "WrongDir", manifest("right-name"))
        make_skill(self.home, "no-triggers", manifest("no-triggers", triggers=[]))
        make_skill(self.home, "no-entry", manifest("no-entry", entry="missing.py"))
        make_skill(self.home, "empty-md", manifest("empty-md"), skill_md="   \n")
        make_skill(self.home, "bad-perms", manifest("bad-perms", permissions="all"))
        make_skill(self.home, "bad-json", "{not valid json")

        result = validate_skills(self.home)
        self.assertEqual(result["total"], 8)
        self.assertEqual(result["passed"], 1)
        self.assertEqual(result["failed"], 7)
        self.assertEqual([skill["name"] for skill in result["valid"]], ["good"])
        error_map = {group["path"]: "；".join(group["errors"]) for group in result["errors"]}
        self.assertEqual(
            set(error_map),
            {
                "bad-version",
                "WrongDir",
                "no-triggers",
                "no-entry",
                "empty-md",
                "bad-perms",
                "bad-json",
            },
        )
        self.assertIn("语义化版本", error_map["bad-version"])
        self.assertIn("必须等于 name", error_map["WrongDir"])
        self.assertIn("triggers", error_map["no-triggers"])
        self.assertIn("不存在", error_map["no-entry"])
        self.assertIn("SKILL.md 不能为空", error_map["empty-md"])
        self.assertIn("permissions 必须是列表", error_map["bad-perms"])
        self.assertIn("无法解析", error_map["bad-json"])

    def test_missing_skills_md_and_entry_escape(self) -> None:
        make_skill(self.home, "no-md", manifest("no-md"), skill_md=None)
        make_skill(self.home, "escape", manifest("escape", entry="../outside.txt"))
        write_text(self.home / "outside.txt", "outside")
        (self.home / "skills" / "escape" / "run.py").unlink()
        make_skill(
            self.home,
            "absolute",
            manifest("absolute", entry=str((self.home / "outside.txt").resolve())),
        )
        result = validate_skills(self.home)
        error_map = {group["path"]: "；".join(group["errors"]) for group in result["errors"]}
        self.assertIn("缺少 SKILL.md", error_map["no-md"])
        self.assertIn("不能指向技能目录之外", error_map["escape"])
        self.assertIn("相对路径", error_map["absolute"])

    def test_missing_required_fields_and_empty_lists(self) -> None:
        make_skill(self.home, "sparse", {"name": "sparse"})
        make_skill(self.home, "blank-triggers", manifest("blank-triggers", triggers=["  "]))
        make_skill(self.home, "bad-desc", manifest("bad-desc", description="  "))
        make_skill(self.home, "bad-risk", manifest("bad-risk", risk=""))
        make_skill(self.home, "empty-entry", manifest("empty-entry", entry=""))
        make_skill(
            self.home,
            "empty-perms",
            manifest("empty-perms", permissions=[]),
        )
        result = validate_skills(self.home)
        error_map = {group["path"]: "；".join(group["errors"]) for group in result["errors"]}
        for field in ("version", "description", "triggers", "permissions", "risk", "entry"):
            self.assertIn(f"缺少必需字段：{field}", error_map["sparse"])
        self.assertIn("triggers 的每一项", error_map["blank-triggers"])
        self.assertIn("description", error_map["bad-desc"])
        self.assertIn("risk", error_map["bad-risk"])
        self.assertIn("entry", error_map["empty-entry"])
        self.assertNotIn("empty-perms", error_map)  # permissions 可以为空列表

    def test_directory_without_skill_json_is_ignored(self) -> None:
        (self.home / "skills" / "notes-only").mkdir(parents=True)
        write_text(self.home / "skills" / "notes-only" / "SKILL.md", "only a doc")
        result = validate_skills(self.home)
        self.assertTrue(result["exists"])
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["passed"], 0)
        self.assertEqual(result["errors"], [])

    def test_utf8_bom_manifest_and_skill_md_are_accepted(self) -> None:
        # Windows PowerShell 5.x 的 UTF-8 输出带 BOM；校验器应正常读取而不是误报解析失败
        directory = self.home / "skills" / "bom-skill"
        directory.mkdir(parents=True)
        import json as _json

        (directory / "skill.json").write_bytes(
            _json.dumps(manifest("bom-skill"), ensure_ascii=False).encode("utf-8-sig")
        )
        (directory / "SKILL.md").write_bytes("带 BOM 的说明正文".encode("utf-8-sig"))
        write_text(directory / "run.py", "# entry\n")
        result = validate_skills(self.home)
        self.assertEqual(result["passed"], 1, result["errors"])
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["valid"][0]["name"], "bom-skill")

    def test_semver_pattern(self) -> None:
        valid = ["0.1.0", "1.0.0", "1.2.3-beta.1", "1.2.3+build.5", "10.20.30-rc.1+exp.sha.5114f85"]
        invalid = ["v1.0.0", "1.0", "01.0.0", "1.0.0-", "1.0.0.0", "", "1.0.a", "1.0.0-01"]
        for version in valid:
            with self.subTest(valid=version):
                self.assertIsNotNone(skills.SEMVER_PATTERN.fullmatch(version))
        for version in invalid:
            with self.subTest(invalid=version):
                self.assertIsNone(skills.SEMVER_PATTERN.fullmatch(version))


class SkillCliTests(TempWorldTestCase):
    def test_cli_without_skills_directory_exits_zero(self) -> None:
        result = run_cli("skills", "validate", "--json", home=self.home)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = parse_json(result)
        self.assertFalse(data["exists"])
        self.assertEqual(data["passed"], 0)
        human = run_cli("skills", "validate", home=self.home)
        self.assertEqual(human.returncode, 0)
        self.assertIn("通过 0 / 共 0", human.stdout)
        listed = run_cli("skills", "list", "--json", home=self.home)
        self.assertEqual(parse_json(listed), [])

    def test_cli_valid_and_invalid_skill_exit_codes(self) -> None:
        make_skill(self.home, "demo", manifest("demo"))
        ok = run_cli("skills", "validate", "--json", home=self.home)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(parse_json(ok)["passed"], 1)
        human = run_cli("skills", "validate", home=self.home)
        self.assertIn("通过 1 / 共 1", human.stdout)
        listed = parse_json(run_cli("skills", "list", "--json", home=self.home))
        self.assertEqual([item["name"] for item in listed], ["demo"])
        human_list = run_cli("skills", "list", home=self.home)
        self.assertIn("demo 1.0.0", human_list.stdout)
        self.assertIn("skills/demo", human_list.stdout)

        make_skill(self.home, "broken", manifest("broken", triggers=[]))
        failed = run_cli("skills", "validate", "--json", home=self.home)
        self.assertEqual(failed.returncode, 1)
        data = parse_json(failed)
        self.assertEqual(data["passed"], 1)
        self.assertEqual(data["failed"], 1)
        human_failed = run_cli("skills", "validate", home=self.home)
        self.assertEqual(human_failed.returncode, 1)
        self.assertIn("失败 1", human_failed.stdout)
        self.assertIn("broken", human_failed.stdout)
        listed_after = parse_json(run_cli("skills", "list", "--json", home=self.home))
        self.assertEqual([item["name"] for item in listed_after], ["demo"])
        human_list_after = run_cli("skills", "list", home=self.home)
        self.assertIn("另有 1 个技能未通过校验", human_list_after.stdout)

        shutil.rmtree(self.home / "skills" / "broken")
        recovered = run_cli("skills", "validate", home=self.home)
        self.assertEqual(recovered.returncode, 0, recovered.stdout)


if __name__ == "__main__":
    unittest.main()
