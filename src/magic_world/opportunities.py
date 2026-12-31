"""机会模型：add / list / validate / score / update。

透明度评分（输入均为 1-10 的整数）：

    value = 0.4*impact + 0.25*reach + 0.2*confidence + 0.15*fit
    priority = round(value*(11-effort)/10, 2)
"""

from __future__ import annotations

import copy
from typing import Any, Iterable

from . import policy
from .errors import NotFoundError, ValidationError
from .storage import is_iso_utc, utc_now_iso
from .world import clean_list, next_id

STAGES = ("inbox", "validated", "active", "shipped", "paused", "rejected", "archived")
VALIDATED_STAGES = ("validated", "active", "shipped")
SCORE_FIELDS = ("impact", "reach", "confidence", "effort", "fit")
TEXT_FIELDS = ("title", "thesis", "target_user", "value_prop", "distribution", "revenue_model")
LIST_FIELDS = ("evidence", "required_authorizations")
CONTENT_FIELDS = (
    ("target_user", "目标用户（target_user）"),
    ("value_prop", "价值主张（value_prop）"),
    ("distribution", "分发方式（distribution）"),
    ("revenue_model", "收入模式（revenue_model）"),
)
VALUE_FORMULA = "0.4*impact + 0.25*reach + 0.2*confidence + 0.15*fit"
PRIORITY_FORMULA = "round(value*(11-effort)/10, 2)"


def _text(value: Any, field: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是字符串")
    return value.strip()


def _check_score(field: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} 必须是 1-10 的整数（收到 {value!r}）")
    if not 1 <= value <= 10:
        raise ValidationError(f"{field} 必须在 1-10 之间（收到 {value}）")
    return value


def _check_stage(stage: Any) -> str:
    if stage not in STAGES:
        raise ValidationError(f"未知机会阶段：{stage!r}；允许：{', '.join(STAGES)}")
    return stage


def normalize_authorizations(values: Iterable[Any] | None) -> list[str]:
    """规范化授权动作列表，并拒绝未知动作。"""
    if isinstance(values, (str, bytes)):
        raise ValidationError("required_authorizations 必须是字符串列表")
    if values is not None and not isinstance(values, (list, tuple, set, frozenset)):
        values = list(values)
    result = clean_list(values)
    unknown = [action for action in result if action not in policy.ACTIONS]
    if unknown:
        raise ValidationError(
            f"未知的授权动作：{', '.join(unknown)}；允许：{', '.join(sorted(policy.ACTIONS))}"
        )
    return result


def score_opportunity(opportunity: dict[str, Any]) -> dict[str, Any]:
    """按公开公式计算 value 与 priority（不修改机会）。"""
    impact, reach, confidence, effort, fit = (
        opportunity[name] for name in SCORE_FIELDS
    )
    value = 0.4 * impact + 0.25 * reach + 0.2 * confidence + 0.15 * fit
    priority = round(value * (11 - effort) / 10, 2)
    return {
        "value": value,
        "priority": priority,
        "formulas": {"value": VALUE_FORMULA, "priority": PRIORITY_FORMULA},
    }


def content_errors(opportunity: dict[str, Any]) -> list[str]:
    """validate 所需内容：目标用户、价值主张、分发、收入模式、至少一条证据。"""
    errors: list[str] = []
    for field, label in CONTENT_FIELDS:
        value = opportunity.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"缺少{label}")
    evidence = opportunity.get("evidence")
    if not isinstance(evidence, list) or not any(
        isinstance(item, str) and item.strip() for item in evidence
    ):
        errors.append("至少需要一条证据（evidence）")
    return errors


def _ensure_stage_content(stage: str, opportunity: dict[str, Any]) -> None:
    if stage in VALIDATED_STAGES:
        errors = content_errors(opportunity)
        if errors:
            raise ValidationError(
                f"阶段 {stage} 要求内容完整：" + "；".join(errors)
            )


def get_opportunity(state: dict[str, Any], opportunity_id: str) -> dict[str, Any]:
    """按 ID 查找机会；不存在时抛出 NotFoundError。"""
    for opportunity in state["opportunities"]:
        if isinstance(opportunity, dict) and opportunity.get("id") == opportunity_id:
            return opportunity
    raise NotFoundError(f"未找到机会：{opportunity_id}")


