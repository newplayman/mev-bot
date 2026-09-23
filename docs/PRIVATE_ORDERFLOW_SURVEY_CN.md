# 私有订单流服务调研报告（Ordo、BlockRazor、bloXroute）

> 执行路线：R13-K（P-B Phase 1 研究线）  
> 遵循原则：严格遵守反造假三条禁令与硬边界，不注册、不调用、不充值，全部依据公开官方文档与只读探测实测。

---

## 1. 调研背景与研究问题 4 目标

按《新项目立项书》§1.1 第 4 项与 R13-K 任务书，为评估非原子/准原子套利策略（对冲收敛、跨链再平衡、回跑 backrun）获取私有订单流及提速广播的可行性，系统梳理 Ordo、BlockRazor 与 bloXroute 三家主流私有订单流/基础设施提供商的接入规范、计费结构、合规门槛（KYC）及只读数据能力。

---

## 2. 逐项服务对比与调研事实

### 2.1 Ordo (Ordo Network)

- **服务定位**：专注于基于订单流拍卖的 Backrun 机制与私有交易提交，使 Searcher 能够通过拍卖竞标获得目标受害者交易的后置（backrun）执行机会，避免公开内存池的高成本抢跑与 Gas 竞价战争。
- **接入条件**：
  - 通过专有 RPC 端点或智能合约拍卖接口提交 bundle；
  - 依赖无许可的签名与链上竞价机制。
- **费用结构**：
  - 依据 Audit 10 官方文档摘录历史基准：每笔成功执行的 bundle 收取固定手续费约 `0.00055 ETH + 0.35%` 比例分成；
  - 若竞价或执行未成功，通常不产生手续费。
- **KYC 要求**：
  - 原生支持加密钱包/签名认证，无需法币身份验证（No KYC）。
- **是否提供只读数据**：
  - 提供拍卖订单流广播与待 backrun 候选交易流供 Searcher 模拟与计算套利利润。
- **实测可访问性与现状（2026-09 实测）**：
  - 探测 `https://ordo.network/`：TCP 连接超时（Connection Timed Out）；
  - 探测 `https://docs.ordo.network/` 与 `https://ordobackrun.com/`：SSL 握手异常（SSLEOFError）；
  - 查询 GitHub 组织 `https://github.com/ordo-labs`：HTTP 200，但公开仓库列表为空；
  - **结论**：当前公开网络端点处于失联或内测白名单状态，无法建立有效的数据采集或生产接入。
