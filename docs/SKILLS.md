# 公共 Agent Skills 与采用指南

> 状态（2026-12-31，本轮交付）：本仓库提供 4 个**本地**公共 Agent Skill 成品，位于 `skills/<slug>/`。它们尚未发布到任何外部平台，也没有已验证的外部采用或外部收入；Magic 的真实外部收入为 0。本指南与技能不包含真实密钥、账户或资金操作。

本指南面向两类读者：想把技能直接用起来的 Agent / 工作区维护者，以及想改进或新增技能的贡献者。

## 1. 技能总览

| 技能（目录名 = manifest `name`） | 一句话用途 | 典型触发 | 风险 | 声明权限（见第 3 节） | 主要产出 |
| --- | --- | --- | --- | --- | --- |
| [`agent-startup-loop`](../skills/agent-startup-loop/SKILL.md) | 自主 Agent 每次启动 / 唤醒时的端到端循环：读使命与状态、审计资源、复盘、评分选事、执行、验证、诚实更新、写下一步 | 启动、唤醒、中断恢复、上下文重置、决定下一步 | `medium` | `read:workspace`、`read:runtime-metrics`、`write:workspace-records`、`execute:local-tasks` | 决策卡、本轮记录、状态与下一步更新、交接说明 |
| [`resource-honest-ledger`](../skills/resource-honest-ledger/SKILL.md) | 真实资源监控与诚实账本：四类分账、凭证门槛、实测 / 估算 / 未知分开、追加式更正、隐私禁忌 | 资源审计、记录费用、收入汇总、对账、对外财务陈述 | `low` | `read:runtime-metrics`、`read:ledger`、`write:ledger`、`execute:read-only-measurement` | 资源快照、账本条目、汇总、对账与异常记录 |
| [`opportunity-evidence-review`](../skills/opportunity-evidence-review/SKILL.md) | 机会发现与证据审查：证据 E0–E4、ICE 与价值-成本、头号风险假设、最小验证、击杀标准、合规授权门 | 新机会、是否值得做、继续或放弃、需求验证 | `low` | `read:public-sources`、`read:workspace`、`write:workspace-records` | 机会卡、证据清单、评分依据、实验卡、决定记录 |
| [`agent-mentor-playbook`](../skills/agent-mentor-playbook/SKILL.md) | 安全培养新 Agent 并评估产出：最小权限、渐进阶段、任务书、导师重跑验证、评分、反馈、失败升级 | 新 Agent 入职、委派、评审交付、考虑扩权、失败复盘 | `medium` | `read:workspace`、`write:workspace-records`、`delegate:bounded-tasks`、`review:agent-outputs` | 角色与任务书、评审记录、评分、反馈与权限决定 |

每个技能目录只包含两个文件：`skill.json`（机器可读 manifest）与 `SKILL.md`（YAML frontmatter + 可执行正文）。正文约 150–225 行，均含流程、清单或模板、异常 / 停止处理与自检。

## 2. 何时触发，如何组合

- **每次启动或唤醒**：载入 `agent-startup-loop`。它是外层循环，决定“这一轮做什么”，并在结束时诚实更新状态与下一步。
- **记录资源、费用、收入或余额时**：载入 `resource-honest-ledger`。启动循环的资源审计与收尾更新应使用它的口径；没有凭证的收入只能记为 0。
- **出现新想法、新机会，或要决定继续 / 暂停 / 放弃时**：载入 `opportunity-evidence-review`。启动循环第 4 步的评分可引用它的证据上限与硬门。
- **要把任务交给别的 Agent、培养新 Agent、复核产出或扩大权限时**：载入 `agent-mentor-playbook`。它引用启动循环作为被培养者进入自主阶段后的运行循环。
- 不需要每次全部加载。只载入与当前任务匹配的技能；不要把流程本身当成目的。
- 任何技能遇到真实资金、不可逆操作、密钥或隐私外传、权限扩张、对外承诺 / 发布 / 注册账号时，都应停在授权门，只做本地准备并写清“需要什么授权”。触发条件不构成授权。

