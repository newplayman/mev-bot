> 二级源码抽核更正：三Fables通过beforeSwap返回LP fee override且delta=0；参数是perpool存储，不能由默认值判当前费。主合约SHA/权限0x2080均实际核，继承base _resolveFee已抽读。WETH包装/赎回不证明借贷清算；本层没有caller/calendar条件不证明全路径无阻碍。

# T011a Fables Hook 机制与静态源码分析报告

## 1. 目标合约与源码全量指纹 (Source Fingerprints & File Anchors)

本报告对 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources` 目录下三个已通过 Sourcify 认证的 Fables Hook 合约包进行第一性原理静态源码审查：
1. `0x08e52564bad99e05a694b4809f397edca417a080` (FablesRamp, ERC20 版本)
2. `0x06a889870c8f83640d6816319f72e2aa579b6080` (FablesRampETH, 早期单体版本)
3. `0x594e8e6281edf2d363a0293a50004cf868e7a080` (FablesRampETH, 成熟模块化版本)

所有合约运行于 Uniswap v4 (Robinhood Chain ID 4663)，RPC 状态 OK，源码与链上字节码验证对齐（match / exact_match）。

### 1.1 文件级 SHA256 与代码规模

| 合约包地址 | 文件相对路径 (src/) | 字节数 (Bytes) | 代码行数 (Lines) | 文件 SHA256 校验和 |
| :--- | :--- | :--- | :--- | :--- |
| **0x08e5...a080** | `src/FablesRamp.sol` | 4,840 | 82 | `3277ad5c644158450c52191c9c6a1f073801c9461e57c7e9156f4ace6d267f6a` |
| | `src/base/FablesBaseHook.sol` | 24,947 | 393 | `c9e62bcb3bf4a02f2e0316fef06bddb419aff91bc66c53cbfbb7957260d84f02` |
| | `src/base/FablesLedger.sol` | 113,170 | 1,680 | `c17144375c36fcc4cc99c034999e7c6cd4701b9afb591b9892ec15b29fbf29ab` |
| | `src/base/LedgerTypes.sol` | 10,027 | 187 | `2d3c840d8290b56467ac9d1a93c2f668298f74d122fb010c9cb042fd4717f7c5` |
| | `src/libraries/LedgerLib.sol` | 48,711 | 820 | `391fb0ebf0d3ec496e854d6c4b313cdd98ec07db6b4ea3003ea2c24469d7ef1a` |
| **0x06a8...6080** | `src/FablesRamp.sol` | 4,078 | 71 | `735083b175de13f3b14239a7e8e6a43f10d267289793cc6320c36c1d1d54fc6b` |
| | `src/FablesRampETH.sol` | 7,818 | 126 | `24fb1207d02c76574d58838c89061ac1b2845338a71555a5287c27f2c7fc7fc3` |
| | `src/base/FablesBaseHook.sol` | 10,564 | 198 | `16159d2964b08fa4a6b7e7658c714f7821bd4b55051f0449d6b3f2fe5cede77a` |
| | `src/base/FablesLedger.sol` | 55,388 | 938 | `3275af2a767cb2070e68c8a0fc13a5791d83c0ab9e61040ee19448757de508d9` |
| | `src/base/LedgerTypes.sol` | 7,389 | 153 | `be622cd00f62761c1f1e39f7af9aa16a59b9e5995ab46dcfb56dbc4a8029a035` |
| | `src/libraries/LedgerLib.sol` | 35,427 | 675 | `b17d568ecec5f8dee095706784128253bfaf03510a9bc8da871eddb6cd5c99ba` |
| **0x594e...a080** | `src/FablesRamp.sol` | 4,840 | 82 | `3277ad5c644158450c52191c9c6a1f073801c9461e57c7e9156f4ace6d267f6a` |
| | `src/FablesRampETH.sol` | 1,468 | 39 | `821fd90b16b83aaa0c51c40fc870987c26dae3771f925d3cc105d7de165328e3` |
| | `src/base/FablesBaseHook.sol` | 24,947 | 393 | `c9e62bcb3bf4a02f2e0316fef06bddb419aff91bc66c53cbfbb7957260d84f02` |
| | `src/base/FablesLedger.sol` | 113,170 | 1,680 | `c17144375c36fcc4cc99c034999e7c6cd4701b9afb591b9892ec15b29fbf29ab` |
| | `src/base/FablesNativeETH.sol` | 23,374 | 323 | `14638a0e6308b1a3537651052a57a5dc8d595ca884e555f51f037b1dd847e431` |
| | `src/base/LedgerTypes.sol` | 10,027 | 187 | `2d3c840d8290b56467ac9d1a93c2f668298f74d122fb010c9cb042fd4717f7c5` |
| | `src/libraries/LedgerLib.sol` | 48,711 | 820 | `391fb0ebf0d3ec496e854d6c4b313cdd98ec07db6b4ea3003ea2c24469d7ef1a` |

---

## 2. 核心 Hook 回调权限与 returnDelta 语义 (Callback Permissions & ReturnDelta)

### 2.1 部署地址位掩码解析 (Hook Address Bitmask)

Uniswap v4 根据 Hook 合约地址的最低 14 位（`uint160(address) & 0x3fff`）决定在哪些生命周期点触发回调：
- `BEFORE_INITIALIZE_FLAG` = `1 << 13` = `0x2000` (8192)
- `BEFORE_SWAP_FLAG` = `1 << 7` = `0x0080` (128)
- 预期回调组合掩码 = `0x2000 | 0x0080` = `0x2080` (8320)

三个合约地址的最低 16 位与掩码计算：
- `0x08e52564bad99e05a694b4809f397edca417a080`: 最低 16 位为 `0xa080`。`0xa080 & 0x3fff = 0x2080`。
- `0x06a889870c8f83640d6816319f72e2aa579b6080`: 最低 16 位为 `0x6080`。`0x6080 & 0x3fff = 0x2080`。
- `0x594e8e6281edf2d363a0293a50004cf868e7a080`: 最低 16 位为 `0xa080`。`0xa080 & 0x3fff = 0x2080`。

三个合约的低位掩码严格相等为 `0x2080`，仅启用了 `beforeInitialize` 与 `beforeSwap`。其他所有标志位（包括 `BEFORE_SWAP_RETURNS_DELTA_FLAG = 1 << 3`, `AFTER_SWAP_FLAG = 1 << 6`, `AFTER_SWAP_RETURNS_DELTA_FLAG = 1 << 2` 等）在地址层面全为 0。

### 2.2 源码级回调重写与行号锚点 (Implementation Anchors)

1. **`_hookPermissions()`**:
   - `0x08e5`: `src/base/FablesBaseHook.sol#L100-L103` 及 `src/FablesRamp.sol#L54-L57`：
     ```solidity
     permissions.beforeInitialize = true;
     permissions.beforeSwap = true;
     ```
   - `0x06a8`: `src/base/FablesBaseHook.sol#L81-L84` 及 `src/FablesRamp.sol#L44-L47`：同样仅开启上述两项。
   - `0x594e`: `src/FablesRampETH.sol#L18-L25` 显式 override 委托至 `FablesRamp._hookPermissions()`。
   - 构造函数均调用 `Hooks.validateHookPermissions(IHooks(address(this)), _hookPermissions())` 校验地址位与返回结构体完全匹配。

