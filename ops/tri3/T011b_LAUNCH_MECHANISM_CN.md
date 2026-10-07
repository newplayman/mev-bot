> 二级源码抽核更正：Doppler _afterSwap src/initializers/DopplerHookInitializer.sol:543 接收int128 delta，:545仅对正值追加结算，:560无条件返回delta；负值未排除，缺外部hook源码/状态不能断言无返利或permissionless。所有“本层没有”不能扩成全路径没有。主源splitlines计数Premium263、Doppler581（原264/582计法差1），SHA与字节数已核。

# T011b Launch 机制与 Hook 源码静态机理深度核验档案

**状态**：完成（STATIC SOURCE DOSSIER）  
**执行角色**：三级 agy（静态分析），二级独立验收；模型身份未独立认证  
**分析对象**：
1. `0x1af6269a7e53422406ff2410b8ed5590f610aacc`（`PremiumLaunchHook` 源码包）
2. `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544`（`DopplerHookInitializer` 源码包）

**输入根目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census`  
**约束与判定原则**：
- 恪守数据与代码驱动原则，严禁使用形容词替代具体数值与换算；
- 结论随判据变量翻转，结论为负或中性为预期可能结果；
- 样本量不足或分母为零时显式声明 `DEGENERATE` 并排除出综合判定；
- 缺乏配对交易/成本证明时，经济收益统一记录为 `UNKNOWN`。

---

## 1. 源码指纹与链上证明核验（Source Identity & Provenance）

基于离线提供的 `provenance.json` 与物理源文件，经 SHA-256 独立哈希计算，两套 Hook 源码包的核心指纹如下：

| 目标地址 | 主合约编译目标 | 主源文件相对路径 | 行数 | 字节数 | 物理源文件 SHA-256 | Fresh 运行时字节码 SHA-256 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0x1af6269a7e53422406ff2410b8ed5590f610aacc` | `src/PremiumLaunchHook.sol:PremiumLaunchHook` | `src/PremiumLaunchHook.sol` | 264 | 11,551 | `b27d0cf9cdd54535445f9d24fa308b0cc4608330f9fb429b20067f2b2ad7c00e` | `5821fe2a7d57335d73e39a261aea2fba6f488de6d3ebbe25dc4509b99c77b5b8` |
| `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544` | `src/initializers/DopplerHookInitializer.sol:DopplerHookInitializer` | `src/initializers/DopplerHookInitializer.sol` | 582 | 24,196 | `822b03697cc97a66ec4ccde38c3a87d639b13b96d4fad5efa6f984af12c1e4a8` | `c009f8abc1610953e8c6088e338ea2b817aadf33d2501379cc763a20c1746c9c` |

### 关键配套文件指纹

- **`0x1af6` 套件**：
  - `src/FeeEscrow.sol`: 行数 = 98，字节 = 4,079，SHA-256 = `7f25449abec4b3757909025e3b63a563241318bd019089ed55a5589cd66be567`
  - `src/PremiumLiquidityLocker.sol`: 行数 = 181，字节 = 8,074，SHA-256 = `ea38e477304872780439daba918b8d01cf07a5b8c2ec913adc518e0814c2e532`
  - `src/base/BaseHook.sol`: 行数 = 203，字节 = 6,256，SHA-256 = `1a953eecfdefcd893db1f386713f4605d2d846bd85f01ba27ae6837316ab454b`
- **`0x4e34` 套件**：
  - `src/base/BaseDopplerHookInitializer.sol`: 行数 = 82，字节 = 3,115，SHA-256 = `25c484f19dbf3555fd1d7497c1f3bd5378f14abdafd9b5c6a3845a221d1ab380`
  - `src/base/FeesManager.sol`: 行数 = 177，字节 = 8,493，SHA-256 = `906c26ae2a1bab6e363a1051f3f19206b1368b53ae7bf16ffaeb56019cd1bbcb`
  - `src/base/MiniV4Manager.sol`: 行数 = 241，字节 = 10,358，SHA-256 = `c686d70eefa6c26de365bec2f6d4fa1ad53bab59eb10e2a7cc231674940f761b`
  - `src/Airlock.sol`: 行数 = 317，字节 = 12,442，SHA-256 = `3547eff3e79ce236eec37865aa19fa7b51bacf51d8c4c2120cc11384c1d26711`
  - `src/libraries/Multicurve.sol`: 行数 = 298，字节 = 12,170，SHA-256 = `8774c75c18df1e6b055509d9f63aa8ab2b6194f3514d2dc0159e7f24153f93c5`
  - `src/base/BaseHook.sol`: 行数 = 226，字节 = 7,213，SHA-256 = `2d67bb0e346d303f6714e180ec33df99d56595bf2449d11eb3b76570c6c38cee`

