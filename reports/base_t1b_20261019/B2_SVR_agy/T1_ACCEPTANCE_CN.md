# 一级验收：B2 Base 上 Chainlink SVR 通道——能否参与 / 搜索者净留存（2026-10-19T17:4xZ，date -u）

**验收结论：第一节"能否参与 = OPEN"采纳（一级独立核了官方原文）；第二节"留存中位 44.95% / 85.05%"驳回（出价被重复计入），一级按原始数据重算：搜索者真实净留存中位 = 0.0000。** 按顾问 `ADVISOR_BASE_B1_SVR_RULING_CN.md` 判定：公开可参与但留存远低于 40% → Base 线收尾，标 **WATCH_SVR（公开但无利润）**，交接留重开条件。

执行器 agy gemini-3.8-flash high，1 轮；按 spec 用 nohup 在 U26D 运行，未再出现进程被带崩。单测 4/4（一级亲跑）。

## 一、能否参与：OPEN（采纳）
- `0x583dcfef0d240dc80753f0f0b26513fee27d9b77` 非代理（EIP-1967 槽为零），入口 `0x4317ca01` 解码为 Atlas `metacall(UserOperation, SolverOperation[], DAppOperation, address)`；DAppControl `0xa5e1a36938769cbd5a26f5e19d8fcb379f597c83`（60/60 笔一致）。
- 一级独立抓取 Chainlink 官方页 "SVR Searcher Onboarding: Atlas"（docs.chain.link/data-feeds/svr-feeds/searcher-onboarding-atlas），原文要点：SVR "has expanded to Base, Arbitrum, BNB Chain, and Monad" 走 Atlas；"Onboarding and access to the high-reputation set is permissionless"；竞价 WebSocket `wss://svr-bid-endpoint.chain.link/ws/solver`；须在 Atlas 合约 bond 原生代币付 gas（Base 建议 0.1 ETH，无硬下限）；出价以 `bidToken` 付给 `executionEnvironment`。文档未写协议/搜索者分成。
- 注意：文档筛选示例代码里 Base（8453）的 DappControl 为 `0xe15BBa987C002ecc3586e81244517877D294d291`，与链上样本的 `0xa5e1…7c83` 不同（可能是版本更替），未核实。
- 随机地址作 `from` 模拟 metacall 回滚自定义错误 `0x1eb2e749(8)`：限制的是**打包者**（tx 发送方），不是 solver；搜索者经链下网关提交 SolverOperation，不直接发 tx。原调用者模拟的 `Panic(0x12)` 系 eth_call 未设 gasPrice 所致，不影响结论。

## 二、净留存：驳回执行器数字，一级重算
**执行器错误**：出价以原生 ETH 支付（solver 先把 WETH unwrap，再把 ETH 付给 executionEnvironment），回执的 ERC20 Transfer 里看不到这笔流出；脚本把 solver 的"出价前毛流入"当成 `searcher_net_usdc`，又把同一笔出价单独记为 `recapture_usdc`——重复计入。证据：
- 第 1 笔 `0x5cad6deb…`（10/08，块 52341833）：Morpho 净流出 22,220.6 USDC → DEX 池 1,355.8、solver 20,864.7；Atlas 出价 8.468893 ETH ≈ 20,869.4 USDC → solver 实留 ≈ −4.6 USDC。
- 60 笔中逐笔核 WETH `Withdrawal(src=solver)`：28 笔与 `bidAmount` 在 0.1% 内一致；其余 32 笔偏差超过 0.1%，前 8 笔里可见的偏差约 1–2%，差额应由 solver 现有原生余额补足，未逐笔证实。

**一级重算**（同一 `b2_rows.jsonl`，`真实留存 = (searcher_net_usdc − atlas_bid_usdc) / gross_reward_usdc`）：

| 口径 | 全部 60 笔 | 爆发日 33 笔 | 平静日 27 笔 |
|---|---|---|---|
| 真实留存 p25 / 中位 / p75 | −0.35% / **0.00%** / +0.08% | −0.19% / 0.00% / +0.08% | −0.49% / 0.00% / +0.08% |
| 出价 ÷ 出价前毛利，中位（p25） | **1.0000**（0.9989） | 1.0000（0.9992） | 1.0000（0.9989） |
| 出价合计 | 234,809 USDC | 155,280 | 79,530 |
| 搜索者实留合计 | −27,267 USDC | −5,814 | −21,454 |

- 10 个不同 solver 合约竞争；60/60 笔都有出价。
- 实留合计为负，主要来自少数样本按现价折算未卖出的抵押品（执行器已注明长尾币"无直连池滑点计 100%"）；中位数不受影响，但负值部分的真实性 UNKNOWN。
- 盲区：搜索者可能有链下对冲、CEX 套利或返佣，链上看不到。这不改变**我方**的结论，因为我方没有这些收入来源。
- 另：`gross_reward_usdc`（来自 EXIT_30D，按还款×LIF 估）对大单明显偏高（第 1 笔 61,740 对比 Morpho 实际净流出 22,221），所以"出价/毛折价"比值不宜引用；判定只用"出价 ÷ 出价前毛利"与"实留"。

## 三、对我方的含义（大白话）
- 门是开的：质押约 0.1 ETH、写一个 Atlas solver 合约、接 Chainlink 竞价 WebSocket 就能参与。
- 但这是一场已卷到头的出价赛：中标者把出价前利润的约 100% 交给协议，自己留下约 0。我方进场要赢就得同样出满价，还要另付质押、新合约部署和运维成本，**期望为负**。
- 所以 Base Morpho 清算对我方**没有可赚的空间**：公开路径只剩零头（B1：28 天约 0.2k–5.7k），SVR 路径利润约 0。

## 四、重开条件（写进交接）
任一出现再看：① SVR 中标者实留中位升到出价前毛利的 ≥10%（例如 solver 数量明显减少）；② Base 上出现不走 SVR 的大额 Morpho 市场（公开推价 + 可清算持续 ≥2 块）；③ Chainlink 或 Morpho 在 Base 上调整 SVR（如改分成、撤 SVR）。