2. **`beforeSwap()`**:
   - `0x08e5`: `src/base/FablesBaseHook.sol#L128-L137`
   - `0x06a8`: `src/base/FablesBaseHook.sol#L109-L118`
   - `0x594e`: `src/base/FablesBaseHook.sol#L128-L137`
   - 子合约 `FablesRamp`、`FablesLedger`、`FablesRampETH` 均**未重写** `beforeSwap`，全部继承自 `FablesBaseHook`。
   - `beforeSwap` 函数签名与返回值：
     ```solidity
     function beforeSwap(address, PoolKey calldata key, IPoolManager.SwapParams calldata params, bytes calldata)
         external view onlyPoolManager returns (bytes4, BeforeSwapDelta, uint24)
     {
         uint24 fee = _resolveFee(key.toId(), params);
         return (IHooks.beforeSwap.selector, BeforeSwapDeltaLibrary.ZERO_DELTA, fee | LPFeeLibrary.OVERRIDE_FEE_FLAG);
     }
     ```

3. **`afterSwap()` 实现情况**:
   - 在三个合约包的全部 `src/` 代码中，`afterSwap` **完全不存在**（行数为 0，未实现）。

4. **returnDelta 签名税 / 返利语义 (ReturnDelta Signing Tax / Rebate Semantics)**:
   - `beforeSwap` 返回的第二个参数为 `BeforeSwapDeltaLibrary.ZERO_DELTA`。
   - 这表明：Hook 在 swap 阶段**完全不执行**任何代币净额扣除（tax）或补贴（rebate），也不改变交易者的结算余额（specified / unspecified delta 均为 0）。
   - 所有的经济费用调整均通过第三个参数 `fee | LPFeeLibrary.OVERRIDE_FEE_FLAG` 注入 Uniswap v4 核心作为动态 LP 费用（Pool LP Fee Override）。

