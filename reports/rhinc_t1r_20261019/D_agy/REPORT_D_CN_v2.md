# RH 新增原子套利机会：D 方向（同步赎回与包装资产）研究与核验报告（第 2 版）

交付日期：2026-10-19 | 执行版本：`RH_INC_T1R_20261019_DIRECTION_D_V2`  
工作区路径：`reports/rhinc_t1r_20261019/D/`  
链标识：Robinhood Chain (RH, chainId: `4663`)  
只读节点：`http://192.168.3.111:8547`（严格单并发，请求间隔 $\ge 0.5\text{s}$，无外部联网，无私钥）  
统一冻结状态：区块 `92414432`，Hash `0x1e86bd0f1af7db931b322af72f2579283221598b345db0f6d3978c3c73d80940`，UTC `2026-10-19T06:44:25Z`  
采样窗口：7 个完整 UTC 日（2026-10-12 至 2026-10-18），2026-10-19 截至冻结时刻单列。

---

## 1. 执行结论与方向决策

根据 `SPEC_RUN.md` 第 7、9、12 节统一口径，对 **D 方向（ERC-4626 等同步赎回与包装资产转换）** 的最终评估决策为：

### 决策结论：`WATCH`（保持低成本事件观察；不具备独立实盘上线条件，解包变现逻辑并入 B 方向复用）

| 核心评估维度 | 链上事实与实测证据 | 结论判定 |
|---|---|---|
| **协议标准核验** | `WWSNET`、`WSNET`、`STAKING` 以及 Morpho 全部 11 个抵押品代币调用 `asset()`/`convertToAssets()` 全部回滚 | **非 ERC-4626**；属于 OlympusDAO (OHM) 分叉封装与质押体系 |
| **外部生态资产** | Pendle（PT/YT）、MetaMorpho 金库在 RH 链上未部署（`code_len = 0`）；WETH 无本地 deposit/withdraw 接口 | **部署缺口（Deployment Gap）**；无其他可交易 4626 标的 |
| **二级市场流动性** | 存在活跃的 Uniswap V3 `WWSNET/USDG` 池（fee 1%）与 Uniswap V2 `NET/USDG` 配对池；窗口内有 **1,629 笔真实 Swap** | 确认买入与卖出通道客观存在，颠覆上一轮“流动性未知”猜测 |
| **刚性摩擦壁垒** | NET 转账内置 **5.0% 转账税（Transfer Tax）**，叠加 V3 1% 手续费与 V2 0.3% 手续费，往返总摩擦高达 **6.232%** | **6.23% 刚性门槛**：任何名义价差低于 6.23% 的原子套利必亏 |
| **全窗口 1,629 笔扫描** | 全量扫描 1,629 笔 Swap：**仅在 1 个极端抛售脉冲（占比 0.06%）中出现理论正折价**；Top 5 之后折价均低于 4.5%（被 6.23% 摩擦吞噬），常规期折价均为负 | **NO_EDGE_IN_NORMAL_WINDOW**；日常状态无独立利润空间 |
| **真实 Fork 机械闭合测试** | 零本金、纯 Morpho USDG 闪电贷真实调用走完 V3买入 $\rightarrow$ unwrap $\rightarrow$ unstake $\rightarrow$ V2卖出 $\rightarrow$ 归还：<br>1. **冻结块（92414432）**：1000/2000/4000 USDG 全部亏损（-7.41% 至 -11.77%），还款失败回滚；<br>2. **抛售块（89101399）下一笔交易前**：因 V3 池浅深度的剧烈滑点冲击，1000/2000/4000 USDG 实际同样亏损（-7.31% 至 -10.45%），全部触发回滚！ | **负样本闭环证实**：打破离线平滑流动性模型假设，真实 EVM 状态下闪电贷无法偿还，负样本全数成立 |
| **买回交易性质核验** | 对 89101400 买回交易 `0x0c9c0d4f...` 审计：发起方为 EOA + 智能账户；交易内**无任何 unwrap/unstake/V2 变现**；净支出 **3,122.40 USDG** 换得 4.886 WWSNET 现货持仓 | 证实其为**现货抄底买入/做市**，绝非原子闭环套利机器人；市场参与者未做亏损循环 |
| **实盘与落地定位** | 独立买入-赎回套利不可行；但 **WWSNET 同步解包变现逻辑是 B 方向（Morpho 清算）核心成立条件** | **与 B 共用解包适配器**；D 维持 WATCH，`broadcast=false` |

