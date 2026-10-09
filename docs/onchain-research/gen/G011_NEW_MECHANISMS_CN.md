# G-011 新协议与机制有限普查（2026-04-09—2026-10-09 UTC）

## 范围与判定
- 有界样本：从 DefiLlama 适配器列表发现候选，再仅保留有官方首发资料的机制；`listedAt`、适配器 `start`、区块均不单独证明上线。
- 本结果不是全市场穷尽普查。以下只确认公开资料支持的上线/主网可用日期；无独立链上创建证据时不推定部署日。

## 窗口内有官方资料的候选
- **Morpho Midnight**：官方称2026-07-21上线；非托管固定利率、固定期限信用，Base 上 cbBTC/USDC 起步。[官方首发](https://morpho.org/blog/now-live-morpho-midnight)
  - 角色/门槛：出借人、借款人、策展人；协议称 permissionless，特定市场仍可设合规/进入门槛；须有资金并承担抵押/清算风险。
  - 收益/证伪：出借利息或两侧报价价差是候选收益；最便宜先统计真实 fill、到期偿付、坏账及 gas，未闭合净账前收益为 UNKNOWN。
- **Term V2 / Terminal 1**：官方2026-08-04宣布上线意图兼容固定利率市场及跨协议路由。[官方首发](https://www.term.finance/post/ordermarkets)
  - 角色/门槛：借贷双方可接受或创建利率、额度、抵押品、期限订单；资本可留在受支持来源待成交。官方未描述独立 permissionless solver 角色，不作此推断。
  - 收益/证伪：出借收益率减资金机会成本、路由/执行成本；最便宜读取订单与实际成交/还款记录，检查净利差是否为正及订单能否原子成交。
- **JustLend SBM V2**：官方2026-06-17宣布上线；隔离抵押市场、Vault 分配及 Adaptive Curve 利率模型，是既有协议的新借贷结构，不称新协议。[官方首发](https://support.justlend.org/hc/en-us/articles/59053169995289-Announcement-on-the-Launch-of-Supply-and-Borrow-Market-V2-on-JustLend-DAO)
  - 角色/门槛：存款人、借款人、清算人；市场可设白名单，须逐市场读取门槛，另需本金及 TRON 资源。[合约文档](https://docs.justlend.org/developers/supply_and_borrow_market/sbmV2/)
  - 收益/证伪：Vault 实际份额增长/市场利息，或清算回收减还债、费用及资源成本；先读 live market 参数、白名单和实际清算，净收益缺腿则仍 UNKNOWN。
- **Powfi**：Alephium 官方称2026-09-22主网上线，提供 CLMM/CPMM、xALPH 与费用回购分配；公开测试网2026-02-19已展示设计，故只计主网可用，不称机制首创。[测试网公告](https://alephium.org/news/post/alephium-core-dapp-%E2%80%9Cpowfi%E2%80%9D-launches-on-testnet/)；[主网公告](https://alephium.org/news/post/powfi-launches-on-mainnet-phase-two-aligned-economics-now-begins/)
  - 角色/门槛：LP、换币者、ALPH 质押者；官方面向用户开放，需资产与链上手续费；活动奖励有额度/资格条件。[活动规则](https://alephium.org/news/post/alph-x-usdteth-farming-campaign-round-0/)
  - 收益/证伪：LP 实收交易费及明确发放奖励，扣无常损失、费用后计；最便宜统计池级 swap、fee、奖励领取与区间外时间，净值非正即证伪。

## 排除项与缺口
- **SODAX**：官方介绍页标注2025-05-05；窗口内多链/SDK扩展不构成本次新协议首发，排除。[官方介绍](https://www.sodax.com/news/introducing-sodax)
- **Theo thUSD**：此前检查的创建区块 24837116 时间为2026-04-08 19:35 UTC，早于窗口（[区块时间](https://etherscan.io/block/24837116)）；DefiLlama 的2026 `listedAt` 不改写创建时间，排除。
- **SATO**：适配器列出窗口内日期，但未找到有日期的官方首发资料；上线日/本次范围资格 UNKNOWN，排除。
- 本次仅确认上述4个候选；其他AMM、拍卖、RWA/股票代币及意图网络未逐项核完。下一步最低成本：对官方公告候选复核部署区块/调用者门槛，再按事件与余额闭合可实现净收入。
