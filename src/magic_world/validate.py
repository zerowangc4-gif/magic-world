"""全量数据校验：schema、重复 ID、账本不变量、状态合理性与必需字段。"""

from __future__ import annotations

from typing import Any

from . import agents as agents_module
from . import ledger, opportunities, tasks as task_model
from .storage import is_iso_utc, read_json, read_jsonl_records
from .world import SCHEMA_VERSION, World


def validate_state(state: Any) -> dict[str, Any]:
    """校验内存中的世界状态（world.json 内容）。"""
    errors: list[str] = []
    warnings: list[str] = []
    counts: dict[str, int] = {
        "opportunities": 0,
        "tasks": 0,
        "agents": 0,
        "ledger": 0,
    }
    if not isinstance(state, dict):
        return {
            "valid": False,
            "errors": ["world.json 顶层必须是 JSON 对象"],
            "warnings": [],
            "counts": counts,
        }

    version = state.get("schema_version")
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        errors.append(f"schema_version 必须为 {SCHEMA_VERSION}（实际：{version!r}）")

    def list_section(key: str) -> list[Any] | None:
        if key not in state:
            errors.append(f"缺少顶层字段 {key}")
            return None
        value = state[key]
        if not isinstance(value, list):
            errors.append(f"顶层字段 {key} 必须是列表")
            return None
        return value

    opps = list_section("opportunities")
    tasks = list_section("tasks")
    agents = list_section("agents")
    entries = list_section("ledger")

    meta = state.get("meta")
    if "meta" not in state:
        errors.append("缺少顶层字段 meta")
        meta = None
    elif not isinstance(meta, dict):
        errors.append("顶层字段 meta 必须是对象")
        meta = None
    if meta is not None:
        cycle = meta.get("cycle")
        if "cycle" not in meta:
            errors.append("meta 缺少 cycle")
        elif isinstance(cycle, bool) or not isinstance(cycle, int) or cycle < 0:
            errors.append("meta.cycle 必须是非负整数")
        if "last_tick" not in meta:
            errors.append("meta 缺少 last_tick")
        else:
            last_tick = meta.get("last_tick")
            if last_tick is not None and not is_iso_utc(last_tick):
                errors.append("meta.last_tick 必须为 null 或带时区的 ISO8601 时间")
        for key in ("last_audit", "created_at", "updated_at"):
            if key in meta and meta[key] is not None and not is_iso_utc(meta[key]):
                errors.append(f"meta.{key} 必须为 null 或带时区的 ISO8601 时间")
        if (
            isinstance(cycle, int)
            and not isinstance(cycle, bool)
            and cycle > 0
            and meta.get("last_tick") is None
        ):
            warnings.append("meta.cycle 大于 0 但 last_tick 为空")

    opportunity_ids: set[str] = set()
    if opps is not None:
        counts["opportunities"] = len(opps)
        for index, opportunity in enumerate(opps):
            if not isinstance(opportunity, dict):
                errors.append(f"opportunities[{index}] 必须是 JSON 对象")
                continue
            loc = f"opportunities[{index}] ({opportunity.get('id', '?')})"
            for message in opportunities.validate_opportunity_record(opportunity):
                errors.append(f"{loc}: {message}")
            ident = opportunity.get("id")
            if isinstance(ident, str) and ident:
                if ident in opportunity_ids:
                    errors.append(f"{loc}: 重复的机会 ID：{ident}")
                opportunity_ids.add(ident)

    task_ids: set[str] = set()
    if tasks is not None:
        counts["tasks"] = len(tasks)
        for index, task in enumerate(tasks):
            if not isinstance(task, dict):
                errors.append(f"tasks[{index}] 必须是 JSON 对象")
                continue
            loc = f"tasks[{index}] ({task.get('id', '?')})"
            for message in task_model.validate_task_record(
                task, opportunity_ids=opportunity_ids
            ):
                errors.append(f"{loc}: {message}")
            ident = task.get("id")
            if isinstance(ident, str) and ident:
                if ident in task_ids:
                    errors.append(f"{loc}: 重复的任务 ID：{ident}")
                task_ids.add(ident)

    agent_ids: set[str] = set()
    agent_names: set[str] = set()
    if agents is not None:
        counts["agents"] = len(agents)
        for index, agent in enumerate(agents):
            if not isinstance(agent, dict):
                errors.append(f"agents[{index}] 必须是 JSON 对象")
                continue
            loc = f"agents[{index}] ({agent.get('id', '?')})"
            for message in agents_module.validate_agent_record(agent):
                errors.append(f"{loc}: {message}")
            ident = agent.get("id")
            if isinstance(ident, str) and ident:
                if ident in agent_ids:
                    errors.append(f"{loc}: 重复的 Agent ID：{ident}")
                agent_ids.add(ident)
            name = agent.get("name")
            if isinstance(name, str) and name.strip():
                key = name.strip().lower()
                if key in agent_names:
                    errors.append(f"{loc}: 重复的 Agent 名称：{name.strip()}")
                agent_names.add(key)

    ledger_ids: set[str] = set()
    if entries is not None:
        counts["ledger"] = len(entries)
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                errors.append(f"ledger[{index}] 必须是 JSON 对象")
                continue
            loc = f"ledger[{index}] ({entry.get('id', '?')})"
            for message in ledger.validate_ledger_record(entry):
                errors.append(f"{loc}: {message}")
            ident = entry.get("id")
            if isinstance(ident, str) and ident:
                if ident in ledger_ids:
                    errors.append(f"{loc}: 重复的账本 ID：{ident}")
                ledger_ids.add(ident)

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "counts": counts,
    }


def validate_world(world: World) -> dict[str, Any]:
    """校验 world.json、journal.jsonl、resource_samples.jsonl 与 token_samples.jsonl（缺失视为通过）。"""
    if not world.world_path.exists():
        return {
            "valid": False,
            "errors": [f"未找到 {world.world_path}：世界尚未初始化"],
            "warnings": [],
            "counts": {"opportunities": 0, "tasks": 0, "agents": 0, "ledger": 0},
        }
    try:
        state = read_json(world.world_path)
    except (OSError, ValueError) as exc:
        return {
            "valid": False,
            "errors": [f"world.json 无法解析：{exc}"],
            "warnings": [],
            "counts": {"opportunities": 0, "tasks": 0, "agents": 0, "ledger": 0},
        }
    result = validate_state(state)
    errors = list(result["errors"])
    warnings = list(result["warnings"])
    for path in (world.journal_path, world.resource_samples_path, world.token_samples_path):
        if path.exists():
            _records, jsonl_errors = read_jsonl_records(path)
            errors.extend(jsonl_errors)
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "counts": result["counts"],
    }
