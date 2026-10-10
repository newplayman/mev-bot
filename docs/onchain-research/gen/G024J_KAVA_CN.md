二级最终验收附注：仅接受有界诊断；Polygon当前窗口UNKNOWN，3599秒只历史窗；Kava16笔闭环UNKNOWN，Rootstock3559秒仅时间锚。净利/路线/G015证据待齐，无第三审、无补采。

# G024J Kava EVM 普查与闭环未验证诊断
- 端点与标识：免费端点 `https://evm.kava.io`，chainId=2222；首快照 block 22967104 / 2026-10-10T23:10:04Z。
- 实际覆盖窗口：block 22966474–22967104，timestamp 1791670202–1791673799 UTC，共 3597 秒（631 blocks）；latest 快照新鲜。
- 候选提取：窗口内 50 条受支持 Swap logs，16 个含两条 shape-valid V2/V3 Swap 候选 tx；RPC archive/pruning 完整性 UNKNOWN。
- 确定性抽样与 raw 核验：全量 16/16 候选确定性抽样；父验收 2 笔 raw 样本（0x0d14276b... 与 0x1094962e...）receipt/tx 字段离线核验一致。
- 闭环诊断纠错：16 笔候选在公共 `cycle_closure.analyze` 中 `closed_loop` 全部为 `None`（未验证/UNKNOWN），严禁表述为“0闭环/真实闭环0”；`observed_token_cycle=1` 仅作为拓扑诊断标记，非经济闭环。
- 闭环前置条件：closed fixture NOT_TESTED，WETH/native NOT_VALIDATED，full trace 未采，内部转账未知。
- 费用核算：20/631 blocks 抽样，candidate-derived top3 to（`0xab340c...`, `0x9940d8...`）匹配 0 笔；0 匹配不等全窗失败费为 0，全窗失败费保持 UNKNOWN。
- 证据与定档：route、净利、bot 数、基础设施成本、币种/USD 费用均 UNKNOWN；依据三级规范证据待齐，不冒父验收，不作 G015 定档。
- 请求与账本核数：累计唯一请求 69，ledger 138 条，无 RPC/429 报错；全量 69 笔 raw SHA-256 全量一致。
