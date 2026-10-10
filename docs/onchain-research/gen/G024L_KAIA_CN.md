二级验收附注：仅接受有界诊断；66候选样本真实闭环UNKNOWN，不称零闭环。Ronin/Kaia同to抽样13/1笔均成功，只该样本无失败，全窗失败费/完整费用/net/路线/G015证据待齐。链上3600秒窗与实际采集时长分别报告，不外推。

# G024L Kaia

- 免费端点 chainId=8217（0x2019）；首快照 block 229472155 / 2026-10-10T23:26:09Z，lag -0.93s（CURRENT）。
- 实际窗口 block 229468555–229472155，timestamp 1791671170–1791674770 UTC，3600 秒；按真实边界块 timestamps 锚定。
- 窗口返回 111 条受支持 Swap topic logs（chunk 1000 blocks），16 个至少含两条 shape-valid V2/V3 Swap 的候选 tx；RPC archive/pruning 完整性 UNKNOWN。
- 确定性 hash 排序抽样 16/16 候选 tx（上限50），保存完整真实 tx/receipt；receipt 日志交公共 `cycle_closure.analyze(tx,receipt)`。
- `closed_loop=true` 0；观察到的 token cycle true 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- route、净利、bot 数、基础设施成本、币种/美元费用均 UNKNOWN；不做 G015 定档。V4 topic 0 条，非标事件未穷尽，UNKNOWN。
- 同 to 费用：20/3601 blocks（0.56%）确定性抽样；top3 来自候选 tx `to`，匹配 1 笔真实 tx+receipt，status 1 known：1 success、0 failed。
- 已知失败 execution fee 为 UNKNOWN（样本内无失败 tx）；未扫块费用、全窗失败费、特殊费用均 UNKNOWN，不把样本零失败当全窗 0。
- 唯一 RPC 请求 81：chainId/latest/边界/日志(4次)/16对 tx+receipt/20 full blocks/1 receipt；ledger 162 事件，无 429/错误，raw SHA256 全部复核一致。
