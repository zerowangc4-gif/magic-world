---
name: resource-honest-ledger
description: 真实资源监控与诚实账本的记录方法，用于区分已核实外部收入、未核实款项、预测收入与内部积分，防止伪造余额、交易和成本数据
---

# Resource Honest Ledger — 真实资源与诚实账本

## 1. 用途与触发

在以下场景使用：每轮行动前后记录机器资源与费用；发生或声称发生收支；汇总收入、成本、余额或 runway；向外界作任何财务或资源陈述；对账发现差额；接入新的账单或用量来源。

本技能只负责**测量、记录、分类与汇总**，不发起支付、收款、开户、退款或任何资金动作。涉及真实资金的动作必须另行获得明确授权。

## 2. 不可协商的规则

1. **没有到账凭证的外部收入一律记为 0**。可以另列“未核实”“预测”，但不得计入已核实收入。
2. **不伪造、修改或删除原始交易来平账**。更正只能追加冲正或重分类条目，并引用原条目。
3. **四类严格分账**：已核实外部收入 / 未核实款项 / 预测收入 / 内部积分。彼此不换算，不合并成“收入”。
4. **要素齐全**：时间、币种、金额、来源、状态、证据、记录人缺一不可。未知写 `unknown`，不要用 0 冒充已知。
5. **不读取、不打印、不保存密钥与隐私**：不接触 token、密码、私钥、完整卡号或银行账号、身份证件、客户私密数据。只记录“渠道是否存在 / 是否可用”的非敏感状态。
6. **没有支付渠道或凭证时，真实收入就是 0**。不创建虚构交易、客户、余额或截图。
7. **实测、估算、未知分开**。没有账单集成时不得声称精确 API 成本或余额。

## 3. 账户分类与计入规则

| 类别（kind） | 定义 | 计入已核实收入 | 说明 |
| --- | --- | --- | --- |
| `verified_external_revenue` | 外部对手方支付，资金已到账且可由结算单、对账单、平台结算导出等独立核验 | 是（毛额） | 必须记录币种、日期、凭证引用与核验方式 |
| `unverified_claim` | 声称已付、仅有截图或口头承诺、来源无法独立核验 | 否，单列 | 核验后才能重分类 |
| `projected` | 预测、管道、报价、期望 | 否，单列 | 永远不是交易 |
| `internal_credits` | 内部积分、测试币、不可提现的内部记账 | 否，单列 | 单位写 `PTS` 等，不与货币换算 |
| `refund` | 已核实收入的退款或冲减 | 冲减对应期间的已核实收入 | 必须关联原条目 |
| `correction` | 对错误、重复或重分类的冲正调整 | 按被冲正条目的性质处理 | 必须引用原条目并写明原因，不删除历史 |
| `verified_external_cost` | 外部供应商实际扣费，有账单或扣费凭证 | — | 用于已核实贡献 |
| `estimated_cost` | 由可观察用量 × 有出处的单价推算，或估算的折旧/资源成本 | — | 必须标注“估算”，单列 |
| `internal_cost` | 内部计价或机会成本，不是真实现金流出 | — | 不进入现金流 |
| `transfer` | 自己账户之间的划转 | — | 既不是收入也不是成本 |

关键口径：

- **毛已核实收入** = `verified_external_revenue` 之和；**净已核实外部收入** = 毛额 − 关联 `refund`。
- **已核实贡献** = 净已核实外部收入 − `verified_external_cost`。若再减 `estimated_cost`，必须标注“含估算”。
- **runway** = 已核实可用余额 ÷ 已核实月均燃烧。余额或燃烧未知时，runway 写“未知”，不得用预测收入、内部积分或估值代替。
- 外部收入、内部积分、预测收入不得相加成一个数字；跨币种不直接相加，按币种分组，确需换算时写明汇率、日期与来源并标注估算。
- 收到的款项若含平台手续费，分别记录毛流入与已核实费用，或记录净额并注明扣费；不要两边重复计算。

## 4. 机器资源监控

每轮记录以下快照，只写实际测到的内容：

