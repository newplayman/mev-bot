二级最终验收附注：仅接受有界诊断；Polygon当前窗口UNKNOWN，3599秒只历史窗；Kava16笔闭环UNKNOWN，Rootstock3559秒仅时间锚。净利/路线/G015证据待齐，无第三审、无补采。

# G024J Rootstock 普查与方法限制诊断
- 端点与标识：免费端点 `https://public-node.rsk.co`，chainId=30；首快照 block 9314243 / timestamp 1791673820。
- 窗口状态纠错：采集时因 `eth_getLogs` 报错抛出异常，原始 `manifest.json` 中 `window=null`。
- 边界块时间锚：可从真实 raw 边界块（`rootstock-000002`、`000011`–`000013`）证明目标 3600 秒对应的 timestamp anchors only（block 9314135–9314243，ts 1791670261–1791673820，跨度 3559 秒）。
- 方法受限：公共端点对 `eth_getLogs` 返回 RPC error -32601（方法不存在/不可用），未能获得日志；coverage 与 candidate 数量均属 UNKNOWN。
- 指标分列：探测累计请求 14 次，探测运行耗时约 14 秒；与链上冻结窗口（3559 秒时间锚）严格分别列出，不合并成连续采集时长。
- 确定性抽样与闭环：候选量 UNKNOWN，receipt 抽样量 0；未执行闭环诊断；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 费用核算：无候选及 receipt，未执行区块费用抽样；全窗失败费保持 UNKNOWN。
- 证据与定档：route、净利、bot 数、基础设施成本、币种/USD 费用均 UNKNOWN；依据三级规范证据待齐，不冒父验收，不作 G015 定档。
- 请求与账本核数：累计唯一请求 14（含 1 笔 getLogs 失败），ledger 28 条，无 429；全部 14 笔 raw（13 正常 + 1 错误）SHA-256 全量一致。