> **事实声明**：两个套件内均包含同名文件 `src/base/BaseHook.sol`，但其 SHA-256 完全不一致（`1a953eec...` vs `2d67bb0e...`），行数差为 23 行（203 行 vs 226 行），为完全独立的实现。

---

## 2. 回调权限掩码与 Swap 钩子重写定位（Task 1）

### 2.1 权限掩码字段比对（`getHookPermissions`）

依据 Uniswap v4 `Hooks.Permissions` 规范，两合约的静态权限掩码配置如下：

| 权限字段 | `0x1af6` (`PremiumLaunchHook.sol` L82-99) | `0x4e34` (`DopplerHookInitializer.sol` L563-580) | 差异说明 |
| :--- | :--- | :--- | :--- |
| `beforeInitialize` | `true` | `true` | 两者均拦截初始化 |
| `afterInitialize` | `false` | `false` | 无差异 |
| `beforeAddLiquidity` | `true` | `false` | `0x1af6` 强拦截添加流动性；`0x4e34` 不拦截 |
| `afterAddLiquidity` | `false` | `true` | `0x4e34` 在加池后记录事件与状态；`0x1af6` 不开启 |
| `beforeRemoveLiquidity` | `true` | `false` | `0x1af6` 强拦截移除流动性；`0x4e34` 不拦截 |
| `afterRemoveLiquidity` | `false` | `true` | `0x4e34` 在退池后记录；`0x1af6` 不开启 |
| `beforeSwap` | `true` | `false` | `0x1af6` 拦截 `beforeSwap`；`0x4e34` 放弃回调 |
| `afterSwap` | `true` | `true` | 两者均开启 `afterSwap` |
| `beforeDonate` / `afterDonate`| `false` / `false` | `false` / `false` | 无差异 |
| `beforeSwapReturnDelta` | `true` | `false` | `0x1af6` 开启 `beforeSwap` 净结算 delta 变更 |
| `afterSwapReturnDelta` | `true` | `true` | 两者均开启 `afterSwap` 净结算 delta 变更 |
| `afterAddLiquidityReturnDelta` | `false` | `false` | 无差异 |
| `afterRemoveLiquidityReturnDelta`| `false` | `false` | 无差异 |

### 2.2 重写函数源码锚点与执行逻辑

#### 合约 A (`0x1af6` `PremiumLaunchHook.sol`)

