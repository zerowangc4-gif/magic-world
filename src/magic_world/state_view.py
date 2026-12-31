"""STATE.md 受管区块与只读状态摘要。"""

from __future__ import annotations

from typing import Any, Iterable

from . import ledger, opportunities, tasks as task_model, usage as usage_mod
from .errors import MagicWorldError
from .formatting import format_bytes, format_priority, render_income_lines
from .resources import collect_resources
from .storage import atomic_write_text, read_jsonl_records, utc_now_iso
from .world import World, load_state, require_initialized

STATE_START = "<!-- WORLD_STATE_START -->"
STATE_END = "<!-- WORLD_STATE_END -->"
QUEUE_LIMIT = 10


def count_by(
    items: Iterable[Any], field: str, allowed: Iterable[str]
) -> dict[str, int]:
    """统计某字段在各允许取值上的数量（保持 allowed 次序，含 0 计数）。"""
    counts = {key: 0 for key in allowed}
    for item in items:
        if isinstance(item, dict) and item.get(field) in counts:
            counts[item[field]] += 1
    return counts


def _nonzero(counts: dict[str, int]) -> str:
    return "、".join(f"{key} {value}" for key, value in counts.items() if value) or "无"


def render_state_content(
    state: dict[str, Any],
    sample: dict[str, Any] | None,
    recent_events: list[dict[str, Any]],
    *,
    generated_at: str,
    usage: dict[str, Any] | None = None,
) -> str:
    """生成受管区块内部文本（不含起止标记），全部来自真实状态与采样。"""
    state = state if isinstance(state, dict) else {}
    meta = state.get("meta") if isinstance(state.get("meta"), dict) else {}
    opps = (
        [item for item in state.get("opportunities", []) if isinstance(item, dict)]
        if isinstance(state.get("opportunities"), list)
        else []
    )
    task_items = (
        [item for item in state.get("tasks", []) if isinstance(item, dict)]
        if isinstance(state.get("tasks"), list)
        else []
    )
    agents = state.get("agents", []) if isinstance(state.get("agents"), list) else []
    entries = state.get("ledger", []) if isinstance(state.get("ledger"), list) else []

    lines: list[str] = [
        "> 以下区块由 `magic-world refresh-state` 根据真实运行数据自动生成；请勿手工编辑。",
        f"- 生成时间（UTC）：{generated_at}",
        f"- 当前周期（cycle）：{meta.get('cycle', 0)}",
        f"- 最近一次 tick：{meta.get('last_tick') or '尚无'}",
        "",
        "### 资源（真实采样）",
    ]
    if isinstance(sample, dict):
        cpu = sample.get("cpu_logical")
        lines.extend(
            [
                f"- 采样时间（UTC）：{sample.get('sampled_at') or '未知'}",
                f"- CPU 逻辑核：{cpu if cpu is not None else '未知'}",
                f"- 内存：可用 {format_bytes(sample.get('memory_available_bytes'))} / 总量 {format_bytes(sample.get('memory_total_bytes'))}",
                f"- 磁盘（{sample.get('disk_path') or '未知路径'}）：可用 {format_bytes(sample.get('disk_free_bytes'))} / 总量 {format_bytes(sample.get('disk_total_bytes'))}",
                f"- 工作区：{sample.get('workspace_bytes')} 字节（{sample.get('workspace_files')} 个文件）",
                f"- Python：{sample.get('python_version')}；平台：{sample.get('platform')}",
            ]
        )
    else:
        lines.append("- 尚无资源采样（运行 `magic-world audit` 或 `magic-world tick` 后生成）。")

    lines.extend(["", "### 真实模型 Token 用量"])
    if isinstance(usage, dict):
        lines.extend(usage_mod.render_usage_lines(usage))
    else:
        lines.append("- 尚无 Token 用量采集（运行 `magic-world usage`、`magic-world tick` 或刷新状态后生成）。")
        lines.append("- 说明：尚未接入计费单价，无法换算货币成本；Token 用量不等于货币成本。")

    lines.extend(["", "### 收入真相（诚实账本）"])
    summary = ledger.ledger_summary(entries)
    lines.extend(render_income_lines(summary))
    lines.append("- 说明：内部积分（CREDIT）与未验证/预测外部收入均不计入已验证外部收入。")

    lines.extend(["", "### 计数与当前队列"])
    opp_counts = count_by(opps, "stage", opportunities.STAGES)
    task_counts = count_by(task_items, "status", task_model.TASK_STATUSES)
    lines.append(f"- 机会：共 {len(opps)} 个（{_nonzero(opp_counts)}）")
    lines.append(f"- 任务：共 {len(task_items)} 个（{_nonzero(task_counts)}）")
    lines.append(f"- Agent：{len(agents)} 个（仅本地登记）")
    queue = task_model.sort_tasks(
        [task for task in task_items if task.get("status") in task_model.SELECTABLE_STATUSES]
    )
    lines.append("- 当前队列（open/in_progress，按优先级降序，最多 10 条）：")
    if not queue:
        lines.append("  - （空）")
    for task in queue[:QUEUE_LIMIT]:
        evaluation = task_model.evaluate_task_policy(task)
        suffix = (
            ""
            if evaluation["eligible"]
            else f"；待授权：{'、'.join(evaluation['blocked_by'])}"
        )
        lines.append(
            f"  - [{task.get('status')}] {task.get('id')}（优先级 {format_priority(task.get('priority'))}）："
            f"{task.get('title')}{suffix}"
        )
    if len(queue) > QUEUE_LIMIT:
        lines.append(f"  - ……其余 {len(queue) - QUEUE_LIMIT} 个任务见 var/world.json")

    lines.extend(["", "### 最近事件"])
    if not recent_events:
        lines.append("- 暂无事件记录。")
    for record in recent_events:
        timestamp = record.get("timestamp", "?")
        event = record.get("event", "?")
        summary_text = record.get("summary") or event
        lines.append(f"- {timestamp} `{event}`：{summary_text}")
    return "\n".join(lines)