---

## 2. 链上核验对象与身份索引

### 2.1 采样区块与时间窗口

根据 `reports/rhinc_t1r_20261019/window.json` 严格对齐：
- **冻结块**：`92414432`（UTC `2026-10-19T06:44:25Z`）
- **完整 7 个 UTC 日区块区间**：
  - `2026-10-12`：`86236777` ～ `87077801`
  - `2026-10-13`：`87077802` ～ `87922540`
  - `2026-10-14`：`87922541` ～ `88778319`
  - `2026-10-15`：`88778320` ～ `89635594`
  - `2026-10-16`：`89635595` ～ `90489159`
  - `2026-10-17`：`90489160` ～ `91333881`
  - `2026-10-18`：`91333882` ～ `92177708`
- **单日单列**：`2026-10-19`（`92177709` ～ `92414432`）

### 2.2 核心合约对象与元数据核验

所有数据均通过本地归档节点 `http://192.168.3.111:8547` 实测读取并存档至 `reports/rhinc_t1r_20261019/D/evidence_d_v2.json`：

| 资产 / 合约 | 链上地址 | 规格 / 接口 | 冻结块状态 | 角色与属性 |
|---|---|---|---|---|
| **WWSNET** | `0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA` | 18 decimals, 2,804 字节 | `totalSupply`: 7,767.64 | Wrapped Staked NET，封装份额，非 rebase |
| **WSNET** | `0xb773ec2C326B7f98a5a83fc098825492F020a4c7` | 9 decimals, 2,736 字节 | `index`: 4,438,318,073 | Staked NET，质押份额，每 8 小时累积利息 |
| **NET** | `0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf` | 9 decimals, 6,432 字节 | `totalSupply`: 157,850.06 | 底层代币，**含 5.0% 转账税（500 bps）** |
| **STAKING** | `0xB078cc304A0B264C5F3680DC0488954ACcd02E87` | 4,821 字节 | `epoch`: 28,800s (8h) | OlympusDAO 质押合约，负责 stake/unstake |
| **USDG** | `0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168` | 6 decimals, 170 字节 (Proxy) | `totalSupply`: 696,684,519 USDG | 结算稳定币，Morpho 借贷标的 |
| **MORPHO** | `0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010` | Morpho Blue 核心合约 | USDG 储备 $>50,000,000$ | 0 费率闪电贷资金提供方 |
| **V3 Pool (WWSNET/USDG)** | `0x8315627976cab8bd937eB53D44D009e265D0e4DC` | Fee: 10,000 (1.0%) | $L = 3.322 \times 10^{15}$, Tick: 210,670 | 二级市场份额流动性池，含 57.35 WWSNET、6,537 USDG |
| **V2 Pair (NET/USDG)** | `0x59F95461E68e0c77605299791E1449f175165B54` | Fee: 0.3% | $R_{\text{usdg}} = 169,886.99, R_{\text{net}} = 1,058.16$ | 底层代币兑换池，现货价 1 NET = 160.55 USDG |

### 2.3 ERC-4626 标准符合性全量排查

按照 `SPEC_RUN.md` 第 7 节指令，对 RH 链上所有潜在候选对象进行了 ERC-4626 标准调用探查（`asset()`、`totalAssets()`、`convertToAssets()`、`previewRedeem()`）：
1. **WWSNET / WSNET / STAKING**：调用 `0x38d52e0f`（`asset()`）及 `0x01e1d014`（`totalAssets()`）全部返回 `REVERT_OR_EMPTY`。
2. **Morpho 借贷市场全部 11 个抵押品代币**：探查结果全部 revert。RH 链上的 Morpho 抵押品中没有任何一个是 ERC-4626 标准金库。
3. **外部包装资产与衍生品排查**：
   - **WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`)**：字节码不含以太坊原生 `deposit()`（`0xd0e30db0`）和 `withdraw()`（`0x2e1a7d4d`），为跨链桥接资产，无本地解包套利机制。
   - **Pendle（PT / YT）与 MetaMorpho 4626 Vaults**：官方常用地址在 RH 链上的代码长度均为 0，链上未部署。

---

## 3. 架构解剖与同步解包机制

通过字节码反编译与函数选择子探查，确认 NET 体系为典型的 **OlympusDAO (OHM) 分叉架构**：

```mermaid
flowchart LR
    A["WWSNET<br/>(18 decimals)"] -->|"unwrap(amount)<br/>Index 缩放"| B["wsNET<br/>(9 decimals)"]
    B -->|"unstake(recipient, amount)<br/>1:1 兑换"| C["NET<br/>(9 decimals)"]
    C -->|"transfer to Pool<br/>扣除 5% 转账税"| D["Uniswap V2 Pair<br/>NET / USDG"]
    D -->|"Swap 99.7%<br/>扣除 0.3% 手续费"| E["USDG<br/>(6 decimals)"]