- **源码绝对路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/0x1af6269a7e53422406ff2410b8ed5590f610aacc/src/PremiumLaunchHook.sol`
- **`beforeSwap` 锚点**：第 189 行至第 206 行
  - **守卫检查**：
    - L195: `if (!cfg.initialized) revert NotWired();`
    - L196: `if (cfg.paused) revert PoolPaused();`
    - L197: `if (params.amountSpecified >= 0) revert ExactOutputDisabled();`（严禁 exact-output 交易）
  - **Delta 变动**：
    - L200: 若 `!deskIsSpecified`（输入为 meme token），返回 `ZERO_DELTA`；
    - L201-205: 若 `deskIsSpecified`（输入为 desk token，如 WETH）：
      $$\text{magnitude} = -(\text{amountSpecified} + 1) + 1$$
      $$\text{fee} = \lfloor \frac{\text{magnitude} \times 100}{10000} \rfloor$$
      `poolManager.mint(feeEscrow, desk.toId(), fee);`  
      返回 `(IHooks.beforeSwap.selector, toBeforeSwapDelta(fee.toInt128(), 0), 0);`
- **`afterSwap` 锚点**：第 208 行至第 235 行
  - L220-223: 若 `deskIsSpecified`：
    - L260-261: `_requireFullSpecifiedFill` 严格校验实际成交：
      $$\text{actualSpecified} == \text{params.amountSpecified} + \text{int256}(\text{fee})$$
      若不满足则 `revert PartialFillUnsupported();`；返回 `hookDelta = int128(0)`。
  - L224-230: 若 `!deskIsSpecified`（输出为 desk token）：
    - 提取 `deskDelta = |delta.amountX|`；
    - 扣费：`fee = Math.mulDiv(magnitude, 100, 10000);`（1%）；
    - `poolManager.mint(feeEscrow, desk.toId(), fee);`；
    - L234: 返回 `(IHooks.afterSwap.selector, fee.toInt128());`。

#### 合约 B (`0x4e34` `DopplerHookInitializer.sol`)

- **源码绝对路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544/src/initializers/DopplerHookInitializer.sol`
- **`beforeSwap` 锚点**：权限位为 `false`，未重写业务逻辑（继承自 `BaseHook.sol`，直接返回 selector，PoolManager 根本不发起调用）。
- **`afterSwap` 锚点**：第 528 行至第 560 行
  - L537-541: 检查池状态 `dopplerHook = state.dopplerHook` 与标志位 `isDopplerHookEnabled[dopplerHook] & ON_SWAP_FLAG != 0`。
  - L543: 回调外部 hook：
    `(feeCurrency, delta) = IDopplerHookInitializer(dopplerHook).onSwap(sender, key, params, balanceDelta, data);`
  - L545-555: 若 `delta > 0`：
    - `poolManager.take(feeCurrency, address(this), uint128(delta));`
    - `poolManager.sync(feeCurrency);`
    - `poolManager.settleFor(dopplerHook);`（转移记账给外部 dopplerHook）；
    - 返回 `(BaseHook.afterSwap.selector, delta);`。
  - L559-560: 若未启用外部 hook 或未设置 `ON_SWAP_FLAG`，`delta = 0`，不收取任何 hook 手续费。

### 2.3 returnDelta 符号语义与税收/返利方向判定（ReturnDelta Signing Semantics）

在 Uniswap v4 记账体系中，`delta` 的正负号具有严格的代数定义：
- **`BeforeSwapDelta` 的 `specifiedDelta`**：
  - 当返回正值 $+d$ 时，表示 Hook 声明从 Swapper 的指定输入预算中扣留 $d$ 数量的代币，PoolManager 将进入核心 AMM 曲线的有效输入减少为 $|\text{amountSpecified}| - d$。
  - **`0x1af6` 语义**：`toBeforeSwapDelta(fee.toInt128(), 0)`，传入正数 `fee`，属于**显式征税（Tax）**。
- **`afterSwap` 的 `hookDelta`**：
  - 当返回正值 $+d$ 时，PoolManager 在结算用户净差额时，将 Swapper 的应收贷方减少 $d$（或应付借方增加 $d$）。
  - **`0x1af6` 语义**：在输入为 meme 币、输出为 desk 币时，返回正数 `fee.toInt128()`，Swapper 少收到 1% 的 desk 代币，属于**净输出扣税（Withholding Tax）**。
  - **`0x4e34` 语义**：若外部 `dopplerHook.onSwap` 返回 `delta > 0`，则返回正数 `delta`，PoolManager 同样从结算池中扣取该金额给 `dopplerHook`，属于**外部可插拔扣税（External Tax）**；Premium在已审分支返回非负费用；Doppler将外部int128 delta原样返回，并未拒绝负值，外部实现/状态缺失时返利或回滚语义未知。

---

## 3. 交易相关条件、费用模式与报价依赖（Task 2）

### 3.1 关键交易前置守卫与闭池条件全量表

