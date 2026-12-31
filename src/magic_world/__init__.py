"""Magic World 核心运行时（Python >=3.11，纯标准库）。

模块划分：

- ``world``：世界根目录、``var/world.json`` 状态与 journal。
- ``storage``：UTC 时间、原子写入、JSONL 与跨平台文件锁。
- ``resources``：真实本机资源审计。
- ``policy``：只做规则判断的策略门。
- ``opportunities`` / ``tasks`` / ``ledger`` / ``agents`` / ``skills``：领域模型。
- ``state_view``：受管 STATE.md 区块与状态摘要。
- ``tick``：一轮自主循环（初始化、审计、维护任务、选择、报告、刷新状态）。
- ``validate``：全量数据校验。
- ``cli``：命令行入口。
"""

__version__ = "0.1.0"

