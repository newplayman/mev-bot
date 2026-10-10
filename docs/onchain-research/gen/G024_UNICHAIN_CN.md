# G-024 Unichain（离线修订）

> 一级裁决附注（21:40Z）：部分接受为有界诊断。循环闭合、失败交易费、请求 ledger 都没完成，净利和路线 = UNKNOWN；Arbitrum / Unichain / Ink 处理状态 = 证据待齐，不定档。

- 原raw receipts SHA256：`5767d965ece5dd1fc13947de69e9c8039ef88a259263118df2b6d1659b2ed32d`。
- 原冻结窗口标签2026-10-10 19:47:26Z–20:47:26Z；日志timestamp实际覆盖19:48:20Z–20:47:26Z。
- raw receipts SHA见外置 replay_manifest.json；本次RPC=0，历史调用数UNKNOWN。
- 331日志、292 tx、27候选；27/27 receipt join；全量候选≤300，SHA排序规则见清单。
- 原“0 cyclic”仅是模型观测结果；候选判定重新标UNKNOWN，确认闭环0，不代表全链零机会。
- 样例1 `0x80287c8a…9b53736`：block60916787/index5，4个Swap；gas370531×2250000=833,694,750,000 wei；l1Fee3,656,524,681；合计837,351,274,681 wei。
- 样例2 `0x098159c3…45f1104f`：block60914077/index5，2个Swap；gas885088×1500000=1,327,632,000,000 wei；l1Fee5,104,325,290；合计1,332,736,325,290 wei。
- 两例池身份/资产顺序与闭环均未由原件证明，归UNKNOWN；V4 unexplained亦UNKNOWN，不归真实非循环。
- 抽样from top1为5/27（18.5%），to top1为6/27（22.2%），仅笔数份额。
- 报价为窗口中点附近参考值，不是交易同块可卖价；可达净利、失败成本与infra覆盖率UNKNOWN。
- G015：证据待齐（不定档）；取得池/ABI/token身份、闭环和可执行价格后再评估。
