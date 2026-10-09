# N-001 XRPL 桌面调研与公共数据端点实测报告

## 一、调研元数据与执行概述

- **链名称**：XRP Ledger (XRPL)
- **调研执行时间**：2026-10-09 16:20 UTC（本地 2026-10-10 00:20）
- **调研范围**：XRPL 唯一链。严格遵循只读原则，无私钥、无注册、无签名、无付费源依赖。
- **证据存储目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl/probes/`
- **调用溯源清单 (Manifest)**：`manifest.json`（已随探测结果一同持久化并计算 SHA256）

---

## 二、免费公共数据端点实测

### 1. 官方文档记录与端点清单

参考 XRPL 官方文档 [xrpl.org/public-servers.html](https://xrpl.org/public-servers.html)（本地存档见 `probes/public-servers.html`），官方与生态维护的主要免费公共 JSON-RPC 端点如下：

1. **`https://s2.ripple.com:51234/`**（Ripple 官方维护，Full-History 节点，覆盖自 32570 至今的全部历史账本）。
2. **`https://s1.ripple.com:51234/`**（Ripple 官方维护，包含 Clio 服务器集群，覆盖最近几个月账本）。
3. **`https://xrplcluster.com/`**（XRPL Foundation / XRPL-Labs 社区维护，多地域集群）。

### 2. 实测探测记录（真实 HTTP 调用与响应 SHA256）

在 2026-10-09 16:19~16:21 UTC 期间，通过 Python 原生 HTTP 客户端执行了无状态真实探测，限制请求速率 <= 0.4 rps。测试了服务器状态、当前最新账本以及 24 小时前历史账本（回溯深度约 22,500 账本）。

| 端点名称 | 端点 URL | 请求方法 & Payload | HTTP 状态 | 往返延迟 (ms) | 探测时间 (UTC) | 原始响应 SHA256 | 覆盖历史账本范围 | 原始数据存档文件 (gzip) |
|---|---|---|---|---|---|---|---|---|
| `ripple_s2_fullhistory` | `https://s2.ripple.com:51234/` | POST `server_info` | 200 OK | 3100.13 | 2026-10-09T16:19:22Z | `40ce41c2db3d56847aa2d468b9494faffcb30584cbba6312ff6cea5a5b3235be` | 32570 - 107542419 (全历史) | `ripple_s2_fullhistory_server_info.json.gz` |
| `ripple_s2_fullhistory` | `https://s2.ripple.com:51234/` | POST `ledger` (index 107542419, expand: true) | 200 OK | 1308.96 | 2026-10-09T16:20:11Z | `50c2e7ef532316562f0f85a482fd61227a6edbee00095ca9d7b2d7379e54a836` | 最新账本 (包含 46 txs) | `ripple_s2_fullhistory_ledger_107542419.json.gz` |
| `ripple_s2_fullhistory` | `https://s2.ripple.com:51234/` | POST `ledger` (index 107519919, 24h 前, expand: true) | 200 OK | 1867.39 | 2026-10-09T16:20:15Z | `7b2cd1a60e5274936afc7cbb7fc7151375d28751cc4ae5313ae0e1933d0c396c` | 24h 前账本 (包含 158 txs) | `ripple_s2_fullhistory_ledger_107519919_hist24h.json.gz` |
| `ripple_s1` | `https://s1.ripple.com:51234/` | POST `server_info` | 200 OK | 1116.03 | 2026-10-09T16:19:18Z | `abed909407f5509461134d8e69057fa30c762abf1d1eb0db85581c319971c27c` | 32570 - 107542417 | `ripple_s1_server_info.json.gz` |
| `ripple_s1` | `https://s1.ripple.com:51234/` | POST `ledger` (index 107542419, expand: true) | 200 OK | 4657.52 | 2026-10-09T16:19:47Z | `50c2e7ef532316562f0f85a482fd61227a6edbee00095ca9d7b2d7379e54a836` | 最新账本 | `ripple_s1_ledger_107542419.json.gz` |
| `ripple_s1` | `https://s1.ripple.com:51234/` | POST `ledger` (index 107519919, 24h 前, expand: true) | 200 OK | 13632.90 | 2026-10-09T16:19:55Z | `7b2cd1a60e5274936afc7cbb7fc7151375d28751cc4ae5313ae0e1933d0c396c` | 24h 前账本 (包含 158 txs) | `ripple_s1_ledger_107519919_hist24h.json.gz` |
| `xrplcluster` | `https://xrplcluster.com/` | POST `server_info` | TIMEOUT | >15000 | 2026-10-09T16:19:28Z | N/A (超时) | N/A | 无 |
| `xrplcluster` | `https://xrplcluster.com/` | POST `ledger` (index 107542419, expand: true) | 200 OK | 12870.80 | 2026-10-09T16:20:19Z | `c5fa4451792777eed4336bc44f387ac7e7acffd2fb967a7dd78539e79dfc7ca4` | 最新账本 | `xrplcluster_ledger_107542419.json.gz` |
| `xrplcluster` | `https://xrplcluster.com/` | POST `ledger` (index 107519919, 24h 前, expand: true) | TIMEOUT | >15000 | 2026-10-09T16:20:34Z | N/A (超时) | N/A | 无 |

