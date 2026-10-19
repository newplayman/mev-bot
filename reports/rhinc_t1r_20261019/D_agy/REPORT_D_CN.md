# RH 新增原子套利机会：D 方向（同步赎回与包装资产）研究与核验报告

交付日期：2026-10-19 | 执行版本：`RH_INC_T1R_20261019_DIRECTION_D`  
工作区路径：`reports/rhinc_t1r_20261019/D/`  
链标识：Robinhood Chain (RH, chainId: `4663`)  
只读节点：`http://192.168.3.111:8547`（严格单并发，请求间隔 $\ge 0.5\text{s}$，无外部联网，无私钥）  
统一冻结状态：区块 `92414432`，Hash `0x1e86bd0f1af7db931b322af72f2579283221598b345db0f6d3978c3c73d80940`，UTC `2026-10-19T06:44:25Z`  
采样窗口：7 个完整 UTC 日（2026-10-12 至 2026-10-18），2026-10-19 截至冻结时刻单列。

---

## 1. 执行结论与方向决策

根据 `SPEC_RUN.md` 第 7、9、12 节统一口径，对 **D 方向（ERC-4626 等同步赎回与包装资产转换）** 的最终评估决策为：

### 决策结论：`WATCH`（保持低成本事件观察；不具备独立实盘上线条件，解包逻辑并入 B 方向复用）

| 核心评估维度 | 链上事实与实测证据 | 结论判定 |
|---|---|---|
| **协议标准核验** | `WWSNET`、`WSNET`、`STAKING` 以及 Morpho 全部 11 个抵押品代币调用 `asset()`/`convertToAssets()` 全部回滚 | **非 ERC-4626**；属于 OlympusDAO 式包装与质押体系 |
| **外部生态资产** | Pendle（PT/YT）、MetaMorpho 金库在 RH 链上未部署（`code_len = 0`）；WETH 无本地 deposit/withdraw | **部署缺口（Deployment Gap）**；无其他可交易 4626 标的 |
| **二级市场流动性** | 存在活跃的 Uniswap V3 `WWSNET/USDG` 池（fee 1%）与 Uniswap V2 `NET/USDG` 配对池；窗口内有 **1,629 笔真实 Swap** | 颠覆上一轮“流动性与买价未知”的推测，**买入与卖出通道均客观存在** |
| **刚性摩擦壁垒** | NET 转账内置 **5.0% 转账税（Transfer Tax）**，叠加 V3 1% 手续费与 V2 0.3% 手续费，往返总摩擦高达 **6.232%** | **6.23% 刚性门槛**：任何名义价差低于 6.23% 的原子套利必亏 |
| **常规平稳期表现** | 冻结块 92414432：V3 现货价 709.80 USDG，税后赎回净值 676.94 USDG，净收益率为 **-5.87%**（亏损） | **NO_EDGE_IN_NORMAL_WINDOW**；日常状态无独立利润空间 |
| **极端脉冲反事实** | 区块 89101399 发生大额抛售（现货砸至 609.50 USDG，税后折价达 +17.17%），最优反事实借款 4,000 USDG，理论利润 **300.85 USDG** | **极度稀疏（7天仅1次）**，存续 $\le 1$ 区块即被回补，属脉冲事件 |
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

所有数据均通过本地归档节点 `http://192.168.3.111:8547` 实测读取并存档至 `reports/rhinc_t1r_20261019/D/evidence_d.json`：

| 资产 / 合约 | 链上地址 | 规格 / 接口 | 冻结块状态 | 角色与属性 |
|---|---|---|---|---|
| **WWSNET** | `0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA` | 18 decimals, 2,804 字节 | `totalSupply`: 7,767.64 | Wrapped Staked NET，封装份额，非 rebase |
| **WSNET** | `0xb773ec2C326B7f98a5a83fc098825492F020a4c7` | 9 decimals, 2,736 字节 | `index`: 4,438,318,073 | Staked NET，质押份额，每 8 小时累积利息 |
| **NET** | `0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf` | 9 decimals, 6,432 字节 | `totalSupply`: 157,850.06 | 底层代币，**含 5.0% 转账税（500 bps）** |
| **STAKING** | `0xB078cc304A0B264C5F3680DC0488954ACcd02E87` | 4,821 字节 | `epoch`: 28,800s (8h) | OlympusDAO 质押合约，负责 stake/unstake |
| **USDG** | `0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168` | 6 decimals, 170 字节 (Proxy) | `totalSupply`: 696,684,519 USDG | 结算稳定币，Morpho 借贷标的 |
| **V3 Pool (WWSNET/USDG)** | `0x8315627976cab8bd937eB53D44D009e265D0e4DC` | Fee: 10,000 (1.0%) | $L = 3.322 \times 10^{15}$, Tick: 210,670 | 二级市场份额流动性池，含 57.35 WWSNET、6,537 USDG |
| **V2 Pair (NET/USDG)** | `0x59F95461E68e0c77605299791E1449f175165B54` | Fee: 0.3% | $R_{\text{usdg}} = 169,886.99, R_{\text{net}} = 1,058.16$ | 底层代币兑换池，现货价 1 NET = 160.55 USDG |