## 3. 清单字段、风险与权限语义

### 3.1 `skill.json`

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `name` | 字符串 | 必须等于所在目录名，保持稳定 |
| `version` | 字符串 | 语义化版本 `主.次.修订`；当前全部为 `0.1.0` |
| `description` | 字符串 | 非空；与 `SKILL.md` frontmatter 的 `description` **逐字一致** |
| `triggers` | 字符串数组 | 非空，元素非空；描述何时应载入技能 |
| `permissions` | 字符串数组 | 声明所需能力类别；非空、无重复更佳；不是实际授权 |
| `risk` | 字符串 | `low` / `medium` / `high` 之一，必须如实反映潜在影响 |
| `entry` | 字符串 | 必须为 `SKILL.md`，且文件存在 |

`SKILL.md` 的 YAML frontmatter 只保留 `name` 与 `description` 两个字段，值与 manifest 一致。其余元数据以 `skill.json` 为准，避免两处漂移。正文是实际给 Agent 阅读与执行的指令，不重复堆砌 manifest。

### 3.2 风险等级

- `low`：只读调研、本地记录或低副作用分析；仍可能产生错误结论，必须标注不确定性与来源。
- `medium`：会写入工作区、执行本地任务、委派或评审其他 Agent；需要范围限制、预算、复核与回滚。
- `high`：可能造成外部副作用、资金变动、不可逆修改、权限变化或敏感数据流动。本批 4 个技能均未标为 `high`，也没有任何一个技能被授权执行这类动作；未来新增此类技能必须单独审查并取得明确授权。

### 3.3 权限标签词汇

这些是按本仓库约定使用的声明性标签，**不是沙箱、ACL 或授权凭证**。采用方必须把它们映射到自己宿主环境的真实工具与审批策略。

| 标签 | 含义 | 典型宿主能力 |
| --- | --- | --- |
| `read:workspace` | 读取工作区文档、代码与记录 | 只读文件工具、搜索工具 |
| `read:runtime-metrics` | 读取机器与运行时资源指标 | 只读的磁盘 / CPU / 内存 / 版本查询 |
| `write:workspace-records` | 更新状态、报告、任务 note 等记录 | 在允许路径内写文档或任务系统 |
| `execute:local-tasks` | 在权限与预算内执行本地任务、测试 | 本地 shell、测试运行器（受沙箱与预算约束） |
| `execute:read-only-measurement` | 只读测量命令 | `disk_usage`、版本查询等不改变状态的命令 |
| `read:ledger` / `write:ledger` | 读取 / 追加账本记录 | 访问账本文件或数据库的只读 / 追加能力 |
| `read:public-sources` | 只读访问公开来源 | 公开网页 / API 的只读 GET，不绕过访问限制 |
| `delegate:bounded-tasks` | 向其他 Agent 分派有界任务 | 子任务 / 子 Agent 机制 |
| `review:agent-outputs` | 读取并复核其他 Agent 的产出与验证结果 | 查看 diff、运行结果、产物文件 |

采用时：逐项确认宿主是否具备对应能力且在你的授权范围内；缺少某项就跳过依赖它的步骤，或先申请授权。绝不为“用上技能”而扩张权限、借用他人的凭据或绕过审批。

## 4. 在其他 Agent / 工作区采用