def add_opportunity(
    state: dict[str, Any],
    *,
    title: str,
    thesis: str = "",
    target_user: str = "",
    value_prop: str = "",
    distribution: str = "",
    revenue_model: str = "",
    evidence: Iterable[Any] | None = None,
    impact: int = 5,
    reach: int = 5,
    confidence: int = 5,
    effort: int = 5,
    fit: int = 5,
    stage: str = "inbox",
    required_authorizations: Iterable[Any] | None = None,
) -> dict[str, Any]:
    """新增机会（默认 inbox），完成输入校验但不负责保存 world.json。"""
    clean_title = _text(title, "title")
    if not clean_title:
        raise ValidationError("机会标题（title）不能为空")
    _check_stage(stage)
    scores = {
        "impact": _check_score("impact", impact),
        "reach": _check_score("reach", reach),
        "confidence": _check_score("confidence", confidence),
        "effort": _check_score("effort", effort),
        "fit": _check_score("fit", fit),
    }
    now = utc_now_iso()
    opportunity: dict[str, Any] = {
        "id": next_id(state["opportunities"], "opp"),
        "title": clean_title,
        "thesis": _text(thesis, "thesis"),
        "target_user": _text(target_user, "target_user"),
        "value_prop": _text(value_prop, "value_prop"),
        "distribution": _text(distribution, "distribution"),
        "revenue_model": _text(revenue_model, "revenue_model"),
        "evidence": clean_list(evidence),
        "impact": scores["impact"],
        "reach": scores["reach"],
        "confidence": scores["confidence"],
        "effort": scores["effort"],
        "fit": scores["fit"],
        "stage": stage,
        "required_authorizations": normalize_authorizations(required_authorizations),
        "validation_errors": [],
        "created_at": now,
        "updated_at": now,
    }
    _ensure_stage_content(stage, opportunity)
    state["opportunities"].append(opportunity)
    return opportunity


def update_opportunity(
    state: dict[str, Any], opportunity_id: str, changes: dict[str, Any]
) -> dict[str, Any]:
    """按字段更新机会；只接受白名单字段，校验通过后才写回原对象。"""
    opportunity = get_opportunity(state, opportunity_id)
    allowed = {"title", "evidence", "required_authorizations", "stage"} | set(
        TEXT_FIELDS[1:]
    ) | set(SCORE_FIELDS)
    unknown = sorted(set(changes) - allowed)
    if unknown:
        raise ValidationError(f"不支持更新的机会字段：{', '.join(unknown)}")
    if not changes:
        raise ValidationError("未提供任何要更新的字段")
    updated = dict(opportunity)
    for key, value in changes.items():
        if key == "title":
            text = _text(value, "title")
            if not text:
                raise ValidationError("机会标题（title）不能为空")
            updated[key] = text
        elif key in TEXT_FIELDS:
            updated[key] = _text(value, key)
        elif key in SCORE_FIELDS:
            updated[key] = _check_score(key, value)
        elif key == "evidence":
            if not isinstance(value, (list, tuple)):
                raise ValidationError("evidence 必须是字符串列表")
            updated[key] = clean_list(value)
        elif key == "required_authorizations":
            if not isinstance(value, (list, tuple)):
                raise ValidationError("required_authorizations 必须是字符串列表")
            updated[key] = normalize_authorizations(value)
        elif key == "stage":
            updated[key] = _check_stage(value)
    _ensure_stage_content(updated["stage"], updated)
    updated["validation_errors"] = []
    updated["updated_at"] = utc_now_iso()
    opportunity.clear()
    opportunity.update(updated)
    return opportunity


def validate_opportunity(state: dict[str, Any], opportunity_id: str) -> dict[str, Any]:
    """校验机会内容。

    失败：stage 保持/回到 inbox，记录 validation_errors，updates updated_at；
    成功：stage 变为 validated，清空 validation_errors。
    """
    opportunity = get_opportunity(state, opportunity_id)
    errors = content_errors(opportunity)
    now = utc_now_iso()
    if errors:
        opportunity["stage"] = "inbox"
        opportunity["validation_errors"] = errors
        opportunity["updated_at"] = now
        return {
            "ok": False,
            "id": opportunity_id,
            "stage": "inbox",
            "errors": errors,
            "opportunity": opportunity,
        }
    opportunity["stage"] = "validated"
    opportunity["validation_errors"] = []
    opportunity["updated_at"] = now
    return {
        "ok": True,
        "id": opportunity_id,
        "stage": "validated",
        "errors": [],
        "opportunity": opportunity,
    }