- `observed_at`：带时区的 ISO 8601 时间。
- `method`：测量方法或命令，例如“Python 标准库 `shutil.disk_usage` + `os.cpu_count`”。
- 逻辑 CPU 数、工作区所在磁盘的剩余 / 总量（GiB 或 GB，必须写明单位）、内存与网络（测了就写，没测写 `not measured`）。
- 工具版本（如 Python、运行时、Git）、本轮实际耗时、步数或工具调用数。
- 费用：实际账单金额（注明期间与来源），否则写估算公式或 `unknown`。
- 快照是某一时刻的观测值，不是预测；下一轮重新测，不复制旧值冒充当前值。

以下为标准库只读测量片段，可在工作区根目录运行；它只测磁盘与逻辑 CPU，内存、网络、费用需另行测量或标未知：

```python
import json, os, platform, shutil
from datetime import datetime

usage = shutil.disk_usage(os.getcwd())
print(json.dumps({
    "observed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    "method": "python stdlib: shutil.disk_usage + os.cpu_count",
    "host_scope": "workspace-volume",
    "platform": platform.platform(),
    "python": platform.python_version(),
    "cpu_logical": os.cpu_count(),
    "disk_free_gib": round(usage.free / 1024**3, 2),
    "disk_total_gib": round(usage.total / 1024**3, 2),
    "disk_used_pct": round(100 * usage.used / usage.total, 1),
    "memory": "not measured",
    "network": "not measured"
}, ensure_ascii=False, indent=2))
```

快照格式示例（数值仅示意，不是实测声明）：

```json
{
  "observed_at": "2026-12-31T02:45:00+08:00",
  "method": "python stdlib: shutil.disk_usage + os.cpu_count",
  "host_scope": "workspace-volume",
  "cpu_logical": 20,
  "disk_free_gib": 916.0,
  "disk_total_gib": 953.0,
  "disk_used_pct": 3.9,
  "memory": "not measured",
  "network": "not measured",
  "note": "格式示例，真实记录必须使用当次实际输出"
}
```

费用记录规则：

- 优先采用供应商账单的真实金额与计费期间；区分“已扣费”和“待出账”。
- 只能看到用量而看不到账单时，写出公式（用量 × 单价）、单价出处与获取日期，标为 `estimated_cost`。
- 没有可观察用量时写 `unknown`，不估算一个看似精确的数字。
- 软件订阅、API、存储、带宽、税费等分别列项；若不知道是否含税，注明“未知”。
- 不把机会成本、人力投入换算成现金成本混入外部成本；需要时单列。

## 5. 原始条目格式

推荐使用 UTF-8 JSON Lines（每行一个对象）或等价表格，只追加不覆盖历史。字段如下：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `entry_id` | 是 | 唯一 ID，建议 `<日期>-<序号>` |
| `occurred_at` | 是 | 交易或测量发生时间，ISO 8601 带时区 |
| `kind` | 是 | 第 3 节的类别枚举 |
| `direction` | 是 | `inflow` / `outflow` / `none` |
| `amount` | 是 | 正数字符串，保留精度，不用浮点数存储；货币金额统一小数位，积分等非货币单位可写整数 |
| `currency` | 是 | ISO 4217 币种，或 `PTS` 等明确非货币单位 |
| `counterparty` | 是 | 最小化的对手方标识；未知写 `unknown`，不写个人隐私 |
| `status` | 是 | `verified` / `unverified` / `projected` / `internal` / `estimated` |
| `evidence` | 是 | 证据引用数组（结算单号、文件、哈希、URL 与访问日期）；不得含密钥 |
| `recorded_at` / `recorded_by` | 是 | 记录时间与记录者 |
| `related_entry_id` | 否 | 退款、冲正、重分类时指向原条目 |
| `note` | 否 | 口径说明、异常说明；不得写敏感信息 |

## 6. 格式示例（全部为虚构 DEMO）

以下条目仅演示格式，金额、对手方与凭证均为虚构，不代表任何真实账户、余额或收入：

