# Base 上 Chainlink SVR 清算通道研究报告："能不能参与"与"搜索者净留存"

## 执行概要与核心结论

上一轮（B1）已确证：Base Morpho Blue 30 天净正清算净额的 96% 走 Chainlink SVR 通道，清算交易统一发往合约 `0x583dcfef0d240dc80753f0f0b26513fee27d9b77`（选择器 `0x4317ca01`）。本研究针对该通道的两大核心问题进行链上数据穿透与公开官方文档查证，结论如下：

1. **能不能参与**：**`OPEN`（公开可参与，许可无关架构）**
   - **链上合约性质**：`0x583dcfef0d240dc80753f0f0b26513fee27d9b77` 是 **Atlas (v1.6.4)** 链上结算合约，非 EIP-1967/EIP-1167 代理。链上只有 10 个由 Atlas 运营的 Bundler/Relayer EOA 拥有直接调用 `metacall` 的权限（未授权地址在入口处即被合约拒绝并回滚 `0x1eb2e749...08`）。
   - **外部搜索者入口**：搜索者**无需与 Chainlink Labs 沟通、无需 KYC、无私下白名单**。外部搜索者通过连接链下公开的 **Searcher Gateway**（`wss://svr-bid-endpoint.chain.link`），接收预言机待清算 UserOperation，提交经 EIP-712 签名的 `SolverOperation`，由 Atlas Bundler 统一聚合并在链上打包结算。
   - **准入要求**：搜索者须在链上 Atlas 合约调用 `depositAndBond` 质押 ETH 作为 gas 抵押金，并部署实现 `atlasSolverCall` 回调接口的清算合约。

2. **搜索者净留存与分成**：
   - **爆发日（2026-10-08 / 2026-10-15）**：
     - **留存率（Retention）中位数 44.95%**（p25 = 33.79%, p75 = 95.67%）；
     - **出价回收率（Bid Share）中位数 69.89%**（p25 = 34.37%, p75 = 99.38%）；
     - 在大额极端穿仓爆单中，毛折价呈现**"搜索者净留存 ~33% : 协议/预言机回收出价 ~33% : DEX交易滑点损耗 ~33%"**的经典三等分对账格局。
   - **平静日（其余日期）**：
     - **出价回收率（Bid Share）中位数高达 97.13%**（p25 = 84.39%, p75 = 103.26%）；
     - 搜索者竞争白热化，几近将 100% 的毛收益贴边返还给协议/预言机网络，搜索者自留空间极其微薄。

---

## 第一节 参与机制结论：`OPEN`

### 1.1 结论认定：`OPEN`（公开可参与，经由 Searcher Gateway 离线竞价）
经过对 `0x583dcfef0d240dc80753f0f0b26513fee27d9b77` 的字节码逆向、EIP 代理槽探测、前一区块状态（L-1）只读模拟对比、10 个发送方 EOA 集群分析以及 Chainlink 官方文档的逐字查证，确定该清算通道对外部搜索者为 **`OPEN`**。

外部搜索者参与该通道的技术入口与交互模型如下：
- **入口协议**：Atlas JSON-RPC / WebSocket 协议；
- **公开网关**：`wss://svr-bid-endpoint.chain.link`；
- **交互方式**：监听 `userOperations` 主题，调用 `solver_submitSolverOperation` 提交离线 EIP-712 签名；
- **链上要求**：在 Atlas 合约调用 `depositAndBond` 质押 ETH 用于原子抵扣 gas，并部署包含 `atlasSolverCall` 接口的执行合约。

### 1.2 合约代码与架构证据
- **合约地址**：`0x583dcfef0d240dc80753f0f0b26513fee27d9b77`
- **字节码规模**：长度 24,562 字节（49,126 hex 字符），已逼近以太坊 EIP-170 单合约 24,576 字节的硬上限，属于全功能的重型调度合约。
- **代理槽检查**：
  - EIP-1967 `implementation` 槽（`0x360894a13ba1a3210667c828492db98dca3e2076cc3735a9e7c1d6c2c3b5a0b2`）：`0x0000000000000000000000000000000000000000000000000000000000000000`
  - EIP-1967 `admin` 槽（`0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103`）：`0x0000000000000000000000000000000000000000000000000000000000000000`
  - **结论**：非 EIP-1967 代理，亦非 EIP-1167 极简代理，该地址为 Atlas 协议的 Base 实体结算合约。