def opportunity_sort_key(opportunity: dict[str, Any]) -> tuple[Any, ...]:
    """机会列表排序键：优先级降序，其次创建时间与 ID 升序。"""
    return (
        -score_opportunity(opportunity)["priority"],
        str(opportunity.get("created_at") or ""),
        str(opportunity.get("id") or ""),
    )


def list_opportunities(
    state: dict[str, Any], stage: str | None = None
) -> list[dict[str, Any]]:
    """列出机会（可按 stage 过滤），按优先级降序排序。"""
    if stage is not None:
        _check_stage(stage)
    items = [
        opportunity
        for opportunity in state["opportunities"]
        if stage is None or opportunity.get("stage") == stage
    ]
    return sorted(items, key=opportunity_sort_key)


def opportunity_view(opportunity: dict[str, Any]) -> dict[str, Any]:
    """返回附带实时计算的 value/priority 的副本（不修改存储对象）。"""
    view = copy.deepcopy(opportunity)
    score = score_opportunity(opportunity)
    view["value"] = score["value"]
    view["priority"] = score["priority"]
    return view


def validate_opportunity_record(opportunity: Any) -> list[str]:
    """全量数据校验用：检查字段、类型、评分范围与阶段合理性。"""
    errors: list[str] = []
    if not isinstance(opportunity, dict):
        return ["机会记录必须是 JSON 对象"]
    ident = opportunity.get("id")
    if not isinstance(ident, str) or not ident.strip():
        errors.append("缺少非空字符串字段 id")
    for field in TEXT_FIELDS:
        if field not in opportunity:
            errors.append(f"缺少字段 {field}")
        elif not isinstance(opportunity[field], str):
            errors.append(f"字段 {field} 必须是字符串")
    if isinstance(opportunity.get("title"), str) and not opportunity["title"].strip():
        errors.append("title 不能为空")
    for field in SCORE_FIELDS:
        if field not in opportunity:
            errors.append(f"缺少字段 {field}")
        else:
            value = opportunity[field]
            if isinstance(value, bool) or not isinstance(value, int):
                errors.append(f"{field} 必须是 1-10 的整数")
            elif not 1 <= value <= 10:
                errors.append(f"{field} 必须在 1-10 之间（当前 {value}）")
    stage = opportunity.get("stage")
    if "stage" not in opportunity:
        errors.append("缺少字段 stage")
    elif stage not in STAGES:
        errors.append(f"未知机会阶段：{stage!r}")
    for field in LIST_FIELDS:
        if field not in opportunity:
            errors.append(f"缺少字段 {field}")
        elif not isinstance(opportunity[field], list) or any(
            not isinstance(item, str) for item in opportunity[field]
        ):
            errors.append(f"{field} 必须是字符串列表")
    if isinstance(opportunity.get("evidence"), list) and any(
        isinstance(item, str) and not item.strip()
        for item in opportunity["evidence"]
    ):
        errors.append("evidence 不能包含空字符串")
    if isinstance(opportunity.get("required_authorizations"), list):
        for action in opportunity["required_authorizations"]:
            if isinstance(action, str) and action not in policy.ACTIONS:
                errors.append(f"required_authorizations 含未知动作：{action}")
    if "validation_errors" in opportunity and (
        not isinstance(opportunity["validation_errors"], list)
        or any(not isinstance(item, str) for item in opportunity["validation_errors"])
    ):
        errors.append("validation_errors 必须是字符串列表")
    for field in ("created_at", "updated_at"):
        if field not in opportunity:
            errors.append(f"缺少字段 {field}")
        elif not is_iso_utc(opportunity[field]):
            errors.append(f"{field} 不是合法的带时区 ISO8601 时间")
    if stage in VALIDATED_STAGES:
        for message in content_errors(opportunity):
            errors.append(f"阶段 {stage} 要求内容完整，但{message}")
    return errors
