#!/usr/bin/env python3
"""Magic Agent Ledger 隔离演示（纯标准库，全部数据为虚构 DEMO）。

用途
----
在系统临时目录中创建一个隔离的 Magic World，通过调用现有
``scripts/mw.py --home <临时目录>`` 真实演示：

1. 初始化世界并登记一个明确标注 DEMO 的本地 Agent；
2. 尝试把无凭证的 external-revenue 记为 verified —— 被真实账本规则拒绝；
3. 写入明确标注虚构示例的 verified external-cost、未验证/预测 external-revenue、
   internal-credit（CREDIT）；
4. 运行 ledger summary、tick、validate，确认已验证外部收入为 0，未验证/预测
   收入与内部积分单列，内部积分不计入外部收入。

边界
----
- 只在系统临时目录创建演示世界；默认运行结束自动清理（``--keep`` 可保留并打印路径）。
- 不读取或写入真实仓库的 ``var/``；不修改仓库内任何文件。
- 不联网、不创建外部账户、不联系任何人、不发起资金交易、不使用任何密钥或凭证。
- 全部演示数据都是虚构示例，不代表真实交易、客户、余额或收入。

用法
----
    python scripts/demo_ledger.py
    python scripts/demo_ledger.py --keep

可从仓库根或任意当前目录运行；脚本基于 ``__file__`` 定位仓库。
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

# 演示脚本自身不应在仓库中写入 __pycache__；子进程也设置同样的环境变量。
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
MW = ROOT / "scripts" / "mw.py"
DEMO_PREFIX = "magic-ledger-demo-"

# 必须原样出现的声明（与任务验收措辞一致）。
DECLARATION = "本演示全部数据为虚构示例，不代表真实交易、客户、余额或收入"

# 演示数据：金额均以最小货币单位表示，全部是虚构值，不是真实余额。
AGENT_NAME = "DEMO-Agent（虚构示例）"
AGENT_ROLE = "demo-bookkeeper（虚构演示角色）"
DEMO_REJECTED_REVENUE_MINOR = 50000  # CNY 500.00，仅用于演示被拒绝，不会写入
DEMO_VERIFIED_COST_MINOR = -1200  # CNY -12.00
DEMO_UNVERIFIED_REVENUE_MINOR = 25000  # CNY 250.00
DEMO_INTERNAL_CREDIT_MINOR = 700  # 700 CREDIT

COST_DESCRIPTION = "DEMO ONLY 虚构示例：演示用云资源成本（非真实支出）"
COST_EVIDENCE = "DEMO-ONLY-INVOICE-0001 (fictional example; 虚构示例，非真实凭证)"
REVENUE_DESCRIPTION = "DEMO ONLY 虚构示例：预测/未成交订单（无真实客户、无到账）"
CREDIT_DESCRIPTION = "DEMO ONLY 虚构示例：内部积分（不是钱，不计入外部收入）"
CREDIT_EVIDENCE = (
    "DEMO-ONLY-CREDIT-GRANT-0001 (fictional internal credit; 虚构示例，非真实积分发放记录)"
)


class DemoFailure(RuntimeError):
    """演示断言失败或环境不满足预期。"""


def _say(text: str = "") -> None:
    print(text, flush=True)


def _safe_stdio() -> None:
    """统一以 UTF-8 输出并在无法编码时替换，保证管道/终端中的中文可读。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass


def _expect(condition: bool, message: str) -> None:
    if not condition:
        raise DemoFailure(message)


def _format_minor(currency: str, amount_minor: int) -> str:
    """仅用于演示输出的人类可读金额格式（不参与账本计算）。"""
    code = str(currency).upper()
    if code == "CREDIT":
        return f"{int(amount_minor)} CREDIT"
    major = Decimal(int(amount_minor)) / Decimal(100)
    return f"{code} {major:.2f}"