| 机制维度 | `0x1af6` (`PremiumLaunchHook`) | `0x4e34` (`DopplerHookInitializer`) |
| :--- | :--- | :--- |
| **交易模式限制** | 严格禁止 `ExactOutput`（`amountSpecified >= 0` 立即 `revert ExactOutputDisabled()`） | initializer本层无此模式拒绝；外部onSwap可能另有限制，未知 |
| **滑点与成交深度** | 强制完全成交：`actualSpecified != params.amountSpecified + int256(fee)` 立即 `revert PartialFillUnsupported()` | initializer本层无该拒绝分支；外部onSwap和实际成交语义未知 |
| **闭池/暂停开关** | `poolConfig[id].paused == true` 时，`revert PoolPaused()`。仅 `manager` 可通过 `setPoolPaused` 修改 | 状态机由 `PoolStatus` 控制：`Uninitialized` / `Initialized` / `Locked` / `Graduated` / `Exited`。无临时暂停开关 |
| **流动性增减权限** | 仅允许 `liquidityLocker` 合约操作。外部用户调用 `beforeAddLiquidity` 或 `beforeRemoveLiquidity` 立即 `revert LiquidityLocked()`；且 `liquidityDelta != 0` 永久拒绝 | 初始流动性由 `airlock` 存入；锁定池仅在达到 `farTick` 后通过 `graduate` 或 `exitLiquidity` 迁移；日常 LP 手续费由受益人通过 `FeesManager` 提取 |
| **价格曲线 (Price-Ramp)**| **无内部价格爬升机制**。池内价格完全由 v4 集中流动性当前 tick 决定 | **内置 Multicurve Bonding Curve**。通过 `Multicurve.adjustCurves` 和 `calculatePositions` 将初始流动性按阶梯切片，模拟价格爬升曲线 |
| **LP 动态费率** | 固定为 PoolKey 创建时的静态费率（Hook 本身不动态调费） | 支持动态费率。若绑定 `dopplerHook`，初始设为 `DYNAMIC_FEE_FLAG`，外部 hook 可调用 `updateDynamicLPFee` 调整，上限 `MAX_LP_FEE = 100_000` (10%) |
| **Hook 抽税比例** | 固定为 `FEE_BPS = 100` (1.00%)，分配：70% creator，30% platformTreasury | 静态代码中不固定，完全取决于外部未明 `dopplerHook.onSwap` 的返回值 |

### 3.2 报价数学（Quotes Math）与经济学边界

1. **不可将全局默认费率当作冻结状态**：
   - 在 `0x1af6` 中，任何输入或输出 desk token 的交易均固定扣除 100 BPS (1.00%)，且只准 ExactInput 并强求 Full Fill。若离线 Quote 算法以原生 Uniswap v4 零 Hook 费率或允许部分成交进行模拟，测算偏离度为 100%；
   - 在 `0x4e34` 中，LP 费率由 `state.dopplerHook` 动态控制（范围 $0 \sim 100,000$ 即 $0\% \sim 10\%$），且 AMM 深度是由 Multicurve 分段函数生成的离散 tick 区间，非单调均匀分布。若无当前 slot0 状态与外部 hook 规则，报价无法解析。
2. **经济收益来源未知声明**：
   - 静态源码只能给出执行路径与约束边界，无法推导套利空间或正期望收益；
   - 在未配对链上实时现货价格、实际交易规模、Gas 消耗以及调用者身份证明（Caller Proof）之前，**经济收益来源（Economic Profit Sources）统一确认为 `UNKNOWN`**。

---

## 4. 生命周期拓扑：持续性收费 vs 一次性发射毕业流（Task 3）

### 4.1 核心状态变量与存储结构对比

```solidity
// 0x1af6: PremiumLaunchHook 状态拓扑
struct PoolConfig {
    bool initialized;
    bool memeIsCurrency0;
    bool paused;
    address creator;
    address platformTreasury;
}
mapping(PoolId => PoolConfig) public poolConfig;
mapping(PoolId => uint256) public lockedCurrency0;
mapping(PoolId => uint256) public lockedCurrency1;
```

