# 三腿套利引擎设计规范与执行合约可达性定稿 (THREE_LEG_ENGINE_DESIGN_CN.md)

**版本号**：v2.0-FINAL  
**对应分支**：`r20/feed-w3leg-design` (`wt-feed-w3leg-a`)  
**代码基线**：`39f4ec21` (T023c tail2)  
**执行合约基准**：`3b680a29` (`contracts/ArbExecutorV2.sol`)  
**对应任务**：T010W-A2 (Stage 2 定稿)  
**发布时间**：2026-10-08 16:00Z  

---

## 1. 现状事实与合约可达性判定 (Contract Reachability Audit)

### 1.1 实盘合约源码逐行核验 (`contracts/ArbExecutorV2.sol` @ `3b680a29`)

经过对当前生产执行合约 `contracts/ArbExecutorV2.sol` 逐行代码核查，得出以下事实依据：

1. **执行计划结构体严格限制为两腿两币 (Lines 201–220)**：
   ```solidity
   struct ArbPlan {
       bytes legA;
       bytes legB;
       address tokenQuote;     // flash-borrowed asset
       address tokenBase;
       uint8 direction;        // 1 => legA then legB; otherwise legB then legA
       uint256 amountIn;       // must equal flash-loaned `assets`
       uint256 minProfit;      // hard floor
       uint256 deadline;
       uint256 maxBlockNumber;
   }
   ```
   - 合约中仅定义了 `legA` 与 `legB` 两个 `bytes` 字段，且仅记录两个代币地址 `tokenQuote` 与 `tokenBase`。
   - 结构体中不存在第三腿 `legC`，也不存在第三个代币（中间代币）的存储字段。

2. **闪电贷回调硬编码两跳顺序执行 (Lines 443–480)**：
   ```solidity
   function onMorphoFlashLoan(uint256 assets, bytes calldata data) external override {
       // ...
       bytes memory firstLeg = (plan.direction == 1) ? plan.legA : plan.legB;
       bytes memory secondLeg = (plan.direction == 1) ? plan.legB : plan.legA;

       // Leg 1: swap tokenQuote -> tokenBase
       uint256 out1 = _executeLeg(firstLeg, plan.tokenQuote, plan.tokenBase, assets);
       require(out1 > 0, "ZERO_LEG1_OUTPUT");

       // Leg 2: swap tokenBase -> tokenQuote
       uint256 out2 = _executeLeg(secondLeg, plan.tokenBase, plan.tokenQuote, out1);
       require(out2 > 0, "ZERO_LEG2_OUTPUT");
       // ...
   }
   ```
   - 回调函数内部无循环执行结构，显式写死仅执行 `_executeLeg` 两次。
   - 资产流转仅支持 $T_{\text{quote}} \to T_{\text{base}} \to T_{\text{quote}}$，无法完成三腿闭环 $T_0 \to T_1 \to T_2 \to T_0$。

3. **静态守卫强制校验目标仅限 A/B 两池 (Lines 364–389)**：
   ```solidity
   (address poolA, bytes32 poolIdA, bool isV4A) = _extractLegTarget(plan.legA);
   (address poolB, bytes32 poolIdB, bool isV4B) = _extractLegTarget(plan.legB);
   // ...
   if (!((hasPoolA && tgt == poolA) || (hasPoolB && tgt == poolB))) {
       revert("GUARD_NOT_IN_PLAN");
   }
   ```
   - `executeArbGuarded` 在前置检查中提取 `poolA` 与 `poolB`；
   - 任何传入的 `PoolGuard` 若目标不是 `poolA` 或 `poolB`，无论池子是否合法，立即回滚报 `GUARD_NOT_IN_PLAN`。
   - 无法对三腿中的第三个池设置前置状态守卫。