def _render_block(
    state: dict[str, Any],
    sample: dict[str, Any] | None,
    recent_events: list[dict[str, Any]],
    generated_at: str,
    usage: dict[str, Any] | None = None,
) -> str:
    inner = render_state_content(
        state, sample, recent_events, generated_at=generated_at, usage=usage
    )
    return STATE_START + "\n" + inner.rstrip("\n") + "\n" + STATE_END


def refresh_state(
    world: World,
    *,
    state: dict[str, Any] | None = None,
    sample: dict[str, Any] | None = None,
    now: str | None = None,
    lock: bool = True,
    usage_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """刷新受管区块。

    - STATE.md 存在且恰有一对顺序正确的标记：只替换两标记之间的内容；
    - STATE.md 不存在：把同样的区块写入 var/state_block.md；
    - STATE.md 存在但没有标记：在文件末尾追加受管区块并保留原有文字；
    - 标记缺失一半、重复或顺序错误：抛出错误且不修改文件。

    未提供 sample 时优先使用 resource_samples.jsonl 的最后一条真实采样；
    若尚无采样则现场只读采集一次（不写入 JSONL）。

    未提供 usage_result 时即时只读采集一次 DSH Token 用量（范围为自世界创建以来，
    与 tick/status 口径一致）；tick 传入已采集结果时直接复用，避免重复扫描。
    """
    if lock:
        if state is None:
            require_initialized(world)
        with world.lock():
            return _refresh_state_impl(
                world, state=state, sample=sample, now=now, usage_result=usage_result
            )
    return _refresh_state_impl(
        world, state=state, sample=sample, now=now, usage_result=usage_result
    )


def _refresh_state_impl(
    world: World,
    *,
    state: dict[str, Any] | None,
    sample: dict[str, Any] | None,
    now: str | None,
    usage_result: dict[str, Any] | None,
) -> dict[str, Any]:
    if state is None:
        state = load_state(world)
    generated_at = now or utc_now_iso()
    if sample is None:
        records, _errors = read_jsonl_records(world.resource_samples_path)
        if records:
            sample = records[-1]
            sample_source = "resource_samples.jsonl"
        else:
            sample = collect_resources(world.home)
            sample_source = "live"
    else:
        sample_source = "provided"
    if usage_result is None:
        created_since = usage_mod.world_created_since(state)
        usage_result = usage_mod.collect_usage(
            world.home,
            since=created_since,
            since_origin="world-created" if created_since else None,
        )
        usage_source = "live"
    else:
        usage_source = "provided"
    recent, _journal_errors = read_jsonl_records(world.journal_path)
    recent = recent[-5:]
    block = _render_block(state, sample, recent, generated_at, usage=usage_result)
    meta = state.get("meta", {}) if isinstance(state, dict) else {}
    result: dict[str, Any] = {
        "cycle": meta.get("cycle") if isinstance(meta, dict) else None,
        "generated_at": generated_at,
        "sampled_at": sample.get("sampled_at") if isinstance(sample, dict) else None,
        "sample_source": sample_source,
        "usage": usage_result,
        "usage_source": usage_source,
    }
    if world.state_path.exists():
        try:
            with open(world.state_path, "r", encoding="utf-8", newline="") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError) as exc:
            raise MagicWorldError(f"无法读取 {world.state_path}：{exc}") from exc
        starts = text.count(STATE_START)
        ends = text.count(STATE_END)
        if starts == 0 and ends == 0:
            prefix = text
            if prefix and not prefix.endswith("\n"):
                prefix += "\n"
            if prefix and not prefix.endswith("\n\n"):
                prefix += "\n"
            new_text = prefix + block + "\n"
            mode = "appended"
        elif (
            starts == 1
            and ends == 1
            and text.index(STATE_START) < text.index(STATE_END)
        ):
            start_index = text.index(STATE_START) + len(STATE_START)
            end_index = text.index(STATE_END)
            inner = block[len(STATE_START) : -len(STATE_END)]
            new_text = text[:start_index] + inner + text[end_index:]
            mode = "updated"
        else:
            raise MagicWorldError(
                "STATE.md 的受管区块标记不完整、重复或顺序错误；已中止，未修改文件。"
            )
        atomic_write_text(world.state_path, new_text)
        result.update(
            {
                "target": str(world.state_path),
                "target_kind": "state_md",
                "mode": mode,
            }
        )
    else:
        atomic_write_text(world.state_block_path, block + "\n")
        result.update(
            {
                "target": str(world.state_block_path),
                "target_kind": "state_block",
                "mode": "state_block",
            }
        )
    return result


