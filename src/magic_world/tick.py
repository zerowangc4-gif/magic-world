"""一轮自主循环（tick）。

流程：加锁（非阻塞，避免并发）→ 初始化（幂等）→ 真实资源审计并追加采样 →
采集真实模型 Token 用量（自世界创建以来；追加 token_samples.jsonl）→
按需生成维护任务 → 选择最高优先级的策略允许任务 → 更新 cycle/last_tick →
写 journal → 生成时间戳中文报告与 NEXT_ACTION.md → 刷新 STATE.md 受管区块。

整个过程只读写本地文件，不执行任何外部动作，也不虚构任何收入。
"""

from __future__ import annotations

import json
from datetime import timezone
from typing import Any

from . import ledger, policy, tasks as task_model, usage as usage_mod
from .errors import LockBusyError
from .formatting import format_bytes_exact, format_priority, render_income_lines
from .resources import collect_resources
from .state_view import refresh_state
from .storage import append_jsonl, atomic_write_text, to_iso, utc_now
from .world import World, init_world, journal_event, save_state


def _auth_text(evaluation: dict[str, Any] | None) -> str:
    if not evaluation:
        return "未知"
    checks = evaluation.get("checks") or []
    if not checks:
        return "无（无需额外授权）"
    text = "、".join(f"{check['action']}（{check['decision']}）" for check in checks)
    if evaluation.get("effective_authorization_ref"):
        text += "；已提供非空 authorization_ref"
    return text


def _acceptance_lines(task: dict[str, Any], indent: str = "") -> list[str]:
    criteria = task.get("acceptance_criteria") or []
    if not criteria:
        return [f"{indent}（未填写验收标准）"]
    return [f"{indent}{index}. {criterion}" for index, criterion in enumerate(criteria, 1)]


def _blocked_lines(
    blocked_status: list[dict[str, Any]], policy_skipped: list[dict[str, Any]]
) -> list[str]:
    lines: list[str] = []
    if blocked_status:
        lines.append(
            "- 状态为 blocked 的任务："
            + "；".join(f"{item['id']}（{item['title']}）" for item in blocked_status)
        )
    else:
        lines.append("- 状态为 blocked 的任务：无")
    if policy_skipped:
        lines.append("- 因策略门槛被跳过的 open/in_progress 任务：")
        for item in policy_skipped:
            lines.append(
                f"  - {item['id']}（{item['title']}）：缺少授权 "
                f"{'、'.join(item['blocked_by'])}；提供非空 authorization-ref 后可执行"
            )
    else:
        lines.append("- 因策略门槛被跳过的 open/in_progress 任务：无")
    lines.append(
        "- 通用策略门槛（仅规则判定，不执行外部动作）："
        + "、".join(policy.GATED_ACTIONS)
        + " 默认 needs_authorization；提供非空 authorization-ref 才 allowed。"
    )
    lines.append("- 本地/只读允许动作：" + "、".join(policy.LOCAL_ACTIONS) + "。")
    lines.append(
        "- 本轮 tick 未执行任何外部动作（无资金、无账户、无发布、无对外承诺）。"
    )
    return lines


