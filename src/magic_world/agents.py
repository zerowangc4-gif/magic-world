"""Agent 花名册：仅在本地登记，不创建、不声称任何真实外部身份。"""

from __future__ import annotations

from typing import Any, Iterable

from .errors import ValidationError
from .storage import is_iso_utc, utc_now_iso
from .world import clean_list, next_id


def add_agent(
    state: dict[str, Any],
    *,
    name: str,
    role: str,
    capabilities: Iterable[Any] | None = None,
    is_mentor: bool = False,
) -> dict[str, Any]:
    """登记一个本地 Agent 记录；重名（忽略大小写）会被拒绝。"""
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("agent name 不能为空字符串")
    if not isinstance(role, str) or not role.strip():
        raise ValidationError("agent role 不能为空字符串")
    clean_name = name.strip()
    clean_role = role.strip()
    for existing in state["agents"]:
        if (
            isinstance(existing, dict)
            and str(existing.get("name", "")).strip().lower() == clean_name.lower()
        ):
            raise ValidationError(
                f"已存在同名 Agent：{clean_name}（id={existing.get('id')}）"
            )
    agent: dict[str, Any] = {
        "id": next_id(state["agents"], "agent"),
        "name": clean_name,
        "role": clean_role,
        "capabilities": clean_list(capabilities),
        "is_mentor": bool(is_mentor),
        "created_at": utc_now_iso(),
    }
    state["agents"].append(agent)
    return agent


def list_agents(state: dict[str, Any]) -> list[dict[str, Any]]:
    """返回按 id 升序排列的本地 Agent 列表。"""
    return sorted(
        [agent for agent in state["agents"] if isinstance(agent, dict)],
        key=lambda agent: str(agent.get("id") or ""),
    )


def validate_agent_record(agent: Any) -> list[str]:
    """全量数据校验用：检查 Agent 必需字段与类型。"""
    errors: list[str] = []
    if not isinstance(agent, dict):
        return ["Agent 记录必须是 JSON 对象"]
    ident = agent.get("id")
    if not isinstance(ident, str) or not ident.strip():
        errors.append("缺少非空字符串字段 id")
    for field in ("name", "role"):
        value = agent.get(field)
        if field not in agent:
            errors.append(f"缺少字段 {field}")
        elif not isinstance(value, str) or not value.strip():
            errors.append(f"{field} 必须是非空字符串")
    capabilities = agent.get("capabilities")
    if "capabilities" not in agent:
        errors.append("缺少字段 capabilities")
    elif not isinstance(capabilities, list) or any(
        not isinstance(item, str) or not item.strip() for item in capabilities
    ):
        errors.append("capabilities 必须是非空字符串列表")
    if "is_mentor" not in agent:
        errors.append("缺少字段 is_mentor")
    elif not isinstance(agent["is_mentor"], bool):
        errors.append("is_mentor 必须是布尔值")
    if "created_at" not in agent:
        errors.append("缺少字段 created_at")
    elif not is_iso_utc(agent["created_at"]):
        errors.append("created_at 不是合法的带时区 ISO8601 时间")
    return errors

