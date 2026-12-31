"""任务模型：add / list / update / next 与自动维护任务生成。

``next`` 只返回策略允许且未阻塞（status 为 open/in_progress）的最高优先级任务。
排序：priority 降序，其次 created_at 升序，最后 id 升序。
"""

from __future__ import annotations

import math
from typing import Any, Iterable

from . import ledger, policy
from .errors import NotFoundError, ValidationError
from .opportunities import normalize_authorizations
from .storage import is_iso_utc, utc_now_iso
from .world import clean_list, next_id

TASK_STATUSES = ("open", "in_progress", "blocked", "done")
SELECTABLE_STATUSES = ("open", "in_progress")
ACTIVE_RELATED_STATUSES = ("open", "in_progress", "blocked")
RISK_LEVELS = ("low", "medium", "high")
TASK_TEXT_FIELDS = ("title", "description", "owner", "opportunity_id", "note")
TASK_LIST_FIELDS = ("acceptance_criteria", "required_authorizations", "artifact_paths")
DEFAULT_PRIORITY = 50.0

REVENUE_TASK_ORIGIN = "revenue-validation"
EXPLORATION_TASK_ORIGIN = "opportunity-exploration"
REVENUE_TASK_TITLE = "验证真实收入渠道并写明授权门槛"
REVENUE_TASK_DESCRIPTION = (
    "当前账本中没有已验证的外部收入。请调研并验证至少一个真实、合法的收入渠道："
    "只做只读公开调研与本地材料整理，记录可核查证据、目标用户、分发方式与授权门槛。"
    "不得创建外部账户、发起资金交易、对外发布或作出承诺；需要这些动作时，"
    "先在任务或报告中写明待授权事项。"
)
REVENUE_TASK_CRITERIA = [
    "至少记录一个候选收入渠道、其目标用户与可核查的真实证据（来源链接或本地文件）",
    "写明该渠道所需的外部动作及对应授权门槛（如 real-money、external-account、external-publish、external-commit）",
    "未进行任何未授权的外部账户、资金、发布或承诺操作",
]
EXPLORATION_TASK_TITLE = "提出并验证下一个机会"
EXPLORATION_TASK_DESCRIPTION = (
    "当前没有可执行的下一任务。请阅读 MISSION.md 与 STATE.md，审计资源与账本，"
    "提出至少一个有真实证据支撑的新机会，并通过 opportunity validate 完成校验；"
    "不得虚构证据、收入或外部身份。"
)
EXPLORATION_TASK_CRITERIA = [
    "新增至少一个机会，包含目标用户、价值主张、分发方式、收入模式与至少一条可核查证据",
    "该机会通过 opportunity validate 校验（失败则如实记录缺失项）",
    "更新相关报告与 NEXT_ACTION.md，写明下一步与任何待授权事项",
]


def _text(value: Any, field: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是字符串")
    return value.strip()


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是字符串或空")
    text = value.strip()
    return text or None


def _check_priority(value: Any) -> float:
    if isinstance(value, bool):
        raise ValidationError("priority 必须是数字")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"priority 必须是数字（收到 {value!r}）") from exc
    if not math.isfinite(number):
        raise ValidationError("priority 必须是有限数字（不能为 NaN 或无穷大）")
    return number


def _string_list(values: Any, field: str) -> list[str]:
    if values is None:
        return []
    if isinstance(values, (str, bytes)) or not isinstance(values, (list, tuple)):
        raise ValidationError(f"{field} 必须是字符串列表")
    if any(not isinstance(item, str) for item in values):
        raise ValidationError(f"{field} 必须是字符串列表")
    return clean_list(values)


def _check_opportunity_reference(state: dict[str, Any], opportunity_id: str) -> str:
    if not opportunity_id:
        return ""
    for opportunity in state.get("opportunities", []):
        if isinstance(opportunity, dict) and opportunity.get("id") == opportunity_id:
            return opportunity_id
    raise ValidationError(f"opportunity_id 不存在：{opportunity_id}")


def get_task(state: dict[str, Any], task_id: str) -> dict[str, Any]:
    """按 ID 查找任务；不存在时抛出 NotFoundError。"""
    for task in state["tasks"]:
        if isinstance(task, dict) and task.get("id") == task_id:
            return task
    raise NotFoundError(f"未找到任务：{task_id}")


