[BLOCKED] T-004 Morpho Blue Base 清算普查；现有可核证据为 3 条 Liquidate，集中在 1 笔交易，不能代表总体。
机会证据：该交易偿还 3,207.976138 USDC、收到 1.390763091206640352 WETH；税前盈亏平衡价约 2,306.63 USDC/WETH，扣费后是否为正未知。
下一步：取得可用的免费历史索引源并完成 20–50 笔独立清算样本，再做市场长尾与执行者画像；不从当前短样本外推。
[NEED-APPROVAL] 若要继续全历史扫描，请用户提供/批准可用的免费 Blockscout 索引 API key 或其他免付费历史日志来源。

本轮窗口仅覆盖区块 52345896–52346895，`base_publicnode` 成功返回 3 条、同一笔交易的 `Liquidate`；扩窗的下一段 1,000 块请求遇 HTTP 403 后停止。成功 receipt 的 3 次重复查询均按发生次数保留，gas+L1 fee 合计 0.000033741336432156 ETH。Receipt Transfer 证明每笔清算的 WETH collateral 转出与 USDC repayment 金额，但含 4,111.266280 USDC Morpho FlashLoan、目前 Transfer 未能闭合返款；无同块定价、滑点和完整资金流，不能给净利结论。

数据质量偏差：本轮误将 `.jsonl` 事件账本路径传给 RpcPool 的 `ledger_path`（参数应是 snapshot `.json`，客户端另派生 `.jsonl`）；共享 ledger 可能已被覆盖。已第一时间通知 root，未修复、恢复或删除共享文件。外置 raw/meta 均保留；顶层操作 6 次（head 1、logs 2、receipt 3），可复核 request IDs 5 个，失败 logs 没有返回 request ID。时间窗：约 `2026-10-08T18:11:46Z–18:13:21Z`，首时刻为保守下界。详情见 `docs/base/T004_MORPHO_CENSUS_CN.md`。