---

## 3. 交换相关条件与费用机制剖析 (Swap Conditions & Fee Mechanics)

### 3.1 交换前置条件检查清单

| 检查项 | 源码位置 (`0x08e5`/`0x594e`) | 判定逻辑与行为 | 对 Swapper 的限制 |
| :--- | :--- | :--- | :--- |
| **调用者 (Caller Gate)** | `FablesBaseHook.sol#L87-L90` | `if (msg.sender != address(poolManager)) revert NotPoolManager();` | 仅限制直接调用者必须是 `PoolManager`。首个参数 `address`（交易发起者）未命名且完全被忽略，**无任何白名单、黑名单或调用者准入限制**。 |
| **动态费池标志** | `FablesBaseHook.sol#L116` | `if (!key.fee.isDynamicFee()) revert NotDynamicFeePool();` | 仅在 `beforeInitialize` 执行，要求池设置 `DYNAMIC_FEE_FLAG = 0x800000`。 |
| **池配置存在性** | `FablesBaseHook.sol#L117` | `if (maxFee[key.toId()] == 0) revert PoolNotConfigured();` | 必须在初始化前由管理员调用 `setPoolConfig`，否则无法建池。 |
| **Native ETH 支持** | `FablesBaseHook.sol#L123` | `if (key.currency0.isAddressZero() && !_nativeAllowed()) revert NativeNotSupported();` | `0x08e5` 返回 `false`（禁止原生 ETH 池）；`0x06a8`/`0x594e` 返回 `true`（允许原生 ETH 池）。 |
| **休市 / 日历 / 关池条件** | - | `beforeSwap` 与 `_resolveFee` **无任何日历、关池（closed-pool）、交易暂停或黑名单检查**。 | beforeSwap本层未检出日历门槛；全路径token/PoolManager/池状态/实际费用仍需验证。 |

> [!NOTE]
> `FablesLedger.sol` 中虽然存在 `ledgerPaused`、`deskWeight` 和断路器状态，但它们仅修饰流动性账本的 `deposit`、`stake`、`unstake`、`syncRanges` 和 `vote`（LP 管理逻辑），**完全不触及** `beforeSwap`，不能拦截 PoolManager 的任何兑换。

### 3.2 费用解析数学与参数 (`_resolveFee`)

在 `0x08e5` 与 `0x594e` 的 `FablesBaseHook.sol#L282-L364` 中：
1. **自主基准费 (`_autonomousFee`)**：
   在 `FablesRamp.sol#L79-L81` 中实现为：
   $$\text{base} = \text{\_flatPips}[poolId]$$
   源码注释明确指称：已测定并彻底移除了 Parkinson 波动率估算器（`VolLib`），**链上不存在自主价格滑坡（price-ramp）或随时间的波动率衰减曲线**。
2. **方向性溢价 (Directional Asymmetry)**：
   $$\text{fee} = \begin{cases} \text{base} + \text{asym.premiumPips}, & \text{if } params.zeroForOne == asym.premiumZeroForOne \\ \text{base}, & \text{otherwise} \end{cases}$$