```

### 3.1 核心解包与包装逻辑

1. **`unwrap` 步骤**：
   - 调用：`IWwsNet(WWSNET).unwrap(wwsAmount)`
   - 销毁调用者持有的 `WWSNET`，按实时指数换出 `wsNET`：
     $$\text{wsAmount} = \frac{\text{wwsAmount} \times \text{index}}{10^{18}}$$
   - 在冻结块 `92414432`，$\text{index} = 4,438,318,073$（即 $1 \text{ WWSNET} = 4.438318 \text{ wsNET}$）。
2. **`unstake` 步骤**：
   - 批准并调用：`IStaking(STAKING).unstake(recipient, wsAmount)`
   - 销毁 `wsNET`，按 $1:1$ 比例向接收方释放 `NET` 代币。
3. **`wrap` / `stake` 反向步骤**：
   - 用户将 `NET` 转入 `STAKING` 执行 `stake` 获得 `wsNET`；随后调用 `WWSNET.wrap(wsAmount)` 铸造 `WWSNET`。

### 3.2 刚性税费摩擦机制

代币 `NET`（`0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf`）在 `transfer` 和 `transferFrom` 中硬编码了 **500 bps (5.0%) 的转账税**。
单次正向原子套利的总理论摩擦损耗为：
$$\text{Total Friction} = 1 - (1 - \text{Fee}_{\text{V3}}) \times (1 - \text{Tax}_{\text{NET}}) \times (1 - \text{Fee}_{\text{V2}})$$
$$\text{Total Friction} = 1 - (1 - 0.01) \times (1 - 0.05) \times (1 - 0.003) = 1 - 0.9376785 = \mathbf{6.232\%}$$

**任何独立原子套利路径，必须在名义价差超过 6.232% 时才可能产生正净收益。**

---

## 4. 全量 1,629 笔 Swap 深度审计与 Top 10 折价点频率分析

### 4.1 全量扫描方法与时序追踪机制

为了彻底消除样本偏差并给出具有统计说服力的频率证据，本轮对采样窗口内 Uniswap V3 `WWSNET/USDG` 池的 **全部 1,629 笔真实 Swap** 进行了全量回溯扫描（见 `reports/rhinc_t1r_20261019/D/scan_all_swaps_top10.py`）：
1. **全窗口 V2 价格追踪**：通过 `eth_getLogs` 拉取全窗口 8 个时间段内 Uniswap V2 `NET/USDG` 池的全部 **3,259 笔 `Sync` 事件**，构建精确到区块和交易序号的 V2 储备时序二分查找表，确保每一笔 V3 Swap 发生时都能匹配到毫秒级的 V2 NET 真实价格；
2. **质押指数精准锚定**：对窗口内关键区块读取链上 `wsNET.index()` 进行时序插值，并在 Top 10 点直接读取该区块的精确指数；
3. **折价率计算定义**：
   - 瞬时 V3 现货价：$P_{\text{V3}} = \frac{10^{12}}{(\text{sqrtPriceX96} / 2^{96})^2}$
   - 税后赎回净值：$\text{PostTaxValue} = (\text{wsNetIndex} / 10^9) \times P_{\text{V2}} \times 0.95$
   - **折价率（Discount Rate）**：$\text{Discount} = \frac{\text{PostTaxValue} - P_{\text{V3}}}{\text{PostTaxValue}} = 1 - \frac{P_{\text{V3}}}{\text{PostTaxValue}}$
   - **相对 V3 价差（Spread over V3）**：$\text{Spread} = \frac{\text{PostTaxValue} - P_{\text{V3}}}{P_{\text{V3}}}$

### 4.2 窗口内全部 1,629 笔 Swap 折价最大的前 10 个点

下表展示了全量 1,629 笔 Swap 执行后，折价幅度最大的前 10 个历史点（按折价率由高到低排序，数据存档于 `top10_v3_discounts.json`）：

| 排名 | 区块高度 | UTC 日期 | 交易 Hash (完整指纹) | V3 现货价 (USDG) | 税后赎回值 (USDG) | 折价率 (Discount) | 相对V3价差 | V3/税后比率 |
|---:|---:|:---:|---|---:|---:|---:|---:|---:|
| **1** | **89101399** | 2026-10-15 | `0xcbadceb35c5805edc3cb9af7fda0fdec8324be0e27a1d8b2b5e0cde515af493e` | **597.2085** | **714.1645** | **+16.38%** | **+19.58%** | **0.8362** |
| **2** | **89101399** | 2026-10-15 | `0xdb7e4393d6579711a0af929ecde8dc1b08cd177522a58e019e70743c620e6403` | **609.5003** | **714.1645** | **+14.66%** | **+17.17%** | **0.8534** |
| **3** | **89101400** | 2026-10-15 | `0xb80a1355ad9dace1edea06728b19e7e9f5e8c70dfe05cefd7a33e4a4512bc2cf` | **609.6985** | **714.1645** | **+14.63%** | **+17.13%** | **0.8537** |
| **4** | **89101400** | 2026-10-15 | `0x0c9c0d4f51d5d87a36344dddd4ab4276b6133b2280d51591f0516239c23a37f7` | **656.5140** | **714.1645** | **+8.07%** | **+8.78%** | **0.9193** |
| 5 | 88372282 | 2026-10-14 | `0xb16b5f7f715b8a802b9ba4077f09034880f1b3d69972f9eb8f5c3a7264b303b5` | 849.5415 | 889.0689 | +4.45% | +4.65% | 0.9555 |
| 6 | 88372282 | 2026-10-14 | `0x48b5c5b72c497eaf0e4d18191bc275c9f9da167ad3c2b5a0cb72e230770a2931` | 851.0607 | 889.0689 | +4.28% | +4.47% | 0.9572 |
| 7 | 88372282 | 2026-10-14 | `0x7f9c51189507c20df5cdcf61149795e2178dd5b9a721a6cfa0fab8d88ee5ff38` | 882.3523 | 889.0689 | +0.76% | +0.76% | 0.9924 |
| 8 | 88770402 | 2026-10-14 | `0x3f92d8f8546b1a35f52c89c601d871727ad97df5ef9d5af294bc0e182b9eb093` | 864.4761 | 851.9143 | -1.47% | -1.45% | 1.0147 |
| 9 | 87735676 | 2026-10-13 | `0x19f2e0c7a98bf8204a5c8005c45eb8929e626ece26fe3bb9596e40d753278c85` | 709.5845 | 696.5757 | -1.87% | -1.83% | 1.0187 |
| 10 | 87596200 | 2026-10-13 | `0x3efee220140cdc0b9556049417f1cf17a0940de1cba089597102101cd32a2b84` | 718.6075 | 704.9474 | -1.94% | -1.90% | 1.0194 |

### 4.3 统计分布与频率结论

1. **突破 6.23% 摩擦的事件极度稀疏**：全窗口 1,629 笔交易中，**只有 Rank 1～4 这 4 笔交易对应的瞬间（集中在 89101399 至 89101400 之间约 1 秒内的单一抛售事件链）** 税后折价突破了 6.23% 的刚性摩擦门槛；
2. **其余时间的常态分布**：从 Rank 5 开始，最大理论折价仅为 4.45%，远远无法抵扣 6.23% 的税费摩擦；而 Rank 8 以后折价率直接转为负值（V3 价格高于税后赎回价值）；
3. **独立发生概率**：在 7 个完整 UTC 日内，正向理论套利窗口仅发生 **1 次**，独立事件概率为 $1 / 1,629 \approx \mathbf{0.061\%}$。

---

## 5. 抛售链深度审计：买回交易与市场参与者定性更正

针对第 1 版中第 143 行“未观察到任何第三方 MEV 机器人做闭环套利”与第 209 行“下一块立即有人买回”的表述疑点，本轮调取了节点底层回执与 `debug_traceTransaction` 完整调用栈，对区块 89101399 抛售后全过程进行了微观还原（见 `reports/rhinc_t1r_20261019/D/analyze_txs_detail.py` 与 `buyback_investigation.json`）：

### 5.1 事件时序全景（区块 89101399 与 89101400）

```mermaid
sequenceDiagram
    participant D as 抛售交易 0xcbad... (89101399 #6)
    participant S as 小额买入 0xdb7e... (89101399 #14)
    participant B as 大额买回 0x0c9c... (89101400 #10)
    
    Note over D: 卖出 14.096 WWSNET<br/>抽走 9,477 USDG<br/>池内仅余 381 USDG (价格跌至 597)
    Note over S: 聚合路由买入 0.0412 WWSNET<br/>花费 25.35 USDG (价格微升至 609.5)
    Note over B: 智能账户买入 4.886 WWSNET<br/>花费 3,122.40 USDG (价格拉回至 656.5)
```

1. **抛售触发**：区块 `89101399` index `6`，交易 `0xcbadceb35c5805edc3cb9af7fda0fdec8324be0e27a1d8b2b5e0cde515af493e`，抛售 14.0960 WWSNET，从池中抽走 9,477.37 USDG，导致池内仅余 381.04 USDG，现货价骤降至 597.21 USDG；
2. **同块小额买入（下一笔触及 V3 池的交易）**：同区块 index `14`，交易 `0xdb7e4393d6579711a0af929ecde8dc1b08cd177522a58e019e70743c620e6403`，投入 25.35 USDG 买入 0.0412 WWSNET，使现货价微升至 609.50 USDG；
3. **下一块大额买回**：区块 `89101400` index `10`，交易 `0x0c9c0d4f51d5d87a36344dddd4ab4276b6133b2280d51591f0516239c23a37f7`，投入 3,122.40 USDG 买回 4.8859 WWSNET，价格回升至 656.51 USDG。

### 5.2 买回交易 `0x0c9c0d4f...` 深入审计

调取交易 `0x0c9c0d4f51d5d87a36344dddd4ab4276b6133b2280d51591f0516239c23a37f7` 的底层回执与 call trace：
- **发起方类型（From）**：`0xb7414bf3e73798e79439238b5478ec3c3f9b8927`，其代码长度为 0 字节，为 **外部私钥账户（EOA）**；
- **交互合约（To）**：`0x103b52a624de94bdf0b9739ae5b5971ff1071809`，代码长度 22,155 字节，为智能钱包/聚合路由合约；
- **同一交易内动作检查**：
  - Trace 树中共计 35 个子调用，全部为权限校验与 DEX 兑换；
  - **绝无任何 `WWSNET.unwrap()` 调用（未触及选择子 `0xde0e9a3e`）**；
  - **绝无任何 `STAKING.unstake()` 调用**；
  - **绝无任何向 Uniswap V2 Pair（`0x59F95461...`）转账或卖出 NET 的行为**；
- **利润接收方资产净变化**：
  - 资金账户 `0x8366a39cc670b4001a1121b8f6a443a643e40951` 净减少 **3,122,397,067 raw USDG (-3,122.40 USDG)**；
  - 净获得 **4,885,890,762,890,569,265 raw WWSNET (+4.8859 WWSNET)** 并保留在地址中。

### 5.3 事实定性更正（修正原第 143 行与第 209 行）

> [!IMPORTANT]
> **更正结论**：  
> 原第 143 行所谓“未观察到任何第三方 MEV 机器人做闭环套利”是**客观属实**的；而第 209 行所谓“下一块立即有人买回”是**现货单边抄底/加仓**行为，两者并无矛盾。  
> 交易 `0x0c9c0d4f...` 的发起方并非原子闭环套利机器人，而是一个使用智能钱包在二级市场低吸现货份额的真实用户或做市商。该用户净支出了 3,122.40 USDG 承担了单边资产风险，并未在单笔交易内零本金结清。  
> **全窗口 1,629 笔交易中，依然没有任何第三方 MEV 机器人实现过“V3 买入 $\rightarrow$ 同步 unwrap $\rightarrow$ unstake $\rightarrow$ V2 卖出”的零本金原子闭环套利。**

---

## 6. 代码与真实 Fork 机械闭合测试验证

为执行严格的一级验收，我们对第 1 版的测试进行了彻底重构：
1. **更正术语定义**：第 1 版的 `test_freezeBlockSpreadNegativeEV` 和 `test_historicalDumpSpreadPositiveEV` 本质上是包含写死数值的离线纯算术，在此正名为 **“合成算术测试（Pure Synthetic Arithmetic Tests）”**，不得称为真实 Fork 测试；
2. **构建全新的真实链状态机械闭合测试套件**：编写 `reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol`。

### 6.1 机械闭合测试执行规范（严格零本金与全流程履约）

测试完全基于本地家庭归档节点 `http://192.168.3.111:8547` 进行 Foundry Fork 执行：
- **不使用任何作弊指令**：绝对不 `vm.etch`、不 `vm.deal` 任何交易代币、不修改任何协议存储；
- **零初始本金**：测试执行器合约（`RhSyncRedemptionDForkExecutor`）创建后，初始 USDG、WWSNET、WSNET、NET 余额严格为 0；
- **全流程真实调用**：资金全部来自 Morpho Blue（`0x9D53d5E3...`）的 0 费率 USDG `flashLoan`，在回调中按真实合约调用执行：
  1. `UniswapV3Pool.swap`（USDG 买入 WWSNET）；
  2. `WWSNET.unwrap`（销毁份额获得 wsNET）；
  3. `STAKING.unstake`（销毁 wsNET 获得底层 NET）；
  4. NET 转入 Uniswap V2 Pair，并调用 `swap` 换回 USDG；
  5. 授权并由 Morpho 执行 `transferFrom` 归还 flashLoan 本金。
- **两个真实状态测试点**：
  - **状态 (a)**：冻结块 `92414432`；
  - **状态 (b)**：区块 `89101399` 抛售交易之后、下一笔触及该 V3 池的交易（`0xdb7e4393d6579711a0af929ecde8dc1b08cd177522a58e019e70743c620e6403`）之前的状态，通过 `vm.createSelectFork(RPC_URL, bytes32(0xdb7e4393...))` 精准还原。

### 6.2 1000 / 2000 / 4000 USDG 三档实测数据与第 1 版对照

通过独立测量进程提取出每个状态、每档借款额在真实 EVM 状态下的各阶段精确整数流（存档于 `fork_parsed_results.json`），并与第 1 版 Python 估计值对照如下：

#### 状态 (a)：冻结块 92414432（常规平静期）

| 借款额 (USDG) | 买入 WWSNET (wei) | 兑出 NET (wei) | V2 实际换回 USDG (最小单位整数) | 最终余额增量 (最小单位整数) | 实际净收益率 | 第 1 版 Python 估计值 | 偏差幅度 | Gas 消耗 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **1,000** | 1,379,337,763,467,231,013 | 6,121,939,724 | **925,857,652** | **-74,142,348** | **-7.41%** | -74.14 USDG (-7.41%) | $<0.003\%$ | 1,865,044 |
| **2,000** | 2,728,494,538,124,553,929 | 12,109,926,620 | **1,821,745,821** | **-178,254,179** | **-8.91%** | -178.25 USDG (-8.91%) | $<0.002\%$ | 1,865,072 |
| **4,000** | 5,340,142,580,961,273,395 | 23,701,251,329 | **3,529,251,780** | **-470,748,220** | **-11.77%** | -470.80 USDG (-11.77%) | $<0.01\%$ | 1,865,048 |

> **状态 (a) 结论**：换回 USDG 远不足以偿还 Morpho 借款（亏损 7.4%～11.8%），还款扣款全数失败触发 revert，**证实为严格负样本**。

#### 状态 (b)：区块 89101399 抛售后、交易 0xdb7e4393... 之前（历史最大抛售期）

| 借款额 (USDG) | 买入 WWSNET (wei) | 兑出 NET (wei) | V2 实际换回 USDG (最小单位整数) | 最终余额增量 (最小单位整数) | 实际净收益率 | 第 1 版 Python 估计值 | 偏差原因分析 | Gas 消耗 |
|---:|---:|---:|---:|---:|---:|---:|---|---:|
| **1,000** | 1,308,892,869,754,770,414 | 5,782,675,210 | **926,855,170** | **-73,144,830** | **-7.31%** | +146.26 USDG (假设可盈利) | **严重失真**：Python 误用冻结块大流动性连续假设 | 1,865,390 |
| **2,000** | 2,601,633,198,360,008,168 | 11,493,988,660 | **1,832,358,369** | **-167,641,631** | **-8.38%** | +235.96 USDG (假设可盈利) | **严重失真**：实际 V3 砸盘后深度极浅，均价被推高 | 1,864,406 |
| **4,000** | 5,139,837,646,359,195,279 | 22,707,749,755 | **3,582,193,704** | **-417,806,296** | **-10.45%** | **+300.85 USDG (原报告最优)** | **彻底颠覆**：实际买入均价高达 778 USDG，远超赎回净值 | 1,865,406 |

### 6.3 关键发现：离线 Python 模型失真的第一性原理解析

第 1 版 Python 脚本曾经计算出借款 4,000 USDG 能获得 +300.85 USDG 的反事实利润，而真实链状态机械测试显示其**实际亏损 -417.81 USDG (-10.45%)**，原因如下：
1. **集中流动性（Tick Range）断崖**：大额抛售（14 WWSNET）发生后，V3 池内的有效 USDG 几乎被抽干（仅余 381 USDG），该特定低价区间的集中流动性极度匮乏；
2. **斜率突变与买入均价恶化**：当输入 1,000～4,000 USDG 买入 WWSNET 时，价格沿着稀疏的 tick 边界以指数级斜率暴涨，买入 4,000 USDG 的实际成交均价高达 **778.23 USDG / WWSNET**，而当时的税后赎回净值仅为 **714.16 USDG**；
3. **真实机械闭合的决定性价值**：未经真实链状态字节码检验的离线公式无法反映复杂的流动性断层。**实际链上事实证明：即使在历史最大抛售时刻，零本金闪电贷也无法完成正收益闭环还款，还款扣款必然因余额不足而回滚！**

### 6.4 独立进程测试执行与退出码

按照验收要求，测试用例全部使用独立进程、独立临时目录运行，完整记录保存于 `reports/rhinc_t1r_20261019/D/fork_execution_records.json`：

```bash
# 状态 (a)：冻结块 3 档偿债回滚断言测试（独立进程，预期 PASS，退出码 0）
forge test --contracts reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol --match-test test_fork_freezeBlock_1000_reverts --out /tmp/out1 --cache-path /tmp/c1 -vvv  # Exit: 0
forge test --contracts reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol --match-test test_fork_freezeBlock_2000_reverts --out /tmp/out2 --cache-path /tmp/c2 -vvv  # Exit: 0
forge test --contracts reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol --match-test test_fork_freezeBlock_4000_reverts --out /tmp/out3 --cache-path /tmp/c3 -vvv  # Exit: 0

# 状态 (b)：抛售后 3 档偿债回滚断言测试（独立进程，预期 PASS，退出码 0）
forge test --contracts reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol --match-test test_fork_historicalDump_1000_reverts --out /tmp/out4 --cache-path /tmp/c4 -vvv # Exit: 0
forge test --contracts reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol --match-test test_fork_historicalDump_2000_reverts --out /tmp/out5 --cache-path /tmp/c5 -vvv # Exit: 0
forge test --contracts reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol --match-test test_fork_historicalDump_4000_reverts --out /tmp/out6 --cache-path /tmp/c6 -vvv # Exit: 0

# 架构与基准接口验证
forge test --contracts reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol --match-test test_stakingArchitectureIdentities --out /tmp/out7 --cache-path /tmp/c7 -vvv       # Exit: 0
forge test --contracts reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol --match-test test_wwsnetIsNotErc4626 --out /tmp/out8 --cache-path /tmp/c8 -vvv               # Exit: 0
```

套件全量汇总输出：
```text
Ran 8 tests for reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol:RhSyncRedemptionDForkTest
[PASS] test_fork_freezeBlock_1000_reverts() (gas: 2280688)
[PASS] test_fork_freezeBlock_2000_reverts() (gas: 2280717)
[PASS] test_fork_freezeBlock_4000_reverts() (gas: 2280693)
[PASS] test_fork_historicalDump_1000_reverts() (gas: 2281056)
[PASS] test_fork_historicalDump_2000_reverts() (gas: 2280117)
[PASS] test_fork_historicalDump_4000_reverts() (gas: 2281094)
[PASS] test_stakingArchitectureIdentities() (gas: 7975)
[PASS] test_wwsnetIsNotErc4626() (gas: 11534)
Suite result: ok. 8 passed; 0 failed; 0 skipped; finished in 58.26ms (228.16ms CPU time)
```

---

## 7. 落地与复用决策

基于以上详实客观的链上事实与全量数据回溯：
1. **D 方向不可独立作为套利盈利源**：
   - 常规平稳期折价为负；
   - 极端抛售脉冲在 7 天内仅发生 1 次（0.06%），且真实链上 V3 浅深度滑点剧烈，即使该时刻发生，零本金 flashLoan 亦无法完成偿债闭环；
   - 维持 **`WATCH`** 状态，`broadcast=false`，不申请生产广播权限，不部署独立合约。
2. **解包变现逻辑全部并入 B 方向（Morpho 清算）复用**：
   - 本研究中经过链上验证的 `WWSNET.unwrap` $\rightarrow$ `STAKING.unstake` $\rightarrow$ `NET -> V2 Pair` 完整通道逻辑，是 B 方向清算没收 WWSNET 抵押品后零滑点退出 USDG 的唯一有效路径；
   - 代码成果已完全并入 `contracts/RhMorphoWwsNetExecutor.sol` 的变现模块中。

---

## 8. 交付物索引与 SHA256 完整性校验

为满足验收要求第 1 项，本报告撰写完毕后重新对工作区所有核心产出文件执行 SHA256 校验，命令与实际哈希记录如下：

### 8.1 核心文件哈希清单

| 文件路径 | 说明 | SHA256 校验哈希 |
|---|---|---|
| `reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol` | 第 2 版真实 Fork 机械闭合测试套件 | `ae21f099b6e7e0db44c0b743b87e497a494e14f20087e0f7a8aee6a89d6b0ea3` |
| `reports/rhinc_t1r_20261019/D/evidence_d_v2.json` | 第 2 版综合证据存档文件 | `96c3fc0203eb570e8791fdbc4a7bb8c574e1929df34d1421c68369c2868ffc65` |
| `reports/rhinc_t1r_20261019/D/fork_parsed_results.json` | 机械闭合实测三档精确整数与对照数据 | `8ff25a5a39e16274e1c1ee840affe59690b9336836ef3f8723d792ef8408280d` |
| `reports/rhinc_t1r_20261019/D/top10_v3_discounts.json` | 全量 1,629 笔 Swap Top 10 折价扫描结果 | `11355ac7f091ca908f899408e93b76c60df5ad2b41679a8210432b465f5e64e2` |
| `reports/rhinc_t1r_20261019/D/buyback_investigation.json` | 买回交易 0x0c9c0d4f... 详尽审计与 Trace | `4980ec99f76f4e14062abcd2012371c780cc9cf72af8b58b4efa877cfd7ab67d` |
| `reports/rhinc_t1r_20261019/D/fork_execution_records.json` | 8 个测试独立进程执行完整日志与退出码 | `946c2824480e1e7e225872cabef8dcdc256f5dc39e8063c2aa8cbb89abbd0513` |

### 8.2 SHA256 检验命令与终端输出

```bash
shasum -a 256 reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol \
  reports/rhinc_t1r_20261019/D/evidence_d_v2.json \
  reports/rhinc_t1r_20261019/D/fork_parsed_results.json \
  reports/rhinc_t1r_20261019/D/top10_v3_discounts.json \
  reports/rhinc_t1r_20261019/D/buyback_investigation.json \
  reports/rhinc_t1r_20261019/D/fork_execution_records.json
```

```text
ae21f099b6e7e0db44c0b743b87e497a494e14f20087e0f7a8aee6a89d6b0ea3  reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol
96c3fc0203eb570e8791fdbc4a7bb8c574e1929df34d1421c68369c2868ffc65  reports/rhinc_t1r_20261019/D/evidence_d_v2.json
8ff25a5a39e16274e1c1ee840affe59690b9336836ef3f8723d792ef8408280d  reports/rhinc_t1r_20261019/D/fork_parsed_results.json
11355ac7f091ca908f899408e93b76c60df5ad2b41679a8210432b465f5e64e2  reports/rhinc_t1r_20261019/D/top10_v3_discounts.json
4980ec99f76f4e14062abcd2012371c780cc9cf72af8b58b4efa877cfd7ab67d  reports/rhinc_t1r_20261019/D/buyback_investigation.json
946c2824480e1e7e225872cabef8dcdc256f5dc39e8063c2aa8cbb89abbd0513  reports/rhinc_t1r_20261019/D/fork_execution_records.json
```