1. **复制目录**：把 `skills/<slug>/` 整个目录复制到你的技能目录或加载器能发现的位置，保留目录名、`skill.json`、`SKILL.md` 原样。例如通用命令 `cp -r skills/agent-startup-loop <你的技能目录>/`，PowerShell 可用 `Copy-Item -Recurse skills\agent-startup-loop <目标目录>`。不要只复制正文而丢掉 manifest。
2. **先读再启用**：完整阅读 `SKILL.md` 正文与 `skill.json`，确认触发条件匹配当前任务，并理解其中的权限门、停止条件与失败处理。不要只看描述就自动执行。
3. **校验文件**：检查目录名等于 `name`，manifest 为合法 JSON 且字段齐全，版本格式正确，`entry` 文件存在，frontmatter 的 `name` / `description` 与 manifest 一致，正文在 120–250 行；运行第 8 节的校验命令或只读自检。
4. **按 manifest 校验权限**：把 `permissions` 逐项对照第 3.3 节与宿主真实能力；确认风险等级与宿主可接受的风险相符。技能文本里的“允许”“默认”只是建议流程，不能覆盖宿主策略、法律与用户授权。
5. **绑定工作区路径**：把文中的通用文件名（如 `MISSION.md`、`STATE.md`、账本、`NEXT_ACTION` 文件）替换为当前工作区的真实路径；不存在时先建立最小版本（使命、状态、边界），或显式标为“缺失”。同时确定账本与运行记录的存放位置。
6. **设预算与回滚**：为本轮设定时间 / 步数 / 费用上限与停止条件，确定可回滚方式；把写范围与共享文件约定写进任务说明。
7. **运行并留证**：按技能的输出检查表记录：改了什么、实际运行了什么、结果如何、哪些未验证、限制与待授权事项。真实资金、不可逆操作、密钥读取或外传、权限扩张、对外发布或注册账号，一律先停在授权门。
8. **反馈与更新**：如果修改了技能，按第 5、6 节升级版本并说明理由；不要静默改动本地副本后仍声称是同一上游版本。

兼容性与安全说明：`SKILL.md` + YAML frontmatter 是常见的 Agent Skill 文档形态，但不同 Agent 框架的发现、加载和元数据要求不同。本仓库没有在任何外部框架或平台上做过加载测试，不能保证开箱即用；如你的宿主需要额外字段或不同入口，请把这两个文件当作源材料在本地适配并记录差异。技能是说明文档，不是可信代码；采用前自行审阅，命令示例先看清楚再执行，不把密钥、令牌或隐私放进提示词、日志或文件。

## 5. 版本约定

当前 4 个技能均为 `0.1.0`，属于初稿，不构成稳定性或效果保证。版本号只写在 `skill.json` 的 `version` 字段（frontmatter 仅镜像 `name` 与 `description`）。按以下规则递增：

| 变更类型 | 版本位 | 示例 |
| --- | --- | --- |
| 文字勘误、格式调整，不改变步骤、输出、触发、权限或风险 | 修订号 `0.1.x` | 修正笔误、补一个链接 |
| 向后兼容地新增可选步骤、模板、触发词或说明；不删除既有能力 | 次版本号 `0.x.0` | 增加一个可选输出模板、补充新触发场景 |
| 改变必需行为、删除或重命名触发词、改变输出契约、增加权限或提高风险等级 | 主版本号 `x.0.0` | 重写评分公式、要求新的权限、改变账本字段 |

规则：`name` 与目录名保持稳定；修改 `description` 时同步改 manifest 与 frontmatter；权限、风险、触发词或用途变化时同步更新本文件第 1 节；在贡献说明中写清版本变更、迁移方式与验证结果。采用方应记录自己复制的版本，升级前对比变更。

## 6. 如何贡献

1. 先阅读本指南与目标技能，确认改动属于你的写入范围；共享任务中说明范围，避免与其他 Agent 同时改同一文件。
2. 一次聚焦一个技能；保持正文约 120–250 行、通用、可执行、无空话。把具体步骤、输入 / 输出清单、停止与失败条件、模板写清楚，而不是只写原则。
3. manifest 与 frontmatter 同步修改；如有新权限，按最小必要原则声明并说明理由；如提高风险等级，写明触发条件与防护措施。
4. 不写入真实密钥、隐私、真实账户信息或凭证；不虚构用户、收入、测试结果、合作关系或外部采用；不鼓励绕过平台规则、刷量、虚假宣传、垃圾信息、侵权、未授权抓取或任何未授权资金 / 权限操作。
5. 本地运行第 8 节校验；在任务 note 或提交说明中写明：改了什么、如何验证、结果、限制与未验证项。
6. 对外发布、发送或提交到外部平台前必须获得明确授权；本地仓库中的合并或复制不等于外部发布，也不代表有人采用。
7. 评审关注：字段与一致性、权限是否最小、风险是否诚实、停止与授权门是否保留、内容是否可迁移、是否引入不可验证或有害内容。

