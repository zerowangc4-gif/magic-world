"""诚实账本：external-revenue / external-cost / internal-credit。

不变量：

- amount_minor 必须是整数（最小货币单位）；external-revenue 必须为正，
  external-cost 必须为负；internal-credit 仅限制币种为 CREDIT。
- internal-credit 的 currency 只能是 CREDIT；外部分录不能使用 CREDIT。
- verified=true 必须提供非空、非占位的真实 evidence 凭证。
- 内部积分绝不计入外部收入；未验证/预测的外部收入与已验证收入严格分开。
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from .errors import ValidationError
from .storage import is_iso_utc, utc_now_iso
from .world import next_id

LEDGER_KINDS = ("external-revenue", "external-cost", "internal-credit")
CURRENCY_PATTERN = re.compile(r"^[A-Z0-9]{2,12}$")

PLACEHOLDER_EVIDENCE = frozenset(
    {
        "none",
        "n/a",
        "na",
        "nil",
        "null",
        "tbd",
        "tba",
        "todo",
        "pending",
        "placeholder",
        "test",
        "testing",
        "dummy",
        "sample",
        "fake",
        "unknown",
        "unverified",
        "nothing",
        "empty",
        "xxx",
        "x",
        "无",
        "暂无",
        "暂无凭证",
        "无凭证",
        "没有",
        "未知",
        "待定",
        "待补充",
        "待补充凭证",
        "待补",
        "占位",
        "占位符",
        "测试",
        "假",
        "空",
        "未验证",
        "待验证",
        "待提供",
    }
)
_PLACEHOLDER_ONLY = re.compile(r"^(?:x+|-+|_+|\.+|\?+|\*+|0+|#+|~+)$")
_PLACEHOLDER_PREFIXES = ("todo", "tbd", "tba", "placeholder", "待补充", "待定", "占位")


def is_placeholder_evidence(value: Any) -> bool:
    """判断 evidence 是否为空或占位内容（如 TODO、none、n/a、待补充、??? 等）。"""
    if not isinstance(value, str):
        return True
    text = value.strip()
    if not text:
        return True
    normalized = re.sub(r"\s+", " ", text).strip().lower()
    stripped = normalized.strip(" .,;:!?-_/*#~`\"'()[]{}<>")
    if not stripped:
        return True
    if normalized in PLACEHOLDER_EVIDENCE or stripped in PLACEHOLDER_EVIDENCE:
        return True
    if _PLACEHOLDER_ONLY.fullmatch(stripped):
        return True
    if stripped.startswith(_PLACEHOLDER_PREFIXES):
        return True
    if re.fullmatch(r"<[^>]*>", normalized):
        return True
    return False


def normalize_currency(value: Any) -> str:
    """把货币代码规范化为大写并校验格式。"""
    if not isinstance(value, str):
        raise ValidationError("currency 必须是字符串")
    currency = value.strip().upper()
    if not CURRENCY_PATTERN.fullmatch(currency):
        raise ValidationError(
            f"currency 必须是 2-12 位字母或数字（如 CNY、USD、CREDIT），收到：{value!r}"
        )
    return currency


def validate_entry_fields(
    kind: Any,
    amount_minor: Any,
    currency: Any,
    verified: Any,
    evidence: Any,
) -> list[str]:
    """校验单条账本分录的业务不变量；返回错误消息列表。"""
    errors: list[str] = []
    if kind not in LEDGER_KINDS:
        errors.append(f"未知账本类型：{kind!r}（允许：{', '.join(LEDGER_KINDS)}）")
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        errors.append("amount_minor 必须为整数（最小货币单位）")
    else:
        if kind == "external-revenue" and amount_minor <= 0:
            errors.append("external-revenue 的 amount_minor 必须为正整数")
        elif kind == "external-cost" and amount_minor >= 0:
            errors.append(
                "external-cost 的 amount_minor 必须为负整数（例如 -500 表示支出 5.00）"
            )
    if not isinstance(currency, str) or not CURRENCY_PATTERN.fullmatch(currency):
        errors.append(
            "currency 必须是 2-12 位大写字母或数字（如 CNY、USD、CREDIT）"
        )
    else:
        if kind == "internal-credit" and currency != "CREDIT":
            errors.append("internal-credit 的 currency 必须为 CREDIT")
        if kind in ("external-revenue", "external-cost") and currency == "CREDIT":
            errors.append(
                f"{kind} 不能使用 CREDIT；内部积分不得计入外部收入或外部成本"
            )
    if not isinstance(verified, bool):
        errors.append("verified 必须为布尔值")
    if not isinstance(evidence, str):
        errors.append("evidence 必须为字符串（无凭证时为空字符串）")
    elif verified is True:
        if not evidence.strip():
            errors.append("verified=true 必须提供非空、非占位的 evidence 凭证")
        elif is_placeholder_evidence(evidence):
            errors.append("verified=true 的 evidence 不能是占位内容；必须提供可核查凭证")
    elif evidence.strip() and is_placeholder_evidence(evidence):
        errors.append("evidence 不能是占位内容（如 TODO、none、n/a、待补充等）")
    return errors


def add_ledger_entry(
    state: dict[str, Any],
    *,
    kind: str,
    amount_minor: int,
    currency: str,
    verified: bool = False,
    evidence: str = "",
    description: str = "",
) -> dict[str, Any]:
    """新增账本分录；不满足不变量时抛出 ValidationError，不修改状态。"""
    if not isinstance(evidence, str):
        raise ValidationError("evidence 必须为字符串")
    if description is None:
        description = ""
    if not isinstance(description, str):
        raise ValidationError("description 必须为字符串")
    if not isinstance(verified, bool):
        raise ValidationError("verified 必须为布尔值")
    normalized_currency = normalize_currency(currency)
    clean_evidence = evidence.strip()
    clean_description = description.strip()
    errors = validate_entry_fields(
        kind, amount_minor, normalized_currency, verified, clean_evidence
    )
    if errors:
        raise ValidationError("；".join(errors))
    entry: dict[str, Any] = {
        "id": next_id(state["ledger"], "ledger"),
        "kind": kind,
        "amount_minor": amount_minor,
        "currency": normalized_currency,
        "verified": verified,
        "evidence": clean_evidence,
        "description": clean_description,
        "created_at": utc_now_iso(),
    }
    state["ledger"].append(entry)
    return entry


def _add_bucket(table: dict[str, dict[str, Any]], currency: str, amount: int) -> None:
    bucket = table.setdefault(
        currency,
        {"currency": currency, "amount_minor": 0, "entry_count": 0},
    )
    bucket["amount_minor"] += amount
    bucket["entry_count"] += 1


def _sorted_buckets(table: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [table[key] for key in sorted(table)]


def has_verified_external_revenue(entries: Iterable[Any]) -> bool:
    """是否存在已验证的真实外部收入（CREDIT 永不计入）。"""
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") != "external-revenue" or entry.get("verified") is not True:
            continue
        amount = entry.get("amount_minor")
        currency = str(entry.get("currency") or "").upper()
        if (
            isinstance(amount, int)
            and not isinstance(amount, bool)
            and amount > 0
            and currency != "CREDIT"
        ):
            return True
    return False


def ledger_summary(entries: Iterable[Any]) -> dict[str, Any]:
    """汇总账本，严格分离：已验证外部收入、未验证/预测外部、外部成本、内部积分。"""
    verified_revenue: dict[str, dict[str, Any]] = {}
    unverified_revenue: dict[str, dict[str, Any]] = {}
    verified_cost: dict[str, dict[str, Any]] = {}
    unverified_cost: dict[str, dict[str, Any]] = {}
    credits: dict[str, dict[str, Any]] = {}
    entry_count = 0
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        entry_count += 1
        kind = entry.get("kind")
        amount = entry.get("amount_minor")
        if isinstance(amount, bool) or not isinstance(amount, int):
            continue
        currency = str(entry.get("currency") or "").upper()
        verified = entry.get("verified") is True
        if kind == "external-revenue" and currency != "CREDIT":
            _add_bucket(
                verified_revenue if verified else unverified_revenue, currency, amount
            )
        elif kind == "external-cost" and currency != "CREDIT":
            _add_bucket(verified_cost if verified else unverified_cost, currency, amount)
        elif kind == "internal-credit":
            _add_bucket(credits, currency, amount)
    summary: dict[str, Any] = {
        "verified_external_revenue": _sorted_buckets(verified_revenue),
        "unverified_external_revenue": _sorted_buckets(unverified_revenue),
        "verified_external_cost": _sorted_buckets(verified_cost),
        "unverified_external_cost": _sorted_buckets(unverified_cost),
        "internal_credits": _sorted_buckets(credits),
        "has_verified_external_revenue": bool(verified_revenue),
        "entry_count": entry_count,
        "note": (
            "内部积分（CREDIT）绝不计入外部收入；未验证/预测的外部收入与已验证外部收入严格分开。"
        ),
    }
    return summary


def list_ledger(
    entries: Iterable[dict[str, Any]], kind: str | None = None
) -> list[dict[str, Any]]:
    """列出账本分录（可按 kind 过滤），保持记录顺序。"""
    if kind is not None and kind not in LEDGER_KINDS:
        raise ValidationError(f"未知账本类型：{kind!r}；允许：{', '.join(LEDGER_KINDS)}")
    return [entry for entry in entries if kind is None or entry.get("kind") == kind]


def validate_ledger_record(entry: Any) -> list[str]:
    """全量数据校验用：检查账本字段、类型与全部账本不变量。"""
    errors: list[str] = []
    if not isinstance(entry, dict):
        return ["账本记录必须是 JSON 对象"]
    ident = entry.get("id")
    if not isinstance(ident, str) or not ident.strip():
        errors.append("缺少非空字符串字段 id")
    for field in ("kind", "amount_minor", "currency", "verified", "evidence", "description"):
        if field not in entry:
            errors.append(f"缺少字段 {field}")
    if "description" in entry and not isinstance(entry["description"], str):
        errors.append("description 必须是字符串")
    if "created_at" not in entry:
        errors.append("缺少字段 created_at")
    elif not is_iso_utc(entry["created_at"]):
        errors.append("created_at 不是合法的带时区 ISO8601 时间")
    errors.extend(
        validate_entry_fields(
            entry.get("kind"),
            entry.get("amount_minor"),
            entry.get("currency"),
            entry.get("verified"),
            entry.get("evidence"),
        )
    )
    return errors
