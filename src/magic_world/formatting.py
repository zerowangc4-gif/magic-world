"""人类可读输出的小工具（不参与任何数据写入或账本计算）。"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

_BUCKET_LABELS = (
    ("verified_external_revenue", "已验证外部收入"),
    ("unverified_external_revenue", "未验证/预测外部收入"),
    ("verified_external_cost", "已验证外部成本"),
    ("unverified_external_cost", "未验证/预测外部成本"),
    ("internal_credits", "内部积分（CREDIT，不计入外部收入）"),
)


def format_bytes(value: Any) -> str:
    """把字节数格式化为人类可读单位；None 显示为“未知”。"""
    if value is None:
        return "未知"
    try:
        number = int(value)
    except (TypeError, ValueError):
        return "未知"
    sign = "-" if number < 0 else ""
    amount = Decimal(abs(number))
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB")
    index = 0
    while amount >= Decimal(1024) and index < len(units) - 1:
        amount /= Decimal(1024)
        index += 1
    if index == 0:
        return f"{sign}{abs(number)} B"
    return f"{sign}{amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)} {units[index]}"


def format_bytes_exact(value: Any) -> str:
    """同时展示人类可读单位与精确字节数。"""
    if value is None:
        return "未知"
    try:
        number = int(value)
    except (TypeError, ValueError):
        return "未知"
    return f"{format_bytes(number)}（{number:,} 字节）"


def format_minor(currency: str, amount_minor: int) -> str:
    """把最小货币单位整数格式化为展示文本；CREDIT 原样显示积分数量。"""
    code = str(currency).upper()
    if code == "CREDIT":
        return f"{int(amount_minor)} CREDIT"
    major = (Decimal(int(amount_minor)) / Decimal(100)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return f"{code} {major:.2f}"


def format_priority(value: Any) -> str:
    """紧凑展示优先级数字。"""
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return str(value)


def _render_buckets(buckets: list[dict[str, Any]]) -> str:
    if not buckets:
        return "无"
    parts = []
    for bucket in buckets:
        parts.append(
            f"{format_minor(bucket.get('currency', '?'), bucket.get('amount_minor', 0))}"
            f"（{bucket.get('entry_count', 1)} 笔）"
        )
    return "、".join(parts)


def render_income_lines(summary: dict[str, Any]) -> list[str]:
    """把账本摘要渲染为明确区分口径的中文条目。

    当没有已验证外部收入时，明确写出“尚未验证任何外部收入（0）”。
    """
    lines: list[str] = []
    for key, label in _BUCKET_LABELS:
        buckets = summary.get(key, [])
        if key == "verified_external_revenue" and not buckets:
            lines.append(f"- {label}：尚未验证任何外部收入（0）。")
        else:
            lines.append(f"- {label}：{_render_buckets(buckets)}。")
    return lines