def add_task(
    state: dict[str, Any],
    *,
    title: str,
    description: str = "",
    acceptance_criteria: Iterable[Any] | None = None,
    priority: float = DEFAULT_PRIORITY,
    status: str = "open",
    owner: str = "",
    opportunity_id: str = "",
    risk_level: str = "low",
    required_authorizations: Iterable[Any] | None = None,
    artifact_paths: Iterable[Any] | None = None,
    note: str = "",
    authorization_ref: str | None = None,
    origin: str | None = None,
) -> dict[str, Any]:
    """新增任务（不负责保存 world.json）。"""
    clean_title = _text(title, "title")
    if not clean_title:
        raise ValidationError("任务标题（title）不能为空")
    if status not in TASK_STATUSES:
        raise ValidationError(f"未知任务状态：{status!r}；允许：{', '.join(TASK_STATUSES)}")
    if risk_level not in RISK_LEVELS:
        raise ValidationError(f"未知风险级别：{risk_level!r}；允许：{', '.join(RISK_LEVELS)}")
    criteria = _string_list(acceptance_criteria, "acceptance_criteria")
    paths = _string_list(artifact_paths, "artifact_paths")
    if required_authorizations is not None and (
        isinstance(required_authorizations, (str, bytes))
        or not isinstance(required_authorizations, (list, tuple, set, frozenset))
    ):
        required_authorizations = list(required_authorizations)
    auths = normalize_authorizations(required_authorizations)
    opp_ref = _check_opportunity_reference(state, _text(opportunity_id, "opportunity_id"))
    now = utc_now_iso()
    task: dict[str, Any] = {
        "id": next_id(state["tasks"], "task"),
        "title": clean_title,
        "description": _text(description, "description"),
        "acceptance_criteria": criteria,
        "priority": _check_priority(priority),
        "status": status,
        "owner": _text(owner, "owner"),
        "opportunity_id": opp_ref,
        "risk_level": risk_level,
        "required_authorizations": auths,
        "artifact_paths": paths,
        "note": _text(note, "note"),
        "authorization_ref": _optional_text(authorization_ref, "authorization_ref"),
        "origin": _optional_text(origin, "origin"),
        "created_at": now,
        "updated_at": now,
    }
    state["tasks"].append(task)
    return task


def update_task(
    state: dict[str, Any], task_id: str, changes: dict[str, Any]
) -> dict[str, Any]:
    """按字段更新任务；只接受白名单字段，校验通过后才写回原对象。"""
    task = get_task(state, task_id)
    allowed = {"title", "authorization_ref"} | set(TASK_TEXT_FIELDS[1:]) | set(
        TASK_LIST_FIELDS
    ) | {"priority", "status", "risk_level"}
    unknown = sorted(set(changes) - allowed)
    if unknown:
        raise ValidationError(f"不支持更新的任务字段：{', '.join(unknown)}")
    if not changes:
        raise ValidationError("未提供任何要更新的字段")
    updated = dict(task)
    for key, value in changes.items():
        if key == "title":
            text = _text(value, "title")
            if not text:
                raise ValidationError("任务标题（title）不能为空")
            updated[key] = text
        elif key in ("description", "owner", "note"):
            updated[key] = _text(value, key)
        elif key == "opportunity_id":
            updated[key] = _check_opportunity_reference(
                state, _text(value, "opportunity_id")
            )
        elif key == "priority":
            updated[key] = _check_priority(value)
        elif key == "status":
            if value not in TASK_STATUSES:
                raise ValidationError(
                    f"未知任务状态：{value!r}；允许：{', '.join(TASK_STATUSES)}"
                )
            updated[key] = value
        elif key == "risk_level":
            if value not in RISK_LEVELS:
                raise ValidationError(
                    f"未知风险级别：{value!r}；允许：{', '.join(RISK_LEVELS)}"
                )
            updated[key] = value
        elif key == "acceptance_criteria":
            updated[key] = _string_list(value, "acceptance_criteria")
        elif key == "artifact_paths":
            updated[key] = _string_list(value, "artifact_paths")
        elif key == "required_authorizations":
            updated[key] = normalize_authorizations(value)
        elif key == "authorization_ref":
            updated[key] = _optional_text(value, "authorization_ref")
    updated["updated_at"] = utc_now_iso()
    task.clear()
    task.update(updated)
    return task