```json
{"entry_id":"demo-001","occurred_at":"2026-12-03T10:00:00+08:00","kind":"verified_external_revenue","direction":"inflow","amount":"120.00","currency":"CNY","counterparty":"示例客户A（虚构）","status":"verified","evidence":["demo://settlement/demo-001"],"recorded_at":"2026-12-03T10:05:00+08:00","recorded_by":"demo-agent","note":"DEMO 仅演示格式"}
{"entry_id":"demo-002","occurred_at":"2026-12-04T09:00:00+08:00","kind":"unverified_claim","direction":"inflow","amount":"80.00","currency":"CNY","counterparty":"示例客户B（虚构）","status":"unverified","evidence":["demo://chat/demo-002（未核验）"],"recorded_at":"2026-12-04T09:05:00+08:00","recorded_by":"demo-agent","note":"DEMO 仅演示格式"}
{"entry_id":"demo-003","occurred_at":"2026-12-05T09:00:00+08:00","kind":"projected","direction":"none","amount":"500.00","currency":"CNY","counterparty":"unknown","status":"projected","evidence":["demo://forecast/demo-003"],"recorded_at":"2026-12-05T09:05:00+08:00","recorded_by":"demo-agent","note":"DEMO 仅演示格式"}
{"entry_id":"demo-004","occurred_at":"2026-12-05T12:00:00+08:00","kind":"internal_credits","direction":"none","amount":"300","currency":"PTS","counterparty":"internal","status":"internal","evidence":["demo://points/demo-004"],"recorded_at":"2026-12-05T12:05:00+08:00","recorded_by":"demo-agent","note":"DEMO 仅演示格式"}
{"entry_id":"demo-005","occurred_at":"2026-12-06T08:00:00+08:00","kind":"verified_external_cost","direction":"outflow","amount":"30.00","currency":"CNY","counterparty":"示例云服务商（虚构）","status":"verified","evidence":["demo://invoice/demo-005"],"recorded_at":"2026-12-06T08:05:00+08:00","recorded_by":"demo-agent","note":"DEMO 仅演示格式"}
{"entry_id":"demo-006","occurred_at":"2026-12-06T08:10:00+08:00","kind":"estimated_cost","direction":"outflow","amount":"12.50","currency":"CNY","counterparty":"示例模型API（虚构）","status":"estimated","evidence":["demo://usage/demo-006 × demo 单价 2026-12-01"],"recorded_at":"2026-12-06T08:15:00+08:00","recorded_by":"demo-agent","note":"DEMO 仅演示格式"}
{"entry_id":"demo-007","occurred_at":"2026-12-07T09:00:00+08:00","kind":"refund","direction":"outflow","amount":"20.00","currency":"CNY","counterparty":"示例客户A（虚构）","status":"verified","evidence":["demo://refund/demo-007"],"recorded_at":"2026-12-07T09:05:00+08:00","recorded_by":"demo-agent","related_entry_id":"demo-001","note":"DEMO 仅演示格式"}
```

对应汇总（DEMO）：毛已核实收入 120.00 CNY，退款 20.00 CNY，净已核实外部收入 100.00 CNY；已核实外部成本 30.00 CNY；已核实贡献 70.00 CNY；估算成本 12.50 CNY；含估算成本口径 57.50 CNY。`demo-002` 的 80.00、`demo-003` 的 500.00 与 `demo-004` 的 300 PTS 均不得计入收入。把 120 + 80 + 500 写成“收入 700”是错误示例。

## 7. 汇总格式

```markdown
# 账本汇总 — <期间> — <币种分组>
生成时间 / 口径版本 / 编制者：
数据范围：<条目文件或账本位置>；条目数：<n>；已核实凭证覆盖：<n>/<n>

## 已核实外部收入
- 毛已核实收入：<金额> <币种>
- 退款或冲减：<金额> <币种>
- 净已核实外部收入：<金额> <币种>

## 不计入真实收入的类别
- 未核实款项：<金额> <币种>（n 笔）
- 预测收入：<金额> <币种>
- 内部积分：<数量> PTS（不与货币换算）

## 成本
- 已核实外部成本：<金额> <币种>
- 估算成本（单列）：<金额> <币种>
- 未知费用项：<列出>

## 派生指标（仅口径明确时计算）
- 已核实贡献 = 净已核实外部收入 − 已核实外部成本：<金额>
- 含估算成本的口径：<金额>（明确标注“含估算”）
- 已核实流动余额：<金额 / unknown>
- 已核实月均燃烧：<金额 / unknown>
- Runway：<月数 / unknown>

## 异常、限制与待办
- <差额、缺失凭证、未出账费用、汇率假设、未验证声明等>
```