def _display_command(args: Sequence[str]) -> str:
    """用于展示的命令文本；完整临时路径以 <demo-home> 代替（上方已打印实际路径）。"""
    rendered = " ".join(shlex.quote(str(arg)) for arg in args)
    return f"python scripts/mw.py --home <demo-home> {rendered}"


def _child_env(home: Path) -> dict[str, str]:
    """子进程环境：强制 UTF-8 输出、禁止写入 .pyc；并把 --home 之外的兜底也指向隔离目录。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["MAGIC_WORLD_HOME"] = str(home)
    return env


def _run_cli(
    home: Path,
    *args: str,
    expect: int = 0,
    show_stdout: bool = True,
) -> subprocess.CompletedProcess[str]:
    """真实运行现有 CLI（始终显式传 --home 隔离目录），打印命令、退出码与输出。"""
    command = [sys.executable, str(MW), "--home", str(home), *args]
    _say(f"  $ {_display_command(args)}")
    try:
        proc = subprocess.run(
            command,
            cwd=str(ROOT),
            env=_child_env(home),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DemoFailure(f"无法运行 CLI 子进程：{exc}") from exc

    note = "" if expect == 0 else "（预期非零）"
    _say(f"  退出码：{proc.returncode}{note}")
    if show_stdout and proc.stdout.strip():
        _say(proc.stdout.rstrip())
    if proc.stderr.strip():
        for line in proc.stderr.strip().splitlines():
            _say(f"  [stderr] {line}")
    if proc.returncode != expect:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise DemoFailure(
            f"CLI {' '.join(args[:3])} 退出码为 {proc.returncode}，预期 {expect}；{detail}"
        )
    return proc


def _parse_json(proc: subprocess.CompletedProcess[str], label: str) -> Any:
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise DemoFailure(
            f"{label} 的 stdout 不是合法 JSON：{exc}；stderr={proc.stderr.strip()!r}"
        ) from exc


def _summary_json(home: Path) -> dict[str, Any]:
    proc = _run_cli(home, "ledger", "summary", "--json", show_stdout=False)
    data = _parse_json(proc, "ledger summary --json")
    _expect(isinstance(data, dict), "ledger summary --json 应返回 JSON 对象")
    return data


def _guard_isolated_directory(home: Path) -> None:
    """防御性检查：演示世界只能位于仓库之外的、带专用前缀的临时目录。"""
    if not MW.is_file():
        raise DemoFailure(f"未找到现有 CLI：{MW}")
    resolved = home.resolve()
    root = ROOT.resolve()
    if resolved == root or root in resolved.parents:
        raise DemoFailure(
            "隔离临时目录位于仓库内；为避免写入仓库，已中止。"
            "请把系统临时目录设置在仓库之外后重试。"
        )
    if not resolved.is_dir():
        raise DemoFailure(f"隔离临时目录不存在：{resolved}")
    if not resolved.name.startswith(DEMO_PREFIX):
        raise DemoFailure(
            f"隔离临时目录名称不以 {DEMO_PREFIX} 开头，已中止：{resolved.name}"
        )


def _check_evidence_text_with_existing_rule() -> None:
    """复用现有 is_placeholder_evidence 记录检查结果；实际写入成功与否仍以 CLI 为准。"""
    src_text = str(SRC)
    if src_text not in sys.path:
        sys.path.insert(0, src_text)
    try:
        from magic_world.ledger import is_placeholder_evidence
    except ImportError as exc:  # pragma: no cover - 仅在仓库结构被破坏时发生
        raise DemoFailure(f"无法导入现有的 magic_world.ledger：{exc}") from exc

    checks = (
        ("虚构成本凭证", COST_EVIDENCE),
        ("虚构内部积分凭证", CREDIT_EVIDENCE),
    )
    _say("【前置检查】复用现有 magic_world.ledger.is_placeholder_evidence：")
    for label, text in checks:
        accepted = not is_placeholder_evidence(text)
        _expect(accepted, f"{label} 被现有占位词规则误拒：{text}")
        _say(f"- {label}：非占位（False）→ 不会被占位规则拒绝。文本：{text}")
    _say("  说明：占位检查只拒绝空值/占位词；工具不能核实凭证真伪，真实账本不得使用虚构凭证。")
    _say("")


def _print_entries(entries: list[dict[str, Any]]) -> None:
    for entry in entries:
        _say(
            f"  - {entry.get('id')} | {entry.get('kind')} | "
            f"{_format_minor(entry.get('currency', '?'), entry.get('amount_minor', 0))} | "
            f"verified={entry.get('verified')}"
        )
        _say(f"    说明：{entry.get('description') or '（空）'}")
        evidence = entry.get("evidence") or "（空；未验证/预测分录不要求凭证）"
        _say(f"    凭证：{evidence}")


def _assert_honest_summary(summary: dict[str, Any]) -> None:
    """断言演示数据的分账结果：结构与数值均来自本次真实运行。"""
    _expect(
        summary.get("verified_external_revenue") == [],
        f"verified_external_revenue 应为空列表，实际：{summary.get('verified_external_revenue')!r}",
    )
    _expect(
        summary.get("has_verified_external_revenue") is False,
        "has_verified_external_revenue 应为 False",
    )
    _expect(
        summary.get("unverified_external_revenue")
        == [{"currency": "CNY", "amount_minor": DEMO_UNVERIFIED_REVENUE_MINOR, "entry_count": 1}],
        f"未验证/预测外部收入分桶不符合预期：{summary.get('unverified_external_revenue')!r}",
    )
    _expect(
        summary.get("verified_external_cost")
        == [{"currency": "CNY", "amount_minor": DEMO_VERIFIED_COST_MINOR, "entry_count": 1}],
        f"已验证外部成本分桶不符合预期：{summary.get('verified_external_cost')!r}",
    )
    _expect(
        summary.get("unverified_external_cost") == [],
        f"未验证外部成本应为空：{summary.get('unverified_external_cost')!r}",
    )
    _expect(
        summary.get("internal_credits")
        == [{"currency": "CREDIT", "amount_minor": DEMO_INTERNAL_CREDIT_MINOR, "entry_count": 1}],
        f"内部积分分桶不符合预期：{summary.get('internal_credits')!r}",
    )
    _expect(summary.get("entry_count") == 3, f"entry_count 应为 3，实际：{summary.get('entry_count')!r}")
    _expect(
        "绝不计入外部收入" in str(summary.get("note", "")),
        "账本摘要应包含内部积分不计入外部收入的说明",
    )


def run_demo(home: Path) -> None:
    """在已创建的隔离临时目录 home 中执行完整演示；失败时抛出 DemoFailure。"""
    _guard_isolated_directory(home)

    _say("=" * 78)
    _say("Magic Agent Ledger — 隔离环境诚实分账演示（全部数据为虚构 DEMO）")
    _say("=" * 78)
    _say(f"【重要声明】{DECLARATION}。")
    _say("")
    _say("【隔离说明】")
    _say(f"- 本次隔离世界根目录：{home}")
    _say(f"- 由系统临时目录创建，名称前缀为 {DEMO_PREFIX}；未把真实仓库根目录或真实 var/ 作为世界目录。")
    _say("- 所有业务操作都通过现有 scripts/mw.py --home <临时目录> 真实执行；本脚本不复制账本规则。")
    _say("- 不联网、不注册账户、不联系任何人、不发起资金交易、不使用任何密钥或外部凭证。")
    _say("")

    _check_evidence_text_with_existing_rule()

    # ---- 1. 初始化与本地 DEMO Agent -------------------------------------
    _say("【步骤 1】初始化隔离世界：init")
    init_proc = _run_cli(home, "init")
    _expect("世界已初始化" in init_proc.stdout, "init 未返回“世界已初始化”")
    _say("")

    _say("【步骤 2】登记一个明确标注 DEMO 的本地 Agent（仅本地花名册，不代表真实外部身份）")
    agent_proc = _run_cli(
        home,
        "agent",
        "add",
        "--name",
        AGENT_NAME,
        "--role",
        AGENT_ROLE,
        "--capabilities",
        "local-ledger-demo,honest-reporting",
    )
    _expect("agent-0001" in agent_proc.stdout, "Agent 未以 agent-0001 登记")
    _expect("仅本地登记" in agent_proc.stdout, "Agent 输出应说明仅本地登记")
    _say("")

    # ---- 2. 无凭证 verified 收入必须被拒绝 -------------------------------
    _say("【步骤 3】尝试把无凭证 external-revenue 记为 verified（预期被真实规则拒绝）")
    _say(
        f"  虚构金额：CNY {Decimal(DEMO_REJECTED_REVENUE_MINOR) / Decimal(100):.2f}；"
        "--verified 且不提供 --evidence。"
    )
    rejected = _run_cli(
        home,
        "ledger",
        "add",
        "--kind",
        "external-revenue",
        "--amount-minor",
        str(DEMO_REJECTED_REVENUE_MINOR),
        "--currency",
        "CNY",
        "--verified",
        "--description",
        "DEMO ONLY 虚构示例：无凭证收入尝试（应被拒绝，不写入）",
        expect=1,
    )
    _expect("evidence" in rejected.stderr, "拒绝原因应提到 evidence")
    _expect("verified=true" in rejected.stderr, "拒绝原因应提到 verified=true")
    _expect("非空" in rejected.stderr or "占位" in rejected.stderr, "拒绝原因应说明凭证非空/非占位要求")
    _say("  说明：上面的 stderr 即真实拒绝原因；退出码 1（非零）。")

    summary_after_reject = _summary_json(home)
    _expect(
        summary_after_reject.get("entry_count") == 0,
        "被拒绝的无凭证收入不应写入账本（entry_count 应为 0）",
    )
    _expect(summary_after_reject.get("verified_external_revenue") == [], "空账本不应有已验证收入")
    _say("  检查：被拒后账本分录数仍为 0，未写入任何数据；演示继续。")
    _say("")

    # ---- 3. 写入三笔明确标注虚构的演示分录 -------------------------------
    _say("【步骤 4】写入三笔明确标注虚构的 DEMO 分录")

    _say("  4.1 verified external-cost（凭证为虚构示例；实际写入成功证明占位检查未误拒）")
    cost_proc = _run_cli(
        home,
        "ledger",
        "add",
        "--kind",
        "external-cost",
        "--amount-minor",
        str(DEMO_VERIFIED_COST_MINOR),
        "--currency",
        "CNY",
        "--verified",
        "--description",
        COST_DESCRIPTION,
        "--evidence",
        COST_EVIDENCE,
    )
    _expect("external-cost" in cost_proc.stdout and "已验证" in cost_proc.stdout, "verified external-cost 未按预期写入")

    _say("  4.2 未验证/预测 external-revenue（无真实客户、无到账；不标记 verified、不提供凭证）")
    revenue_proc = _run_cli(
        home,
        "ledger",
        "add",
        "--kind",
        "external-revenue",
        "--amount-minor",
        str(DEMO_UNVERIFIED_REVENUE_MINOR),
        "--currency",
        "CNY",
        "--description",
        REVENUE_DESCRIPTION,
    )
    _expect(
        "external-revenue" in revenue_proc.stdout and "未验证" in revenue_proc.stdout,
        "未验证 external-revenue 未按预期写入",
    )
    _expect(
        "未验证收入仅进入“未验证/预测外部收入”" in revenue_proc.stdout,
        "CLI 应提示未验证收入不计入已验证收入",
    )

    _say("  4.3 internal-credit（仅 CREDIT；即使带虚构凭证并标记 verified，也不得计入外部收入）")
    credit_proc = _run_cli(
        home,
        "ledger",
        "add",
        "--kind",
        "internal-credit",
        "--amount-minor",
        str(DEMO_INTERNAL_CREDIT_MINOR),
        "--currency",
        "CREDIT",
        "--verified",
        "--description",
        CREDIT_DESCRIPTION,
        "--evidence",
        CREDIT_EVIDENCE,
    )
    _expect(
        "internal-credit" in credit_proc.stdout and "CREDIT" in credit_proc.stdout,
        "internal-credit 未按预期写入",
    )
    _expect("绝不计入外部收入" in credit_proc.stdout, "CLI 应提示内部积分绝不计入外部收入")

    listed = _run_cli(home, "ledger", "list", "--json", show_stdout=False)
    entries = _parse_json(listed, "ledger list --json")
    _expect(isinstance(entries, list) and len(entries) == 3, "账本应恰有 3 条演示分录")
    for entry in entries:
        marker_text = f"{entry.get('description', '')} {entry.get('evidence', '')}"
        _expect("DEMO" in marker_text, f"演示分录 {entry.get('id')} 未明确标注 DEMO")
        _expect("虚构示例" in marker_text, f"演示分录 {entry.get('id')} 未明确标注“虚构示例”")
    _say("  已写入的演示分录（来自 ledger list --json 的真实输出）：")
    _print_entries(entries)
    _say("")

    # ---- 4. 账本摘要与断言 ----------------------------------------------
    _say("【步骤 5】运行账本摘要 ledger summary，并断言诚实分账结果")
    human_summary = _run_cli(home, "ledger", "summary")
    expected_summary_lines = (
        "已验证外部收入：尚未验证任何外部收入（0）。",
        "未验证/预测外部收入：CNY 250.00（1 笔）。",
        "已验证外部成本：CNY -12.00（1 笔）。",
        "未验证/预测外部成本：无。",
        "内部积分（CREDIT，不计入外部收入）：700 CREDIT（1 笔）。",
    )
    for line in expected_summary_lines:
        _expect(line in human_summary.stdout, f"ledger summary 输出缺少预期行：{line}")

    summary = _summary_json(home)
    _assert_honest_summary(summary)
    _say("  自动断言（均来自 ledger summary --json 的真实结果）：")
    _say("    [OK] verified_external_revenue = []（已验证外部收入为 0）")
    _say("    [OK] has_verified_external_revenue = False")
    _say("    [OK] 未验证/预测外部收入单列 = CNY 250.00（1 笔）")
    _say("    [OK] 已验证外部成本单列 = CNY -12.00（1 笔）")
    _say("    [OK] 内部积分单列 = 700 CREDIT（1 笔）")
    _say("    [OK] entry_count = 3；内部积分未进入任何外部收入分桶")
    _say("")

    # ---- 5. tick（只在隔离世界中） --------------------------------------
    _say("【步骤 6】在隔离世界中运行一轮 tick（资源审计、任务选择、报告；不触碰真实世界）")
    tick_proc = _run_cli(home, "tick")
    _expect("Tick 第 1 轮完成" in tick_proc.stdout, "tick 应完成第 1 轮")
    _expect(
        "尚未验证任何外部收入（0）" in tick_proc.stdout,
        "tick 输出的收入事实应保持“尚未验证任何外部收入（0）”",
    )
    reports = sorted((home / "var" / "reports").glob("tick-*.md"))
    _expect(len(reports) == 1, f"隔离世界应生成 1 份 tick 报告，实际 {len(reports)} 份")
    _expect((home / "NEXT_ACTION.md").is_file(), "隔离世界应生成 NEXT_ACTION.md")
    summary_after_tick = _summary_json(home)
    _expect(
        summary_after_tick == summary,
        "tick 不应改变账本分录或分账汇总",
    )
    if "真实模型 Token 用量" in tick_proc.stdout:
        _expect(
            "状态：不可用" in tick_proc.stdout and "本次未测得" in tick_proc.stdout,
            "隔离演示世界的 Token 用量章节应显示“不可用/本次未测得”，不能把未采集当成 0 消耗",
        )
        _say(
            "  说明：最新核心在 tick 中附带真实模型 Token 用量（只读；自世界创建以来）。"
            "本演示的隔离世界没有对应的 DSH 会话日志，因此显示“不可用/本次未测得”；"
            "tokens 为 0 仅表示未采集，不代表真实消耗为 0；只统计 Token，不换算成金额。"
        )
    _say(
        f"  检查：报告已生成（{reports[0].relative_to(home).as_posix()}）；"
        "NEXT_ACTION.md 已生成；tick 前后账本摘要完全一致。"
    )
    _say("")

    # ---- 6. validate ----------------------------------------------------
    _say("【步骤 7】全量校验隔离世界：validate")
    validate_proc = _run_cli(home, "validate")
    _expect("校验通过" in validate_proc.stdout, "validate 应通过")
    _expect("账本分录 3" in validate_proc.stdout, "validate 应报告 3 条账本分录")
    _say("")

    # ---- 7. 结论 --------------------------------------------------------
    _say("=" * 78)
    _say("【诚实分账结论】（来自本次隔离世界的真实运行）")
    _say(
        "- 已验证外部收入（verified_external_revenue）：0 / 空；"
        f"has_verified_external_revenue={summary['has_verified_external_revenue']}。"
    )
    _say("- 未验证/预测外部收入：CNY 250.00（1 笔）—— 单列，不计入已验证收入。")
    _say("- 已验证外部成本：CNY -12.00（1 笔）—— 单列，仅演示虚构支出。")
    _say("- 内部积分（CREDIT）：700 CREDIT（1 笔）—— 单列；即使标 verified，也绝不计入外部收入。")
    _say("- 无凭证 verified external-revenue 尝试：退出码 1，被拒绝且未写入（拒绝后 entry_count=0）。")
    _say("- tick 退出码：0（cycle=1）；validate 退出码：0（校验通过）。")
    _say("")
    _say("边界提醒：verified 只是本地自填标记 + 占位检查，工具不会核验凭证真伪；")
    _say("本演示只在隔离临时世界中用明确标注 DEMO 的虚构凭证演示规则，请勿用于真实账本。")
    _say("")
    _say("*" * 78)
    _say(f"* {DECLARATION}")
    _say("*" * 78)


def _run_and_report(home: Path) -> int:
    try:
        run_demo(home)
        return 0
    except DemoFailure as exc:
        print(f"\n演示失败：{exc}", file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="demo_ledger.py",
        description=(
            "Magic Agent Ledger 隔离演示：在系统临时目录中真实运行现有 CLI，展示"
            "无凭证 verified 收入被拒绝与诚实分账。全部数据为虚构 DEMO，不触碰真实 var。"
        ),
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="保留隔离的临时演示目录并在结束时打印路径（默认自动清理）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _safe_stdio()
    args = _build_parser().parse_args(argv)

    if args.keep:
        home = Path(tempfile.mkdtemp(prefix=DEMO_PREFIX))
        try:
            code = _run_and_report(home)
        except BaseException:
            print(f"演示中止；已保留隔离目录用于排查：{home}", file=sys.stderr)
            raise
        if code == 0:
            _say("")
            _say(f"【--keep】已保留隔离演示目录：{home}")
            _say("目录内全部是虚构 DEMO 数据；检查后请自行清理，切勿导入真实世界账本。")
        else:
            print(f"演示失败；已保留隔离目录用于排查：{home}", file=sys.stderr)
        return code

    with tempfile.TemporaryDirectory(prefix=DEMO_PREFIX) as tmp:
        code = _run_and_report(Path(tmp))
    if code == 0:
        _say("")
        _say("【清理】隔离演示目录已自动删除；本次演示未把真实仓库 var/ 作为世界目录。")
    else:
        print("隔离演示目录已自动清理。", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