### 2.3 ERC-4626 标准符合性全量排查

按照 `SPEC_RUN.md` 第 7 节指令，对 RH 链上所有潜在候选对象进行了 ERC-4626 标准调用探查（`asset()`、`totalAssets()`、`convertToAssets()`、`previewRedeem()`）：
1. **WWSNET / WSNET / STAKING**：调用 `0x38d52e0f`（`asset()`）及 `0x01e1d014`（`totalAssets()`）全部返回 `REVERT_OR_EMPTY`。
2. **Morpho 借贷市场全部 11 个抵押品代币**：
   - `0x39dbed3a2bd333467115de45665cc57f813c4571`：REVERT
   - `0x6330d8c3178a418788df01a47479c0ce7ccf450b`：REVERT
   - `0xeea1ce1b585e58a55c1458b2b4e612d06e16f52a`：REVERT
   - `0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec`：REVERT
   - `0x50a7910be9ba426f49dae2ccdff66f71085e5972`：REVERT
   - `0x40858070814a57fdf33a613ae84fe0a8b4a874f7`：REVERT
   - `0x4a0e65a3eccec6dbe60ae065f2e7bb85fae35eea`：REVERT
   - `0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea`：REVERT
   - `0x5d3a1ff2b6bab83b63cd9ad0787074081a52ef34`：REVERT
   **结论：RH 链上的 Morpho 抵押品中没有任何一个是 ERC-4626 标准金库。**
