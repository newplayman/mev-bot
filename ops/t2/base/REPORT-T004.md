[BLOCKED] T-004 Morpho Blue Base 清算普查；现有可核证据为 3 条 Liquidate，集中在 1 笔交易，不能代表总体。
机会证据：一笔交易内有 3 个同市场清算；caller 净消耗 0.315864516508456037 ETH 等值，并向 0x52aa 转出 899.182993 USDC。收款关系、同块估值未证，净利未知。
下一步：取得可用的免费历史索引源并完成 20–50 笔独立清算样本，再做市场长尾与执行者画像；不从当前短样本外推。
[NEED-APPROVAL] 若要继续全历史扫描，请用户提供/批准可用的免费 Blockscout 索引 API key 或其他免付费历史日志来源。

本轮窗口仅覆盖区块 52345896–52346895，`base_publicnode` 成功返回 3 条、同一笔交易的 `Liquidate`；扩窗的下一段 1,000 块请求遇 HTTP 403 后停止。成功 receipt 的 3 次重复查询均按发生次数保留，gas+L1 fee 合计 0.000033741336432156 ETH。离线重读全部 15 条 ERC20 Transfer 后，确认 4,111.266280 USDC Morpho FlashLoan 在 logIndex `0x566` 由 caller 等额归还；此前报告称缺少返还 Transfer 是错误，现已更正。USDC caller 流入/流出各 8,383,976,486 raw，净值0；两笔 Swap、WETH Deposit/Withdrawal 与逐地址 signed delta 已在外置 `meta/receipt_address_deltas.json` 核算。另有899,182,993 raw USDC转至0x52aa，执行合约 native ETH 通过wrap/unwrap净流出315,864,516,508,456,037 wei；这是可见现金流，不足以确定最终利润。

数据质量偏差：本轮误将 `.jsonl` 事件账本路径传给 RpcPool 的 `ledger_path`（参数应是 snapshot `.json`，客户端另派生 `.jsonl`）；共享 ledger 可能已被覆盖。已第一时间通知 root，未修复、恢复或删除共享文件。离线更正依据是本轮外置原始 receipt 的 Transfer logIndex `0x566`，FlashLoan event logIndex `0x54a`；没有重抓链上数据。外置 raw/meta 均保留；顶层操作 6 次（head 1、logs 2、receipt 3），可复核 request IDs 5 个，失败 logs 没有返回 request ID。时间窗：约 `2026-10-08T18:11:46Z–18:13:21Z`，首时刻为保守下界。详情见 `docs/base/T004_MORPHO_CENSUS_CN.md`。

离线复核命令输出：`offline_assertions=PASS`；Transfer logs=15；FlashLoan=`4,111,266,280` raw，matching caller→Morpho transfer at log `0x566`=`4,111,266,280`；caller USDC in/out=`8,383,976,486 / 8,383,976,486`；WETH Transfer delta=`-315,864,516,508,456,037` wei，Deposit `+384,656,296,995,444,160`、Withdrawal `-68,791,780,486,988,123` 后 WETH token delta=`0`、wrap/unwrap native ETH delta=`-315,864,516,508,456,037` wei；两笔 Swap 与 Transfer 完全匹配。收款地址0x52aa获899,182,993 raw USDC，关联/估值未知。
