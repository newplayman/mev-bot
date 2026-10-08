# T-007：PoolTogether UniswapFlashLiquidation 路径与限制

## 结论

PoolTogether 官方实现提供“LiquidationPair 先交出 tokenOut → callback 用 Uniswap V3 路径换成 tokenIn → 归还 pair target → 剩余 tokenIn 发给 receiver”的协议内零本金候选；调用者仍须承担交易 gas。实现接收通用 `ILiquidationPair`，但官方 OP 部署表未列该 helper，且没有证据证明样本中的 74 个 pair 均有可用路由或流动性。同币 WETH/WETH 不能直连同一币池，必须依赖至少一个中间资产的 WETH→…→WETH 循环路径。没有验证为该官方 helper 地址/字节码的同路径成功 receipt，gas 与实际净利仍未知。

## 官方证据及适用边界

PoolTogether [UniswapFlashLiquidation reference](https://dev.pooltogether.com/protocol/reference/liquidator/uniswapflashliquidation/) 给出 ABI 形状：`flashLiquidate(ILiquidationPair,address,uint256,uint256,uint256,uint256,bytes)`，分别承载 pair、receiver、amountOut、amountInMax、profitMin、deadline、Uniswap V3 path；helper 构造参数为 quoter 与 router。该文档描述的是通用合约接口，不给部署地址。官方 [Optimism deployments](https://dev.pooltogether.com/protocol/deployments/optimism/) 页有核心合约和 TPDA 部署，但未列出 `UniswapFlashLiquidation`；因此本研究不声称已定位 OP mainnet helper 地址，也不把其他网络或测试部署地址套用到 OP。

固定版本的[官方源码](https://github.com/GenerationSoftware/pt-v5-flash-liquidator/blob/a4c783f12113237b2bd4bcc9e46aafe23ccde1d6/src/UniswapFlashLiquidation.sol) 可逐步核验结算：外层先调用 pair 的 `swapExactAmountOut(address(this), amountOut, amountInMax, path)`；pair 把 tokenOut 交给 helper 并回调；helper 把 `amountOut` tokenOut 转至 router，执行 `exactInput(path, recipient=MSG_SENDER, amountIn=CONTRACT_BALANCE, amountOutMinimum=amountIn)`；V3 输出低于 callback 的 `amountIn` 时整笔回滚，否则 helper 将准确 `amountIn` tokenIn 转至 pair 的 target。外层随后读取 helper 的 tokenIn 全部余额，检查 `profitMin` 后把余额转给 receiver。源码入口不收 native value，也没有要求预置 tokenIn；所以“零本金”仅指无需预先持有兑换本金，不包含 gas、失败交易费用或额外运营资金。若 helper 留有既存 tokenIn，外层余额结算会将其一并计入并发送 receiver，不能在没有余额状态核验时把 event 中 profit 全当本次交易利润。

`_amountInMax` 限制送给 liquidation target 的 tokenIn；`_profitMin` 是 helper 最终 tokenIn 余额下限；两者不能替代 Uniswap 路径滑点保护。callback 将 `amountIn` 直接设为 `amountOutMinimum`，没有单独的百分比容忍参数：路径实际输出不足时回滚并仍产生 gas 成本，输出超出偿付额的部分成为 tokenIn 余额并依上述逻辑发给 receiver。`findBestQuoteStatic` 与 `getProfitInfoStatic` 官方文档均标记为 STATIC 调用，不是链上可执行报价保证；本任务未调用它们。

## 74 个 pair 与 WETH/WETH

源码参数是任意 `ILiquidationPair` 和调用者给定 bytes path，没有 pair 白名单或固定 pair 数量，因此接口层面可覆盖多种 pair；但每个候选仍必须满足 pair 回调兼容、路由 token 顺序正确、Uniswap V3 每一跳 pool 已部署且有足够深度，并在执行时达到至少 `amountIn`。这不证明 74 个已观察 pair 都有满足条件的路径或可盈利深度。

对 tokenOut=tokenIn=WETH，单跳 WETH→WETH pool 不可能存在。Uniswap 官方 [`UniswapV3Factory.createPool`](https://github.com/Uniswap/v3-core/blob/main/contracts/UniswapV3Factory.sol) 明确要求 `tokenA != tokenB`；因此 V3 path 若要 WETH 回到 WETH，必须经过另一种 token（如 WETH→X→WETH），并支付各跳 pool fee、价格冲击与潜在流动性费用。Factory 源码初始化的标准 fee tiers 为 500/3000/10000（分母 1,000,000，对应 0.05%/0.30%/1.00% 每跳）；链上 factory 可增添其它费档。净兑换成本还取决于每个具体 pool 的深度和时点状态。本研究没有为 74 个 pair 查询/证明路由池与余额，因此所需 path、费率组合、滑点、能否满足最低偿付都逐 pair unknown。

## 费用、规模与 gas 证据

协议上限为当时 pair 可兑现的 `amountOut` / `maxAmountOut` 以及 TPDA `amountInMax`，代码没有为该 helper 设统一固定的最小清算规模或批次数限制。真正的有效规模由 source 可用余额、Pair 上限、所选 V3 路径深度及交易 gas 共同限定。Uniswap swap 不要求事先准备 tokenIn，但必须有可成交的反向/循环 token 路径；tokenOut 与 tokenIn 不同的常规 pair 则需要 tokenOut→tokenIn 路径。每跳费用和曲线价格冲击从 `amountOut` 中扣减可换回量，低于 `amountIn` 即失败。

已有 R010 receipt 属于其他执行路径，无法证明调用本官方 helper，也未能把 helper 地址/代码与交易对应；普通 sender 的 L2 gas、L1 data fee 不能外推至含 pair swap、callback、多跳 V3 的 helper 路径。因此这里不报 gas 数值或假设净收益。至少还缺：已验证 OP helper 部署地址/代码、候选 route 每跳状态/流动性、同 helper 的成功或失败 receipt（gasUsed 与 L1 fee）、receiver 和 helper 前后余额/Transfer 归属。现有公共池的后续有界只读核验按 T-007 预算安排；新增来源另列待批。

## 可读证据与复核

本结论只读 PoolTogether 官方文档、固定版本 Solidity 源码、Uniswap v3-core 官方源码和已有 T-003b R010 本地 receipt/metrics；无新 RPC、API、报价或交易。关键源码检查点（GitHub 固定版本源文件的实际 Solidity 行号）：`flashLiquidate` 外层结算约行 83–109；callback 约行 113–130；官方 reference ABI/参数表在 `flashLiquidate` 节。部署表无 helper 名称。R010 Base fixed-lot 时间阈值另见 [REPORT-R012-BASE.md](../../ops/t2/base/REPORT-R012-BASE.md)。

## OP 74 个 PairCreated 的离线 token 映射

复用已有 `OP-r008-history/factory_paircreated_coverage.json` 对 74 个唯一 pair 做逐条映射：3 个 `tokenIn=WETH, tokenOut=WETH`；71 个 `tokenIn=WETH, tokenOut=非 WETH`；没有 `tokenIn` 非 WETH 的条目。这里只按 PairCreated ABI 原始字段分类，不把字段箭头误写成 Uniswap 兑换方向；闪兑回调的 V3 path 方向是 tokenOut→tokenIn。71 个 tokenOut 地址当前没有对应的既有样本 receipt token metadata，故 symbol、decimals、经济资产身份与估值均 unknown；不得直接对不同币种 raw 数相减。

已有 OP-r010 `tx_details_sample50.jsonl` + `tx_details_rest751.jsonl` 里 317 条交易详情只有一个 pair 能与 PairCreated 对应；该 pair 是 WETH/WETH。现有活跃详情不能证明其余 73 个 pair 的路由、池深、费用或流动性，因此应优先为异币对补齐 token 元数据及 tokenOut→WETH 路径成本证据，不从 WETH/WETH 样本外推。完整映射和复核 stdout / SHA256 在外盘 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/token_pair_inventory.json` 与 `token_pair_inventory_build_evidence.txt`；PairCreated 输入 SHA256 `073abbe17dcec0b369193d17775f4f07579416c51156542d8937f25c98b61a16`，映射文件 SHA256 `a3eca9445306f6c1194cbcd88d2e15745a7e433b7fa11f14211486c3cb89d6c6`。该步骤纯离线，没有查询 74 个 getter。

## OP shadow 的最小准入证据（离线准备，不代表已具备执行条件）

后续若要把任一 PairCreated 市场列为 shadow 候选，至少应逐笔满足下列三组证据；任何一项缺失都保留 unknown，不把样本算作可执行机会：

1. **同一时点的 pair 可用量与拍卖价。** 对明确 lot `B=amountOut`，用同一历史 block 的 source `maxAmountOut(t)≥B` 证明可取到该 lot；用该 block 的 TPDA `P(t)=computeExactAmountIn(B)`（按官方实现实际函数语义核对）与策略可承受 `amountInMax` 比较。WETH/WETH 的毛价候选还需 `P(t)≤B`；不得把 41 秒 fixed-lot 条件阈值当余额可用、quote 或实际 BE。
2. **经批准且链上身份明确的零本金路径。** 要有 OP helper 部署地址与代码/ABI 的核验，再核交易 calldata 的七个 `flashLiquidate` 参数和成功 callback→偿付 target→receiver 路径；若没有 helper，则替代路径须由一级明确批准并用既有已验证代码/receipt证实。当前官方 OP 部署表没有列 helper，不能把接口存在当部署或运行证据。
3. **实际资产路径和整笔交易成本。** 先验证两端代币地址、decimals 与经济身份；V3 path 每一跳必须有真实 pool/fee tier及足够历史流动性，输出 tokenIn 不低于偿付 amountIn。成本核算应来自同执行路径 receipt 的 `gasUsed × effectiveGasPrice`、L1 data fee 和完整 receiver/executor token、native/wrapped-native delta；分开扣除池费、价格冲击/失败gas并证明收款归属。没有同路径 receipt 时不填 gas estimate 或净利润数。

4. **采样覆盖。** 只对已有事件中有完整前态/前序成功 swap、source cap、block timestamp及可追溯 receipt 的 pair 做同口径统计；缺页、token identity 或历史余额状态缺口需单列。当前74条中有3个 WETH/WETH pair，71个异币输出pair，但现有317条 R010交易详情仅对应一个 WETH/WETH pair；不得由这一个市场推广到其它73个。
