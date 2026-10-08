[DONE] R014 离线前态与反事实 join 已完成；无新增网络请求。
机会证据：top10 冻结窗 931/931 条成功 Swap 均可恢复前一条事件；top10 内 0 笔交易含多条候选 pair 事件。
覆盖：样本来自已捕获 T-007 OP-r012/R014 页；20 条月度分层样本有事件/前态 join，独立代表事件报价 10 条、receipt 8 条。
利润：严格“两块前同 lot cap + 曲线阈值”证据为 0；缺同 lot 历史 cap 时均为 unknown，不把终块报价当执行价格。
下一步：t004 可按下述 hash/pair/前态复用；异币只有实际 token→WETH 现金流与对应费用齐备后才进入净额判断。

R014 `top10_candidates.json` 的前十是基于冻结 30 日内每 pair 独立交易数排序。重新读取已保存 Blockscout 原页，以 `(pair, txHash, logIndex)` 去重后得到 931 条事件、931 个不同 tx；这些 pair 内没有一笔 tx 含多条 top10 事件。按 pair、block、logIndex 排序，931 条事件都在已保存页中找到此前一条成功 `SwappedExactAmountOut` 事件（缺前态 0）。这只恢复 TPDA 的事件锚点，不证明完整前置余额或策略当时可执行。各 pair 的覆盖标记均为 `boundary_reached`，即已到 30 日窗口下界；它不证明 Blockscout 在冻结 head 的索引完整。

period 可由 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r008-history/factory_paircreated_coverage.json` 的官方 `PairCreated` 页第二个 data word 解码（uint64）；top10 10/10 pair 都有该证据。前态记录、period、候选 tx、quote/receipt 的精确 join 已写入 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r014/offline_counterfactual_summary.json`。20 条额外月度分层样本均成功匹配冻结窗事件并找到前态；本目录对应的 `stratified_two_per_pair.json` 仅定义选样，未携带这些 tx 的 quote/receipt。可复用的代表 tx 报价集是 `full_quote_probe_raw.json` 的 10 条；`receipt_quote_probe_raw.json` 含其中 8 笔 receipt。故不将该组代表点误称为额外 20/21 个已报价、已取 receipt 的样本。

公式接口：同币或已由同块证据估值的 lot 记 `V`（WETH），交易费 `fee`（WETH），目标余量 `X`，输入预算 `B=V-fee-X`。存在 period `T` 与前一成功事件 `(A,L)` 时，`B≥100` 的固定 lot 首个满足 TPDA 输入价 `P(t)≤B` 的整数秒为 `A + floor(T·L/(B+1)) + 1`。该式是条件固定 lot 反事实；`source.maxAmountOut` 可能变化。严格样本还要求同一 lot 在至少两个前置实测块可用且 cap 足额；top10 本轮没有任何该类 cap 证据，因此 strict 可达数必须保持 unknown/0 verified，而非把 931 条事件当机会数。费用缺失、路径缺失、token/underlying 未能估价时保持 unknown。

离线核查还解释了 rank 1 代表 tx `0xed5ddaea455f14afe5d6dabb3364ef829f193d253c521da06c4b7ea1cc7bde5c` 的报价差异：该 tx 的真实转账页显示 19.113191 USDC 从 Prize USDC vault share 赎回路径流出，进入 WETH/USDC pool `0x478946bcd4a5a22b316470f5486fafb928c0ba25`，随后返回 0.007765308391994883 WETH；TPDA pair 输入为 0.007727389057151951 WETH。液化器向 tx.from 转出 0.000025405954344765 WETH，并向另一地址转出 0.000012513380498167 WETH；Blockscout tx 详情记录费用 0.000000025514003621 WETH 等值，tx.from 的已知转出减该 fee 代理约为 +0.000025380440341144 WETH。R014 代表点的标准 V3 fee100 终块报价为 0.006536447222571313 WETH，低于实际捕获的池转账量；实际 tx 使用的 pool/区块执行流与终块 quote 不同，终块状态可能已被本笔及同块交易改变。该 indexed transfer/tx-detail 证据解释这笔差异，不构成完整 native ETH 内部流或其他 pair 的可执行利润证明。

复现命令：`python3 research/base/analyze_t007_r014_counterfactual.py`。输出摘要在外置盘，不将原始日志复制进 git。验证：`python3 -m py_compile research/base/analyze_t007_r014_counterfactual.py` 通过；运行输出 `top10_raw_event_count=931`, `top10_predecessor_recovered_event_count=931`, `top10_predecessor_missing_event_count=0`, `same_tx_multiple_top10_events=0`, `strict_two_block_same_lot_cap_proven_count=0`, `additional_stratified_join_count=20`（20/20 有前态）、`representative_quote_join_count=10`（10/10 有前态，8/10 有 receipt）。

### rank3 WETH-underlying 条件毛差敏感性（补充）

Rank 3 pair `0x006e714accbfeecd561a9b590e919402e871a91d` 的 120 条冻结窗事件按条件 `gross_raw = amountOut_raw − amountIn_raw` 计算。假设整窗每份 vault share 都能 1:1 兑换为 WETH，毛差中位数为 `1,024,459,852,258 wei`（0.000001024459852258 WETH），最大 `15,279,379,301,679 wei`（0.000015279379301679 WETH），最小 `96,675,309,932 wei`。超过 X=0.0001、0.0003、0.001 WETH 的事件数均为 0；各档最大毛差分别短 `84,720,620,698,321`、`284,720,620,698,321`、`984,720,620,698,321 wei`。这些是未扣费用的条件毛差，不等于 realized/net profit；三处 `asset()`/`previewRedeem()` 采样只能确认对应时点与 lot 的 underlying=WETH 且 preview 数值等于 amountOut，不能推断整窗兑换率不变。

样本证据：起点 block 156657537 amountOut=previewRedeem=`1385220150362808`（request IDs `c9d8225f281d4af79e1779363ff31bc3`, `b82b67a8bed1481da556df9ee977c54d`）；中段 block 157295036 `1346060730196688`（`87101845f51345ceabca42ffc757ff11`, `6b5850991a6341e7b19aa12b98412cab`）；末段代表 block 157942585 `1404888113715568`（`a3e6ee9aca12499285902c57eb9bab2c`, `0c475b0dea7e479ebdb4c25e930297f5`）。本地 T-007 工作树和既有 T-007 数据没有找到官方 PrizeVault 源码或 verified ABI，故不将三点观察提升为恒等机制。

成本判断：要从 N=931 的完整逐笔分布严格证明 median gross `<0.0001 WETH`，至少须有 466 笔 gross 严格低于该阈值（466/931≈50.05%）；这是统计覆盖要求，不是已观测结论。当前 T004 仅 21 个估值点不能代替 931 笔分布。rank3 的 120 笔在条件1:1下均低于三档 X，但不能据此推断其余九个异币 vault，也不能以不完整路径报价证伪其他 nested ERC-4626 / 多跳路线。逐笔数值及 sample request IDs 已加到外盘 `offline_counterfactual_summary.json` 的 `rank3_conditional_gross_sensitivity`。