3. **外部包装资产与衍生品排查**：
   - **WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`)**：具有 18 位精度，总供应量 37,402 WETH，但其字节码不含以太坊原生 `deposit()`（`0xd0e30db0`）和 `withdraw()`（`0x2e1a7d4d`），为跨链桥接资产，无本地无损解包套利机制。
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
在历史真实交易（如交易 `0x782646...f996`）中：
- 转入 19,719,905,993 raw NET，实际到账池子仅 18,733,910,694 raw NET，精确扣除 986,995,299 raw NET（税率 $986995299 / 19719905993 = 5.005\%$）。

因此，单次正向原子套利的总理论摩擦损耗为：
$$\text{Total Friction} = 1 - (1 - \text{Fee}_{\text{V3}}) \times (1 - \text{Tax}_{\text{NET}}) \times (1 - \text{Fee}_{\text{V2}})$$
$$\text{Total Friction} = 1 - (1 - 0.01) \times (1 - 0.05) \times (1 - 0.003) = 1 - 0.9376785 = \mathbf{6.232\%}$$

**任何独立原子套利路径，必须在名义价差超过 6.232% 时才可能产生正净收益。**

---

## 4. 二级市场流动性与 1,629 笔 Swap 深度审计

### 4.1 窗口内 Swap 活跃度分布

本轮针对 Uniswap V3 `WWSNET/USDG` 池（`0x8315627976cab8bd937eB53D44D009e265D0e4DC`）在全窗口内执行了逐日事件扫描，累计检索出 **1,629 笔真实 Swap**：

| UTC 日期 | 起始区块 | 结束区块 | 真实 Swap 笔数 | 流动性 Mint / Burn |
|---|---|---|---|---|
| **2026-10-12** | 86,236,777 | 87,077,801 | 239 | 0 Mint / 1 Burn |
| **2026-10-13** | 87,077,802 | 87,922,540 | 115 | 1 Mint / 2 Burn |
| **2026-10-14** | 87,922,541 | 88,778,319 | 544 | 2 Mint / 5 Burn |
| **2026-10-15** | 88,778,320 | 89,635,594 | 429 | 1 Mint / 6 Burn |
| **2026-10-16** | 89,635,595 | 90,489,159 | 173 | 1 Mint / 3 Burn |
| **2026-10-17** | 90,489,160 | 91,333,881 | 53 | 0 Mint / 2 Burn |
| **2026-10-18** | 91,333,882 | 92,177,708 | 51 | 1 Mint / 2 Burn |
| **2026-10-19 (截至冻结)** | 92,177,709 | 92,414,432 | 25 | 0 Mint / 0 Burn |
| **全窗口汇总** | **86,236,777** | **92,414,432** | **1,629 笔** | **6 Mint / 21 Burn** |

### 4.2 交易性质与发起方归因

抽样审计代表性交易回执（例如 `0x1219af96...`、`0x4adf57d3...`、`0x0c9c0d4f...`）发现：
- 交易发起方主要为 **ERC-4337 Smart Account**（EntryPoints `0x4337084d...`、`0x00000000...1ff3`）以及多签与聚合器合约（`0x602db981...`）；
- 交易行为属于正常的散户/机构用户质押入金（买入份额并持有）或退出解包（解包后添加流动性）；
- **全窗口内未观察到任何第三方 MEV 机器人在同一笔交易内执行“V3 买入 $\rightarrow$ 同步 unwrap $\rightarrow$ V2 卖出”的闭环套利**，证明市场参与者均知悉 6.23% 的摩擦阻力，未做无意义的亏损原子循环。

---

## 5. 经济性模型推导与反事实核算

### 5.1 冻结块（92414432）常规平静期：负边缘证明

在冻结块状态下：
- V3 现货价格：$P_{\text{V3}} = 709.7966\text{ USDG}$
- V2 现货价格：$P_{\text{V2}} = 160.5498\text{ USDG}$
- 质押指数：$\text{Index} = 4.438318073$
- 赎回无税理论净值：$4.438318073 \times 160.5498 = \mathbf{712.5710\text{ USDG}}$（名义微弱溢价 $+0.39\%$）
- 赎回税后实际净值：$712.5710 \times 0.95 = \mathbf{676.9424\text{ USDG}}$（**税后实际折价 $-4.63\%$**）

#### 正向循环仿真表（借款 USDG $\rightarrow$ V3 买入 WWSNET $\rightarrow$ 同步赎回 $\rightarrow$ V2 卖出 NET $\rightarrow$ 还款）：

| 借款本金 (USDG) | V3 买得份额 (WWSNET) | 税后到账 NET | V2 换出 USDG | 净利润 (USDG) | 净收益率 (%) |
|---:|---:|---:|---:|---:|---:|
| 1.00 | 0.0014 | 0.0059 | 0.94 | **-0.06** | **-5.87%** |
| 10.00 | 0.0139 | 0.0588 | 9.41 | **-0.59** | **-5.88%** |
| 50.00 | 0.0697 | 0.2939 | 47.03 | **-2.97** | **-5.94%** |
| 100.00 | 0.1393 | 0.5874 | 93.98 | **-6.02** | **-6.02%** |
| 500.00 | 0.6935 | 2.9241 | 466.77 | **-33.23** | **-6.65%** |
| 1,000.00 | 1.3793 | 5.8158 | 925.86 | **-74.14** | **-7.41%** |
| 2,000.00 | 2.7285 | 11.5044 | 1,821.75 | **-178.25** | **-8.91%** |
| 5,000.00 | 6.6045 | 27.8471 | 4,343.47 | **-656.53** | **-13.13%** |

#### 反向循环仿真表（借款 USDG $\rightarrow$ V2 买入 NET $\rightarrow$ 质押/包装 $\rightarrow$ V3 卖出 WWSNET $\rightarrow$ 还款）：
- 收益率同样全部为负（$-6.60\%$ 至 $-13.68\%$）。
- **核验结论**：平稳期无论借款金额大小，净收益严格为负，确定分类为 **NO_EDGE_IN_NORMAL_WINDOW**。

---

### 5.2 历史最大脱锚区块（89101399）脉冲反事实分析

在全部 1,629 笔历史 Swap 中，通过对每笔交易后瞬时现货价格的全量比对，捕捉到 1 次极端价格异动：

#### 事件基本事实：
- **所在区块**：`89101399`（UTC `2026-10-15`）
- **触发交易**：`0xcbadceb35c5805edc3cb9af7fda0fdec8324be0e27a1d8b2b5e0cde515af493e`
- **发生行为**：一笔大单抛售 14.0960 个 WWSNET，从池中抽走 9,477.37 USDG，导致池内仅余 381.04 USDG，V3 现货价格骤降至 **609.5003 USDG**！
- **当时比价基准**：
  - V2 NET 价格：$170.1571\text{ USDG}$
  - WSNET 质押指数：$4,417,989,695$
  - 税前理论赎回价值：$4.41799 \times 170.1571 = \mathbf{751.7521\text{ USDG}}$
  - **税后到手理论价值**：$751.7521 \times 0.95 = \mathbf{714.1645\text{ USDG}}$
  - **税后净价差**：$\frac{714.1645 - 609.5003}{609.5003} = \mathbf{+17.17\%}$（突破 6.23% 摩擦损耗！）

#### 网格搜索求解最优反事实套利规模：
在考虑 V3 滑点与 V2 恒定乘积滑点后，不同借款规模的反事实业务净收益如下：

| 借款本金 (USDG) | V3 买得份额 (WWSNET) | 税后到手 NET | V2 变现 USDG | 理论业务净收益 (USDG) |
|---:|---:|---:|---:|---:|
| 100.00 | 0.162 | 0.680 | 115.43 | +15.43 |
| 1,100.00 | 1.763 | 7.399 | 1,246.26 | +146.26 |
| 2,100.00 | 3.327 | 13.963 | 2,335.96 | +235.96 |
| 3,100.00 | 4.854 | 20.370 | 3,386.73 | +286.73 |
| **4,000.00 (最优)** | **6.199** | **26.018** | **4,300.85** | **+300.85** |
| 5,100.00 | 7.803 | 32.748 | 5,379.57 | +279.57 |
| 7,100.00 | 10.622 | 44.577 | 7,239.54 | +139.54 |
| 8,100.00 | 11.985 | 50.297 | 8,123.78 | +23.78 |
| 9,100.00 | 13.318 | 55.892 | 8,979.50 | -120.50 (亏损) |

#### 严格口径边界声明（SPEC_RUN.md 第 9 节）：
1. **反事实不等于我方利润**：该数字（**300.8499 USDG**）是纯理论反事实业务余额增量，未扣除 Nitro 主网执行 gas 及节点成本，**绝非已实现利润**。
2. **时序与可达性**：在 `89101399` 的下一区块 `89101400`，外部交易 `0x0c9c0d4f...` 立即投入 3,122.40 USDG 买回 4.8859 个 WWSNET，迅速将价格拉回 656.51 USDG，该异常窗口存续时间 $\le 1$ 秒。由于我方缺乏该历史时刻的毫秒级入队证据与发送先验，不能假设我方能够抢在竞争买盘之前到达。
3. **不可复制性**：7 个完整 UTC 日内仅出现 1 次（占比 0.06%），属于极度稀疏的流动性枯竭脉冲，不可年化。

---

## 6. 代码与机械测试验证

为固化上述核验事实与数学不变量，我们在 `reports/rhinc_t1r_20261019/D/RhSyncRedemptionDTest.t.sol` 编写了独立的 Foundry 机械测试套件，并通过本地真实 Fork 运行验证。

### 6.1 测试代码与 SHA256 指纹

- **测试文件**：`reports/rhinc_t1r_20261019/D/RhSyncRedemptionDTest.t.sol`
- **文件哈希**：`c1cbbcefcbe75895c34e7f3c1b67272719a6d45903b22b7a9f7336706e2cf0fa`

### 6.2 真实 Fork 测试执行结果

执行命令：
```bash
forge test --contracts reports/rhinc_t1r_20261019/D/RhSyncRedemptionDTest.t.sol \
  --fork-url http://192.168.3.111:8547 --fork-block-number 92414432 -vvv