4. **中间代币余额防盗与泄漏守卫缺失 (Lines 411–425)**：
   ```solidity
   uint256 baseBefore = _balanceOf(plan.tokenBase);
   // ...
   require(_balanceOf(plan.tokenBase) >= baseBefore, "BASE_BALANCE_DECREASED");
   ```
   - 现行核心仅对 `tokenBase` 做余额防减少断言；在三跳流程中，若存在 $T_1$ 和 $T_2$ 两个中间代币，现行合约完全没有机制监控第二个中间代币的余额安全。

### 1.2 辨析：为什么「不得仅因 bytes 有长度便断言多跳支持」

在合约中，`legA` 和 `legB` 均为动态 `bytes` 类型。代码中存在以下分支解析逻辑：
- `legData.length == 20` 或 `32`：Lines 735–742，解码为单个 Uniswap V3 池地址；
- `legData.length == 96`：Lines 722–734，解码为 `(uint8 kind, address pair, uint16 feeBps)` 单个 Uniswap V2 池；
- `legData.length >= 160`：Lines 718–721，解码为 `PoolKey` 单个 Uniswap V4 池元数据。

**核心结论**：`bytes` 的长度变化**仅用于适配不同 DEX 协议（V2 / V3 / V4）单跳参数的不同 ABI 长度**，每条 `leg` 内部仅代表**单个池（One Single Hop）**的交互元数据，内部绝非 Uniswap Router 的多跳路径（multi-hop path）编码。**当前实盘合约 ArbExecutorV2 100% 不支持三跳或多跳套利**。

### 1.3 最小执行合约升级设计（只设计，不改合约，不发交易，不部署）

未来若开启三腿实盘，执行合约的最小改动方案如下：

1. **结构体改动**：
   ```solidity
   struct ArbPlanTri {
       bytes legA;
       bytes legB;
       bytes legC;             // 新增第三腿参数
       address tokenQuote;     // T0: 借贷与最终结算资产
       address tokenMid1;      // T1: 第一跳输出资产
       address tokenMid2;      // T2: 第二跳输出资产
       uint256 amountIn;
       uint256 minProfit;
       uint256 deadline;
       uint256 maxBlockNumber;
   }
   ```
2. **回调与执行流程改动**：
   - `onMorphoFlashLoan` 中：
     ```solidity
     uint256 out1 = _executeLeg(plan.legA, plan.tokenQuote, plan.tokenMid1, assets);
     require(out1 > 0, "ZERO_LEG1_OUTPUT");
     uint256 out2 = _executeLeg(plan.legB, plan.tokenMid1, plan.tokenMid2, out1);
     require(out2 > 0, "ZERO_LEG2_OUTPUT");
     uint256 out3 = _executeLeg(plan.legC, plan.tokenMid2, plan.tokenQuote, out2);
     require(out3 > 0, "ZERO_LEG3_OUTPUT");
     ```
   - `_executeArbCore` 中：增加中间资产无损防盗校验：
     ```solidity
     require(_balanceOf(plan.tokenMid1) >= mid1Before, "MID1_BALANCE_DECREASED");
     require(_balanceOf(plan.tokenMid2) >= mid2Before, "MID2_BALANCE_DECREASED");
     ```
3. **守卫改动**：
   - `executeArbGuarded` 中提取 `poolA`, `poolB`, `poolC` 三个目标；
   - 允许 guard target 属于三者之一；
   - `MAX_GUARDS` 维持 4 或提升至 6。

---

## 2. 支持池型、旋转/反向/借贷区别与状态栅栏

### 2.1 支持池型与 Census 边界 (Uniswap V3 vs Generic V3 / Ramses)

根据 `ops/t2/census/T010_INTERIM.md` 的实证数据：
1. **标准 Uniswap V3 工厂覆盖度极低**：
   - 官方标准 Uniswap V3 工厂（`0x1F98431c8aD98523631AE4a59f267346ea31F984`）在 census 6 段 6640 条历史三腿记录中仅占 **155 条已知记录、55 个池组合，净利润仅 $10.86**。
   - 大多数被标记为 generic V3 的池子属于 fork（如 Ramses CL、Slipstream、PancakeSwap V3 等）。