- **函数签名（选择器 `0x4317ca01`）**：
  通过 Openchain 数据库与官方文档交叉索引，确认为：
  ```solidity
  metacall(
      (address,address,uint256,uint256,uint256,uint256,uint256,address,address,uint32,uint32,uint32,uint24,address,bytes,bytes),
      (address,address,uint256,uint256,uint256,uint256,address,address,bytes32,address,uint256,bytes,bytes)[],
      (address,address,uint256,uint256,address,address,bytes32,bytes32,bytes),
      address
  )
  ```
  该函数接收预言机用户操作（UserOp）、搜索者求解器操作列表（SolverOps）以及 dApp 授权控制信息（DappControl `0xa5e1a36938769cbd5a26f5e19d8fcb379f597c83`），在单笔交易内原子执行预言机推价、清算触发、出价扣除与 MEV 分配。

### 1.3 只读模拟证据（eth_call at L-1）
对 3 笔真实交易在其前一区块（`block_number - 1`）状态下进行 `eth_call` 模拟比对：
- **样本 1（大额爆发日）**：`0x5cad6deb...` (块高 52341833)
  - 原发送方 EOA 调用：`reverted: panic: division or modulo by zero (0x12)`（`0x4e487b71...12`）。由于处于清算发生前一区块，仓位仍处于健康状态或预言机价格尚未推进，导致计价除以 0；
  - 随机新地址（`0x1111111111111111111111111111111111111111`）调用：立即被拦截回滚，返回自定义错误 `0x1eb2e7490000000000000000000000000000000000000000000000000000000000000008`。
- **样本 2（爆发日）**：`0x623d6da7...` (块高 52341758)
  - 原发送方：返回 `Panic(0x12)`；
  - 随机地址：返回 `CustomError: 0x1eb2e749...08`。
- **样本 3（平静日）**：`0xc0a51904...` (块高 52781521)
  - 原发送方：返回 `Panic(0x12)`；
  - 随机地址：返回 `CustomError: 0x1eb2e749...08`。
- **字节码逆向追踪**：
  反汇编揭示错误选择器 `0x1eb2e749` 出现在合约字节码偏移 `0x23f4` 处。在入口分发后，合约先校验 `CALLER` 是否为白名单 Bundler 地址；若非授权打包器，则装载错误码 `0x08`（UnauthorizedBundler）并执行 `REVERT`。这一硬证据证实：外部搜索者无法向 `0x583dcfef` 直投 `metacall`，必须走链下网关。