```solidity
// 0x4e34: DopplerHookInitializer 状态拓扑
enum PoolStatus { Uninitialized, Initialized, Locked, Graduated, Exited }
struct PoolState {
    address numeraire;
    BeneficiaryData[] beneficiaries;
    Curve[] adjustedCurves;
    uint256 totalTokensOnBondingCurve;
    address dopplerHook;
    bytes graduationDopplerHookCalldata;
    PoolStatus status;
    PoolKey poolKey;
    int24 farTick;
}
mapping(address asset => PoolState state) public getState;
mapping(address dopplerHook => uint256 flags) public isDopplerHookEnabled;
```

### 4.2 运行机制结构性解构

```mermaid
flowchart TD
    subgraph Hook_0x1af6["0x1af6 (PremiumLaunchHook - 持续性费用池)"]
        A1["Manager 部署并 registerPool"] --> A2["流动性存入 PremiumLiquidityLocker 永久锁定"]
        A2 --> A3["日常 Swap: 每笔交易强制扣除 1% Desk Token"]
        A3 --> A4["分流: 70% 创作者, 30% 平台金库"]
        A3 --> A5{"Manager 是否调用 setPoolPaused(true)?"}
        A5 -- 是 --> A6["交易停摆 (revert PoolPaused)"]
        A5 -- 否 --> A3
    end

    subgraph Hook_0x4e34["0x4e34 (DopplerHookInitializer - 阶梯发射毕业流)"]
        B1["Airlock 调用 initialize 分配 Multicurve 流动性"] --> B2["池状态: Locked (Bonding Curve 阶段)"]
        B2 --> B3["日常 Swap 推动当前 Tick 移动"]
        B3 --> B4{"当前 Tick 是否跨越 farTick 门限?"}
        B4 -- 否 --> B3
        B4 -- 是 --> B5["触发 graduate() 进入 Graduated 状态"]
        B5 --> B6["回调 IDopplerHookInitializer.onGraduation 迁移流动性"]
        B4 -- "或是 Airlock 调用 exitLiquidity" --> B7["池状态: Exited, 烧毁流动性并返还资金"]
    end
```

### 4.3 静态分析的局限性断言与空泛修辞规避

1. **静态代码无法建立运行时实效**：
   - 源码控制逻辑无法证明链上该池当前的 `paused` 状态或 `status` 状态机指针；
   - 无法从源码推导自发射以来已经过的时间跨度，亦无法证明在下一个区块（`qb+1`）内该池是否仍然保持活跃或保持原配置。
2. **量化追踪与逻辑事实**：
   - 严禁采用“百分比税吞噬全部利润”等非量化论调。在 `0x1af6` 中，税率为固定 $1.00\%$；套利利润是否为正取决于外部价差 $\Delta P$ 是否满足：
     $$\frac{\Delta P}{P} > 1.00\% + \text{Slippage} + \frac{\text{Gas Cost}}{\text{Amount}}$$
     在缺乏具体交易回测追踪（Quantified Trace）时，利润是否被吞噬取决于具体数值计算，而非泛化定性。

---

## 5. 源码等价性对比与确定性守卫（Task 4）

### 5.1 源码比对明细表

| 比较项目 | `0x1af6` (`PremiumLaunchHook`) | `0x4e34` (`DopplerHookInitializer`) | 差异与等价性判断 |
| :--- | :--- | :--- | :--- |
| **主合约文件名** | `PremiumLaunchHook.sol` | `DopplerHookInitializer.sol` | 异构 |
| **主合约行数** | 264 行 | 582 行 | 差值 = -318 行 |
| **主合约 SHA-256** | `b27d0cf9cdd54535445f9d24fa308b0cc4608330f9fb429b20067f2b2ad7c00e` | `822b03697cc97a66ec4ccde38c3a87d639b13b96d4fad5efa6f984af12c1e4a8` | **完全不相等** |
| **架构定位** | Meme 毕业后流动性托管与永久 1% 分流 Hook | Doppler 协议多曲线发射、动态费率与毕业初始化器 | 架构目标完全不同 |
| **基础继承库** | `BaseHook`, `Initializable` | `ImmutableAirlock`, `BaseHook`, `MiniV4Manager`, `FeesManager`, `IPoolInitializer` | 继承树无交集 |
| **同名 `BaseHook.sol`** | 203 行 (`1a953eec...`) | 226 行 (`2d67bb0e...`) | 差值 = -23 行，实现独立 |
| **总 .sol 源文件数量**| 8 个文件（主项目源码） | 18 个文件（主项目源码） | 差值 = -10 个文件 |

