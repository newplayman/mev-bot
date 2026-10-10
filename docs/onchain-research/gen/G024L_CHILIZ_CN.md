二级验收附注：仅接受有界诊断；66候选样本真实闭环UNKNOWN，不称零闭环。Ronin/Kaia同to抽样13/1笔均成功，只该样本无失败，全窗失败费/完整费用/net/路线/G015证据待齐。链上3600秒窗与实际采集时长分别报告，不外推。

# G024L Chiliz

- 免费端点 chainId=88888（0x15b38）；首快照 block 38301816 / 2026-10-10T23:25:23Z，lag 0.73s（CURRENT）。
- 实际窗口 block 38300616–38301816，timestamp 1791671123–1791674723 UTC，3600 秒；按真实边界块 timestamps 锚定。
- 窗口返回 12 条受支持 Swap topic logs（chunk 1000 blocks），0 个至少含两条 shape-valid V2/V3 Swap 的候选 tx（12 笔 tx 各仅含 1 条 Swap）；RPC archive/pruning 完整性 UNKNOWN。
- 候选 tx 数量为 0，receipt 抽样 0；无候选 tx 输入公共 `cycle_closure.analyze`。
- `closed_loop=true` 0；观察到的 token cycle true 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- route、净利、bot 数、基础设施成本、币种/美元费用均 UNKNOWN；不做 G015 定档。V4 topic 0 条，非标事件未穷尽，UNKNOWN。
- 同 to 费用：20/1201 blocks（1.67%）确定性抽样；因无合格候选 tx，candidate top3 to 为空，匹配到 0 笔 target 交易。
- 已知失败 execution fee 为 UNKNOWN；未扫块费用、全窗失败费、特殊费用均 UNKNOWN。
- 唯一 RPC 请求 44：chainId/latest/边界/日志(2次)/20 full blocks；ledger 88 事件，无 429/错误，raw SHA256 全部复核一致。