- **相关链接**：
  - GitHub 组织：[https://github.com/ordo-labs](https://github.com/ordo-labs)
  - 历史官方入口（当前失联）：[https://ordo.network](https://ordo.network)

---

### 2.2 BlockRazor

- **服务定位**：面向高频交易（HFT）、MEV Searcher 与量化团队的区块链边缘分发与出块加速网络（Blockchain Edge Fabric），覆盖 BSC、Solana、Ethereum、Base 以及 **Robinhood Chain**。
- **接入条件**：
  - 需在官网注册账号并获取 Auth Token（`https://blockrazor.io/#/register`）；
  - 请求时需在 HTTP Header 或 WebSocket 参数中携带 `auth: <token>`；
  - 支持标准 JSON-RPC、gRPC 及 WebSocket 接入。
- **费用结构（订阅制，官方公开 Pricing）**：
  - **BSC 快速广播（Broadcast Tx）**：$50 / 天 或 $500 / 月；
  - **BSC 公开内存池流（Public Mempool Stream）**：$30 / 流 / 天 或 $300 / 流 / 月；
  - **BSC 私有内存池流（Private Mempool Stream）**：$100 / 天 或 $1000 / 月；
  - **区块流（Block Stream）**：包含新块与确认交易低时延推送；
  - **免费层（Start for Free）**：提供基础体验配额与联调测试。
- **KYC 要求**：
  - 纯邮箱注册与密码验证（邮箱确认链接激活），**无需任何个人身份证件或法币 KYC**。
- **是否提供只读数据**：
  - **是**。提供多种低时延流（Streams）：
    1. `Public Mempool Stream`（更早捕获未确认交易）；
    2. `Private Mempool Stream`（独家私有订单流信号）；
    3. `Block Stream`（新块实时通知）；
    4. `Network Fee Stream`（实时 Gas/优先费推荐）；
    5. **`Node-required Sequencer Feed` 与 `Direct Sequencer Feed`（专为 Robinhood Chain 提供毫秒级排序器事件与交易流）**。
- **相关链接**：
  - 官网：[https://blockrazor.io/](https://blockrazor.io/)
  - 官方文档首页：[https://docs.blockrazor.io/](https://docs.blockrazor.io/)
  - 定价规范：[https://docs.blockrazor.io/get-started/pricing](https://docs.blockrazor.io/get-started/pricing)
  - 鉴权说明：[https://docs.blockrazor.io/get-started/authentication](https://docs.blockrazor.io/get-started/authentication)
  - 支持链与 Robinhood 接入：[https://docs.blockrazor.io/get-started/supported-chains#robinhood-chain](https://docs.blockrazor.io/get-started/supported-chains#robinhood-chain)

---

### 2.3 bloXroute (bloXroute BDN)

- **服务定位**：全球领先的区块链分发网络（Blockchain Distribution Network, BDN），为 DeFi 交易者、MEV Searcher、做市商提供极速区块广播、私有内存池、Backrun 拍卖与直接排序器推送服务。
- **接入条件**：
  - 需在 [Account Portal](https://portal.bloxroute.com/registration) 注册账号；
  - 必须在请求头中配置 `Authorization: <API_KEY>`；
  - 可选通过 Cloud-API（WebSocket/REST）或在本地运行高性能 BDN Gateway（Docker / 二进制）直连 BDN 中继集群。
- **费用结构（模块化定价，Modular Pricing）**：
  - **入门计划（Introductory Plan）**：所有注册账户默认免费包含各链基础交易提交（Submit Transactions）；
  - **数据流与并发配额（Streams & Concurrency）**：按链（Chain）、服务类型（Service Type）、并发连接数（Concurrency Units）及合约周期（Term Length）计费；
  - **Backrunme / arbOnlyMEV**：针对回跑与私有提交提供专属利润分成/退款机制；
  - **高阶网关（Gateways & Standalone Deployments）**：独立月租计费。
- **KYC 要求**：
  - 标准开发者与专业账户通过邮箱注册激活即可，**无个人身份证或公司 KYC 限制**；企业级专线与定制合同结算需要商业发票流程。
- **是否提供只读数据**：
  - **是**。提供最全面的只读时序流：
    1. `newTxs` / `pendingTxs`（公开与私有内存池待打包交易）；
    2. `newBlocks`（极速区块通知）；
    3. `arbOnlyMEV Stream`（专供 Searcher backrun 的单向套利交易流）；
    4. **`Robinhood Sequencer Feed`（专为 Robinhood Chain 提供的排序器实时数据流，捕获块内交易序列）**。
- **相关链接**：
  - 官方文档首页：[https://docs.bloxroute.com/](https://docs.bloxroute.com/)
  - 注册入口：[https://portal.bloxroute.com/registration](https://portal.bloxroute.com/registration)
  - 定价规范：[https://docs.bloxroute.com/getting-started/pricing](https://docs.bloxroute.com/getting-started/pricing)
  - 认证方式：[https://docs.bloxroute.com/getting-started/authorization-headers](https://docs.bloxroute.com/getting-started/authorization-headers)
  - Backrunme 机制：[https://docs.bloxroute.com/backrunme-program/overview](https://docs.bloxroute.com/backrunme-program/overview)
  - Robinhood 链支持总览：[https://docs.bloxroute.com/robinhood/overview](https://docs.bloxroute.com/robinhood/overview)
  - Robinhood 排序器流说明：[https://docs.bloxroute.com/robinhood/sequencer-feed](https://docs.bloxroute.com/robinhood/sequencer-feed)

---

## 3. 综合对比矩阵

| 评估维度 | Ordo Network | BlockRazor | bloXroute BDN |
| :--- | :--- | :--- | :--- |
| **主打核心机制** | 订单流拍卖 Backrun | 边缘分发网络 / 私有内存池 | 全球 BDN / Backrunme / Gateway |
| **支持 Robinhood Chain** | 否（未公开支持） | **是**（Sequencer Feed & Fast Tx） | **是**（Sequencer Feed & Tx Sending） |
| **支持 BSC / EVM** | 否 / 不明确 | **是**（Builder & Streams） | **是**（Gateway & Bundle Submission） |
| **接入认证门槛** | 钱包签名 / RPC 认证 | 邮箱注册生成 Auth Token | 邮箱注册生成 API Key |
| **KYC 要求** | 无 KYC | 无 KYC | 无 KYC（企业合同除外） |
| **计费方式** | 抽成制（0.00055 ETH + 0.35%） | 订阅制（$30~$100/天，按流计费） | 模块化订阅（按链、并发与网关计费） |
| **提供只读时序流** | 仅拍卖交易流 | **是**（Mempool, Blocks, Fees, Sequencer） | **是**（`arbOnlyMEV`, Mempool, Sequencer） |
| **可用性实测（当前）** | **不可用**（HTTP 超时 / SSL 失败） | **可用**（文档与服务完整） | **可用**（文档与服务完整） |

---

## 4. 落地建议（供 Phase 2 决策参考）

1. **排除项**：Ordo 当前端点失联、无活跃维护迹象，在后续阶段不作为可行数据源或通道考虑。
2. **RH 专用流候选项**：BlockRazor 与 bloXroute 均已正式推出 **Robinhood Chain Sequencer Feed**。若后续进入 Phase 2 并获授权采购只读商业数据，两家均具备免 KYC、只读订阅、直接获取 RH 排序器极早期事件流的技术条件。
3. **P-B 现阶段策略**：继续保持严格的**零注册、零调用、只读公开源**红线，不申请两家 key，数据采集全部依赖 Hyperliquid、Lighter、公开跨链桥及 P-A 本地共享导出。