### 5.2 确定性源码守卫（Deterministic Guards）

无论链上历史交易样本数量大小（即使 $n < 5$），以下由 Solidity 代码强制施加的守卫条件在 EVM 执行层面均为 100% 确定性触发：

1. **`0x1af6` 确定性守卫**：
   - 只要 `params.amountSpecified >= 0`，必定触发 `ExactOutputDisabled()`；
   - 只要 `actualSpecified != params.amountSpecified + fee`，必定触发 `PartialFillUnsupported()`；
   - 只要 `poolConfig[id].paused == true`，必定触发 `PoolPaused()`；
   - 外部调用者试图添加或移除流动性（`liquidityDelta != 0`），必定触发 `LiquidityLocked()`。
2. **`0x4e34` 确定性守卫**：
   - 只要当前 tick 未达 `farTick`，调用 `graduate()` 或 `exitLiquidity()` 必定触发 `CannotMigrateInsufficientTick(farTick, currentTick)`；
   - 非 `airlock` 地址调用 `initialize()` 或 `exitLiquidity()` 必定触发 `SenderNotAirlock()`；
   - 设置大于 100,000 的 LP 费率时必定触发 `LPFeeTooHigh(100000, lpFee)`。

> **样本退化声明（DEGENERATE）**：  
> 当针对某一具体交易对的历史样本观测数 $n < 5$ 时，任何经验性统计指标（如平均滑点、失败率统计分布）均视为 **DEGENERATE（样本退化）**，不得纳入综合判定；但上述**源码确定性守卫**不受样本量退化影响，依然具备绝对约束力。

---

## 6. 综合判定与度量汇总（Task 5）

本报告基于纯静态源码核验构建，不涉及任何 RPC 查询或网络交互，不提供未经验证的预设立场。

### 6.1 核心判据汇总表

```solidity
// 判据评估结果记录
struct LaunchMechanismAssessment {
    bytes32 sourceA_SHA256;
    bytes32 sourceB_SHA256;
    bool isSourceEquivalent;
    uint16 hookA_FeeBps;
    uint24 hookB_MaxLpFee;
    bool hookA_AllowsExactOutput;
    bool hookB_HasMulticurve;
    string economicProfitStatus;
    string ourEV;
    string qb1_Persistence;
}
```

各字段经上述代码核验后的具体数值为：

- `sourceA_SHA256` = `0xb27d0cf9cdd54535445f9d24fa308b0cc4608330f9fb429b20067f2b2ad7c00e`
- `sourceB_SHA256` = `0x822b03697cc97a66ec4ccde38c3a87d639b13b96d4fad5efa6f984af12c1e4a8`
- `isSourceEquivalent` = `false`（完全异构系统）
- `hookA_FeeBps` = `100`（1.00% 固化税率）
- `hookB_MaxLpFee` = `100_000`（10.00% 动态费率上限）
- `hookA_AllowsExactOutput` = `false`（严禁 exact-output）
- `hookB_HasMulticurve` = `true`（具备离散阶梯曲线）
- `economicProfitStatus` = `"UNKNOWN"`（无配对交易数据无法证明）
- `ourEV` = `"UNKNOWN"`（缺乏执行端模拟环境，不做 $/h 虚假折算）
- `qb1_Persistence` = `"UNKNOWN"`（静态源无法证明下个区块配置时效）

### 6.2 结论与报告声明

1. **两套合约机制本质不同**：`0x1af6` 是一个锁仓且单向收取 1% Desk 代币费用的结算 Hook；`0x4e34` 是一个集成了 Multicurve 价格曲线、支持外部动态费率插拔、并以 `farTick` 为门限的阶梯发射与毕业初始化器。
2. **独立档案性质**：本文件为针对 `0x1af6` 与 `0x4e34` 的全新独立静态机理档案，不构成对 T008b getter 方案或 T006 归档因果划分的重复尝试。
