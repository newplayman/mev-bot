[DONE] R014 OP 前十异币报价首轮：7/10 pair 已按三时点取样估值，3/10 仍未找到所测两跳路线。
当前 7 个可估 pair 的 21 个样本毛差均低于 0.0001 WETH；分层费后代理也低于该阈值，但不是全 931 笔总体中位数或成交前可执行净利证明。
3 个未估 pair 的 ERC4626 底层再封装检查均回退，24 次指定两跳报价未找到路线；其价值仍为 unknown，不计作零。
窗口为 2026-09-08 21:13:55Z 至 2026-10-08 21:13:55Z，冻结窗口样本有 1,190 条日志；Top10 合计 931 条候选事件，覆盖边界不等于全历史。
累计共享 ledger begin 增量 711/800；外盘 raw 约 1.3 MB，未达停止预算，当前未新增网络采集计划。

## 范围与排序

排序按冻结窗口可见日志中每个 pair 的 distinct Swap 事件；此 top10 中事件数与 distinct tx 数一致。pair 内同 tx 多事件为 0。计数依次为 121、121、120、120、120、119、95、56、30、29，合计 931/1,190。窗口来自外盘 `T-007/OP-r012/coverage_summary_r012.json`，其覆盖只到已采集地址日志边界，不能代表完整 30 天或全部 74 pair。前态/period 离线索引见 `T-007/OP-r014/offline_counterfactual_summary.json`，由 T003b 核验；本报告没有把前态等同可用余额或可执行报价。

## 取样与结果

每个 pair 先取最新代表交易，再为 7 个可估 pair 增加窗口起点附近一笔和窗口中点附近、金额接近该时段中位数的一笔，形成每 pair n=3（共 21 个可估样本）。另外 3 个 pair 各只取最新代表点检查底层资产和有限报价路径。报价先将 share 的 `previewRedeem(amountOut)` 作为兑换金额代理，再对 underlying→WETH 做精确输入报价；无直接 WETH 池时有限检查 V3 fee tier 100/500/3000/10000 和 Velodrome stable/volatile 路径。报价为目标区块结束状态的只读 `eth_call`，不是交易前状态，也不是完整 flash-liquidation 路径。

下表数值为 WETH wei。每行 `n/N` 是样本数/该 pair 窗口候选事件数；毛差中位数按 `best tested quote − swap amountIn`；费后代理中位数逐样本减该笔 receipt 的 `gasUsed × effectiveGasPrice + l1Fee`。费用缺字段不会置零。所有结果均低于 1e14 wei（0.0001 WETH）。

| Rank | Pair（缩写） | n/N | 毛差中位数 | 毛差最大值 | 费后代理中位数 | 费后代理最大值 |
|---:|---|---:|---:|---:|---:|---:|
| 1 | `0x7d72…62f0` | 3/121 | 16,305,558,264,696 | 36,322,728,574,340 | 15,587,135,715,848 | 36,297,214,570,719 |
| 2 | `0xdb3d…c39f` | 3/121 | 3,791,070,960,035 | 11,131,243,296,308 | 3,762,670,678,362 | 10,408,337,814,281 |
| 3 | `0x006e…a91d` | 3/120 | 579,294,379,355 | 5,372,864,694,362 | 468,743,940,859 | 5,023,301,969,290 |
| 5 | `0xf040…1281` | 3/120 | 2,813,874,971,118 | 10,085,991,738,659 | 2,798,897,770,368 | 9,407,370,163,080 |
| 6 | `0xc9a3…70e8` | 3/119 | 1,615,393,431,754 | 9,776,536,612,344 | 1,375,857,586,063 | 9,175,520,108,100 |
| 9 | `0x9a0c…3b72` | 3/30 | 52,039,714,745 | 384,093,322,692 | 41,363,344,155 | 322,602,424,209 |
| 10 | `0x4ea2…6771` | 3/29 | 493,861,766,329 | 1,521,622,461,564 | 350,597,020,317 | 1,445,707,948,147 |

先取的 Top10 最新代表点逐笔结果如下（WETH wei）。其中报价仍为同块尾状态代理；rank3 按 share preview 的 WETH underlying 1:1 映射计算。

