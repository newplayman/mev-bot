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
   - *Jack The Rippler: Arbitrage on the Decentralized Exchange of the XRP Ledger*（arXiv:2106.16158，作者 Gaspard Peduzzi, Jason James, Jiahua Xu, 2021）：详细分析了早期 XRPL 原生限价订单簿（CLOB）中的循环套利（Cyclic Arbitrage）。论文记录了在未引入 AMM 前，套利机器人通过跨货币 Payment 寻找订单挂单错配产生的环路价差，在同笔交易中完成兑换。佐证 URL：[https://arxiv.org/abs/2106.16158](https://arxiv.org/abs/2106.16158)
2. **XLS-30d 官方规范与经济模型**：
   - XLS-30d 官方 AMM 规范与讨论：AMM 价格与 CLOB/外部市场价差会被套利者立即填平；为了减小 MEV 对 LP 的无常损失，协议特设 `AMMBid` 拍卖槽位（Auction Slot），允许套利者缴纳竞拍费用以换取短期低费率，从而将套利价值留在池内。官方文档与规范 URL：[https://xrpl.org/docs/concepts/tokens/decentralized-exchange/automated-market-makers](https://xrpl.org/docs/concepts/tokens/decentralized-exchange/automated-market-makers) 与 [XLS-30d Discussion](https://github.com/XRPLF/XRPL-Standards/discussions/67)
3. **社区/论坛次级来源（标注为 UNKNOWN / 缺乏审计证据）**：
   - 社区关于跨货币自循环套利频率及 tecPATH 失败率的讨论：状态为 **UNKNOWN**。虽然开发者论坛与讨论区提及多数套利尝试以 `Account == Destination` 的跨货币路径支付出现且失败交易产生 `tecPATH_PARTIAL` / `tecPATH_DRY`，但社区非正式讨论缺乏经过核验的统计 URL 与复现账本清单，不作为已证实的统计依据。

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
  - `result.ledger.close_time`: 账本时间戳（Ripple Epoch 秒数，+946684800 对应 Unix 时间戳）。
  - `result.ledger.close_time_human`: 账本时间戳字符串（UTC）。
  - `result.ledger.transactions[]`: 交易对象列表。

### 2. 核心字段与会计/提取规则

| 检测需求 | XRPL 原始字段路径 | 说明与判断规则（遵循 N-002 会计审计口径） |
|---|---|---|
| **签名者标识** | `tx.Account` | 发起该交易并支付手续费的签名者账户 |
| **交易类型** | `tx.TransactionType` | 过滤 `Payment`（主要路径支付载体）及 `OfferCreate` 等 |
| **自循环判定** | `tx.Account == tx.Destination` | 发送方与接收方为同一地址（`is_self_payment`）。**注意**：自循环仅代表可能闭环的形式，并不自动等价于发生套利或套利盈利 |
| **执行结果** | `tx.metaData.TransactionResult` | 成功为 `tesSUCCESS`；失败统计 `tecPATH_PARTIAL`、`tecPATH_DRY` 等 |
| **手续费成本** | `tx.Fee` | 手续费（单位 drops，1 XRP = 1,000,000 drops）。**注意**：`Fee` 是交易消耗的显式成本，但 AccountRoot 前后余额差已直接包含手续费扣减 |
| **原生 XRP 净变动** | `AccountRoot` 节点差值 | **核心会计规则**：直接计算 `FinalFields.Balance - PreviousFields.Balance`。该差值**已经是扣费后的净变动（fee-net）**。原先尝试 `+ Fee` 计算的是扣费前的变动，绝不能将 `+Fee` 计为净收益；Fee 仅作为成本解释项 |
| **IOU 资产变动** | `RippleState` 节点差值 | **持有方向与限额**：RippleState 的 `Balance` 严格从 `LowLimit` 账户视角记录。若目标账户为 `HighLimit`，资产净变动符号必须**取反**。必须按 `(currency, issuer)` 严格区分资产，CreatedNode/DeletedNode 分别补零；不得将信任线限额（LimitAmount）误计为资产 |
| **DEX 交换判定** | `tx.metaData.AffectedNodes` 与执行元数据 | **严禁虚构 DEX 调用**：`Offer`/`AMM` 节点数量、`RippleState` 节点数量及 `Paths` 跳数**绝不等于**实际 DEX 调用次数。单笔自循环交易即使包含多个 RippleState 变动，在没有可核实的多次撮合证据前，**不能推定满足 >= 2 次 DEX 兑换**，必须标为 **UNKNOWN / 候选** |

### 3. 实测账本验证证据（基于 N-001 审计抽样核验）

根据审计报告 `wt-nevm-n002-xrpl-audit/docs/onchain-research/nevm/N001_XRPL_ACCOUNTING_AUDIT_CN.md` 对历史账本 `107519919`（时间 2026-Oct-08 16:10:02 UTC）的严格核算（解压 SHA256: `7b2cd1a60e5274936afc7cbb7fc7151375d28751cc4ae5313ae0e1933d0c396c`）：
- 该账本共 158 笔交易，`Payment` 共 99 笔，其中 `Account == Destination` 的自循环交易 80 笔，成功执行（`tesSUCCESS`）的自循环交易共 **11 笔**。
- 抽样核查其中 3 笔典型自循环交易：
  1. `2A65889FA627A33CBFE53CE3F6C53704C492BF62DC3F26572FC82BED9BF932E7`（账户 `rVVaRnktKdWsT7ToPbbnfVuTWGSJAp5i9`，Fee: 12 drops）：
     - XRP Δ = `+878,604 drops`（AccountRoot 原始差值已含 12 drops 手续费，为净变动，不得加回 Fee）；
     - 但该账户在 `XDC/rL2mB7aK22Fdzvx7Hp277cJcvPNC2V3QeF` 上的资产变动为 **`-923335.0793124`**（净付出/消耗大量 XDC）；
     - 且其 `AffectedNodes` 中无任何 `Offer` 或 `AMM` 节点，当前元数据无法证明 >= 2 次 DEX 调用；非全资产非负，判定为 **UNKNOWN / 不合格**。
  2. `3FF3359111A95F99FD2BE30B7F1633A609B900D2B309E575FE1DD65389A051CD`（同账户，Fee: 12 drops）：
     - XRP Δ = `-12 drops`；XDC Δ = `+923335.0793124`；但 `HBAR/rBWPqhs7YZdUN2CJcZPQTv4qAvqts3nkBw` Δ = **`-5414891.433765`**（净消耗大量 HBAR）；
     - 4 个 RippleState 变动不等于 4 次 DEX 调用，无 Offer/AMM，>= 2 调用未证；由于单项资产严重负变动，绝不能计为闭环合格套利，判定为 **UNKNOWN / 不合格**。
  3. `EA8650BF19FCAEE2156E37F5B52C13654E478BA6F02FADE9EBAAAB18E685B8AB`（账户 `r123QZphcAocEj6k9E3biWxcQACNKVHLz`，Fee: 12 drops）：
     - XRP Δ = `-112 drops`；BEAR(`42454152`)/rBEAR... Δ = `+0.05647085894088377`；
     - 仅有 1 个 Offer 节点变动，不能证明 >= 2 次 DEX 调用；由于未定义 dust 且净闭环未证，判定为 **UNKNOWN / 不合格**。
- **审计结论与局限**：
  - 抽查的 3 笔交易均无法由当前元数据证明至少 2 次 DEX 调用，0 笔可列为严格合格套利。
  - 此结论并非证明 XRPL 不存在套利，而是本样本证据不足。缺乏证明即为 **UNKNOWN / 候选**。
  - **纠正过度断言**：删除原报告中关于“所有字段均完备且可精确判定套利”的过度断言。底层字段可机械采集，但在缺乏更丰富账本数据与严格撮合路径证明前，不能武断裁定合格套利。原始数据采集工作应持续进行以获取充分证据。

### 4. 采集规划与安全运行边界

- **全量 vs 抽样**：
  - XRPL 24 小时账本数量约为 22,500 个。
  - 在保守 <= 0.5 rps 限制下，无法在 4 小时内抓取全部 22,500 个账本。
  - **解决方案**：采用严格冻结的二分查找精确 UTC 窗口（24 小时）并固定随机种子（`seed=20261010`），目标抽取 1,200 个样本账本。
- **磁盘与内存控制**：
  - 原始账本响应以 `.json.gz` 格式流式持久化至外接盘目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl/raw_ledgers`；
  - 严格限制单链磁盘使用量 <= 2 GB，全线 <= 20 GB；运行截止时间严格受控在启动后 4 小时内。