2. **Ramses ABI 与标准 V3 的不兼容性**：
   - Ramses 的 `slot0` 第 6 字段为 `uint24`（实测链上值 `50000`），而标准 Uniswap V3 的 `slot0` 第 6 字段为 `uint8 feeProtocol`；
   - 标准 V3 quoter / 解码器若强行解码 Ramses 池状态，会因字节布局不匹配产生解码回滚或字段错位。
3. **严格 Fail-Closed 原则**：
   - **严禁冒称“所有 V3 均支持”**。
   - 任何非标准 Uniswap V3 工厂的池子，其本地数学模型与 quoter 若未完成对齐与单元测试覆盖，必须执行 **Fail-Closed**，拒绝生成候选。
   - 引擎首期仅支持已验证的标准 Uniswap V2 及标准 Uniswap V3。

### 2.2 旋转、反向与借贷资产区别

1. **同向旋转等价类与去重 (Clockwise Rotation Deduplication)**：
   - 顺时针旋转：$(P_0, P_1, P_2)$、$ (P_1, P_2, P_0)$、$ (P_2, P_0, P_1)$ 属于几何同向闭环。
   - **去重算法**：
     取池 ID 字典序最小者作为规范首位：
     $$\text{canonical\_key} = \min \{(P_0, P_1, P_2), (P_1, P_2, P_0), (P_2, P_0, P_1)\}$$
   - 在拓扑枚举阶段必须以此 `canonical_key` 去重，防止同一拓扑重复枚举 3 次。
2. **反向环路独立保留 (Counter-Clockwise Independence)**：
   - 逆时针环路 $(P_0, P_2, P_1)$ 即代币流向为 $T_0 \to T_2 \to T_1 \to T_0$；
   - 其每跳交易方向（`zero_for_one`）与顺时针完全相反，触及池内相反的流动性曲线与价差。
   - **严禁将反向与顺向合并**，必须作为独立候选保留评估。
3. **借贷资产（Quote / Collateral Asset）限制**：
   - 闭环执行必须由借贷资产 $T_0$ 启动；
   - 必须在底层借贷协议（Morpho Blue）中有充足流动性与借贷市场；当前生产主要为 WETH。
   - 若旋转后的起始代币在 Morpho Blue 中无无费闪电贷市场，该旋转不可作为执行入口。

### 2.3 状态栅栏与准入机制

1. **转账税栅栏 (Tax Fence)**：
   - 涉及的所有 3 个代币 ($T_0, T_1, T_2$) 必须在 `tax_cache` 中有记录；
   - 状态必须为 `KNOWN` 且买/卖 `deficit_bps == 0.0`；
   - 任何代币出现 `UNKNOWN`、`STALE` 或 `NONZERO`，全闭拒绝 (`TAX_FAIL_CLOSED`)。
2. **费率与 Hook 栅栏 (Fee & Hook Fence)**：
   - 若任何池为 V4 池且 hooks 字段非零，全闭拒绝 (`V4_HOOKS_NONZERO_UNTRUSTED`)；
   - 若 V4 动态费率未从链上明确解析，全闭拒绝 (`V4_DYNAMIC_FEE_UNRESOLVED`)；
   - 若 V2 手续费异常（$\ge 10000$ bps），拒绝。
3. **Gas 栅栏与净利不可达原则 (Gas Fence & Net Profit Reachability)**：
   - 当前 Robinhood Nitro 链上三腿交易的真实执行 gas 成本尚未通过链上测量闭合；
   - **铁律**：**三腿 gas 标为 `UNKNOWN` 时，引擎严禁产出可执行净利（Net Profit）**！
   - 只能输出毛利（Gross Profit），并标记 `gas_cost_status = "UNKNOWN_THREE_LEG_GAS"` 及 `net_profit_status = "UNKNOWN_CANNOT_PRODUCE"`。严禁套用两腿 gas 成本伪造三腿净利。