| Rank | gross proxy | fee（完整 L2+L1 receipt） | gross−fee proxy |
|---:|---:|---:|---:|
| 1 | 36,322,728,574,340 | 25,514,003,621 | 36,297,214,570,719 |
| 2 | 3,791,070,960,035 | 28,400,281,673 | 3,762,670,678,362 |
| 3 | 579,294,379,355 | 110,550,438,496 | 468,743,940,859 |
| 4 | unknown | 35,282,436,425 | unknown |
| 5 | 2,813,874,971,118 | 14,977,200,750 | 2,798,897,770,368 |
| 6 | 1,615,393,431,754 | 239,535,845,691 | 1,375,857,586,063 |
| 7 | unknown | 19,818,563,168 | unknown |
| 8 | unknown | 20,011,312,223 | unknown |
| 9 | 38,420,807,860 | 7,310,764,582 | 31,110,043,278 |
| 10 | 493,861,766,329 | 143,264,746,012 | 350,597,020,317 |

三组报价未定价资产为 rank 4/7/8。其 receipt 费用已知，表中列出；未知的是同区块报价毛差及 quote-minus-fee，不能再把费用列成 unknown。其 share `asset()` 指向的底层合约在代表区块调用 `asset()` 均以 EVM revert（RPC error code 3）结束，不能确认它们是可继续赎回的 ERC4626 wrapper。随后只检查了每个 underlying→USDC/DAI→WETH 的 8 条指定 V3/Velodrome 两跳组合，24 次调用均无成功报价。该有限路由集合没有证明不存在其他池、多跳路线或非标准兑换，三组价值均保留 unknown。

这三笔已保存 receipt 可确认实际清算 pair 事件和 WETH 现金流：

| Rank | liquidation pair 地址 | pair tokenOut raw | pair WETH amountIn raw | 底层地址向执行合约转入 WETH raw | tx.from WETH delta−全额 L2+L1 fee raw |
|---:|---|---:|---:|---:|---:|
| 4 | `0xa67e22fcd27f36ad699504e37d278dc4c6c89433` | 20,445,509,452,210,503 | 97,786,873,279,839 | `0xdb1fe6da83698885104da02a6e0b3b65c0b0de80`: 99,394,530,320,125 | 1,041,847,780,567 |
| 7 | `0x1ecef235f5354dbdf53e32912921ed086cda49e2` | 168,914,571,568 | 71,791,339,713 | `0x6da98bde0068d10ddd11b468b197ea97d96f96bc`: 376,949,297,248 | 184,637,268,381 |
| 8 | `0x70c62c00497b0bf26f773712f84892a49c3a07c8` | 12,653,498,332,067 | 4,566,941,376,559 | `0x6ed6df1c23c51cb7cc67a348cc8d9e6108ea3bfe`: 4,791,406,081,646 | 130,380,040,186 |

以上 pair 地址与 tokenOut/amountIn 来自交易内 `SwappedExactAmountOut` 事件，表示实际目标 pair 结算；底层合约给执行合约的 WETH Transfer 是真实流量。原始 receipt 中标准 Uniswap V2、Uniswap V3 和 Slipstream `Swap` topic 计数均为 0，因此不能把底层合约称为兑换池，也无法确认内部 WETH 来源路径或外部 pool address；Slipstream 非 V2 的判断同样没有这三笔 receipt 的证据。receipt ERC20 Transfer 中 tx.from 没有其他直接 token delta。以上只表示 sender 的 WETH 现金流，不是完整多资产 PnL。

Top10 十个代表点的 WETH 直接收款/执行端余额变化减已知链费均低于 `0.0001 WETH`：rank1 `25,380,440,341,144`（既有 executor Transfer 对账）、rank2 `2,374,990,573,050`、rank3 `468,743,940,859`、rank4 `1,041,847,780,567`、rank5 `1,879,302,410,982`、rank6 `1,389,960,477,214`、rank7 `184,637,268,381`、rank8 `130,380,040,186`、rank9 `18,370,239,255`（rank2–9 为 receipt.from 的 WETH Transfer delta 扣 gas+L1）、rank10 `350,685,987,961`（既有 detail/transfer 汇总）。这是十个点的 WETH cashflow 交叉核对，receipt fee 分摊、其他资产的完整归属及全路线可执行 PnL 仍未证明；不能将十个点外推总体。