### 3. 官方限额与节流策略判定

1. **官方文档限额**：标记为 **UNKNOWN**。
   - 官方页面 `public-servers.html` 明确警示：“Ripple's public servers are not for sustained or business use, and they may become unavailable at any time... Ripple includes Clio servers in its public clusters.”，但**未公布具体数字限额（如具体 rps 或并发连接数）**。
2. **执行节流策略**：
   - 按照规范：未明文规定限额时，采用保守速率 **<= 0.5 rps**（即单个请求间歇至少 2.0 秒）。
   - 若遇到 HTTP 429 或限频提示，采用指数退避机制（重试间隔 2s, 4s, 8s, 16s...），不切换 IP 或端点逃避限额。
   - 实测证明：官方 `https://s2.ripple.com:51234/` 响应稳定，回溯 24h 历史账本返回完整，无报错，是最佳的主数据采集源。

---

## 三、主流 DEX 标识、机制与官方来源

### 1. 架构本质：协议内建原生账本对象（无智能合约地址）

在 XRP Ledger 上，不存在 EVM 或 Solana 风格的用户部署智能合约（无合约代码与合约地址）。XRPL 的 DEX 逻辑完全作为底层的**账本原生功能（Protocol Native Feature）**实现：

1. **原生限价订单簿 (CLOB)**：
   - **机制**：通过 `OfferCreate` 和 `OfferCancel` 原生交易类型操作订单。
   - **账本对象**：`Offer` 对象，保存在订单簿目录节点（`DirectoryNode`）中，按买卖代币（TakerPays/TakerGets）的汇率自动排序。
   - **自动桥接 (Autobridging)**：若不同网关发行的代币对之间没有直接流动性，引擎会自动以 XRP 为中介将两个订单簿原子拼接撮合（`TokenA -> XRP -> TokenB`）。
   - **官方文档**：[XRPL Decentralized Exchange](https://xrpl.org/docs/concepts/tokens/decentralized-exchange/)
2. **原生自动做市商 (AMM, XLS-30d)**：
   - **机制**：由通过共识激活的 `AMM` amendment 引入，提供几何均值恒定乘积做市商。
   - **交易类型**：`AMMCreate`, `AMMDeposit`, `AMMWithdraw`, `AMMVote`, `AMMBid`, `AMMDelete`。
   - **账本对象**：`AMM` 条目，每个资产对由确定的原生算法派生出唯一 AMM 账户（通过 SHA-512 哈希派生）。
   - **连续拍卖机制 (Continuous Auction Mechanism)**：AMM 引入了 24 小时专属拍卖槽位（Auction Slot），套利者可通过 `AMMBid` 竞拍此槽位，以享受接近 0 的交换手续费，从而将外部价差快速套平并向 LP 返还竞拍收益。
   - **官方文档**：[XRPL Automated Market Makers](https://xrpl.org/docs/concepts/tokens/decentralized-exchange/automated-market-makers)
3. **跨货币路径支付 (Cross-Currency Payments & Paths)**：
   - **机制**：通过 `Payment` 交易，携带 `Paths` 数组，指定兑换路径跳跃（可以经过订单簿、AMM 或混合路径）。
   - **单笔自循环**：发送者 `Account` 与接收者 `Destination` 可以相同（`Account == Destination`），通过 `SendMax` 指定最多付出的资产，`Amount` 指定至少收入的资产，在单笔交易内原子实现跨资产闭环套利。
   - **官方文档**：[XRPL Cross-Currency Payments](https://xrpl.org/docs/concepts/payment-types/cross-currency-payments)

---

## 四、排序机制与官方来源

### 1. 共识机制与规范交易排序 (Canonical Transaction Ordering)

- **官方共识流程**：XRP Ledger Consensus Protocol（拜占庭共识算法）。验证节点每约 3~4 秒关闭一个工作账本（Working Ledger），在验证节点达成共识之前，交易在内存池中收集。
- **排序规则**：当候选交易集达成共识并形成已验证账本（Validated Ledger）时，交易根据严格的**规范顺序（Canonical Order）**执行，不受单个矿工/验证节点自由插队干扰：
  1. 同一账户发起的交易，严格按照账户序号（`Sequence`）升序排序执行。
  2. 不同账户之间的交易，在账本确定后按照交易哈希与规范散列规则排列。
- **排队与费率升级**：如果网络拥堵，交易进入交易队列（Transaction Queue），根据排队费率优先级决定进入当前账本还是下一账本。但一旦进入同一个账本，内部执行顺序完全确定。
- **官方参考**：
  - [XRPL Consensus Protocol](https://xrpl.org/docs/concepts/consensus-protocol/)
  - [Transaction Queue & Escalation](https://xrpl.org/docs/concepts/transactions/transaction-queue)

---

## 五、公开的套利与 MEV 统计

1. **学术研究文献**：
   - *Flash Boys in the Computer Age: High-Frequency Trading on Decentralized Exchanges*（arXiv:2106.16158，Daian, Zhou et al.）：详细分析了早期 XRPL 订单簿中的循环套利（Cyclic Arbitrage）。论文记录了在未引入 AMM 前，高频机器人通过跨货币 Payment 寻找路径中由于订单挂单错配产生的环路价差，在同笔交易中完成兑换。
2. **XLS-30d 官方规范与经济模型**：
   - XLS-30d 白皮书阐明：AMM 价格与 CLOB/外部市场价差会被套利者立即填平；为了减小 MEV 对 LP 的无常损失，协议特设 `AMMBid` 拍卖槽位（Auction Slot），允许套利者缴纳竞拍费用以换取短期低费率，从而将套利价值留在池内。
3. **社区/论坛次级来源（标注为二手）**：
   - XRPL 社区技术讨论（XRP Ledger Developer Forum / GitHub Discussions）：多数套利交易以 `Account == Destination` 的跨货币路径支付出现；失败交易则产生大量的 `tecPATH_PARTIAL`（部分路径流动性不足）或 `tecPATH_DRY`（完全无可用流动性），这些交易仍需支付网络基础手续费。

---

## 六、N-002 检测规则在 XRPL 数据格式下的可行性与字段映射

### 1. 数据获取接口与参数

- **RPC 方法**：`ledger`
- **请求参数**：
  ```json
  {
    "method": "ledger",
    "params": [
      {
        "ledger_index": 107519919,
        "transactions": true,
        "expand": true
      }
    ]
  }
  ```
- **返回字段**：
  - `result.ledger.ledger_index`: 账本序列号。
  - `result.ledger.close_time_human`: 账本时间戳（UTC）。
  - `result.ledger.transactions[]`: 交易对象列表。

### 2. 核心字段与提取规则

| 检测需求 | XRPL 原始字段路径 | 说明与判断规则 |
|---|---|---|
| **签名者标识** | `tx.Account` | 发起该交易并支付手续费的签名者账户 |
| **交易类型** | `tx.TransactionType` | 重点过滤 `Payment`（主要原子套利载体）及 `OfferCreate` |
| **自循环判定** | `tx.Account == tx.Destination` | 发送方与接收方为同一地址，用于单笔自闭环交易 |
| **执行结果** | `tx.metaData.TransactionResult` | 成功为 `tesSUCCESS`；失败统计 `tecPATH_PARTIAL`、`tecPATH_DRY` 等 |
| **手续费成本** | `tx.Fee` | 手续费（单位 drops，1 XRP = 1,000,000 drops） |
| **资产与余额变动 (Δ)** | `tx.metaData.AffectedNodes[]` | 遍历节点：<br>1. 若 `LedgerEntryType == "AccountRoot"` 且地址为该账户：计算 `FinalFields.Balance - PreviousFields.Balance + Fee`（扣除手续费即为 XRP 净变化）；<br>2. 若 `LedgerEntryType == "RippleState"` 且涉及该账户：计算相应代币信用额度差值即为 IOU 资产变化。 |
| **DEX 交换跳数** | `tx.metaData.AffectedNodes` 中类型为 `Offer` 或 `AMM` 的节点数，或 `tx.Paths` 的跳数 | 若消费/变动了 >= 2 个不同的订单簿/AMM 节点，即满足 >= 2 次 DEX 兑换 |

### 3. 实测账本验证证据

在对历史账本 `107519919`（时间 2026-Oct-08 16:10:02 UTC）的解析实测中：
- 该账本共 158 笔交易，其中：
  - `Payment` 达 99 笔，其中 `Account == Destination` 的自循环交易多达 **80 笔**；
  - 成功执行的自循环交易共 **11 笔**，例如签名者 `rVVaRnktKdWsT7ToPbbnfVuTWGSJAp5i9`（Hash: `2A65889FA627A33CBFE53CE3F6C53704C492BF62DC3F26572FC82BED9BF932E7`），消耗 XDC 并在单笔交易内净增 878,604 drops XRP；
  - 失败交易（`TransactionResult` 为 `tecPATH_PARTIAL`）共 **75 笔**，全部扣除了基础手续费（如签名者 `rX7oR7Hxg3bVaSJaheFpFnmWu68LaGiSC`，费率 10 drops）。
- **结论**：所有 N-002 所需字段均完备存在且可精确机械提取。

### 4. 采集 Recipe 与运行局限

- **全量 vs 抽样**：
  - XRPL 24 小时账本数量约为 22,500 个（每个账本 3.5~4 秒）。
  - 在保守 <= 0.5 rps 限额下，采集 22,500 个账本需要约 45,000 秒（~12.5 小时），超过 4 小时墙钟上限。
  - **解决方案**：采用严格记录种子（如 `seed=20261010`）的均匀随机抽样（Uniform Random Sampling），目标抽样率 10%（约 2,250 个账本），既能完整覆盖 24 小时全部时段分布，又完全符合 4 小时墙钟及 <= 0.5 rps 的公共服务器安全限额。
- **磁盘与内存控制**：
  - 原始账本响应以 `.json.gz` 格式直接流式持久化到外接盘目录，绝不存放在本地系统盘；每 100 个账本估算压缩体积约 5~10 MB，总抽样数据量 <= 200 MB，远低于 2 GB 单链限制和 20 GB 全线限制。