3. **操作员动态微调 (Poke Override & TTL)**：
   若 `poke.expiry > block.timestamp` 且 `poked != 0`：
   - 记录预调整费：$$\text{preFee} = \text{fee}$$
   - 替换为微调值：$$\text{fee} = \text{poked}$$
   - 下限保护（防止微调大幅削减预定保护费）：
     $$\text{effectiveBase} = \min(\text{preFee}, \text{cap})$$
     $$\text{discountFloor} = \frac{\text{effectiveBase} \times (10000 - \text{MAX\_POKE\_DISCOUNT\_BPS})}{10000} = 0.5 \times \text{effectiveBase}$$
     $$\text{floor\_} = \max(\text{asym.floor}, \text{discountFloor})$$
     $$\text{fee} = \max(\text{fee}, \text{floor\_})$$
4. **上限截断 (Cap Clamping)**：
   $$\text{finalFee} = \min(\text{fee}, \text{cap})$$

### 3.3 报价计算与经济收益未知性 (Economic UNKNOWN Status)

- **报价数学不能使用全局默认值作为冻结状态**：`_flatPips`、`maxFee`、`asym.floor`、`asym.premiumPips` 以及 `pokeOf` 均为池级别的动态存储变量。若不通过 RPC 或读取链上真实 Getter 状态，静态默认值不可作为实际费率推导依据。
- **经济收益归因未知 (Economic profit sources UNKNOWN)**：在没有成对的链上交易价格、交换数量、Gas 消耗、外部参考价格以及实际 Caller 证明的前提下，Hook 的具体盈利/亏损来源定性为 **UNKNOWN**。

---

## 4. 持久性与一次性启动流程结构剖析 (Launch Flow Structural Analysis)

### 4.1 状态机结构与变量引用

审查 `FablesRamp.sol`、`FablesBaseHook.sol` 和 `FablesLedger.sol` 的全部状态变量定义：
- **无启动阶段状态机**：合约中**不存在** `isLaunched`、`launchTime`、`openingBlock` 等布尔或时间计数器。
- **无首笔交易特殊逻辑**：`beforeSwap` 对第 1 笔交易与第 10,000 笔交易的执行代码完全同构。
- **持久性配置状态变量**：
  - `mapping(PoolId => uint24) internal _flatPips` (`FablesRamp.sol#L46`)：持久平准费率。
  - `mapping(PoolId => uint24) public maxFee` (`FablesBaseHook.sol#L70`)：持久费率上限。
  - `mapping(PoolId => AsymConfig) internal _asym` (`FablesBaseHook.sol#L81`)：持久方向性溢价配置。
- **临时性覆盖状态变量**：
  - `mapping(PoolId => Poke) public pokeOf` (`FablesBaseHook.sol#L84`)：
    ```solidity
    struct Poke { uint24 fee0For1; uint24 fee1For0; uint40 expiry; }
    ```
    由具备权限的地址调用 `pokeFee` 写入，有效期受 `expiry` 限制（最大 `MAX_POKE_TTL = 72 hours`）。一旦 `block.timestamp >= expiry`，覆盖自动失效，平滑回退至自主费率。

### 4.2 静态分析边界与反套利修辞澄清

1. **配置与时间不可推导**：静态源码控制无法证明链上特定池的当前配置数值、距离创建已过去的区块时间，亦无法确立 $qb+1$ 区块套利机会的持久性。
2. **严禁“百分比税率完全吞噬利润”的无量纲修辞**：
   - 任何声称“X% 手续费必然杜绝 MEV 套利”的断言均属定性臆测。
   - 当池内价格偏离外部市场价的幅度 $\Delta P > \text{fee} + \text{GasCost} / \text{Amount}$ 时，哪怕费率达到上限（例如 500 pips 或更高），套利收益依然客观存在。在没有成对的量化轨迹追踪（Trace Proof）前，禁止推断手续费是否吃尽套利空间。

---

## 5. 合约源码演进对比与差异计算 (Contract Equality & Diffs)

### 5.1 模块与文件哈希对比矩阵