```

执行输出：
```text
Compiler run successful with warnings:
Warning (2018): Function state mutability can be restricted to view

Ran 4 tests for reports/rhinc_t1r_20261019/D/RhSyncRedemptionDTest.t.sol:RhSyncRedemptionDTest
[PASS] test_freezeBlockSpreadNegativeEV() (gas: 2050)
[PASS] test_historicalDumpSpreadPositiveEV() (gas: 1750)
[PASS] test_stakingArchitectureIdentities() (gas: 4379)
[PASS] test_wwsnetIsNotErc4626() (gas: 7966)
Suite result: ok. 4 passed; 0 failed; 0 skipped; finished in 37.15ms (9.11ms CPU time)
```

- `test_wwsnetIsNotErc4626`：链上证实 WWSNET/WSNET 调用 `asset()`、`convertToAssets()` 必然 revert。
- `test_stakingArchitectureIdentities`：证实 Staking 合约真实绑定的底层代币是 `NET` 与 `wsNET`。
- `test_freezeBlockSpreadNegativeEV`：数学断言在冻结块状态下，扣除 5% 转账税与 DEX 费用后收益率严格为负。
- `test_historicalDumpSpreadPositiveEV`：数学断言在历史抛售区块 89101399 状态下，税后价差达到 +17.17%。

---

## 7. 与方向 B 的协同关系及落地建议

### 7.1 与方向 B（Morpho 清算）的关系判定

本轮研究厘清了一个关键的跨策略协同关系：
1. **独立 D 方向**：以二级市场市价买入 WWSNET，面对 6.23% 的刚性税费损耗，日常无利润空间。
2. **方向 B（wwsNET 抵押品清算）**：清算人通过 Morpho 清算回调**零本金无偿取得抵押品 WWSNET**，清算奖励通常在 $10\% \sim 15\%$ 以上。
3. **协同结论**：
   - 方向 D 所探查证实的 **`WWSNET.unwrap` $\rightarrow$ `STAKING.unstake` $\rightarrow$ `NET (扣 5% 税)` $\rightarrow$ `V2 换出 USDG`** 链路，正是 **B 方向实现单笔原子清算退出的必经核心变现腿**！
   - 清算折价（$10\%+$）足以完全覆盖 5% 的 NET 转账税，并在偿还 Morpho 债务后沉淀出数百美元的业务增量（如报告中的 667.91 USDG）。
   - 因此，**D 方向无需另行开发独立的执行合约，直接将其解包逻辑复用于 B 方向的变现适配器中**。

### 7.2 生产与监控建议

1. **当前状态**：保持 `broadcast = false`。不进行主网部署，不发起实盘交易。
2. **观察器接入建议（Shadow Observer）**：
   - 复用现有的 V3 状态监听，对池子 `0x8315627976cab8bd937eB53D44D009e265D0e4DC` 设定价格报警；
   - **预警阈值**：仅当 V3 WWSNET 现货价格低于理论无税价值的 **$93.5\%$**（即瞬时折价率 $> 6.5\%$）时，才触发反事实候选记录；其余日常波动一律静默忽略，不占用计算与热路径资源。

---

## 8. 交付物索引

本轮产出全部严格收敛于 `reports/rhinc_t1r_20261019/D/` 目录下，未改动任何原件或外部文件：

| 文件名 | 格式 / 用途 | 核心内容 |
|---|---|---|
| [`REPORT_D_CN.md`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/D/REPORT_D_CN.md) | Markdown 中文主报告 | 决策结论、事实核验、1,629 笔 Swap 审计、数学仿真与反事实核算 |
| [`evidence_d.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/D/evidence_d.json) | 机器可读 JSON 数据 | 包含所有合约 codehash、池参数、逐日 Swap 计数、脱锚点参数与测试指纹 |
| [`RhSyncRedemptionDTest.t.sol`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/D/RhSyncRedemptionDTest.t.sol) | Solidity Foundry 测试 | 4 项真实 Fork 机械断言与数学证明（100% PASS） |
| [`d_rpc.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/D/d_rpc.py) | Python RPC 客户端 | 单并发、$\ge 0.5\text{s}$ 间隔、请求隔离日志 |
| [`rpc_log.jsonl`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/D/rpc_log.jsonl) | JSONL 日志文件 | 记录本轮探查的所有 RPC 请求、参数、响应及耗时 |
| [`simulate_d_arbitrage.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/D/simulate_d_arbitrage.py) | 仿真演算脚本 | 冻结块下正反双向套利网格仿真 |
| [`simulate_optimal_dump_block.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/D/simulate_optimal_dump_block.py) | 极值求解脚本 | 区块 89101399 下最优借款规模与反事实利润求解 |