def build_status(world: World, state: dict[str, Any]) -> dict[str, Any]:
    """构造 status 命令的结构化摘要（不修改任何文件）。"""
    meta = state.get("meta", {}) if isinstance(state.get("meta"), dict) else {}
    opps = (
        [item for item in state.get("opportunities", []) if isinstance(item, dict)]
        if isinstance(state.get("opportunities"), list)
        else []
    )
    task_items = (
        [item for item in state.get("tasks", []) if isinstance(item, dict)]
        if isinstance(state.get("tasks"), list)
        else []
    )
    agents = state.get("agents", []) if isinstance(state.get("agents"), list) else []
    entries = state.get("ledger", []) if isinstance(state.get("ledger"), list) else []
    summary = ledger.ledger_summary(entries)
    analysis = task_model.analyze_next_task(state, None)
    queue = task_model.sort_tasks(
        [task for task in task_items if task.get("status") in task_model.SELECTABLE_STATUSES]
    )
    recent, journal_errors = read_jsonl_records(world.journal_path)
    created_since = usage_mod.world_created_since(state)
    usage_result = usage_mod.collect_usage(
        world.home,
        since=created_since,
        since_origin="world-created" if created_since else None,
    )
    return {
        "initialized": True,
        "home": str(world.home),
        "schema_version": state.get("schema_version"),
        "cycle": meta.get("cycle"),
        "last_tick": meta.get("last_tick"),
        "last_audit": meta.get("last_audit"),
        "counts": {
            "opportunities": {
                "total": len(opps),
                "by_stage": count_by(opps, "stage", opportunities.STAGES),
            },
            "tasks": {
                "total": len(task_items),
                "by_status": count_by(task_items, "status", task_model.TASK_STATUSES),
            },
            "agents": len(agents),
            "ledger_entries": len(entries),
        },
        "income": summary,
        "income_lines": render_income_lines(summary),
        "usage": usage_result,
        "usage_lines": usage_mod.render_usage_lines(usage_result),
        "next_task": analysis["selected"],
        "next_task_policy": analysis["policy"],
        "policy_blocked_tasks": [
            {
                "id": task.get("id"),
                "title": task.get("title"),
                "priority": task.get("priority"),
                "status": task.get("status"),
                "blocked_by": evaluation["blocked_by"],
            }
            for task, evaluation in analysis["skipped"]
        ],
        "queue": queue[:QUEUE_LIMIT],
        "recent_events": recent[-5:],
        "journal_errors": journal_errors[:5],
    }
