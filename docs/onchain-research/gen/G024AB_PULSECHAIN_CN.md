# G024AB PulseChain

- 公共端点：`https://rpc.pulsechain.com`；chainId 实测 369；snapshot block 27765988，timestamp `2026-10-11T00:41:25Z`，fresh。
- 原窗口：block 27765637–27765988，timestamp `2026-10-10T23:41:35Z`–`2026-10-11T00:41:25Z`，实际 3590 秒；端点归档完整性 UNKNOWN。
- V2/V3 标准 Swap 日志 6,805（V2 6,692、V3 113）；符合至少两条合法 shape 日志的候选 1,692，按 tx hash 排序抽样 50。
- 50/50 tx 与 receipt 可得且 status=1；真实 receipt `transactionIndex` 保留。analyzer 的 `closed_loop` 与 `observed_token_cycle` 均 UNKNOWN；route/net profit/bot identity UNKNOWN。
- receipt 样本 `from` 地址 top1=0.12、HHI=0.036，仅为签名地址集中度，不能解释为 bot 数；bot_count UNKNOWN。
- V4 topic 查询为 0 条；hooks/非标事件未穷尽，仍 UNKNOWN。native 符号/decimals、USD 价格 UNKNOWN。
- 失败费样本：20/352 块（5.68%），top3 `to` 匹配 39 笔、receipt 39、status 已知 39、失败 3；执行费合计 53,508,425,120,482,735,740 wei，native 换算/L1 fee UNKNOWN。
- 未采块费用、全窗失败费用、route、净利、基础设施成本均 UNKNOWN；`closed_fixture=NOT_TESTED`、`WETH/native=NOT_VALIDATED`、G015 未定档。
- 累计请求 175（本次 175、历史 0）；ledger dispatch/post 对齐，raw SHA 核验通过，无 429。