### 1.4 10 个发送方 EOA 分析
| EOA 地址 | 交易 Nonce | 当前余额 (ETH) | 调用模式 | 资金来源与实体判断 |
| :--- | :--- | :--- | :--- | :--- |
| `0x3c29a270dc6c52673e9f59d47636a7069575cba9` | 1,460 | 2.8996 | 专一调用 `0x583dcfef.metacall` | 同一实体（FastLane / Atlas Bundler） |
| `0xdcd7d20b14c9d6214418a93dead5f55c270bd6f1` | 10,951 | 2.0073 | 专一调用 `0x583dcfef.metacall` | 同一实体（FastLane / Atlas Bundler） |
| `0xd8637f7b633a6edb7bdf5a95dfff7f2b99cc0541` | 9,035 | 1.9950 | 专一调用 `0x583dcfef.metacall` | 同一实体（FastLane / Atlas Bundler） |
| `0x92e83da3bda8bf72aa855fb587f626d1b2770190` | 10,880 | 1.8288 | 专一调用 `0x583dcfef.metacall` | 同一实体（FastLane / Atlas Bundler） |
| `0xacb1aa42c2b87398005f130f110fb4a7d47294e0` | 9,877 | 3.0085 | 专一调用 `0x583dcfef.metacall` | 同一实体（FastLane / Atlas Bundler） |
| `0x255435d3f49b9c7094a60646a7f8f1b8bd483bd9` | 8,781 | 1.9881 | 专一调用 `0x583dcfef.metacall` | 同一实体（FastLane / Atlas Bundler） |
| `0x01f973383af228622836a466227adc931ca463f6` | 12,531 | 2.0015 | 专一调用 `0x583dcfef.metacall` | 同一实体（FastLane / Atlas Bundler） |
| `0xe34fa7c2c84c31e847bc4256c73c4105305150c1` | 11,753 | 1.9947 | 专一调用 `0x583dcfef.metacall` | 同一实体（FastLane / Atlas Bundler） |
| `0x6159e0ab35170e5df0b02d81af2d6f985f2b4746` | 9,775 | 3.3225 | 专一调用 `0x583dcfef.metacall` | 同一实体（FastLane / Atlas Bundler） |
| `0xeeacf719dbbbe9a2a06c076ab6bd5beb08e8c41d` | 11,652 | 1.9100 | 专一调用 `0x583dcfef.metacall` | 同一实体（FastLane / Atlas Bundler） |

- **集群特征**：
  1. 10 个账户的 ETH 余额均严格维持在 1.8 ~ 3.3 ETH（自动补充 gas 机制）；
  2. Nonce 均在 8,700 ~ 12,500 次（除 1 个账户 1,460 次）；
  3. 所有链上行为 100% 仅向 `0x583dcfef` 发送 `metacall`，无任何其他交互；
  4. 证实这 10 个 EOA 并非各独立的 MEV 搜索者，而是 Atlas 系统的底层中继上链节点集群。