费后代理不是最终净利润：receipt fee 是整笔 tx 费用，可能包含多个操作；同区块尾状态报价与实际成交路径也可能不同。Rank 1 已有 Transfer 核算显示 executor 实际 WETH delta 扣全额 L2+L1 fee 后约 `+25,380,440,341,144 wei`，而相同区块所测标准 V3 路径报价净代理约 `+36,297,214,570,719 wei`，差异说明该报价不能替代真实 cashflow。Rank 1 实际 swap 所用池 getter 返回 fee=344，非标准 V3 常见 tier；其他行仍是报价代理。

## 总体判定与限制

在有报价的 7 个高频 pair 上，3 点分层样本均显示低于 0.0001 WETH 的费后代理；这是“当前被测固定路线/样本门槛偏低”的证据，支持按一级决定暂停该子集的扩展采集。它不能证明整个 Top10 的 fee-after 中位数低于阈值：931 笔总体的中位数判定至少需要 466 笔有可信毛差上界低于阈值，而本轮只有 21 笔分层报价，另外 271 笔属于三个未估 pair。样本也不能外推 74 pair、全 OP 或竞争者归因。严格可执行证据还缺交易前状态、当时可赎回余额/流动性、完整 helper 路径、实际成本以及 30 天全覆盖。

继续扩展前应先由一级决定是否接受“固定路线候选子集停止、全 OP 仍未证伪”的结论。若要廉价判断 Top10 中位数，优先找可证明的资产兑换/赎回上界，再按明确预算抽取能形成 466 个事件可信上界的证据；不得将 preview 或无报价记为 0。没有这些数据时，结论保持总体 unknown。

## 来源、复核与预算