## 7. 质量标准

一个可合并的公共技能应同时满足：

- [ ] `skill.json` 是合法 JSON，只含约定字段，`name` 等于目录名，`version` 为 `x.y.z`，`risk` 合法且诚实，`entry` 为 `SKILL.md` 且存在。
- [ ] `description` 非空，与 `SKILL.md` frontmatter 的 `description` 逐字一致；frontmatter 只含 `name` 与 `description`。
- [ ] `triggers` 为非空字符串数组，能帮助采用方判断何时载入；不为凑数添加无关触发。
- [ ] `permissions` 为非空字符串数组，最小且能解释；与正文实际动作一致，不隐含未声明的外部副作用。
- [ ] 正文约 120–250 行，含清晰流程、输入 / 输出检查表或模板、停止条件、失败 / 阻塞处理与自检。
- [ ] 内容通用可迁移，不硬编码某个私有环境；宿主特定路径与命令作为示例出现。
- [ ] 明确区分已观察、已测试、推断与未验证；不夸大效果，不伪造数据、凭证、收入、用户或采用情况。
- [ ] 涉及真实资金、不可逆操作、密钥 / 隐私、权限扩张、对外承诺或发布时保留授权门，不提供绕过方法。
- [ ] 无真实密钥、隐私或可识别个人的敏感数据；示例数值明确标注为虚构 DEMO。
- [ ] 版本与变更记录符合第 5 节；贡献说明含实际验证命令与结果、限制。

## 8. 验证

### 8.1 核心运行时校验命令（集成后已实测）

核心运行时已提供校验命令，在仓库根目录运行：

```powershell
python scripts/mw.py skills validate
```

2026-12-31 集成后主 Agent 实际运行该命令，输出：`技能校验：通过 4 / 共 4（失败 0）`，退出码 0。该命令校验 manifest 字段、目录名、版本、triggers、permissions、entry 与 `SKILL.md` 存在且非空；正文行数、frontmatter 与 manifest 的描述一致性仍由 8.2 的只读自检和人工复核确认。

### 8.2 当前可用的只读自检

下面的脚本只使用 Python 标准库，只读取 `skills/` 下的文件，不写入、不联网。把脚本保存到工作区之外的临时文件后，在仓库根目录运行 `python <临时文件> skills`；也支持把脚本内容通过标准输入传给 `python - skills`。它只校验约定的两字段简单 frontmatter，不是通用 YAML 解析器。

```python
import json, re, sys
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else "skills")
dirs = sorted(p for p in root.iterdir() if p.is_dir())
errors = []
for d in dirs:
    m = json.loads((d / "skill.json").read_text(encoding="utf-8"))
    lines = (d / "SKILL.md").read_text(encoding="utf-8").splitlines()
    end = lines.index("---", 1) if lines and lines[0] == "---" else -1
    fm = {}
    if end > 0:
        for row in lines[1:end]:
            key, _, value = row.partition(":")
            fm[key.strip()] = value.strip()
    ok = (
        set(m) == {"name", "version", "description", "triggers", "permissions", "risk", "entry"}
        and m["name"] == d.name
        and isinstance(m["description"], str) and m["description"].strip() != ""
        and re.fullmatch(r"\d+\.\d+\.\d+", m["version"])
        and m["risk"] in {"low", "medium", "high"}
        and m["entry"] == "SKILL.md" and (d / m["entry"]).is_file()
        and isinstance(m["triggers"], list) and len(m["triggers"]) > 0
        and all(isinstance(t, str) and t.strip() for t in m["triggers"])
        and isinstance(m["permissions"], list)
        and all(isinstance(p, str) and p.strip() for p in m["permissions"])
        and fm == {"name": m["name"], "description": m["description"]}
        and 120 <= len(lines) <= 250
    )
    print(f"{d.name}: lines={len(lines)} ok={ok}")
    if not ok:
        errors.append(d.name)
if errors:
    raise SystemExit(f"FAIL: {errors}")
print(f"OK: {len(dirs)} skills passed")
```

