# OP WETH/WETH TPDA：按实际状态求保本时点

## 结论

官方 `TpdaLiquidationPair.sol` 实现的不是线性降价。若前一次成功 swap 的状态是 `lastAuctionAt=A`、`lastAuctionPrice=L`，immutable `targetAuctionPeriod=T`，在整数区块时间戳 `t>A` 时，实际输入价为：

```text
P(t) = max(100, floor(T × L / (t − A)))
```

在 `t=A` 时源码单独返回 `uint192.max`。同币种 WETH/WETH 的协议毛保本阈值是 `B=amountOut`。当 `B≥100` 时，首次达到 `P(t)≤B` 的整数秒偏移为：

```text
elapsed_BE = floor((T × L) / (B + 1)) + 1
t_BE       = A + elapsed_BE
```

`+1` 来自 Solidity 整数除法的严格边界；直接套用源码 `computeTimeForPrice(B)` 的 `A+floor(T×L/B)` 可能早一秒，不是精确的首次不亏时间。若把 gas、L1 data fee 或其他外部费用折成 WETH raw units，总费用为 `C`，则成本后阈值改为 `B_net=amountOut−C`，再代入同一公式；`B_net<100` 时因 `MIN_PRICE=100` 不存在满足阈值的时点。费用换算为 WETH 的价格假设必须单列，不能当作合约事实。

## 状态能否由事件恢复

[官方 `TpdaLiquidationPair.sol`](https://github.com/GenerationSoftware/pt-v5-tpda-liquidator/blob/main/src/TpdaLiquidationPair.sol) 在构造时把 `lastAuctionAt` 置为部署区块时间戳、把 `lastAuctionPrice` 置为 factory 参数 `_targetAuctionPrice`。每笔成功 `swapExactAmountOut` 先计算当前输入价，再将 `lastAuctionAt=block.timestamp`、`lastAuctionPrice=swapAmountIn`；随后 `SwappedExactAmountOut` 发出同一 `amountIn`。回滚交易不留下状态改变。因此，完整有序事件流中，每笔成功 pair swap 之后的两个 mutable 字段都能从本笔 `amountIn` 与区块 timestamp 恢复；预测本笔交易之前的价格则须拿到上一个成功 pair swap 的状态。

[官方 `TpdaLiquidationPairFactory.sol`](https://github.com/GenerationSoftware/pt-v5-tpda-liquidator/blob/main/src/TpdaLiquidationPairFactory.sol) 的 `PairCreated` 发出 pair、tokenIn/tokenOut、`uint64 targetAuctionPeriod`、`uint192 targetAuctionPrice`、smoothingFactor。该事件时间戳加初始价格可还原构造后的初态；若分析起点晚于创建事件且又没有前一个成功 swap，单独一条当前 `SwappedExactAmountOut` 只能给出本次 swap 之后的状态，无法倒推出执行前的 `lastAuctionAt/lastAuctionPrice`。这时需要补全历史成功 swap 日志，或用 archive state 在相关历史位置读取这两个字段。若同一 block 有多笔 swap，按 block 和 logIndex 顺序逐笔应用状态；前一笔同 block swap 已通过完整事件流恢复时无需另查 archive。

另一个容易误读的实现细节：`computeExactAmountIn(uint256)` 当前源码忽略输入参数并返回 `_computePrice()`。`amountOut` 影响可用余额检查，不参与这里的价格式；不能把价曲线乘除 `amountOut` 或对相邻成交点做线性插值。[官方 TPDA reference](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpair/) 说明相同的反比价格机制与公开状态字段。

## 既有 OP 样本离线复算

只使用已保存的 T-003b R-009 raw，无新增链读取。Factory 日志为 pair `0xe288c8a0cebaca52e68b1414b03fe0625af0698c` 记录：tokenIn=tokenOut=OP WETH、`targetAuctionPeriod=21600` 秒、初始 `targetAuctionPrice=4268000000000000` raw；创建事件在 block `148870810`。来源是外置 `T-003b/OP-r009/factory_address_logs_page1.json`，不是重新请求。

已存完整配对日志中，选中交易 `0xde00ae7d54892e97e29f03216257b41977a43cfee19377e815aacde7007993fa` 前一个成功 pair swap 是 block `157930199`、index `66`、timestamp `2026-10-08T11:32:55Z`：`amountIn=L=4267601799378469`，`amountOut=4268058353790603`。目标交易是 block `157940999`、index `233`、timestamp `2026-10-08T17:32:55Z`：`amountIn=4267601799378469`、`amountOut=4268453580209742`。相邻交易间隔正好 `21600` 秒，所以源码预测：

```text
P = floor(21600 × 4267601799378469 / 21600)
  = 4267601799378469 raw WETH
gross_same_asset_delta = amountOut − amountIn
                      = 851780831273 raw WETH wei
```

以目标交易 `amountOut` 为纯协议毛保本阈值，离散首次 `P≤B` 时点是前次 swap 后 `21596` 秒，即 `2026-10-08T17:32:51Z`；实际成交 timestamp 为 `17:32:55Z`，相对毛保本线晚4秒。该交易已存 receipt 的 gas+L1 data fee 合计 `111320052072 wei ETH`。若只作 `1 ETH=1 WETH` 的资产单位换算，成本后阈值为 `4268342260157670 raw WETH`，首次 `P≤B_net` 为 `A+21597s=17:32:52Z`，成交在该线之后3秒。receipt 亦观察到发送者 WETH 奖励 `851780831273 wei`；减上述费用并作同一换算后为 `740460779201 wei ETH-equivalent`。这是这一笔交易的可观察费用后同币代理，不是所有竞争者的真实净利估计。

离散计算的实跑输出：`events=801`；所选 pair 事件相邻 gap=`21600s`；观察输入=`4267601799378469`；观察输出=`4268453580209742`；毛保本 `17:32:51Z`、实际 `17:32:55Z`（余量4s）；同单位扣已知总链费的时点 `17:32:52Z`（余量3s）。block timestamp 只有秒精度，这个差值不是毫秒级订单到达领先量，也不证明交易此前有可执行报价。

## 分账与后续采数

协议阈值 `amountIn=amountOut` 只表示输入输出同币种毛保本，不包含 gas；成本后阈值另减已核费用。Router 的 flash-swap callback 是融资/结算路径：pair 先向 receiver 转出 `amountOut`，callback 再安排精确 `amountIn` 到 source target，成功后 Router 把输出交给 receiver。该路径可能产生 callback 内部兑换、转账或第三方费用；pair/router event 不是完整 receiver 资产损益表。应以交易 receipt/token Transfer、L1 fee 和实际 receiver/tx sender 资金流核算，再把未观测的 PrizePool/source 经济归属保留 unknown。源码中的 pair 自身没有单独扣一个百分比费率，但 `source` 的可用余额、target 与其它上游成本仍须独立分账。

用于比较相邻 WETH/WETH 竞品事件的最低原始字段：factory `PairCreated`（pair、source、tokenIn/out、period、initial price、时间戳）；pair `SwappedExactAmountOut`（amountIn/out、block、logIndex、tx hash）；每个 block timestamp；以及连续历史区间没有缺页的证据。对任何缺少前序成功事件的交易，先查事件缺口；不可用相邻非成交点线性插值，不能恢复所需历史 state 时再走被批准的 archive state-read 路径。候选单笔随后配 transaction receipt/logs/transfers 才能独立评估费用、receiver收益、gas和source/PrizePool流向。