官方接口依据：Uniswap OP V3 部署表 [Uniswap 官方部署文档](https://developers.uniswap.org/docs/protocols/v3/deployments/v3-optimism-deployments)，QuoterV2 的 `quoteExactInput(bytes,uint256)` 定义见 [官方 IQuoterV2.sol](https://github.com/Uniswap/v3-periphery/blob/main/contracts/interfaces/IQuoterV2.sol)；Velodrome 路由参数与 `getAmountsOut` 见 [官方 Router.sol](https://github.com/velodrome-finance/contracts/blob/main/contracts/Router.sol) 和 [IRouter.sol](https://github.com/velodrome-finance/contracts/blob/main/contracts/interfaces/IRouter.sol)，部署地址见 [官方 contracts README](https://github.com/velodrome-finance/contracts/blob/main/README.md)。实际使用的 V3 factory 为 `0x1F98431c8aD98523631AE4a59f267346ea31F984`、QuoterV2 `0x61fFE014bA17989E743c5F6cB21bF9697530B21e`；Velodrome factory `0xF1046053aa5682b4F9a81b5481394DA16BE5FF5a`、router `0xa062aE8A9c5e11aaA026fc2670B0D65cCc8B2858`。报告只引用这些官方源码/部署资料和已保存原始记录。

请求通过统一 RpcPool；公共 OP 历史调用此前遇 URLError / HTTP 403 后，成功的历史 eth_call/receipt 由既有 Alchemy 池完成。未发 PRO 请求、未签名或发送交易。canonical ledger 从 origin 1660 到最新 global count 2371，保守累计增量 711；其中分层 raw v3 结束于 2312（delta 652，108 quote/receipt query，14 个新增样本、14 receipts），unknown nested 3 次调用，最后两跳 24 次调用。其他任务并发请求也计入 global delta，因此这是保守预算账，不声称全是本任务消费。最新两跳 raw 中 3 个资产各 8 route queries，全部无报价。

外盘复核文件：

- `T-007/OP-r014/top10_candidates.json`：Top10 固定样本及窗口；SHA-256 `5bb5147c27764c5a263ac51e96a13adc2baac1e9b184f97a213a51ae7aa8947e`。
- `T-007/OP-r014/alternate_routes_raw.json`：10 个代表点底层、fee-tier/Velodrome 报价、request IDs；SHA-256 `0061691816152fb2d3e0d33e99a7a0b9bdcd6bb101bebf784c4129c5ab054b66`。
- `T-007/OP-r014/stratified_probe_raw_v3.json`：14 个新增分层样本，108 queries、receipt IDs、fee 与 gross/net 代理；SHA-256 `35202ce03c2b1371b98d88ea09472fa2d435fb6b942d7e63c092aad446e1de93`。
- `T-007/OP-r014/unknown_routes_probe_raw.json`：3 个底层 `asset()` revert；SHA-256 `9ec5b4bf7acdf17f9b7babe936b437bff8ee8dc471f3e1d6ff6eeb422295842c`。
- `T-007/OP-r014/unknown_multihop_raw.json`：24 个受限两跳调用均无可用路线；SHA-256 `c23d86d766e88d17714de42a5830952bbd68080a31c53671531a1245a616ff0e`。
- `T-007/OP-r014/receipt_quote_probe_raw.json`：代表样本 receipt 原始记录；SHA-256 `037fca52a585dfffa78d2f4a80a4b91d00d298306ec658a5cd1dee11b867af2a`。

累计 OP-r014 目录数据低于 2 MB；本轮新增文件合计约 0.94 MB。共享 ledger 有并发调用，文件位置和每个 raw 的 request IDs 供抽核；没有复制或改写共享历史 ledger。

## ABI 与离线复核、扩展成本

离线复核脚本见 [`tools/t007_r014_review.py`](../../../tools/t007_r014_review.py)。它不联网，按事件输入重建调用 calldata，并关联 raw 的 label/request ID/block 与返回值。该轮 RPC logger 没保存原始 calldata，故脚本明确标识为“重建”，不声称是逐字节捕获的 sent payload。R1 起点样本重建 QuoterV2 `quoteExactInput(bytes,uint256)`：selector `0xcdca1753`，path=`tokenIn(20 bytes)||fee(3 bytes)||WETH(20 bytes)`，ABI 参数为动态 path 与 `previewRedeem` raw 输入；raw request `04a74dc8d5894fc6810b828bd08ad303` 的 block 为 156653413，返回解码为 `5105889552273437` WETH raw，与保存的 fee500结果一致。脚本也编码/本地 round-trip 检查 QuoterV2 `quoteExactInputSingle((address,address,uint256,uint24,uint160))`、SwapRouter `exactInput((bytes,address,uint256,uint256,uint256))` / `exactInputSingle((address,address,uint24,address,uint256,uint256,uint256,uint160))`，以及 Velodrome `getAmountsOut(uint256,(address,address,bool,address)[])`；后两种 V3 execution ABI 仅作 selector/编码核对，本轮没有执行它们。

费用复算为 `gasUsed × effectiveGasPrice + l1Fee`，任一字段缺失即返回 `null`，L1 只计一次。脚本对 rank1-start receipt 独立复算为 `718422548848 wei`，与 raw 一致；还核验了 Velo Route tuple 编码、分层表中位数与 unknown 路径保留为 null，并抽核 rank4/7/8 的 pair 事件、underlying 地址 WETH 流、sender WETH delta/receipt fee 和 V2/V3/Slipstream 标准 Swap topic 计数。实际命令：`python3 tools/t007_r014_review.py`；输出保存在外盘 `T-007/OP-r014/offline_review_output.json`。`python3 -m py_compile tools/t007_r014_review.py` 与 `git diff --check` 均通过。

若把 466 笔作为总体中位数判定门槛，最低的已知路线取数底线约为 466 次 `previewRedeem` + 466 次 exact-block quote（至少 932 个历史 `eth_call`；不含 receipt/health，也未证明这是可信的全路线毛差上界）。按公共池 0.5 RPS 上限串行折算，调用间隔下限约 31 分钟；若每笔都复查 4 个 V3 tier 与 2 个 Velodrome 路径，加 preview 则约 3,262 calls、109 分钟下限。即便完成该有限清单，它只覆盖被测路线，不是任意 route 的上界；非标准池/赎回能力仍会破坏“可信毛差上界”前提。因此在没有可审计的路线全集/兑换上界前，不建议把简单扩大 quote 样本当作 466 笔证明，本阶段停在固定路径候选子集结论，总体中位数仍 unknown。
