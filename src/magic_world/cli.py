"""Magic World 命令行入口。

用法：``magic-world [--home DIR] [--json] COMMAND ...``
（也可用 ``python scripts/mw.py ...`` 或 ``python -m magic_world ...``）。

约定：``--home`` / ``--json`` 既可以放在子命令之前，也可以放在命令末尾。
所有命令只操作本地文件；策略门与 tick 不执行任何外部动作。
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Iterable, Sequence

from . import __version__, agents, ledger, opportunities, policy, skills
from . import state_view, tasks as task_model, tick, usage as usage_mod
from .errors import MagicWorldError
from .formatting import format_bytes, format_minor, format_priority, render_income_lines
from .resources import audit_world
from .validate import validate_world
from .world import (
    World,
    init_world,
    journal_event,
    load_state,
    require_initialized,
    save_state,
)


def _safe_stdio() -> None:
    """在无法编码某些字符的终端/管道上避免崩溃（仅替换不可编码字符）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass


def _print_json(data: Any) -> None:
    # ensure_ascii=True：输出纯 ASCII JSON，任何区域设置的管道/终端都不会损坏机器可读结果。
    print(json.dumps(data, ensure_ascii=True, indent=2))


def _unique(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value not in result:
            result.append(value)
    return result


def _split_values(values: Iterable[str] | None, separators: tuple[str, ...] = (",", "，")) -> list[str]:
    """把可重复参数按分隔符拆分、去空白、去重。"""
    result: list[str] = []
    for raw in values or []:
        text = str(raw)
        for separator in separators[1:]:
            text = text.replace(separator, separators[0])
        for part in text.split(separators[0]):
            part = part.strip()
            if part:
                result.append(part)
    return _unique(result)


def parse_authorizations(values: Iterable[str] | None) -> list[str]:
    """授权动作参数：支持重复、逗号/中文逗号分隔。"""
    return _split_values(values)


def parse_paths(values: Iterable[str] | None) -> list[str]:
    """产物路径参数：支持重复、逗号分隔。"""
    return _split_values(values)


def parse_capabilities(values: Iterable[str] | None) -> list[str]:
    """能力参数：支持重复、逗号/中文逗号分隔。"""
    return _split_values(values)


def parse_acceptance_criteria(values: Iterable[str] | None) -> list[str]:
    """验收标准参数：支持重复、一次多个、用 ``|`` 或换行分隔多条。"""
    result: list[str] = []
    for raw in values or []:
        for chunk in str(raw).split("|"):
            for line in chunk.splitlines():
                line = line.strip()
                if line:
                    result.append(line)
    return result


def build_parser() -> argparse.ArgumentParser:
    """构造 argparse 解析器（``--home``/``--json`` 可出现在任意层级）。"""

    def sub_parent() -> argparse.ArgumentParser:
        parent = argparse.ArgumentParser(add_help=False)
        parent.add_argument(
            "--home",
            metavar="DIR",
            default=argparse.SUPPRESS,
            help="世界根目录（默认：MAGIC_WORLD_HOME 环境变量，否则当前目录）",
        )
        parent.add_argument(
            "--json", action="store_true", default=argparse.SUPPRESS, help="输出机器可读 JSON"
        )
        return parent

    main_parent = argparse.ArgumentParser(add_help=False)
    main_parent.add_argument(
        "--home",
        metavar="DIR",
        default=None,
        help="世界根目录（默认：MAGIC_WORLD_HOME 环境变量，否则当前目录）",
    )
    main_parent.add_argument(
        "--json", action="store_true", default=False, help="输出机器可读 JSON"
    )
    parser = argparse.ArgumentParser(
        prog="magic-world",
        description="Magic World：本地优先、可审计的自主 Agent 世界运行时（Python 标准库）。",
        epilog=(
            "所有数据只写入 --home 指定目录的 var/ 与受管文件；"
            "本工具不执行任何外部动作、资金交易、账户注册或对外发布。"
        ),
        parents=[main_parent],
    )
    parser.add_argument("--version", action="version", version=f"magic-world {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", title="命令")

    def add_group(name: str, help_text: str, description: str) -> argparse._SubParsersAction:
        group = sub.add_parser(
            name, parents=[sub_parent()], help=help_text, description=description
        )
        return group.add_subparsers(dest="subcommand", metavar="SUBCOMMAND")

    # ---- 基础命令 -------------------------------------------------------
    sub.add_parser(
        "init",
        parents=[sub_parent()],
        help="初始化世界（幂等）",
        description="创建 var/world.json、空的 journal/采样文件与 reports 目录；世界已存在时不覆盖任何数据。",
    )
    sub.add_parser(
        "audit",
        parents=[sub_parent()],
        help="真实资源审计并追加采样",
        description="读取真实 CPU 逻辑核、内存、磁盘、工作区字节数、Python 版本与平台，追加到 var/resource_samples.jsonl。",
    )
    p = sub.add_parser(
        "usage",
        parents=[sub_parent()],
        help="只读审计 DSH 会话日志中的真实模型 Token 用量（不读取/输出正文）",
        description=(
            "读取 DSH 工作区会话目录下 *.jsonl.zstd 与 *.jsonl：只统计顶层 "
            "assistant/message.data.usage，不重复计 stream chunk，按事件 id/seq/行号去重；"
            "不读取或输出消息正文。默认统计全部可读会话（非仅某一轮），可用 --since 或 "
            "--since-world-init 限定范围。尚未接入计费单价，无法换算货币成本。"
        ),
    )
    p.add_argument(
        "--sessions-dir",
        metavar="DIR",
        default=None,
        help="覆盖 DSH 工作区会话目录（默认由 DSH_HOME 与当前世界根目录推导）",
    )
    _since_group = p.add_mutually_exclusive_group()
    _since_group.add_argument(
        "--since",
        metavar="TIME",
        default=None,
        help="只统计时间 >= TIME 的事件（ISO8601 或 Unix 时间戳）；时间无法解析的事件仍计入总量",
    )
    _since_group.add_argument(
        "--since-world-init",
        action="store_true",
        help="使用世界创建时间（var/world.json 的 meta.created_at）作为 since；世界未初始化时报错",
    )
    p = sub.add_parser(
        "tick",
        parents=[sub_parent()],
        help="执行一轮自主循环（加锁、审计、维护任务、选择、报告、刷新状态）",
        description="执行一轮完整的本地 tick；若世界锁被占用则立即失败且不修改任何状态。",
    )
    p.add_argument(
        "--authorization-ref",
        default=None,
        help="提供给任务选择使用的非空授权引用（仅规则判定；默认无）",
    )
    sub.add_parser(
        "status",
        parents=[sub_parent()],
        help="查看世界摘要（只读）",
        description="展示周期、计数、收入真相、下一任务、当前队列与最近事件；未初始化时给出提示。",
    )
    sub.add_parser(
        "validate",
        parents=[sub_parent()],
        help="全量校验 world.json / JSONL（schema、重复 ID、账本不变量等）",
        description="校验 schema、重复 ID、账本不变量、状态合理性与必需字段；有问题时退出码为 1。",
    )
    sub.add_parser(
        "refresh-state",
        parents=[sub_parent()],
        help="只更新 STATE.md 受管区块（或写 var/state_block.md）",
        description=(
            "仅替换 <!-- WORLD_STATE_START --> 与 <!-- WORLD_STATE_END --> 之间的内容，保留其余文字；"
            "STATE.md 不存在时写入 var/state_block.md；存在但没有标记时在末尾追加受管区块。"
        ),
    )
    p = sub.add_parser(
        "next",
        parents=[sub_parent()],
        help="等价于 task next：查看下一任务",
        description="返回策略允许且未阻塞的最高优先级 open/in_progress 任务；没有时输出 null/提示并以 0 退出。",
    )
    p.add_argument("--authorization-ref", default=None, help="提供给任务选择使用的非空授权引用")

    # ---- 策略门 ---------------------------------------------------------
    policy_sub = add_group(
        "policy",
        "策略门：check（只做规则判定，不执行外部动作）",
        "策略门只做规则判断：本地/只读动作 allowed；受控动作默认 needs_authorization，提供非空 authorization_ref 才 allowed；未知动作 denied。",
    )
    p = policy_sub.add_parser(
        "check",
        parents=[sub_parent()],
        help="检查动作的策略判定",
        description="退出码：0=allowed，2=needs_authorization 或 denied。",
    )
    p.add_argument("action_name", metavar="ACTION", help="动作名（如 local-create、network-read、real-money）")
    p.add_argument("--authorization-ref", default=None, help="非空授权引用（仅对需授权动作生效）")

    # ---- 机会 -----------------------------------------------------------
    opp_sub = add_group(
        "opportunity",
        "机会模型：add / list / validate / score / update",
        "机会评分：value=0.4*impact+0.25*reach+0.2*confidence+0.15*fit；priority=round(value*(11-effort)/10, 2)。",
    )
    p = opp_sub.add_parser(
        "add",
        parents=[sub_parent()],
        help="新增机会（默认 stage=inbox）",
        description="新增机会；目标用户、价值主张、分发、收入模式与证据可稍后补全，再运行 validate。",
    )
    p.add_argument("--title", required=True, help="机会标题")
    p.add_argument("--thesis", default="", help="核心论点")
    p.add_argument("--target-user", default="", help="目标用户")
    p.add_argument("--value-prop", default="", help="价值主张")
    p.add_argument("--distribution", default="", help="分发方式")
    p.add_argument("--revenue-model", default="", help="收入模式")
    p.add_argument(
        "--evidence", action="extend", nargs="+", default=None, metavar="EVIDENCE",
        help="可核查证据；可重复或一次多个",
    )
    for _name in opportunities.SCORE_FIELDS:
        p.add_argument(f"--{_name}", type=int, default=5, help="1-10 的整数（默认 5）")
    p.add_argument("--stage", choices=opportunities.STAGES, default="inbox", help="机会阶段（默认 inbox）")
    p.add_argument(
        "--required-authorizations", action="extend", nargs="+", default=None, metavar="ACTION",
        help="所需授权动作；可重复或用逗号分隔",
    )

    p = opp_sub.add_parser(
        "list", parents=[sub_parent()], help="列出机会（按优先级降序）"
    )
    p.add_argument("--stage", choices=opportunities.STAGES, default=None, help="只看某个阶段")

    p = opp_sub.add_parser(
        "validate", parents=[sub_parent()], help="校验机会内容（失败时保持/回到 inbox）"
    )
    p.add_argument("opportunity_id", metavar="ID", help="机会 ID，如 opp-0001")

    p = opp_sub.add_parser("score", parents=[sub_parent()], help="展示机会的透明评分计算")
    p.add_argument("opportunity_id", metavar="ID", help="机会 ID，如 opp-0001")

    p = opp_sub.add_parser(
        "update", parents=[sub_parent()], help="更新机会字段（未给出的字段保持不变）"
    )
    p.add_argument("opportunity_id", metavar="ID", help="机会 ID，如 opp-0001")
    p.add_argument("--title", default=None)
    p.add_argument("--thesis", default=None)
    p.add_argument("--target-user", default=None)
    p.add_argument("--value-prop", default=None)
    p.add_argument("--distribution", default=None)
    p.add_argument("--revenue-model", default=None)
    p.add_argument(
        "--evidence", action="extend", nargs="+", default=None, metavar="EVIDENCE",
        help="替换全部证据（至少一个值；空字符串表示清空）",
    )
    for _name in opportunities.SCORE_FIELDS:
        p.add_argument(f"--{_name}", type=int, default=None, help="1-10 的整数")
    p.add_argument("--stage", choices=opportunities.STAGES, default=None, help="新的阶段")
    p.add_argument(
        "--required-authorizations", action="extend", nargs="+", default=None, metavar="ACTION",
        help="替换所需授权动作列表",
    )

    # ---- 任务 -----------------------------------------------------------
    task_sub = add_group(
        "task",
        "任务模型：add / list / update / next",
        "next 只返回策略允许且未阻塞的最高优先级 open/in_progress 任务（priority 降序，其次 created_at、id 升序）。",
    )
    p = task_sub.add_parser("add", parents=[sub_parent()], help="新增任务")
    p.add_argument("--title", required=True, help="任务标题")
    p.add_argument("--description", default="", help="任务描述")
    p.add_argument(
        "--acceptance-criteria", action="extend", nargs="+", default=None, metavar="TEXT",
        help="验收标准；可重复、一次多个，或用 | 分隔多条",
    )
    p.add_argument(
        "--priority", type=float, default=task_model.DEFAULT_PRIORITY,
        help="优先级数字（越大越优先，默认 50）",
    )
    p.add_argument("--status", choices=task_model.TASK_STATUSES, default="open", help="任务状态（默认 open）")
    p.add_argument("--owner", default="", help="负责人（本地标签）")
    p.add_argument("--opportunity-id", default="", help="关联的机会 ID（必须存在）")
    p.add_argument("--risk-level", choices=task_model.RISK_LEVELS, default="low", help="风险级别（默认 low）")
    p.add_argument(
        "--required-authorizations", action="extend", nargs="+", default=None, metavar="ACTION",
        help="所需授权动作；可重复或用逗号分隔",
    )
    p.add_argument(
        "--artifact-paths", action="extend", nargs="+", default=None, metavar="PATH",
        help="相关产物路径；可重复或用逗号分隔",
    )
    p.add_argument("--note", default="", help="备注")
    p.add_argument("--authorization-ref", default=None, help="任务已获得的授权引用（仅规则判定用）")

    p = task_sub.add_parser("list", parents=[sub_parent()], help="列出任务（按优先级降序）")
    p.add_argument("--status", choices=task_model.TASK_STATUSES, default=None, help="只看某个状态")
    p.add_argument("--owner", default=None, help="只看某个负责人")

    p = task_sub.add_parser(
        "update", parents=[sub_parent()], help="更新任务字段（未给出的字段保持不变）"
    )
    p.add_argument("task_id", metavar="ID", help="任务 ID，如 task-0001")
    p.add_argument("--title", default=None)
    p.add_argument("--description", default=None)
    p.add_argument(
        "--acceptance-criteria", action="extend", nargs="+", default=None, metavar="TEXT",
        help="替换验收标准；可重复、一次多个，或用 | 分隔；空字符串表示清空",
    )
    p.add_argument("--priority", type=float, default=None)
    p.add_argument("--status", choices=task_model.TASK_STATUSES, default=None)
    p.add_argument("--owner", default=None)
    p.add_argument("--opportunity-id", default=None, help="关联机会 ID；空字符串表示解除关联")
    p.add_argument("--risk-level", choices=task_model.RISK_LEVELS, default=None)
    p.add_argument(
        "--required-authorizations", action="extend", nargs="+", default=None, metavar="ACTION",
        help="替换所需授权动作；空字符串表示清空",
    )
    p.add_argument(
        "--artifact-paths", action="extend", nargs="+", default=None, metavar="PATH",
        help="替换产物路径；空字符串表示清空",
    )
    p.add_argument("--note", default=None)
    p.add_argument(
        "--authorization-ref", default=None,
        help="设置授权引用；空字符串表示清除（未给出该参数则保持不变）",
    )

    p = task_sub.add_parser(
        "next", parents=[sub_parent()], help="选择策略允许且未阻塞的最高优先级任务"
    )
    p.add_argument("--authorization-ref", default=None, help="提供给任务选择使用的非空授权引用")

    # ---- 账本 -----------------------------------------------------------
    ledger_sub = add_group(
        "ledger",
        "诚实账本：add / list / summary",
        "账本类型：external-revenue（正数）、external-cost（负数）、internal-credit（仅 CREDIT）。不应虚构任何账目。",
    )
    p = ledger_sub.add_parser("add", parents=[sub_parent()], help="新增账本分录")
    p.add_argument("--kind", required=True, choices=ledger.LEDGER_KINDS, help="账本类型")
    p.add_argument(
        "--amount-minor", required=True, type=int,
        help="整数最小货币单位（如 1000 表示 CNY 10.00）；收入为正、成本为负",
    )
    p.add_argument("--currency", required=True, help="CNY / USD 等；internal-credit 仅 CREDIT")
    p.add_argument("--description", default="", help="说明")
    p.add_argument("--evidence", default="", help="可核查凭证；verified 时必填且不能是占位内容")
    p.add_argument("--verified", action="store_true", help="标记为已验证（必须有非占位 evidence）")
    p = ledger_sub.add_parser("list", parents=[sub_parent()], help="列出账本分录")
    p.add_argument("--kind", choices=ledger.LEDGER_KINDS, default=None, help="只看某个类型")
    ledger_sub.add_parser(
        "summary", parents=[sub_parent()], help="按口径分开展示账本摘要（内部积分不计入外部收入）"
    )

    # ---- 技能 -----------------------------------------------------------
    skills_sub = add_group(
        "skills",
        "技能校验：validate / list",
        "扫描 <home>/skills/*/skill.json；要求目录名=name、版本为语义化版本、triggers 非空、entry 与 SKILL.md 存在且 SKILL.md 非空。",
    )
    skills_sub.add_parser(
        "validate", parents=[sub_parent()], help="校验技能并报告错误列表与通过数量（有错误时退出码 1）"
    )
    skills_sub.add_parser("list", parents=[sub_parent()], help="列出通过校验的技能")

    # ---- Agent 花名册 ----------------------------------------------------
    agent_sub = add_group(
        "agent",
        "Agent 花名册（仅本地登记）：add / list",
        "仅本地登记，不会创建或声称任何真实外部身份。",
    )
    p = agent_sub.add_parser("add", parents=[sub_parent()], help="在本地花名册登记一个 Agent")
    p.add_argument("--name", required=True, help="本地名称（重名忽略大小写将被拒绝）")
    p.add_argument("--role", required=True, help="角色")
    p.add_argument(
        "--capabilities", action="extend", nargs="+", default=None, metavar="CAP",
        help="能力列表；可重复或用逗号分隔",
    )
    p.add_argument("--mentor", action="store_true", help="标记为 mentor")
    agent_sub.add_parser("list", parents=[sub_parent()], help="列出本地 Agent 花名册")

    return parser


# ---------------------------------------------------------------------------
# 基础命令
# ---------------------------------------------------------------------------
def _cmd_init(args: argparse.Namespace, world: World) -> int:
    with world.lock():
        state, created = init_world(world, lock=False)
    data = {
        "home": str(world.home),
        "created": created,
        "cycle": state["meta"].get("cycle", 0),
        "schema_version": state.get("schema_version"),
        "world_path": str(world.world_path),
    }
    if args.json:
        _print_json(data)
        return 0
    if created:
        print(f"世界已初始化：{world.home}（schema_version={state.get('schema_version')}，cycle=0）")
        print(f"状态文件：{world.world_path}")
        print("提示：运行 `magic-world tick` 进行首次资源审计、任务选择与状态刷新。")
    else:
        print(f"世界已存在，未做更改：{world.home}（cycle={state['meta'].get('cycle', 0)}）")
    return 0


def _show(value: Any) -> str:
    return "未知" if value is None else str(value)


def _cmd_audit(args: argparse.Namespace, world: World) -> int:
    sample = audit_world(world)
    if args.json:
        _print_json(sample)
        return 0
    print(f"资源审计完成（采样时间 {sample['sampled_at']} UTC）")
    print(f"  CPU 逻辑核：{_show(sample.get('cpu_logical'))}")
    print(
        f"  内存：可用 {format_bytes(sample.get('memory_available_bytes'))} / "
        f"总量 {format_bytes(sample.get('memory_total_bytes'))}"
    )
    print(
        f"  磁盘（{sample.get('disk_path')}）：可用 {format_bytes(sample.get('disk_free_bytes'))} / "
        f"总量 {format_bytes(sample.get('disk_total_bytes'))}"
    )
    print(
        f"  工作区：{sample.get('workspace_bytes')} 字节（{sample.get('workspace_files')} 个文件，"
        "未跟随符号链接）"
    )
    print(f"  Python：{sample.get('python_version')}；平台：{sample.get('platform')}")
    print(f"采样已追加：{world.resource_samples_path}")
    return 0


def _cmd_usage(args: argparse.Namespace, world: World) -> int:
    since_value: Any = None
    since_origin: str | None = None
    if getattr(args, "since_world_init", False):
        state = load_state(world)
        since_value = usage_mod.world_created_since(state)
        if since_value is None:
            raise MagicWorldError(
                "世界 meta.created_at 缺失或无效，无法使用 --since-world-init。"
            )
        since_origin = "world-created"
    elif getattr(args, "since", None) is not None:
        since_value = args.since
        since_origin = "explicit"
    result = usage_mod.collect_usage(
        world.home,
        sessions_dir=args.sessions_dir,
        since=since_value,
        since_origin=since_origin,
    )
    if args.json:
        _print_json(result)
        return 0
    print("DSH 真实模型 Token 用量（只读；不读取/输出消息正文）")
    for line in usage_mod.render_usage_lines(result):
        print(line)
    return 0


def _cmd_tick(args: argparse.Namespace, world: World) -> int:
    result = tick.run_tick(world, authorization_ref=args.authorization_ref)
    if args.json:
        _print_json(result)
        return 0
    sample = result["resources"]
    print(f"Tick 第 {result['cycle']} 轮完成（UTC {result['timestamp']}）")
    print(
        f"- 资源：CPU {_show(sample.get('cpu_logical'))} 逻辑核；"
        f"内存 可用 {format_bytes(sample.get('memory_available_bytes'))} / "
        f"总量 {format_bytes(sample.get('memory_total_bytes'))}；"
        f"磁盘 可用 {format_bytes(sample.get('disk_free_bytes'))} / "
        f"总量 {format_bytes(sample.get('disk_total_bytes'))}；"
        f"工作区 {sample.get('workspace_bytes')} 字节"
    )
    print("- 真实模型 Token 用量（只读；自世界创建以来）：")
    for line in usage_mod.render_usage_lines(result.get("usage") or {}):
        print(f"  {line}")
    print("- 收入事实（诚实账本）：")
    for line in result["income"]["lines"]:
        print(f"  {line}")
    selected = result["selected_task"]
    if selected is not None:
        print(
            f"- 被选任务：{selected['id']}（优先级 {format_priority(selected['priority'])}，"
            f"状态 {selected['status']}）：{selected['title']}"
        )
    else:
        print("- 被选任务：无（没有策略允许且未阻塞的 open/in_progress 任务）")
    if result["created_tasks"]:
        print(
            "- 本轮新建维护任务："
            + "；".join(f"{task['id']}（{task['title']}）" for task in result["created_tasks"])
        )
    else:
        print("- 本轮未新建维护任务。")
    if result["blocked_tasks"] or result["policy_blocked_tasks"]:
        print("- 阻塞/待授权：")
        for item in result["blocked_tasks"]:
            print(f"  - [blocked] {item['id']}：{item['title']}")
        for item in result["policy_blocked_tasks"]:
            print(
                f"  - [需授权] {item['id']}：需要 {'、'.join(item['blocked_by'])}"
                "（提供非空 --authorization-ref 后可执行）"
            )
    else:
        print("- 阻塞/待授权：当前没有状态为 blocked 或因策略门槛被跳过的任务。")
    print(f"- 报告：{result['report_path']}")
    print("- 下一步：NEXT_ACTION.md")
    state_update = result["state_update"]
    if state_update.get("mode") == "state_block":
        print(f"- 状态区块：STATE.md 不存在，已写入 {state_update['target']}")
    else:
        print(f"- 状态区块：已更新 {state_update['target']}")
    return 0


def _cmd_status(args: argparse.Namespace, world: World) -> int:
    if not world.world_path.exists():
        data = {
            "initialized": False,
            "home": str(world.home),
            "world_path": str(world.world_path),
            "hint": "运行 `magic-world init` 或 `magic-world tick`。",
        }
        if args.json:
            _print_json(data)
            return 0
        print(f"世界尚未初始化：{world.home}")
        print(f"未找到：{world.world_path}")
        print("提示：运行 `magic-world init` 或 `magic-world tick`。")
        return 0
    state = load_state(world)
    data = state_view.build_status(world, state)
    if args.json:
        _print_json(data)
        return 0

    def nonzero(counts: dict[str, int]) -> str:
        return "、".join(f"{key} {value}" for key, value in counts.items() if value) or "无"

    print(f"Magic World 状态 — {data['home']}")
    print(
        f"- 周期（cycle）：{data['cycle']}；最近 tick：{data['last_tick'] or '尚无'}；"
        f"最近审计：{data['last_audit'] or '尚无'}"
    )
    counts = data["counts"]
    print(
        f"- 机会：共 {counts['opportunities']['total']} 个"
        f"（{nonzero(counts['opportunities']['by_stage'])}）"
    )
    print(
        f"- 任务：共 {counts['tasks']['total']} 个（{nonzero(counts['tasks']['by_status'])}）"
    )
    print(
        f"- Agent：{counts['agents']} 个（仅本地登记）；账本分录：{counts['ledger_entries']} 条"
    )
    print("- 收入事实（诚实账本）：")
    for line in data["income_lines"]:
        print(f"  {line}")
    print("- 真实模型 Token 用量（只读；自世界创建以来）：")
    for line in data["usage_lines"]:
        print(f"  {line}")
    next_task = data.get("next_task")
    if next_task is not None:
        pol = data.get("next_task_policy") or {}
        checks = pol.get("checks") or []
        auth = (
            "无需额外授权"
            if not checks
            else "、".join(f"{check['action']}={check['decision']}" for check in checks)
        )
        print(
            f"- 下一任务：{next_task['id']}（优先级 {format_priority(next_task['priority'])}，{auth}）："
            f"{next_task['title']}"
        )
    else:
        print("- 下一任务：无（没有策略允许的 open/in_progress 任务）")
    if data["policy_blocked_tasks"]:
        print("- 被策略阻塞：")
        for item in data["policy_blocked_tasks"]:
            print(f"  - {item['id']}：需要 {'、'.join(item['blocked_by'])}")
    print("- 当前队列（open/in_progress，按优先级降序）：")
    if not data["queue"]:
        print("  - （空）")
    for task in data["queue"]:
        print(
            f"  - [{task.get('status')}] {task.get('id')}"
            f"（优先级 {format_priority(task.get('priority'))}）：{task.get('title')}"
        )
    print("- 最近事件：")
    if not data["recent_events"]:
        print("  - 暂无")
    for event in data["recent_events"]:
        print(
            f"  - {event.get('timestamp', '?')} `{event.get('event', '?')}`："
            f"{event.get('summary') or event.get('event', '')}"
        )
    return 0


def _cmd_validate(args: argparse.Namespace, world: World) -> int:
    result = validate_world(world)
    if args.json:
        _print_json(result)
    elif result["valid"]:
        counts = result["counts"]
        print(
            f"校验通过：机会 {counts['opportunities']}、任务 {counts['tasks']}、"
            f"Agent {counts['agents']}、账本分录 {counts['ledger']}。"
        )
        for warning in result["warnings"]:
            print(f"警告：{warning}")
    else:
        print(f"校验失败：共 {len(result['errors'])} 个问题")
        for error in result["errors"]:
            print(f"- {error}")
        for warning in result["warnings"]:
            print(f"警告：{warning}")
    return 0 if result["valid"] else 1


def _cmd_refresh_state(args: argparse.Namespace, world: World) -> int:
    result = state_view.refresh_state(world)
    if args.json:
        _print_json(result)
        return 0
    if result["mode"] == "state_block":
        print(
            f"STATE.md 不存在：已把受管区块写入 {result['target']}（cycle={result['cycle']}）"
        )
    elif result["mode"] == "updated":
        print(
            f"已更新 STATE.md 受管区块，其余文字保持不变（cycle={result['cycle']}，"
            f"采样时间 {result['sampled_at']}）"
        )
    else:
        print(
            f"STATE.md 中没有受管区块标记：已在文件末尾追加受管区块并保留原有文字"
            f"（cycle={result['cycle']}，采样时间 {result['sampled_at']}）"
        )
    for line in usage_mod.render_usage_lines(result.get("usage") or {}):
        print(f"  {line}")
    return 0


def _cmd_policy(args: argparse.Namespace, world: World) -> int:
    del world
    result = policy.evaluate(args.action_name, args.authorization_ref)
    if args.json:
        _print_json(result)
    else:
        print(f"策略判定：{result['action'] or '(空)'} -> {result['decision']}")
        print(f"原因：{result['reason']}")
        if result.get("authorization_ref"):
            print(f"授权引用（authorization_ref）：{result['authorization_ref']}")
        print("说明：策略门只做规则判断，不执行任何外部动作。")
    return 0 if result["allowed"] else 2


# ---------------------------------------------------------------------------
# 机会
# ---------------------------------------------------------------------------
def _cmd_opportunity(args: argparse.Namespace, world: World) -> int:
    sub = args.subcommand
    if sub == "add":
        require_initialized(world)
        with world.lock():
            state = load_state(world)
            opportunity = opportunities.add_opportunity(
                state,
                title=args.title,
                thesis=args.thesis,
                target_user=args.target_user,
                value_prop=args.value_prop,
                distribution=args.distribution,
                revenue_model=args.revenue_model,
                evidence=args.evidence,
                impact=args.impact,
                reach=args.reach,
                confidence=args.confidence,
                effort=args.effort,
                fit=args.fit,
                stage=args.stage,
                required_authorizations=parse_authorizations(args.required_authorizations),
            )
            save_state(world, state)
            journal_event(
                world,
                "opportunity_added",
                summary=f"新增机会 {opportunity['id']}：{opportunity['title']}（stage={opportunity['stage']}）",
                opportunity_id=opportunity["id"],
                stage=opportunity["stage"],
            )
        view = opportunities.opportunity_view(opportunity)
        if args.json:
            _print_json(view)
            return 0
        print(f"已新增机会 {opportunity['id']}（stage={opportunity['stage']}）：{opportunity['title']}")
        print(f"评分：value={view['value']:.2f}，priority={view['priority']:.2f}")
        if opportunity["stage"] == "inbox":
            print(
                "提示：补全目标用户/价值主张/分发/收入模式/证据后运行 "
                f"`magic-world opportunity validate {opportunity['id']}`。"
            )
        return 0

    if sub == "list":
        state = load_state(world)
        items = opportunities.list_opportunities(state, stage=args.stage)
        views = [opportunities.opportunity_view(item) for item in items]
        if args.json:
            _print_json(views)
            return 0
        if not views:
            print("没有符合条件的机会。")
            return 0
        for view in views:
            print(
                f"- {view['id']} [{view['stage']}] priority={view['priority']:.2f} "
                f"value={view['value']:.2f} | {view['title']}"
            )
        return 0

    if sub == "score":
        state = load_state(world)
        opportunity = opportunities.get_opportunity(state, args.opportunity_id)
        score = opportunities.score_opportunity(opportunity)
        data = {
            "id": opportunity["id"],
            "title": opportunity["title"],
            **{name: opportunity[name] for name in opportunities.SCORE_FIELDS},
            "value": score["value"],
            "priority": score["priority"],
            "formulas": score["formulas"],
        }
        if args.json:
            _print_json(data)
            return 0
        impact = opportunity["impact"]
        reach = opportunity["reach"]
        confidence = opportunity["confidence"]
        effort = opportunity["effort"]
        fit = opportunity["fit"]
        value = score["value"]
        print(f"机会 {opportunity['id']} 评分：{opportunity['title']}")
        print(f"  impact={impact} reach={reach} confidence={confidence} effort={effort} fit={fit}")
        print(
            f"  value = 0.4*{impact} + 0.25*{reach} + 0.2*{confidence} + 0.15*{fit} = {value:.2f}"
        )
        print(
            f"  priority = round(value*(11-effort)/10, 2) = round({value:.2f}*{11 - effort}/10, 2) "
            f"= {score['priority']:.2f}"
        )
        return 0

    if sub == "validate":
        require_initialized(world)
        with world.lock():
            state = load_state(world)
            result = opportunities.validate_opportunity(state, args.opportunity_id)
            save_state(world, state)
            if result["ok"]:
                journal_event(
                    world,
                    "opportunity_validated",
                    summary=f"机会 {result['id']} 校验通过：stage=validated",
                    opportunity_id=result["id"],
                    stage=result["stage"],
                )
            else:
                journal_event(
                    world,
                    "opportunity_validation_failed",
                    summary=f"机会 {result['id']} 校验失败：保持/回到 inbox（{len(result['errors'])} 个缺失项）",
                    opportunity_id=result["id"],
                    stage=result["stage"],
                    errors=result["errors"],
                )
        payload = {
            "id": result["id"],
            "ok": result["ok"],
            "stage": result["stage"],
            "errors": result["errors"],
            "opportunity": opportunities.opportunity_view(result["opportunity"]),
        }
        if args.json:
            _print_json(payload)
        elif result["ok"]:
            print(f"机会 {result['id']} 校验通过：stage=validated")
        else:
            print(f"机会 {result['id']} 校验失败（stage 保持/回到 inbox）：")
            for error in result["errors"]:
                print(f"- {error}")
        return 0 if result["ok"] else 1

    if sub == "update":
        changes: dict[str, Any] = {}
        for attribute in ("title", "thesis", "target_user", "value_prop", "distribution", "revenue_model"):
            value = getattr(args, attribute)
            if value is not None:
                changes[attribute] = value
        if args.evidence is not None:
            changes["evidence"] = args.evidence
        for attribute in opportunities.SCORE_FIELDS:
            value = getattr(args, attribute)
            if value is not None:
                changes[attribute] = value
        if args.stage is not None:
            changes["stage"] = args.stage
        if args.required_authorizations is not None:
            changes["required_authorizations"] = parse_authorizations(args.required_authorizations)
        if not changes:
            raise MagicWorldError("未提供任何要更新的字段（至少给出一个 --字段）")
        require_initialized(world)
        with world.lock():
            state = load_state(world)
            opportunity = opportunities.update_opportunity(state, args.opportunity_id, changes)
            save_state(world, state)
            journal_event(
                world,
                "opportunity_updated",
                summary=f"更新机会 {opportunity['id']}：{', '.join(sorted(changes))}",
                opportunity_id=opportunity["id"],
                fields=sorted(changes),
            )
        view = opportunities.opportunity_view(opportunity)
        if args.json:
            _print_json(view)
            return 0
        print(
            f"已更新机会 {opportunity['id']}（stage={opportunity['stage']}）：{opportunity['title']}"
        )
        return 0

    raise MagicWorldError(f"未知的 opportunity 子命令：{sub}")


# ---------------------------------------------------------------------------
# 任务
# ---------------------------------------------------------------------------
def _print_task_detail(task: dict[str, Any], evaluation: dict[str, Any] | None = None) -> None:
    if evaluation is None:
        evaluation = task_model.evaluate_task_policy(task)
    print(f"- ID：{task['id']}")
    print(f"- 标题：{task['title']}")
    print(
        f"- 状态：{task['status']}；优先级：{format_priority(task['priority'])}；"
        f"风险级别：{task['risk_level']}"
    )
    print(f"- 负责人：{task['owner'] or '未指定'}；机会：{task['opportunity_id'] or '无'}")
    auths = task.get("required_authorizations") or []
    if not auths:
        print("- 所需授权：无")
    else:
        checks = "、".join(
            f"{check['action']}={check['decision']}" for check in evaluation["checks"]
        )
        print(f"- 所需授权：{', '.join(auths)}（{checks}）")
    if task.get("authorization_ref"):
        print(f"- 任务已记录 authorization_ref：{task['authorization_ref']}")
    print(f"- 描述：{task.get('description') or '（无）'}")
    print("- 验收标准：")
    criteria = task.get("acceptance_criteria") or []
    if not criteria:
        print("  - （未填写）")
    for index, criterion in enumerate(criteria, 1):
        print(f"  {index}. {criterion}")
    if task.get("artifact_paths"):
        print(f"- 产物路径：{', '.join(task['artifact_paths'])}")
    if task.get("note"):
        print(f"- 备注：{task['note']}")


def _print_next_human(analysis: dict[str, Any]) -> None:
    selected = analysis["selected"]
    if selected is not None:
        print(f"下一任务：{selected['id']}（优先级 {format_priority(selected['priority'])}）")
        _print_task_detail(selected, analysis["policy"])
    else:
        print("没有可执行的下一任务：不存在策略允许且未阻塞的 open/in_progress 任务。")
    skipped = analysis["skipped"]
    if skipped:
        print("被策略门槛跳过的任务：")
        for task, evaluation in skipped:
            print(
                f"- {task.get('id')}（{task.get('title')}）：需要 "
                f"{', '.join(evaluation['blocked_by'])}（提供非空 --authorization-ref 后可执行）"
            )


def _cmd_next(args: argparse.Namespace, world: World) -> int:
    state = load_state(world)
    analysis = task_model.analyze_next_task(state, args.authorization_ref)
    if args.json:
        _print_json(analysis["selected"])
        return 0
    _print_next_human(analysis)
    return 0


def _cmd_task(args: argparse.Namespace, world: World) -> int:
    sub = args.subcommand
    if sub == "add":
        require_initialized(world)
        with world.lock():
            state = load_state(world)
            task = task_model.add_task(
                state,
                title=args.title,
                description=args.description,
                acceptance_criteria=parse_acceptance_criteria(args.acceptance_criteria),
                priority=args.priority,
                status=args.status,
                owner=args.owner,
                opportunity_id=args.opportunity_id,
                risk_level=args.risk_level,
                required_authorizations=parse_authorizations(args.required_authorizations),
                artifact_paths=parse_paths(args.artifact_paths),
                note=args.note,
                authorization_ref=args.authorization_ref,
            )
            save_state(world, state)
            journal_event(
                world,
                "task_added",
                summary=f"新增任务 {task['id']}：{task['title']}（优先级 {format_priority(task['priority'])}）",
                task_id=task["id"],
                priority=task["priority"],
                status=task["status"],
            )
        if args.json:
            _print_json(task)
            return 0
        print(
            f"已新增任务 {task['id']}（优先级 {format_priority(task['priority'])}，"
            f"状态 {task['status']}）：{task['title']}"
        )
        print(f"验收标准 {len(task['acceptance_criteria'])} 条；运行 `magic-world task next` 查看是否被选中。")
        return 0

    if sub == "list":
        state = load_state(world)
        items = task_model.list_tasks(state, status=args.status, owner=args.owner)
        if args.json:
            _print_json(items)
            return 0
        if not items:
            print("没有符合条件的任务。")
            return 0
        for task in items:
            evaluation = task_model.evaluate_task_policy(task)
            suffix = (
                ""
                if evaluation["eligible"]
                else f"；需授权：{', '.join(evaluation['blocked_by'])}"
            )
            print(
                f"- {task['id']} [{task['status']}] 优先级 {format_priority(task['priority'])} | "
                f"{task['title']} | 负责人：{task['owner'] or '未指定'}{suffix}"
            )
        return 0

    if sub == "update":
        changes: dict[str, Any] = {}
        for attribute in ("title", "description", "owner", "opportunity_id", "note"):
            value = getattr(args, attribute)
            if value is not None:
                changes[attribute] = value
        if args.acceptance_criteria is not None:
            changes["acceptance_criteria"] = parse_acceptance_criteria(args.acceptance_criteria)
        if args.priority is not None:
            changes["priority"] = args.priority
        if args.status is not None:
            changes["status"] = args.status
        if args.risk_level is not None:
            changes["risk_level"] = args.risk_level
        if args.required_authorizations is not None:
            changes["required_authorizations"] = parse_authorizations(args.required_authorizations)
        if args.artifact_paths is not None:
            changes["artifact_paths"] = parse_paths(args.artifact_paths)
        if args.authorization_ref is not None:
            changes["authorization_ref"] = args.authorization_ref
        if not changes:
            raise MagicWorldError("未提供任何要更新的字段（至少给出一个 --字段）")
        require_initialized(world)
        with world.lock():
            state = load_state(world)
            task = task_model.update_task(state, args.task_id, changes)
            save_state(world, state)
            journal_event(
                world,
                "task_updated",
                summary=f"更新任务 {task['id']}：{', '.join(sorted(changes))}（status={task['status']}）",
                task_id=task["id"],
                fields=sorted(changes),
                status=task["status"],
            )
        if args.json:
            _print_json(task)
            return 0
        print(
            f"已更新任务 {task['id']}（状态 {task['status']}，优先级 "
            f"{format_priority(task['priority'])}）：{task['title']}"
        )
        return 0

    if sub == "next":
        return _cmd_next(args, world)

    raise MagicWorldError(f"未知的 task 子命令：{sub}")


# ---------------------------------------------------------------------------
# 账本
# ---------------------------------------------------------------------------
def _cmd_ledger(args: argparse.Namespace, world: World) -> int:
    sub = args.subcommand
    if sub == "add":
        require_initialized(world)
        with world.lock():
            state = load_state(world)
            entry = ledger.add_ledger_entry(
                state,
                kind=args.kind,
                amount_minor=args.amount_minor,
                currency=args.currency,
                verified=args.verified,
                evidence=args.evidence,
                description=args.description,
            )
            save_state(world, state)
            journal_event(
                world,
                "ledger_added",
                summary=(
                    f"记账 {entry['id']}：{entry['kind']} "
                    f"{format_minor(entry['currency'], entry['amount_minor'])}"
                    f"（{'已验证' if entry['verified'] else '未验证'}）"
                ),
                ledger_id=entry["id"],
                kind=entry["kind"],
                currency=entry["currency"],
                amount_minor=entry["amount_minor"],
                verified=entry["verified"],
            )
        if args.json:
            _print_json(entry)
            return 0
        print(
            f"已记账 {entry['id']}：{entry['kind']} "
            f"{format_minor(entry['currency'], entry['amount_minor'])}"
            f"（{'已验证' if entry['verified'] else '未验证'}）"
        )
        if entry["kind"] == "external-revenue" and not entry["verified"]:
            print("提示：未验证收入仅进入“未验证/预测外部收入”，不计入已验证外部收入。")
        if entry["kind"] == "internal-credit":
            print("提示：内部积分（CREDIT）绝不计入外部收入。")
        return 0

    if sub == "list":
        state = load_state(world)
        entries = ledger.list_ledger(state["ledger"], kind=args.kind)
        if args.json:
            _print_json(entries)
            return 0
        if not entries:
            print("没有符合条件的账本分录。")
            return 0
        for entry in entries:
            verified_text = "已验证" if entry.get("verified") is True else "未验证"
            line = (
                f"- {entry.get('id')} {entry.get('created_at')} {entry.get('kind')} "
                f"{format_minor(entry.get('currency', '?'), entry.get('amount_minor', 0))} "
                f"[{verified_text}]"
            )
            if entry.get("description"):
                line += f" {entry['description']}"
            if entry.get("evidence"):
                line += f"；凭证：{entry['evidence']}"
            print(line)
        return 0

    if sub == "summary":
        state = load_state(world)
        summary = ledger.ledger_summary(state["ledger"])
        if args.json:
            _print_json(summary)
            return 0
        print("账本摘要（诚实账本）：")
        for line in render_income_lines(summary):
            print(line)
        print(f"- 说明：{summary['note']}")
        return 0

    raise MagicWorldError(f"未知的 ledger 子命令：{sub}")


# ---------------------------------------------------------------------------
# 技能与 Agent
# ---------------------------------------------------------------------------
def _cmd_skills(args: argparse.Namespace, world: World) -> int:
    result = skills.validate_skills(world.home)
    if args.subcommand == "list":
        if args.json:
            _print_json(result["valid"])
            return 0
        if not result["valid"]:
            print("没有通过校验的技能。")
        for skill in result["valid"]:
            print(
                f"- {skill['name']} {skill['version']}（risk={skill['risk']}，"
                f"path={skill['path']}）：{skill['description']}"
            )
        if result["failed"]:
            print(
                f"另有 {result['failed']} 个技能未通过校验（运行 `magic-world skills validate` 查看）。"
            )
        return 0

    if args.subcommand == "validate":
        if args.json:
            _print_json(result)
            return 0 if result["failed"] == 0 else 1
        if not result["exists"]:
            print(f"未找到 skills 目录：{result['skills_dir']}（通过 0 / 共 0）")
            return 0
        print(
            f"技能校验：通过 {result['passed']} / 共 {result['total']}（失败 {result['failed']}）"
        )
        for group in result["errors"]:
            print(f"- {group['path']}：")
            for message in group["errors"]:
                print(f"  - {message}")
        return 0 if result["failed"] == 0 else 1

    raise MagicWorldError(f"未知的 skills 子命令：{args.subcommand}")


def _cmd_agent(args: argparse.Namespace, world: World) -> int:
    if args.subcommand == "add":
        require_initialized(world)
        with world.lock():
            state = load_state(world)
            agent = agents.add_agent(
                state,
                name=args.name,
                role=args.role,
                capabilities=parse_capabilities(args.capabilities),
                is_mentor=args.mentor,
            )
            save_state(world, state)
            journal_event(
                world,
                "agent_added",
                summary=f"本地登记 Agent {agent['id']}：{agent['name']}（{agent['role']}）",
                agent_id=agent["id"],
                name=agent["name"],
            )
        if args.json:
            _print_json(agent)
            return 0
        print(
            f"已在本地花名册登记 {agent['id']}：{agent['name']} — {agent['role']}"
            f"{'（mentor）' if agent['is_mentor'] else ''}"
        )
        print("说明：仅本地登记，不代表创建了任何真实外部身份或账户。")
        return 0

    if args.subcommand == "list":
        state = load_state(world)
        items = agents.list_agents(state)
        if args.json:
            _print_json(items)
            return 0
        if not items:
            print("本地 Agent 花名册为空。")
            return 0
        for agent in items:
            capabilities = "、".join(agent.get("capabilities") or []) or "无"
            print(
                f"- {agent['id']}：{agent['name']} — {agent['role']}"
                f"{'（mentor）' if agent.get('is_mentor') else ''}；能力：{capabilities}"
            )
        return 0

    raise MagicWorldError(f"未知的 agent 子命令：{args.subcommand}")


def _dispatch(args: argparse.Namespace, world: World) -> int:
    command = args.command
    if command == "init":
        return _cmd_init(args, world)
    if command == "audit":
        return _cmd_audit(args, world)
    if command == "usage":
        return _cmd_usage(args, world)
    if command == "tick":
        return _cmd_tick(args, world)
    if command == "status":
        return _cmd_status(args, world)
    if command == "validate":
        return _cmd_validate(args, world)
    if command == "refresh-state":
        return _cmd_refresh_state(args, world)
    if command == "policy":
        return _cmd_policy(args, world)
    if command == "opportunity":
        return _cmd_opportunity(args, world)
    if command == "task":
        return _cmd_task(args, world)
    if command == "next":
        return _cmd_next(args, world)
    if command == "ledger":
        return _cmd_ledger(args, world)
    if command == "skills":
        return _cmd_skills(args, world)
    if command == "agent":
        return _cmd_agent(args, world)
    raise MagicWorldError(f"未知命令：{command}")


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：解析参数、执行命令并返回退出码。"""
    _safe_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    world = World(args.home)
    try:
        return _dispatch(args, world)
    except MagicWorldError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