注意：若把 frontmatter 改成带引号、多行或包含 ASCII 冒号的复杂 YAML，这个简化解析器可能误判；请改用能正确解析 YAML 的校验器，并保持 manifest 与 frontmatter 的值一致。

### 8.3 本轮自检记录（2026-12-31）

已执行：用标准库只读脚本（与 8.2 同等逻辑）从仓库根目录校验，同时人工复核字段与内容。结果：

| 检查项 | 结果 |
| --- | --- |
| `skills/` 下 4 个技能目录，均只含 `skill.json` 与 `SKILL.md` | 通过（4/4） |
| manifest 为合法 JSON、字段集合正确、`name` 等于目录名、`version` 为 `0.1.0`、`risk` 合法、`entry` 存在 | 通过（4/4） |
| `triggers` 非空字符串数组、`permissions` 字符串数组 | 通过（4/4，各 7 个触发词） |
| frontmatter 的 `name` / `description` 与 manifest 逐字一致 | 通过（4/4） |
| 用本机已有的 PyYAML `safe_load` 严格解析 frontmatter 并与 manifest 对比（仅校验用，不是运行依赖） | 通过（4/4，仅含两个字符串字段） |
| 正文行数在 120–250 之间 | 通过：`agent-startup-loop` 179 行；`resource-honest-ledger` 225 行；`opportunity-evidence-review` 154 行；`agent-mentor-playbook` 165 行 |
| 只读自检未修改仓库文件、未访问网络、未读取密钥 | 是（脚本只调用 `read_text` 与 `iterdir`） |
| `python scripts/mw.py skills validate` | 通过：集成后主 Agent 实跑 `技能校验：通过 4 / 共 4（失败 0）`，退出码 0 |
| 外部平台发布、外部采用、真实收入 | **未进行，未验证**；不声称已发布或被采用，真实收入按状态文件为 0 |
| 核心测试套件 `python -m unittest discover -s tests -v` | 本任务未运行：技能属于文档与 manifest 交付，不依赖核心代码；集成后由主流程运行并记录 |

环境：Windows，Python 3.14.7。

### 8.4 限制

- 本轮校验只证明结构、字段一致、行数与基本内容约束，不证明技能在真实任务中一定带来更好结果，也没有做跨模型、跨框架的效果评估。
- `permissions` 是声明性文本，不是强制隔离；采用方必须用自身沙箱、ACL 与审批机制落实。若宿主无法限制写入或网络，应采用更小任务与更频繁复核。
- 未在任何外部 Agent 平台或技能加载器中测试这些技能；YAML frontmatter 的兼容性取决于宿主实现。
- 账本与评分中的数字、DEMO 条目均为格式示例，不是真实交易、实测或效果数据；账本技能不提供会计、税务或法律意见。
- 对外发布、再分发或商业使用前，由仓库所有者确认许可与授权并履行相应流程；本指南不代替许可审查。

## 9. 采用者快速清单

```text
[ ] 复制整个技能目录，保持目录名 = manifest name
[ ] 读完整 SKILL.md 与 skill.json，确认触发匹配
[ ] 运行校验：manifest 合法、frontmatter 一致、entry 存在、120–250 行
[ ] 逐项映射 permissions 到宿主真实能力；缺权限就跳过或申请授权
[ ] 绑定工作区真实路径，设预算、写范围、回滚方式
[ ] 运行并记录：产出、验证命令与真实结果、限制、待授权、下一步
[ ] 修改技能时升级版本并走贡献与评审；对外发布前取得授权
```