def task_sort_key(task: dict[str, Any]) -> tuple[Any, ...]:
    """任务排序键：优先级降序，其次创建时间与 ID 升序。"""
    return (
        -float(task.get("priority", 0.0)),
        str(task.get("created_at") or ""),
        str(task.get("id") or ""),
    )


def sort_tasks(task_items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """按优先级降序（tie-breaker：created_at、id 升序）排序任务。"""
    return sorted(
        [task for task in task_items if isinstance(task, dict)], key=task_sort_key
    )


def list_tasks(
    state: dict[str, Any], status: str | None = None, owner: str | None = None
) -> list[dict[str, Any]]:
    """列出任务（可按 status / owner 过滤），按优先级降序排序。"""
    if status is not None and status not in TASK_STATUSES:
        raise ValidationError(f"未知任务状态：{status!r}；允许：{', '.join(TASK_STATUSES)}")
    items = []
    for task in state["tasks"]:
        if not isinstance(task, dict):
            continue
        if status is not None and task.get("status") != status:
            continue
        if owner is not None and task.get("owner") != owner:
            continue
        items.append(task)
    return sort_tasks(items)


def evaluate_task_policy(
    task: dict[str, Any], authorization_ref: str | None = None
) -> dict[str, Any]:
    """评估任务所需授权是否满足。

    生效的 authorization_ref：任务自身记录的非空值优先，其次调用方传入的非空值。
    """
    stored_ref = _optional_text(task.get("authorization_ref"), "authorization_ref")
    caller_ref = (
        authorization_ref.strip()
        if isinstance(authorization_ref, str) and authorization_ref.strip()
        else None
    )
    effective = stored_ref or caller_ref
    checks = [
        policy.evaluate(action, effective)
        for action in (task.get("required_authorizations") or [])
    ]
    blocked_by = [check["action"] for check in checks if not check["allowed"]]
    return {
        "eligible": not blocked_by,
        "effective_authorization_ref": effective,
        "blocked_by": blocked_by,
        "checks": checks,
    }


def analyze_next_task(
    state: dict[str, Any], authorization_ref: str | None = None
) -> dict[str, Any]:
    """返回下一任务选择结果：selected / policy / skipped（全部被策略阻塞的候选）。"""
    eligible: list[tuple[dict[str, Any], dict[str, Any]]] = []
    skipped: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for task in sort_tasks(state.get("tasks", [])):
        if task.get("status") not in SELECTABLE_STATUSES:
            continue
        evaluation = evaluate_task_policy(task, authorization_ref)
        if evaluation["eligible"]:
            eligible.append((task, evaluation))
        else:
            skipped.append((task, evaluation))
    selected = eligible[0] if eligible else None
    return {
        "selected": selected[0] if selected else None,
        "policy": selected[1] if selected else None,
        "skipped": skipped,
    }


def select_next_task(
    state: dict[str, Any], authorization_ref: str | None = None
) -> dict[str, Any] | None:
    """返回策略允许且未阻塞的最高优先级 open/in_progress 任务，没有则返回 None。"""
    return analyze_next_task(state, authorization_ref)["selected"]


def _is_active_related(task: Any) -> bool:
    return isinstance(task, dict) and task.get("status") in ACTIVE_RELATED_STATUSES


def _is_revenue_task(task: Any) -> bool:
    if not isinstance(task, dict):
        return False
    if task.get("origin") == REVENUE_TASK_ORIGIN:
        return True
    title = str(task.get("title") or "")
    return (
        title == REVENUE_TASK_TITLE
        or "验证真实收入渠道" in title
        or ("收入渠道" in title and "授权" in title)
    )


def _is_exploration_task(task: Any) -> bool:
    if not isinstance(task, dict):
        return False
    if task.get("origin") == EXPLORATION_TASK_ORIGIN:
        return True
    return "提出并验证下一个机会" in str(task.get("title") or "")


def ensure_maintenance_tasks(
    state: dict[str, Any], *, authorization_ref: str | None = None
) -> list[dict[str, Any]]:
    """按需生成维护任务并返回新建任务列表（不负责保存 world.json）。

    1. 无已验证外部收入且无相关开放任务（open/in_progress/blocked）时，
       生成“验证真实收入渠道并写明授权门槛”任务。
    2. 若仍没有可执行的下一任务且不存在相关开放探索任务，生成
       “提出并验证下一个机会”的探索任务，避免空转。
    """
    created: list[dict[str, Any]] = []
    tasks_list = state.setdefault("tasks", [])
    has_verified = ledger.has_verified_external_revenue(state.get("ledger", []))
    has_revenue_task = any(
        _is_active_related(task) and _is_revenue_task(task) for task in tasks_list
    )
    if not has_verified and not has_revenue_task:
        created.append(
            add_task(
                state,
                title=REVENUE_TASK_TITLE,
                description=REVENUE_TASK_DESCRIPTION,
                acceptance_criteria=list(REVENUE_TASK_CRITERIA),
                priority=60.0,
                status="open",
                risk_level="low",
                required_authorizations=["network-read"],
                note="由 tick 自动生成的维护任务：当前没有已验证外部收入。",
                origin=REVENUE_TASK_ORIGIN,
            )
        )
    analysis = analyze_next_task(state, authorization_ref)
    has_exploration_task = any(
        _is_active_related(task) and _is_exploration_task(task) for task in tasks_list
    )
    if analysis["selected"] is None and not has_exploration_task:
        created.append(
            add_task(
                state,
                title=EXPLORATION_TASK_TITLE,
                description=EXPLORATION_TASK_DESCRIPTION,
                acceptance_criteria=list(EXPLORATION_TASK_CRITERIA),
                priority=30.0,
                status="open",
                risk_level="low",
                required_authorizations=[],
                note="由 tick 自动生成的探索任务：当前没有可执行的下一任务。",
                origin=EXPLORATION_TASK_ORIGIN,
            )
        )
    return created


def validate_task_record(
    task: Any, *, opportunity_ids: set[str] | None = None
) -> list[str]:
    """全量数据校验用：检查任务字段、类型、状态合理性与机会引用。"""
    errors: list[str] = []
    if not isinstance(task, dict):
        return ["任务记录必须是 JSON 对象"]
    ident = task.get("id")
    if not isinstance(ident, str) or not ident.strip():
        errors.append("缺少非空字符串字段 id")
    for field in TASK_TEXT_FIELDS:
        if field not in task:
            errors.append(f"缺少字段 {field}")
        elif not isinstance(task[field], str):
            errors.append(f"字段 {field} 必须是字符串")
    if isinstance(task.get("title"), str) and not task["title"].strip():
        errors.append("title 不能为空")
    if "priority" not in task:
        errors.append("缺少字段 priority")
    else:
        value = task["priority"]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            errors.append("priority 必须是有限数字")
    if "status" not in task:
        errors.append("缺少字段 status")
    elif task["status"] not in TASK_STATUSES:
        errors.append(f"未知任务状态：{task['status']!r}")
    if "risk_level" not in task:
        errors.append("缺少字段 risk_level")
    elif task["risk_level"] not in RISK_LEVELS:
        errors.append(f"未知风险级别：{task['risk_level']!r}")
    for field in ("acceptance_criteria", "artifact_paths"):
        if field not in task:
            errors.append(f"缺少字段 {field}")
        elif not isinstance(task[field], list) or any(
            not isinstance(item, str) or not item.strip() for item in task[field]
        ):
            errors.append(f"{field} 必须是非空字符串列表")
    if "required_authorizations" not in task:
        errors.append("缺少字段 required_authorizations")
    elif not isinstance(task["required_authorizations"], list) or any(
        not isinstance(item, str) for item in task["required_authorizations"]
    ):
        errors.append("required_authorizations 必须是字符串列表")
    else:
        for action in task["required_authorizations"]:
            if action not in policy.ACTIONS:
                errors.append(f"required_authorizations 含未知动作：{action}")
    for field in ("created_at", "updated_at"):
        if field not in task:
            errors.append(f"缺少字段 {field}")
        elif not is_iso_utc(task[field]):
            errors.append(f"{field} 不是合法的带时区 ISO8601 时间")
    if "authorization_ref" in task and task["authorization_ref"] is not None:
        if not isinstance(task["authorization_ref"], str):
            errors.append("authorization_ref 必须是字符串或 null")
    if "origin" in task and task["origin"] is not None:
        if not isinstance(task["origin"], str):
            errors.append("origin 必须是字符串或 null")
    opp_id = task.get("opportunity_id")
    if isinstance(opp_id, str) and opp_id and opportunity_ids is not None:
        if opp_id not in opportunity_ids:
            errors.append(f"opportunity_id 引用了不存在的机会：{opp_id}")
    return errors

