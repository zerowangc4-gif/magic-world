"""公共技能校验：扫描 <home>/skills/*/skill.json 与其目录内容。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

# SemVer 2.0.0 官方正则（编号版本 + 可选预发布/构建元数据）。
SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
REQUIRED_FIELDS = (
    "name",
    "version",
    "description",
    "triggers",
    "permissions",
    "risk",
    "entry",
)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_skill_directory(skill_dir: Path) -> dict[str, Any]:
    """校验单个技能目录；返回 valid、errors 与合法时的 skill 摘要。"""
    skill_dir = Path(skill_dir)
    manifest = skill_dir / "skill.json"
    relative_name = skill_dir.name
    try:
        # utf-8-sig：兼容 Windows PowerShell 5.x / 记事本带 BOM 的 UTF-8 文件
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {
            "path": relative_name,
            "directory": str(skill_dir),
            "valid": False,
            "errors": [f"skill.json 无法解析：{exc}"],
            "skill": None,
        }
    if not isinstance(data, dict):
        return {
            "path": relative_name,
            "directory": str(skill_dir),
            "valid": False,
            "errors": ["skill.json 顶层必须是 JSON 对象"],
            "skill": None,
        }

    errors: list[str] = []
    for field in REQUIRED_FIELDS:
        if field not in data:
            errors.append(f"缺少必需字段：{field}")

    name = data.get("name")
    if "name" in data:
        if not _nonempty_str(name):
            errors.append("name 必须是非空字符串")
        elif name != skill_dir.name:
            errors.append(
                f"目录名 {skill_dir.name!r} 必须等于 name {name!r}"
            )

    version = data.get("version")
    if "version" in data:
        if not isinstance(version, str) or not SEMVER_PATTERN.fullmatch(version):
            errors.append(
                "version 必须是语义化版本（MAJOR.MINOR.PATCH，如 1.0.0 或 1.2.0-beta.1）"
            )

    description = data.get("description")
    if "description" in data and not _nonempty_str(description):
        errors.append("description 必须是非空字符串")

    triggers = data.get("triggers")
    if "triggers" in data:
        if not isinstance(triggers, list) or not triggers:
            errors.append("triggers 必须是非空列表")
        elif any(not _nonempty_str(item) for item in triggers):
            errors.append("triggers 的每一项都必须是非空字符串")

    permissions = data.get("permissions")
    if "permissions" in data:
        if not isinstance(permissions, list):
            errors.append("permissions 必须是列表（可以为空列表）")
        elif any(not _nonempty_str(item) for item in permissions):
            errors.append("permissions 的每一项都必须是非空字符串")

    risk = data.get("risk")
    if "risk" in data and not _nonempty_str(risk):
        errors.append("risk 必须是非空字符串")

    entry = data.get("entry")
    if "entry" in data:
        if not _nonempty_str(entry):
            errors.append("entry 必须是非空字符串")
        else:
            entry_path = Path(entry)
            if entry_path.is_absolute():
                errors.append("entry 必须是技能目录内的相对路径")
            else:
                try:
                    resolved_dir = skill_dir.resolve()
                    resolved_entry = (skill_dir / entry_path).resolve()
                    resolved_entry.relative_to(resolved_dir)
                except (OSError, ValueError):
                    errors.append("entry 不能指向技能目录之外")
                else:
                    if not resolved_entry.exists():
                        errors.append(f"entry 指向的文件不存在：{entry}")
                    elif not resolved_entry.is_file():
                        errors.append(f"entry 必须是文件：{entry}")

    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        errors.append("缺少 SKILL.md")
    else:
        try:
            if not skill_md.read_text(encoding="utf-8-sig").strip():
                errors.append("SKILL.md 不能为空")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"无法读取 SKILL.md：{exc}")

    valid = not errors
    summary: dict[str, Any] | None = None
    if valid:
        summary = {
            "name": name,
            "version": version,
            "description": description.strip(),
            "triggers": list(triggers),
            "permissions": list(permissions),
            "risk": risk.strip(),
            "entry": entry,
            "path": f"skills/{skill_dir.name}",
        }
    return {
        "path": relative_name,
        "directory": str(skill_dir),
        "valid": valid,
        "errors": errors,
        "skill": summary,
    }


def scan_skills(skills_dir: Path) -> dict[str, Any]:
    """扫描 skills_dir 下所有包含 skill.json 的直接子目录。"""
    skills_dir = Path(skills_dir)
    exists = skills_dir.is_dir()
    reports: list[dict[str, Any]] = []
    if exists:
        try:
            directories = sorted(
                [path for path in skills_dir.iterdir() if path.is_dir()],
                key=lambda path: path.name.lower(),
            )
        except OSError:
            directories = []
        for directory in directories:
            if (directory / "skill.json").is_file():
                reports.append(validate_skill_directory(directory))
    valid = [report["skill"] for report in reports if report["valid"]]
    invalid = [report for report in reports if not report["valid"]]
    return {
        "skills_dir": str(skills_dir),
        "exists": exists,
        "total": len(reports),
        "passed": len(valid),
        "failed": len(invalid),
        "valid": valid,
        "errors": [
            {"path": report["path"], "errors": report["errors"]} for report in invalid
        ],
    }


def validate_skills(home: Path) -> dict[str, Any]:
    """校验 <home>/skills；目录不存在时通过数量为 0 且不报错。"""
    return scan_skills(Path(home) / "skills")
