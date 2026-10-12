[BLOCKED] (a)1 flashblock 内有效优先费排序统计未能安全启动新采集

- 目标：免费 Flashblocks 实时流 + 公共 RPC，至少 200 个 sub-block，检验同一 sub-block 内交易是否按 effective priority fee 降序。
- 可复用本地 `gen/c2/c112/d/r2/flashblocks.jsonl` 仅存 9,891 条帧的 `block/index/size/top_keys` 摘要（901 个 block）；没有 `diff.transactions` 原文或费用字段，不能据此测排序。
- 本轮历史查询在 `https://mainnet.base.org` 的 `eth_getLogs` 收到 HTTP 429；按 4xx/429 闸门立即停止该端点，未重试或切换 endpoint。另有 C112 7 日 observer gate/heartbeat 于 2026-10-12T06:50:28Z 显示仍在使用 publicnode；不另开并行外联采集以避免突破 1 并发 / 3 req/s 全局闸门。
- 未采集 200 sub-block，未对“按费排序”作结论。需要在现有 observer 结束后，由 c2 安排单一 gated collector 保存交易原文或 tx fee 字段，再完成统计。
- 无资金、钱包、私钥操作；未发交易。