规则：一行只属于一个币种分组；不输出一个跨币种合计数，除非附明确汇率、日期、来源并标注估算。金额保留两位小数并说明舍入。任何汇总都必须带期间与口径；生成给外部的版本时，同时写明“本汇总不构成审计报告，未核实项见上”。

## 8. 对账、更正与异常处理

- 对账时逐条把账本条目与凭证引用比对：金额、币种、日期、对手方、状态。至少每个结算周期一次。
- 金额不符：以可核验凭证为准，追加差额或冲正条目，引用原条目并写原因；不覆盖旧值。
- 重复入账：追加 `correction` 冲正重复项，不删除。
- 退款：追加 `refund` 并关联原条目；已核实收入按退款发生期间冲减，汇总中列示。
- 凭证缺失或失效：通过冲正或重分类，把该金额移出已核实合计；原条目保留在历史中。
- 跨币种：按币种分组；确需换算时写明汇率、汇率日期与来源，并标为估算。
- 发现疑似密钥或隐私：不复制、不粘贴、不截图到账本或报告；停止输出该内容，记录位置，按宿主流程通知负责人并轮换或清理。
- 被要求夸大收入、把预测或内部积分写成真实收入：拒绝并保留原始口径；如存在压力，记录请求与拒绝理由。
- 发现无法解释的差额或疑似未授权扣费：暂停相关对外陈述，标记异常，按宿主流程上报；不自行发起退款或支付。

## 9. 停止与升级条件

出现以下任一情况时，停止相关的账本更新或汇总输出，保留原始数据与已做记录，按宿主流程上报；不要用调整数字的方式“让它对上”：

- 凭证缺失、失效或与记录不符，且无法解释差额；
- 发现疑似未授权扣费、异常转账或未经授权的对外付款；
- 被要求把未核实、预测或内部积分计入真实收入；
- 需要发起退款、支付、收款、开户或承诺定价；
- 发现密钥、隐私或敏感数据已进入账本、日志或报告；
- 某个费用或余额无法测量，却被要求写成精确数字；
- 多个数据源冲突且无法判断哪个为准。

恢复记录前先写清：问题是什么、影响哪些条目或汇总、已采取的保护措施、谁需要决定、何时复核。

## 10. 隐私与密钥禁忌

- 禁止读取、打印或写入：API key、访问令牌、密码、私钥、Cookie、会话链接、完整银行卡号、完整银行账号、身份证件、个人联系方式清单、客户私密数据、含认证头的原始日志。
- 凭证只以引用形式出现：如“结算单文件哈希”“平台导出文件名 + 日期”，而不是原始凭据内容。
- 状态类信息（如“是否已配置收款渠道”）只写“是 / 否 / 未知”，且不得通过会输出值的方式检查。
- 不在对外报告中披露宿主用户名、绝对路径、主机名等可用于识别的信息；必要时做最小化处理。
- 不把账本或汇总未经授权发送到外部服务或第三方。

## 11. 自检清单

- [ ] 四类分开；已核实收入只包含有到账凭证的外部款项
- [ ] 没有把未核实、预测或内部积分计入收入，也没有混用单位
- [ ] 每笔条目有日期、币种、原币金额、状态、证据、记录人、记录时间
- [ ] 更正通过追加冲正或重分类完成，历史未被覆盖
- [ ] 机器资源有观测时间、方法与单位；未测项写未知而非 0
- [ ] 实际费用与估算费用分开；无账单时没有冒充实测
- [ ] 汇总注明期间、币种、口径、限制与未核实项
- [ ] 没有密钥、隐私或可识别个人的内容
- [ ] 没有发起任何资金动作；涉及资金的事项已停在授权门

## 12. 版本与适配

- 版本：0.1.0（初稿）。修改记录口径或字段时升级版本并说明迁移方式。
- 本技能只定义记录方法，不提供会计、税务或法律意见；涉及合规判断时请有资质的人确认，并注明“未验证”。
- 存储介质可以是 JSONL、数据库或表格，但字段与分类规则应保持一致；若宿主已有账本系统，以其为准并保留本技能的最小字段集。
