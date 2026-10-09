[DONE] T-004-R016-SUMMARY
Base 90 日 API 集为 3,224 条事件 / 1,841 笔交易；30 日为 2,384 条 / 1,249 笔。
10 笔独立交易、12 条事件链上抽核全部通过；R015 两份 receipt 已复用。
当前估价重估下，90 日 3,218 条 repaid 可估，gross 2,938 条可估；30 日分别为 2,382 与 2,108。
金额分桶是清算额 `repaid`，不是仓位全债务；gross 只是当前价格下的抵押品减债务估值。
真实交易时价格、可执行兑换、滑点、收款人利润归属和全体交易费用未证；严格净利保持 unknown。

官方 API 分页集及冻结范围见 [`REPORT-T004-R016-AUDIT.md`](REPORT-T004-R016-AUDIT.md)；原始 17 页和 coverage 在外盘 `T-004/R016/official_90d/`。官方页面共 3,224 个唯一事件 key、1,841 个 tx、78 个 market、220 个 liquidator；30 日子集 2,384 个事件 / 1,249 tx。价格 join 复用 t005 已存的 78 market active-price snapshot（外盘 `T-004/R016/prices/active_market_prices_page_000.json`）：143/156 market-asset sides 有 USD price，13 个为空；采集时间约 2026-10-08T20:50:29Z 至 2026-10-09T00:18:59Z，不是交易时间价格。没有为本分析额外请求价格或交易行情。

下面的 repaid USD 桶仅为历史 token 数量乘异步当前价格后的**名义重估**。repaid 是该次清算偿还额；Morpho 部分清算可能只处理仓位的一部分，不能将桶当作全仓债务规模。gross = seized collateral 当前估值 − repaid debt 当前估值，不含执行费、滑点或变现约束。

| 窗口 | repaid < $100 | $100–1k | $1k–10k | >$10k | repaid unknown | gross 可估 n / median / P90 | 上市 / 未上市事件 |
|---|---:|---:|---:|---:|---:|---|---:|
| 90 日 | 1,787 | 844 | 432 | 155 | 6 | 2,938 / $12.93 / $584.68 | 2,793 / 431 |
| 30 日 | 1,314 | 623 | 333 | 112 | 2 | 2,108 / $12.84 / $543.28 | 2,066 / 318 |

gross 估值方向（非利润）：90 日可估事件为 2,834 正、104 负、0 零，另 286 条因至少一侧资产无现价而 unknown；30 日为 2,092 正、16 负、0 零、276 unknown。四条 loan/collateral 为同一 token 的事件，其原始 seized−repaid 均为正 token 数；这只反映协议事件数量差，不代表其可卖出或成本后盈利。

按 API `market.listed` 分层的现价 gross 重估：90 日已上市 2,793 行全有价格，median `$15.59` / P90 `$614.41`；未上市 431 行中仅 145 行两侧都有价格，priced-subset median `$0.000764` / P90 `$3.83`，余 286 行 unknown。未上市的 priced subset 不能代表未上市整体，也不能当作套利利润。这里“同一 token”按 loan/collateral token 地址相等统计，两个字段地址与 symbol 交叉核对均为 4 行。

API 的 220 个清算者按事件行计数，最多的单一地址有 431/3,224（13.4%）；前五名合计 1,137/3,224（35.3%）。376 笔交易有多条 liquidation event，最多 30 条；所以 gas 是 tx 级共同费用，不能将同一批次费用按 borrower 独立利润重复计入。

抽核样本中的 12 条事件按 repaid 当前估价分桶：`<$100 n=8`、`$100–1k n=2`、`$1k–10k n=1`、`>$10k n=1`、unknown n=0；其中 gross 中位数分别为 `$0.75 (7/8 可估)`、`$86.43 (2/2)`、`$234.17 (1/1)`、`$22,458.26 (1/1)`。样本非全量随机代表，不能外推总体各规模机会。12 条 gross 估值为 10 正、1 负、1 unknown；其中 4 条在 API 标为 unlisted。

样本 10 笔交易实际 receipt fee 均可计算 L2 `gasUsed × effectiveGasPrice` + L1 `l1Fee` 一次；按当前 WETH 估价后 tx fee 中位约 `$0.088`。对同交易所有事件聚合的 9 笔完整当前 gross proxy 扣该 tx fee proxy，中位约 `$3.25`；第 10 笔 collateral 无当前价，未以 0 填充。该数只用作敏感性参考：收据的普通执行者费用不能证明本任务可实现的 callback gas，也没有历史路由报价和资产收款归属。严格净利所有样本均 unknown。

清算者集中度、规模桶、全量 gross 分布来自官方 API 行，不是链上逐条收据验证结果。抽核细节、8 个收据 request ID、两个恢复成功的 endpoint error、实际共享 ledger 20 begin / Alchemy 0 见 [`REPORT-T004-R016-VERIFY.md`](REPORT-T004-R016-VERIFY.md)。代码复现：`python3 tools/t004_r016_analysis.py`（离线）；本次链上只读命令见 verify 报告。工具与原始数据外置路径分别为 `tools/t004_r016_{verify_sample,analysis}.py` 和 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016/`。