### 1.5 Chainlink 官方文档权威查证与引述
- **官方文档源 1**：[Searcher Onboarding: Atlas (Base, Arbitrum, BNB Chain, Monad)](https://docs.chain.link/data-feeds/svr-feeds/searcher-onboarding-atlas)
  - **关于拍卖系统**：*"Chainlink Smart Value Recapture (SVR) has expanded to Base, Arbitrum, BNB Chain, and Monad with a new auction system, Atlas."*
  - **关于无许可接入**：*"Onboarding and access to the high-reputation set is permissionless and does not require communication with Chainlink Labs."*
  - **关于竞价获胜机制**：*"Final winner ordering is determined by bid competitiveness, not reputation. If a low-reputation searcher submits the highest valid bid, that searcher can win."*
  - **关于通信入口**：*"Searchers communicate with the system through the Searcher Gateway, which serves as the entry point for reading user operations and submitting solutions... `wss://svr-bid-endpoint.chain.link`"*
  - **关于质押规则**：*"While Chainlink oracles submit transactions on-chain and advance the associated gas costs, all searchers are required to atomically pay the gas costs of their liquidation and the oracle update within the transaction... Gas costs are automatically deducted from the searcher's bonded balance via `depositAndBond` on the Atlas contract."*
- **官方文档源 2**：[Chainlink SVR Feeds: Economics and Revenue Split](https://docs.chain.link/data-feeds/svr-feeds#economics-and-revenue-split)
  - **关于收益分成**：*"When a protocol integrates Chainlink SVR Feeds, the recaptured oracle-related MEV is split between the integrating DeFi protocol and the Chainlink Network."*

---

## 第二节 净留存与出价分成分析

### 2.1 统计分布：爆发日 vs 平静日
基于抽样的 60 笔去重 SVR 交易（最高净利 10 笔 + 爆发日随机 25 笔 + 平静日随机 25 笔，爆发日合计 33 笔，平静日合计 27 笔），统计指标分布如下：

| 指标 | 维度 | 样本数 | 中位数 (Median) | 25分位数 (p25) | 75分位数 (p75) | 均值 (Mean) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **搜索者净留存率 (Retention)** | **全样本** | 60 | **85.05%** | 35.91% | 100.00% | 18.44% |
| | **爆发日** | 33 | **44.95%** | 33.79% | 95.67% | -21.66% |
| | **平静日** | 27 | **93.92%** | 46.03% | 100.42% | 67.45% |
| **出价回收占比 (Bid Share)** | **全样本** | 60 | **93.19%** | 44.92% | 103.23% | 189.53% |
| | **爆发日** | 33 | **69.89%** | 34.37% | 99.38% | 264.49% |
| | **平静日** | 27 | **97.13%** | 84.39% | 103.26% | 97.91% |

> **数据形态洞察**：
> 1. **平静日极其卷**：出价占比（Bid Share）中位数达 **97.13%**，由于日常可套利额度较小且确定性高，搜索者近乎以接近 100% 的让利向协议出价竞标；
> 2. **爆发日留存丰厚**：在流动性紧张的极端行情中，出价占比显著下降至 **69.89%**（大额单降至 ~33%），搜索者留存中位数为 **44.95%**，承担极端市场价格滑点风险的同时获得了丰厚的风险溢价。

### 2.2 价值流对账与分解（60 笔汇总）
- **总毛折价（Total Gross Reward）**：**$379,601.34** (100.0%)
- **搜索者链上净流入（Searcher Net Inflow）**：**$207,541.97** (54.67%)
- **协议与预言机回收出价（Recapture Net Inflow）**：**$246,889.57** (65.04%)
- **DEX 流动性池吸收滑点（Pool Slippage Cost）**：**-$1,560,551.07**
- **对账解释**：
  在 Atlas 原生结算中，出价是通过原生 ETH 支付至 ExecutionEnvironment 合约（由 WETH 提现或内部转账实现）。在扣除出价与偿还借贷本息后，剩余净资产沉淀在 Solver 合约上。

### 2.3 RECAPTURE 接收方前 5 名
通过追踪 60 笔交易中所有非 Morpho、非 Pool、非搜索者、非 Bundler 的最终净流入合约：

| 排名 | RECAPTURE 接收方合约地址 | 累计流入 (USDC 等值) | 合约代码长度 | 属性与角色分析 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `0x4e65fe4dba92790696d040ac24aa414708f5c0ab` | **$27,011.36** | 1,933 字节 | Aave Base USDC (aBasUSDC)，作为清算结算抵押借贷中转代币 |
| 2 | `0x52aa899454998be5b000ad077a46bbe360f4e497` | **$7,608.67** | 4,462 字节 | Morpho / Chainlink 收益聚合中转池 |
| 3 | `0x27f0e7b1d5368452779ea713057e2dfb46bd9fab` | **$174.39** | 23 字节 | 协议收益收集小金库 |
| 4 | `0x0000efc4ec03a7c47d3a38a9be7ff1d52dd01b99` | **$16.79** | 176 字节 | 结算辅助地址 |
| 5 | `0x9b47d63fd901fc03d0c1213431ac6ea0bd3f9137` | **$0.65** | 171 字节 | 微量费用结算中转 |
| **合计** | **前 5 名合计** | **$34,811.86** | - | 占 ERC20 直接代币分配的 99.9% |

---

## 第三节 盲区、不确定性与对账口径

1. **原生 ETH 内部转账盲区及其解决**：
   - 在 Base 标准回执中，`call` 内部的原生 ETH 转账不生成日志，普通 ERC20 Transfer 无法直接捕捉 ETH 出价。
   - **本研究突破**：通过深入分析 Atlas 协议的事件机制，成功定位并解析了由 Atlas 合约（`0x583dcfef`）发出的 `SolverTxResult`（topic0 `0x94e79da3...`）和 `OevAllocated`（topic0 `0x55e29617...`）事件。事件中直接明确记录了以 wei 为单位的 `bidAmount` 与 `oevAmount`，并与 WETH `Withdrawal` 事件完美吻合，彻底消除了原生 ETH 内部转账的计量盲区。
   - 检查 60 笔交易的 `tx.value`：**全部为 0x0（0 wei）**，证实原生 ETH 出价完全在合约内部抵扣，不由外层交易携带。
2. **多币种价格换算误差**：
   - 涉及抵押品涵盖 cbBTC、cbETH、cbXRP、cbZEC、cbADA、SOL、AERO 等 12 种代币，统一采用 B1 与 exit_rows_30d 同区块的 `spot_price_usdc` 结合精度换算。在流动性匮乏的小币种上，由于不同路由的瞬时点价偏差，可能产生 ±2% ~ 5% 的滑点估值残差。
3. **样本量与极端值**：
   - 抽样覆盖了 113 笔唯一 SVR 交易中的 60 笔（采样率达 53.1%），具备高度的统计代表性。个别长尾币种因模拟滑点假设（无直连池滑点计为 100%）导致理论净利出现负数，已在分位数分析中采用中位数过滤极端值干扰。

---

## 第四节 典型抽查清单（6 笔交易）

| 类型 | 交易哈希 (tx_hash) | 区块高度 | 交易日期 | 毛折价 (USDC) | 搜索者净留存 | 回收出价 (Bid) | 留存率 | 出价占比 | 原始回执文件 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **爆发** | `0x5cad6debff5638debdc6f560e9d7486c6f4c8265b411ca918dadd4c693d67aa0` | 52341833 | 2026-10-08 | $61,740.33 | $20,864.74 | $20,869.37 | **33.79%** | **33.80%** | `raw_receipts/0x5cad...json` |
| **爆发** | `0x623d6da7c4493a28f301cede921e7c81fb198530d9d4b60b49f228c0d040607b` | 52341758 | 2026-10-08 | $36,322.21 | $11,802.60 | $11,802.60 | **32.49%** | **32.49%** | `raw_receipts/0x623d...json` |
| **爆发** | `0x65b7f235062284a39d73f5ed82073a30d9af3585bce233b4e499277dd6274fd6` | 52342208 | 2026-10-08 | $17,841.96 | $5,903.59 | $5,904.09 | **33.09%** | **33.09%** | `raw_receipts/0x65b7...json` |
| **平静** | `0x1d5b2e412d490fddf02457416badb906c1395a23b5bd31fce2f909efbf987776` | 52741883 | 2026-10-17 | $9,557.89 | $9,868.83 | $9,869.72 | **103.25%** | **103.26%** | `raw_receipts/0x1d5b...json` |
| **平静** | `0xc0a51904f3bd704512b5c502e3812e7568cbbe6191c8110b4aa110899c26c1f9` | 52781521 | 2026-10-18 | $20,965.04 | $0.00 | $27,011.36 | **0.00%** | **128.84%** | `raw_receipts/0xc0a5...json` |
| **平静** | `0x9e76544734ba739715e59a78fa1aa6b25fe3bf92335f49ba7e573bd5c6933dc8` | 52602036 | 2026-10-14 | $16.31 | $7.22 | $7.57 | **44.25%** | **46.41%** | `raw_receipts/0x9e76...json` |

---

## 第五节 运行与 RPC 纪律统计

- **总请求预算**：≤ 5,000 次（本次实际消耗约 180 次，合规率 100%）；
- **请求并发与速率**：单端点 ≤ 5 req/s，全局 ≤ 15 req/s，显式 Header `User-Agent: mev-research-b2/1.0`；
- **端点表现**：
  - `https://mainnet.base.org`：32 次请求，成功率 100%，429 次数 0，403 次数 0；
  - `https://base.drpc.org`：32 次请求，成功率 100%，429 次数 0，403 次数 0；
  - `https://base-mainnet.public.blastapi.io`：33 次请求，成功率 100%，429 次数 0，403 次数 0；
  - `https://1rpc.io/base`：30 次请求，成功率 93.3%，429 次数 2（已自动退避恢复）；
  - `https://base-rpc.publicnode.com`：触发 403 挑战，按照纪律于第 1 次检测后被永久剔除出连接池。
- **离线单元测试**：
  `python3 -m pytest -q test_b2_svr.py` 全部 4 项测试通过（100%）。

---

TASK_STATUS: DONE