def render_tick_report(
    *,
    cycle: int,
    now: str,
    initialized: bool,
    report_rel: str,
    sample: dict[str, Any],
    income_summary: dict[str, Any],
    selected: dict[str, Any] | None,
    selected_policy: dict[str, Any] | None,
    analysis_skipped: list[tuple[dict[str, Any], dict[str, Any]]],
    created_tasks: list[dict[str, Any]],
    blocked_status: list[dict[str, Any]],
    usage_result: dict[str, Any] | None = None,
) -> str:
    """生成中文 tick 报告（Markdown）。"""
    cpu = sample.get("cpu_logical")
    lines: list[str] = [
        f"# Magic World Tick 报告 — 第 {cycle} 轮",
        "",
        f"- 生成时间（UTC）：{now}",
        f"- 当前周期（cycle）：{cycle}",
        f"- 本轮是否新建世界：{'是' if initialized else '否'}",
        f"- 报告文件：{report_rel}",
        "",
        "## 资源（真实采样）",
        "",
        "| 项目 | 实测值 |",
        "| --- | --- |",
        f"| 采样时间（UTC） | {sample.get('sampled_at')} |",
        f"| CPU 逻辑核 | {cpu if cpu is not None else '未知'} |",
        f"| 内存总量 | {format_bytes_exact(sample.get('memory_total_bytes'))} |",
        f"| 内存可用 | {format_bytes_exact(sample.get('memory_available_bytes'))} |",
        f"| 磁盘总量（{sample.get('disk_path')}） | {format_bytes_exact(sample.get('disk_total_bytes'))} |",
        f"| 磁盘可用 | {format_bytes_exact(sample.get('disk_free_bytes'))} |",
        f"| 工作区字节数 | {sample.get('workspace_bytes')} 字节（{sample.get('workspace_files')} 个文件，未跟随符号链接） |",
        f"| Python 版本 | {sample.get('python_version')} |",
        f"| 平台 | {sample.get('platform')} |",
        "",
        "## 真实模型 Token 用量",
        "",
        *(
            usage_mod.render_usage_lines(usage_result)
            if isinstance(usage_result, dict)
            else [
                "- 本轮未采集 Token 用量。",
                "- 说明：尚未接入计费单价，无法换算货币成本。",
            ]
        ),
        "",
        "## 收入事实（诚实账本）",
        "",
        *render_income_lines(income_summary),
        "- 说明：内部积分（CREDIT）绝不计入外部收入；未验证/预测外部分录与已验证外部收入严格分开。本报告不虚构任何收入。",
        "",
        "## 被选任务",
        "",
    ]
    if selected is not None:
        lines.extend(
            [
                f"### {selected.get('id')} — {selected.get('title')}",
                "",
                f"- ID：{selected.get('id')}",
                f"- 标题：{selected.get('title')}",
                f"- 优先级：{format_priority(selected.get('priority'))}",
                f"- 状态：{selected.get('status')}",
                f"- 负责人：{selected.get('owner') or '未指定'}",
                f"- 机会：{selected.get('opportunity_id') or '无'}",
                f"- 所需授权：{_auth_text(selected_policy)}",
                "- 验收标准：",
                *_acceptance_lines(selected, indent="  "),
                f"- 描述：{selected.get('description') or '（无）'}",
            ]
        )
    else:
        lines.append(
            "本轮没有可执行的下一任务（不存在 open/in_progress 任务，或全部被策略门槛阻塞）。详见下方“阻塞与待授权”。"
        )
    lines.extend(["", "## 阻塞与待授权", ""])
    policy_skipped = [
        {
            "id": task.get("id"),
            "title": task.get("title"),
            "blocked_by": evaluation.get("blocked_by", []),
        }
        for task, evaluation in analysis_skipped
    ]
    lines.extend(_blocked_lines(blocked_status, policy_skipped))
    lines.extend(["", "## 本轮自动维护", ""])
    if created_tasks:
        for task in created_tasks:
            lines.append(
                f"- 新建任务 {task['id']}：{task['title']}（优先级 {format_priority(task['priority'])}，"
                f"来源：{task.get('origin') or '维护'}）"
            )
    else:
        lines.append("- 本轮未新建维护任务。")
    lines.extend(
        [
            "",
            "## 资源采样（原始记录）",
            "",
            "```json",
            json.dumps(sample, ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def render_next_action(
    *,
    cycle: int,
    now: str,
    report_rel: str,
    selected: dict[str, Any] | None,
    selected_policy: dict[str, Any] | None,
    analysis_skipped: list[tuple[dict[str, Any], dict[str, Any]]],
    blocked_status: list[dict[str, Any]],
) -> str:
    """生成根目录 NEXT_ACTION.md 的中文内容。"""
    lines: list[str] = [
        "# NEXT_ACTION — 下一步最高价值行动",
        "",
        f"- 生成时间（UTC）：{now}",
        f"- 周期（cycle）：{cycle}",
        f"- 完整报告：`{report_rel}`",
        "",
        "## 下一任务",
        "",
    ]
    if selected is not None:
        lines.extend(
            [
                f"- ID：{selected.get('id')}",
                f"- 标题：{selected.get('title')}",
                f"- 优先级：{format_priority(selected.get('priority'))}",
                f"- 状态：{selected.get('status')}",
                f"- 负责人：{selected.get('owner') or '未指定'}",
                f"- 机会：{selected.get('opportunity_id') or '无'}",
                f"- 所需授权：{_auth_text(selected_policy)}",
                "- 验收标准：",
                *_acceptance_lines(selected, indent="  "),
                f"- 描述：{selected.get('description') or '（无）'}",
            ]
        )
    else:
        lines.append(
            "本轮没有可执行的下一任务。请检查下方阻塞与待授权事项，或运行 `magic-world tick` 重新评估。"
        )
    lines.extend(["", "## 待授权与阻塞", ""])
    policy_skipped = [
        {
            "id": task.get("id"),
            "title": task.get("title"),
            "blocked_by": evaluation.get("blocked_by", []),
        }
        for task, evaluation in analysis_skipped
    ]
    lines.extend(_blocked_lines(blocked_status, policy_skipped))
    lines.append("")
    return "\n".join(lines)


def run_tick(world: World, *, authorization_ref: str | None = None) -> dict[str, Any]:
    """执行一轮 tick。

    使用非阻塞世界锁：若另一个 tick 或写操作正在运行，立即抛出 LockBusyError，
    本次 tick 不修改任何状态。返回结构化结果（供 --json 与测试使用）。
    """
    lock = world.lock()
    try:
        lock.acquire(blocking=False, timeout=None)
    except LockBusyError as exc:
        raise LockBusyError(
            "世界锁被占用：另一个 tick 或写操作正在运行；本次 tick 已取消，未修改任何状态。"
        ) from exc
    try:
        now_dt = utc_now()
        now = to_iso(now_dt)
        state, initialized = init_world(world, lock=False)

        # 1. 真实资源审计（采样追加到 resource_samples.jsonl）
        sample = collect_resources(world.home)
        append_jsonl(world.resource_samples_path, sample)
        state["meta"]["last_audit"] = sample["sampled_at"]
        journal_event(
            world,
            "audit",
            summary=(
                f"资源审计：CPU {sample.get('cpu_logical')} 逻辑核，"
                f"工作区 {sample.get('workspace_bytes')} 字节"
            ),
            cpu_logical=sample.get("cpu_logical"),
            memory_total_bytes=sample.get("memory_total_bytes"),
            memory_available_bytes=sample.get("memory_available_bytes"),
            disk_free_bytes=sample.get("disk_free_bytes"),
            workspace_bytes=sample.get("workspace_bytes"),
        )

        # 1b. 真实模型 Token 用量（只读；自世界创建以来，避免计入史前会话）
        world_since = usage_mod.world_created_since(state)
        usage_result = usage_mod.collect_usage(
            world.home,
            since=world_since,
            since_origin="world-created" if world_since else None,
        )
        append_jsonl(world.token_samples_path, usage_result)
        journal_event(
            world,
            "usage",
            summary=usage_mod.usage_journal_summary(usage_result),
            available=bool(usage_result.get("available")),
            total_tokens=(usage_result.get("tokens") or {}).get("total", 0),
            events_counted=usage_result.get("events_counted", 0),
            session_files=usage_result.get("session_files", 0),
            incomplete=bool(usage_result.get("incomplete")),
            since=usage_result.get("since"),
            since_origin=usage_result.get("since_origin"),
        )

        # 2. 确保合适维护任务，并选择下一任务
        created_tasks = task_model.ensure_maintenance_tasks(
            state, authorization_ref=authorization_ref
        )
        for task in created_tasks:
            journal_event(
                world,
                "task_created",
                summary=f"自动创建任务 {task['id']}：{task['title']}",
                task_id=task["id"],
                title=task["title"],
                priority=task["priority"],
                origin=task.get("origin"),
                source="tick",
            )
        analysis = task_model.analyze_next_task(state, authorization_ref)
        selected = analysis["selected"]
        selected_policy = analysis["policy"]

        # 3. 更新周期与时间并原子保存
        cycle = int(state["meta"].get("cycle", 0)) + 1
        state["meta"]["cycle"] = cycle
        state["meta"]["last_tick"] = now
        save_state(world, state)
        income_summary = ledger.ledger_summary(state["ledger"])

        # 4. 生成时间戳报告与 NEXT_ACTION.md
        report_stamp = now_dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        world.reports_dir.mkdir(parents=True, exist_ok=True)
        report_path = world.reports_dir / f"tick-{report_stamp}-cycle-{cycle:04d}.md"
        suffix = 2
        while report_path.exists():
            report_path = (
                world.reports_dir / f"tick-{report_stamp}-cycle-{cycle:04d}-{suffix}.md"
            )
            suffix += 1
        report_rel = report_path.relative_to(world.home).as_posix()
        ordered_tasks = task_model.sort_tasks(state.get("tasks", []))
        blocked_status = [
            {
                "id": task.get("id"),
                "title": task.get("title"),
                "status": task.get("status"),
                "priority": task.get("priority"),
            }
            for task in ordered_tasks
            if task.get("status") == "blocked"
        ]
        report_text = render_tick_report(
            cycle=cycle,
            now=now,
            initialized=initialized,
            report_rel=report_rel,
            sample=sample,
            income_summary=income_summary,
            selected=selected,
            selected_policy=selected_policy,
            analysis_skipped=analysis["skipped"],
            created_tasks=created_tasks,
            blocked_status=blocked_status,
            usage_result=usage_result,
        )
        atomic_write_text(report_path, report_text)
        next_action_text = render_next_action(
            cycle=cycle,
            now=now,
            report_rel=report_rel,
            selected=selected,
            selected_policy=selected_policy,
            analysis_skipped=analysis["skipped"],
            blocked_status=blocked_status,
        )
        atomic_write_text(world.next_action_path, next_action_text)

        # 5. 写 tick journal（供 refresh-state 的“最近事件”包含本轮）
        selected_id = selected.get("id") if selected else None
        journal_event(
            world,
            "tick",
            summary=(
                f"第 {cycle} 轮 tick 完成：选中 {selected_id}"
                if selected_id
                else f"第 {cycle} 轮 tick 完成：无可执行任务"
            ),
            cycle=cycle,
            sampled_at=sample["sampled_at"],
            selected_task_id=selected_id,
            created_task_ids=[task["id"] for task in created_tasks],
            report_path=report_rel,
            has_verified_external_revenue=income_summary["has_verified_external_revenue"],
        )

        # 6. 刷新 STATE.md 受管区块（未加锁内部调用，避免重复加锁）
        state_update = refresh_state(
            world,
            state=state,
            sample=sample,
            now=now,
            lock=False,
            usage_result=usage_result,
        )

        policy_skipped = [
            {
                "id": task.get("id"),
                "title": task.get("title"),
                "priority": task.get("priority"),
                "status": task.get("status"),
                "blocked_by": evaluation["blocked_by"],
                "checks": evaluation["checks"],
            }
            for task, evaluation in analysis["skipped"]
        ]
        return {
            "cycle": cycle,
            "timestamp": now,
            "initialized": initialized,
            "home": str(world.home),
            "resources": sample,
            "usage": usage_result,
            "token_samples_path": "var/token_samples.jsonl",
            "income": {
                "has_verified_external_revenue": income_summary[
                    "has_verified_external_revenue"
                ],
                "summary": income_summary,
                "lines": render_income_lines(income_summary),
            },
            "selected_task": selected,
            "selected_task_policy": selected_policy,
            "created_tasks": created_tasks,
            "blocked_tasks": blocked_status,
            "policy_blocked_tasks": policy_skipped,
            "report_path": report_rel,
            "next_action_path": "NEXT_ACTION.md",
            "state_update": state_update,
        }
    finally:
        lock.release()