4. **同 Hash 因果状态栅栏 (Causal State Fence)**：
   - 所有 3 个池的预判或报价必须基于**同一父块 / 同一 block_hash** 的一致因果状态；
   - 严禁凭对手交易 receipt 事件反推或编造本地 tick/reserve；
   - 严禁将对手历史已实现利润（如 6 段 $1584.87 / 22.64h）当作我方 EV。
5. **默认关闭与零发送 (Default-Off & Zero-Send)**：
   - 引擎配置中 `enable_three_leg` 默认必须为 `false`；
   - 开启影子测试时，运行在只读通道，禁止调用任何签名与网络发送代码，确保生产 hotpath 零发送。

---

## 3. 供 B/C 离线 Adapter 契约

### 3.1 Watchlist 真实图与 Canonical Touched 闭包

1. **Watchlist 范围收敛**：
   - 排除历史全量扫描的 4308 池集合，强制限定在当前生产配置的**正式 Watchlist（1139 个白名单池）**构建代币邻接图；
2. **Canonical Touched 闭包生成规则**：
   - 输入：当前块中产生事件日志的白名单池集合 `canonical_touched: HashSet<PoolId>`；
   - 约束：每个候选三元组 $(P_0, P_1, P_2)$ 中，**必须至少有 1 个池属于 `canonical_touched`**；
   - 若当前块无白名单池被 touch，则当前块三腿候选集合输出为空。

### 3.2 报价锚点与候选预算截断

1. **报价锚点 (Quote Anchor)**：
   - 离线回放与影子流中，必须显式标明报价状态锚点：
     - `BLOCK_FINAL`：基于当前块末状态报价；
     - `FEED_PENDING`：基于 feed 交易模拟预测状态报价。
2. **候选预算与显式截断 (Candidate Budget & Truncation)**：
   - 每块候选数量硬上限：`max_tri_candidates_per_block = 64`；
   - 若枚举出的有效拓扑候选数 $> 64$：
     - 截断保留前 64 个候选；
     - 必须输出指标：`candidates_truncated: true`，`total_candidates_enumerated: N`，`retained_candidates: 64`；
     - 严禁隐式截断。

### 3.3 节点影子数据需求与排程

1. **数据源仅限 nitro8548**：
   - 仅允许通过本机 WebSocket 连接 `ws://127.0.0.1:8548` 订阅 `newHeads` 与 `logs`（针对白名单池）；
   - **严格禁止连接官方 feed**，严禁使用任何代理或 IPv6 绕过；
2. **排程要求**：
   - 节点影子任务必须在 t2-p4 节点门之后由主脑统筹排程；
   - 本任务只交付离线设计与 adapter 契约，**不启动任何节点服务**。

---

## 4. 可行性与未闭合清单 (Feasibility & Gap Matrix)

| 项目 | 状态 | 事实依据与原因 |
|---|---|---|
| **合约多跳执行支持** | **UNREACHABLE (不可达)** | `contracts/ArbExecutorV2.sol` (commit `3b680a29`) 仅硬编码两腿两币，无多跳支持；`bytes` 长度仅代表 DEX 类型适配，非多跳路由。 |
| **标准 Uniswap V3 覆盖** | **LIMITED (有限覆盖)** | Census 证实标准 V3 仅占 155 条已知记录 ($10.86)，其余 Generic V3 (含 Ramses) slot0 字段不兼容；quoter 对 fork 必须 fail-closed。 |
| **三腿真实 Gas 成本** | **UNKNOWN (未知)** | 缺乏链上实测三跳调用 gas 数据，不可用两腿 gas 替代，无法产出可执行净利。 |
| **因果状态下持续性** | **UNKNOWN (未知)** | 现有两池 endstates 与三腿 basis 无交集，历史持续性尚未闭合。 |
| **C 模块引擎接入** | **WIP (未闭合)** | `wt-feed-w3leg-c` 分支未 commit，代码处于未暂存状态，测试套件尚未全量跑通。 |
| **离线拓扑枚举与报价** | **FEASIBLE (可行)** | 依赖已有 `quote_one_leg` 与 1139 池图闭包，离线原型可安全运行并输出毛利。 |