| 文件名 | 0x06a8 (早期版) SHA256 | 0x08e5 (成熟 ERC20) SHA256 | 0x594e (成熟 Native) SHA256 | 对比结论 |
| :--- | :--- | :--- | :--- | :--- |
| `src/FablesRamp.sol` | `735083b1...` (71 行) | `3277ad5c...` (82 行) | `3277ad5c...` (82 行) | 0x08e5 与 0x594e **完全一致 (Identical)**；0x06a8 缺少 `_checkOwnPool` 校验。 |
| `src/base/FablesBaseHook.sol` | `16159d29...` (198 行) | `c9e62bcb...` (393 行) | `c9e62bcb...` (393 行) | 0x08e5 与 0x594e **完全一致 (Identical)**；0x06a8 为早期单边 Poke 版本。 |
| `src/base/FablesLedger.sol` | `3275af2a...` (938 行) | `c1714437...` (1680 行) | `c1714437...` (1680 行) | 0x08e5 与 0x594e **完全一致 (Identical)**；0x06a8 规模较小。 |
| `src/libraries/LedgerLib.sol` | `b17d568e...` (675 行) | `391fb0eb...` (820 行) | `391fb0eb...` (820 行) | 0x08e5 与 0x594e **完全一致 (Identical)**。 |
| `src/base/LedgerTypes.sol` | `be622cd0...` (153 行) | `2d3c840d...` (187 行) | `2d3c840d...` (187 行) | 0x08e5 与 0x594e **完全一致 (Identical)**。 |
| `src/FablesRampETH.sol` | `24fb1207...` (126 行) | *无此文件* | `821fd90b...` (39 行) | 0x06a8 为内联单体实现；0x594e 继承自抽离的 `FablesNativeETH`。 |
| `src/base/FablesNativeETH.sol`| *无此文件* | *无此文件* | `14638a0e...` (323 行) | 0x594e 专有，提供 WETH 包装与清算机制。 |

### 5.2 核心代码逻辑演化计算 (0x06a8 vs 0x08e5/0x594e)

- **`FablesBaseHook.sol` 行数差**：`393 - 198 = +195` 行。
- **演化特性 1：单边微调至双边微调 (Poke Structure)**：
  - 0x06a8: `struct Poke { uint24 fee; uint40 expiry; }`（单边同一费率）
  - 0x08e5/0x594e: `struct Poke { uint24 fee0For1; uint24 fee1For0; uint40 expiry; }`（支持方向性独立微调）
- **演化特性 2：方向性溢价支持 (Asymmetry)**：
  - 0x06a8: 无 `AsymConfig`，无 `setPoolAsymmetry`。
  - 0x08e5/0x594e: 新增 `struct AsymConfig { uint24 floor; uint24 premiumPips; bool premiumZeroForOne; }` 及 `setPoolAsymmetry` 函数。
- **演化特性 3：微调下限保护算法重构**：
  - 0x06a8: `if (fee < floor_) fee = floor_;`（仅比较固定下限）
  - 0x08e5/0x594e: 引入 `MAX_POKE_DISCOUNT_BPS = 5000`（50% 折扣上限），将折扣测量基准严格绑定至含溢价的未调整费率 `effectiveBase = min(preFee, cap)`，防止微调抹去预置溢价保护。

---

## 6. 确定性守卫与判据退化声明 (Deterministic Guards & Degeneracy Rules)

1. **样本量退化判定 (DEGENERATE Trigger)**：
   - 当特定池或 Hook 的实际交易样本量 $n < 5$ 时，任何经验性统计指标（如平均滑点、交易频率、经验费率）均显式标记为 **DEGENERATE**，不得作为经验结论或混入总体裁决。
2. **确定性源码守卫不受样本量约束**：
   - 尽管交易样本量不足，$beforeSwap$ 中的权限校验（`onlyPoolManager`）、零余额偏移（`ZERO_DELTA`）以及上限截断（$\le cap$）由 EVM 字节码和数学逻辑直接保证，属于确定性守卫（Deterministic Guards），在 $n=0$ 时依然成立。
3. **禁止聚合归因 (No Hook-linked Aggregate Attribution)**：
   - 严禁将链上观测到的总套利利润粗暴归因于某一 Hook 是否存在。利润分配取决于整个路由路径、对手方行为、外部预言机差价与区块内排序。
4. **本档案定位与未知量确认**：
   - 我方期望收益（Our EV）：**UNKNOWN**。
   - $qb+1$ 套利机会持久性：**UNKNOWN**。
   - 美元时薪（$/h$）估算：**无估算 (ABSENT)**。
   - 本机制档案严格基于已认证源码的静态分析，不构成 T008b Getter 测试或 T006 归因拆分的复核。
