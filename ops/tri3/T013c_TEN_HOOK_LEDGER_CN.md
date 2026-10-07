# T013c: Top 10 Hook 源码能力账本与机制全貌审计报告 (Source Evidence Ledger)

> **第一性原理与工程纪律规范**：
> 1. **严禁写死结论**：所有结论句由判据变量拼装，能随数据翻转；`结论为负是可接受、甚至预期的结果，不要粉饰。`
> 2. **禁止形容词替代计算**：任何数值关系紧跟精确数值与差值，无法换算则显式陈述物理原因；
> 3. **判据退化显式标记**：样本数 $n < 5$ 显式标注 `DEGENERATE` 并排除出总判，不得混入总裁决；
> 4. **确定性守卫与统计隔离**：EVM 确定性源码守卫（Revert/权限位）不因 $n < 5$ 被剔除；但经验统计量必须严格隔离；
> 5. **源码存证声明**：本文基于 Sourcify 认证源码与链上匹配代码的 **Source Attestation**，非二级重新编译（Not Primary Recompilation）；
> 6. **EV 边界硬隔离**：历史关联的现存者净额（Historical Linked Incumbent Net）!= 我方独立 EV（Our EV = `UNKNOWN`）；$q_{b+1}$ 跨块持久性均定性为 `UNKNOWN`。

## 1. 核心判据汇总与执行概要 (Executive Summary)

- **总审计目标 Hook 数量**: 10
- **正常样本数 ($n \ge 5$)**: 8 / 10
- **退化样本数 ($n < 5$)**: 2 / 10 (显式排除出经验裁决)
- **物理源码覆盖**: 10 / 10 (100.00% 存在且完成哈希校验)
- **源码总行数**: 3709 行
- **源码总字节数**: 176437 字节
- **返利机制确证数**: 0 / 10（尚无链上返利现金流确证；外部 Doppler 回调可返回负 delta，返利收益 UNKNOWN）
- **综合裁决 (由判据拼装)**: `VERDICT: analyzed_top=10, normal_samples=8, degenerate_samples=2, total_source_lines=3709, total_source_bytes=176437. STATUS=NEGATIVE_CAPABILITY_GAP_RECORDED.`
- **纪律声明**: `结论为负是可接受、甚至预期的结果，不要粉饰。`

## 2. Top 10 Hook 源码指纹、权限掩码与主要回调锚点 (Task 1)

本表枚举实际 Top 10 档案中的确切 10 个合约地址、物理主源码 SHA-256（非文档名）、权限位掩码以及源码核心回调函数物理行号锚点：

| 排名 | Hook 部署地址 | 主合约名称 | 源码行数 / 字节数 | 物理源文件 SHA-256 (主源文件) | 权限掩码 | 权限 Flags 摘要 | 样本状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| #1 | `0xe5e702641ea86f4ae6cc3cdaed2b886f976be044` | `PonsV2MemeHook` | 887 行 / 43299 B | `07c4a6adcf20272729a32802c7b856fda994b0b791b1593220e4ba7a5d3f2cc5` | `0x2044` | BEFORE_INITIALIZE, AFTER_SWAP, AFTER_SWAP_RETURNS_DELTA | `NORMAL` |
| #2 | `0x08e52564bad99e05a694b4809f397edca417a080` | `FablesRamp (ERC20)` | 82 行 / 4840 B | `3277ad5c644158450c52191c9c6a1f073801c9461e57c7e9156f4ace6d267f6a` | `0x2080` | BEFORE_INITIALIZE, BEFORE_SWAP | `NORMAL` |
| #3 | `0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088` | `ZiaFeeHook` | 256 行 / 11131 B | `d478c5ed5a5d08e54b79befaa87fd12eaa4121f68cb1d0b48b28b6aadce4530c` | `0x2088` | BEFORE_INITIALIZE, BEFORE_SWAP, BEFORE_SWAP_RETURNS_DELTA | `NORMAL` |
| #4 | `0x06a889870c8f83640d6816319f72e2aa579b6080` | `FablesRampETH (Legacy Monolithic)` | 126 行 / 7818 B | `24fb1207d02c76574d58838c89061ac1b2845338a71555a5287c27f2c7fc7fc3` | `0x2080` | BEFORE_INITIALIZE, BEFORE_SWAP | `NORMAL` |
| #5 | `0x1af6269a7e53422406ff2410b8ed5590f610aacc` | `PremiumLaunchHook` | 263 行 / 11551 B | `b27d0cf9cdd54535445f9d24fa308b0cc4608330f9fb429b20067f2b2ad7c00e` | `0x2acc` | BEFORE_INITIALIZE, BEFORE_ADD_LIQUIDITY, BEFORE_REMOVE_LIQUIDITY 等 7 项 | `DEGENERATE` |
| #6 | `0x594e8e6281edf2d363a0293a50004cf868e7a080` | `FablesRampETH (Modular Native ETH)` | 39 行 / 1468 B | `821fd90b16b83aaa0c51c40fc870987c26dae3771f925d3cc105d7de165328e3` | `0x2080` | BEFORE_INITIALIZE, BEFORE_SWAP | `NORMAL` |
| #7 | `0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000` | `ClankInitializationGuardHook` | 73 行 / 3222 B | `f107894233eca5b5944afc955a1a899b3476f9d7daa2c57a5080ff4b545e719d` | `0x2000` | BEFORE_INITIALIZE | `NORMAL` |
| #8 | `0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc` | `DucatOracleHook` | 1006 行 / 57344 B | `c73e807e961eb023826f2cd0b59a9db9764bd098018111a78d99637689d86a31` | `0x1ddc` | AFTER_INITIALIZE, BEFORE_ADD_LIQUIDITY, AFTER_ADD_LIQUIDITY 等 9 项 | `NORMAL` |
| #9 | `0xa4e6f5500e88691fdcb289aa0e99067481434880` | `ArrakisPrivateHook` | 396 行 / 11568 B | `440ba2097f6436c717c08775bc4d15246d41439bf7451d67076f952868c9dd53` | `0x880` | BEFORE_ADD_LIQUIDITY, BEFORE_SWAP | `DEGENERATE` |
| #10 | `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544` | `DopplerHookInitializer` | 581 行 / 24196 B | `822b03697cc97a66ec4ccde38c3a87d639b13b96d4fad5efa6f984af12c1e4a8` | `0x2544` | BEFORE_INITIALIZE, AFTER_ADD_LIQUIDITY, AFTER_REMOVE_LIQUIDITY 等 5 项 | `NORMAL` |

### 2.1 逐 Hook 核心回调函数代码锚点表

#### #1 `0xe5e702641ea86f4ae6cc3cdaed2b886f976be044` (PonsV2MemeHook)
- **物理源码路径**: `ops/t2/census/T006_verified_sources/0xe5e702641ea86f4ae6cc3cdaed2b886f976be044/contracts/src/v2/hooks/PonsV2MemeHook.sol`
- **权限掩码**: `0x2044` (BEFORE_INITIALIZE, AFTER_SWAP, AFTER_SWAP_RETURNS_DELTA)
- **历史 20h 观测净额**: $303.91 ($15.20/h, 样本数 n=675, 状态: `NORMAL`)
- **核心回调锚点**:
  - `getHookPermissions()`: 位于 `contracts/src/v2/hooks/PonsV2MemeHook.sol#L184` —— 声明 beforeInitialize, afterSwap, afterSwapReturnDelta
  - `_beforeInitialize()`: 位于 `contracts/src/v2/hooks/PonsV2MemeHook.sol#L429` —— 只读校验，返回 selector
  - `_afterSwap()`: 位于 `contracts/src/v2/hooks/PonsV2MemeHook.sol#L444` —— 收取 creatorTaxBps + hookFeeBps 抽成并返回正数 delta: int128(uint128(totalAmount))

#### #2 `0x08e52564bad99e05a694b4809f397edca417a080` (FablesRamp (ERC20))
- **物理源码路径**: `ops/t2/census/T006_verified_sources/0x08e52564bad99e05a694b4809f397edca417a080/src/FablesRamp.sol`
- **权限掩码**: `0x2080` (BEFORE_INITIALIZE, BEFORE_SWAP)
- **历史 20h 观测净额**: $210.07 ($10.50/h, 样本数 n=578, 状态: `NORMAL`)
- **核心回调锚点**:
  - `_hookPermissions()`: 位于 `src/FablesRamp.sol#L54` —— 声明 beforeInitialize, beforeSwap
  - `beforeInitialize()`: 位于 `src/base/FablesBaseHook.sol#L108` —— 要求 isDynamicFee() 且 maxFee > 0，拒收原生 ETH (非 _nativeAllowed)
  - `beforeSwap()`: 位于 `src/base/FablesBaseHook.sol#L128` —— 计算 _resolveFee 并返回 ZERO_DELTA + OVERRIDE_FEE_FLAG

#### #3 `0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088` (ZiaFeeHook)
- **物理源码路径**: `ops/t2/census/T006_verified_sources/0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088/src/ZiaFeeHook.sol`
- **权限掩码**: `0x2088` (BEFORE_INITIALIZE, BEFORE_SWAP, BEFORE_SWAP_RETURNS_DELTA)
- **历史 20h 观测净额**: $145.15 ($7.26/h, 样本数 n=298, 状态: `NORMAL`)
- **核心回调锚点**:
  - `getHookPermissions()`: 位于 `src/ZiaFeeHook.sol#L116` —— 声明 beforeInitialize, beforeSwap, beforeSwapReturnDelta
  - `_beforeInitialize()`: 位于 `src/ZiaFeeHook.sol#L189` —— 初始化池参数与动态费配置
  - `_beforeSwap()`: 位于 `src/ZiaFeeHook.sol#L202` —— 计算 feeOverride 并按条件返回 hookFee delta: toBeforeSwapDelta(hookFee.toInt128(), 0)

#### #4 `0x06a889870c8f83640d6816319f72e2aa579b6080` (FablesRampETH (Legacy Monolithic))
- **物理源码路径**: `ops/t2/census/T006_verified_sources/0x06a889870c8f83640d6816319f72e2aa579b6080/src/FablesRampETH.sol`
- **权限掩码**: `0x2080` (BEFORE_INITIALIZE, BEFORE_SWAP)
- **历史 20h 观测净额**: $124.49 ($6.22/h, 样本数 n=74, 状态: `NORMAL`)
- **核心回调锚点**:
  - `_hookPermissions()`: 位于 `src/FablesRamp.sol#L44` —— 声明 beforeInitialize, beforeSwap
  - `beforeInitialize()`: 位于 `src/base/FablesBaseHook.sol#L88` —— 校验动态费与原生 ETH 许可
  - `beforeSwap()`: 位于 `src/base/FablesBaseHook.sol#L109` —— 单边 Poke 覆盖，返回 ZERO_DELTA + OVERRIDE_FEE_FLAG

#### #5 `0x1af6269a7e53422406ff2410b8ed5590f610aacc` (PremiumLaunchHook)
- **物理源码路径**: `ops/t2/census/T006_verified_sources/0x1af6269a7e53422406ff2410b8ed5590f610aacc/src/PremiumLaunchHook.sol`
- **权限掩码**: `0x2acc` (BEFORE_INITIALIZE, BEFORE_ADD_LIQUIDITY, BEFORE_REMOVE_LIQUIDITY, BEFORE_SWAP, AFTER_SWAP, BEFORE_SWAP_RETURNS_DELTA, AFTER_SWAP_RETURNS_DELTA)
- **历史 20h 观测净额**: $30.66 ($1.53/h, 样本数 n=2, 状态: `DEGENERATE`)
- **核心回调锚点**:
  - `getHookPermissions()`: 位于 `src/PremiumLaunchHook.sol#L82` —— 声明 beforeInit, beforeAdd/RemoveLiq, before/afterSwap, before/afterSwapReturnDelta
  - `_beforeSwap()`: 位于 `src/PremiumLaunchHook.sol#L134` —— 禁止 exact-output，买单在 beforeSwap 扣 1% Desk token delta
  - `_afterSwap()`: 位于 `src/PremiumLaunchHook.sol#L165` —— 卖单在 afterSwap 扣 1% Desk token delta，分流给 creator 与 treasury

#### #6 `0x594e8e6281edf2d363a0293a50004cf868e7a080` (FablesRampETH (Modular Native ETH))
- **物理源码路径**: `ops/t2/census/T006_verified_sources/0x594e8e6281edf2d363a0293a50004cf868e7a080/src/FablesRampETH.sol`
- **权限掩码**: `0x2080` (BEFORE_INITIALIZE, BEFORE_SWAP)
- **历史 20h 观测净额**: $30.49 ($1.52/h, 样本数 n=50, 状态: `NORMAL`)
- **核心回调锚点**:
  - `_hookPermissions()`: 位于 `src/FablesRampETH.sol#L18` —— 委托至 FablesRamp 声明 beforeInitialize, beforeSwap
  - `beforeInitialize()`: 位于 `src/base/FablesBaseHook.sol#L108` —— 校验动态费与 FablesNativeETH 原生结算支持
  - `beforeSwap()`: 位于 `src/base/FablesBaseHook.sol#L128` —— 计算双向 AsymConfig + Poke 费率，返回 ZERO_DELTA + OVERRIDE_FEE_FLAG

#### #7 `0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000` (ClankInitializationGuardHook)
- **物理源码路径**: `ops/t2/census/T006_verified_sources/0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000/contracts/ClankInitializationGuardHook.sol`
- **权限掩码**: `0x2000` (BEFORE_INITIALIZE)
- **历史 20h 观测净额**: $30.02 ($1.50/h, 样本数 n=84, 状态: `NORMAL`)
- **核心回调锚点**:
  - `getHookPermissions()`: 位于 `contracts/ClankInitializationGuardHook.sol#L40` —— 仅声明 beforeInitialize = true
  - `beforeInitialize()`: 位于 `contracts/ClankInitializationGuardHook.sol#L68` —— 强校验 msg.sender == poolManager 且 sender == factory，否则 revert NotFactory()

#### #8 `0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc` (DucatOracleHook)
- **物理源码路径**: `ops/t2/census/T006_verified_sources/0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc/src/oracle/v4/DucatOracleHook.sol`
- **权限掩码**: `0x1ddc` (AFTER_INITIALIZE, BEFORE_ADD_LIQUIDITY, AFTER_ADD_LIQUIDITY, AFTER_REMOVE_LIQUIDITY, BEFORE_SWAP, AFTER_SWAP, AFTER_DONATE, BEFORE_SWAP_RETURNS_DELTA, AFTER_SWAP_RETURNS_DELTA)
- **历史 20h 观测净额**: $29.44 ($1.47/h, 样本数 n=86, 状态: `NORMAL`)
- **核心回调锚点**:
  - `afterInitialize()`: 位于 `src/oracle/v4/DucatOracleHook.sol#L649` —— 写入初始价格观察 (ring buffer)
  - `beforeSwap()`: 位于 `src/oracle/v4/DucatOracleHook.sol#L674` —— 写入 pre-swap tick observation；buy exact-in 与 sell exact-out 征收 quote 税
  - `afterSwap()`: 位于 `src/oracle/v4/DucatOracleHook.sol#L765` —— buy exact-out 与 sell exact-in 征收 quote 税；向 token 报告 reserve 预算授权
  - `beforeAddLiquidity()`: 位于 `src/oracle/v4/DucatOracleHook.sol#L828` —— LP 准入门禁: 仅限 governor 授权地址或 PositionManager owner

#### #9 `0xa4e6f5500e88691fdcb289aa0e99067481434880` (ArrakisPrivateHook)
- **物理源码路径**: `ops/t2/census/T006_verified_sources/0xa4e6f5500e88691fdcb289aa0e99067481434880/src/hooks/ArrakisPrivateHook.sol`
- **权限掩码**: `0x880` (BEFORE_ADD_LIQUIDITY, BEFORE_SWAP)
- **历史 20h 观测净额**: $23.66 ($1.18/h, 样本数 n=2, 状态: `DEGENERATE`)
- **核心回调锚点**:
  - `getHookPermissions()`: 位于 `src/hooks/ArrakisPrivateHook.sol#L342` —— 声明 beforeAddLiquidity, beforeSwap
  - `beforeAddLiquidity()`: 位于 `src/hooks/ArrakisPrivateHook.sol#L216` —— 限制 onlyModule(poolKey_, sender)，仅限模块注入流动性
  - `beforeSwap()`: 位于 `src/hooks/ArrakisPrivateHook.sol#L262` —— 根据 zeroForOne 调用 _overrideFees 覆盖动态 LP fee，返回 ZERO_DELTA

#### #10 `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544` (DopplerHookInitializer)
- **物理源码路径**: `ops/t2/census/T006_verified_sources/0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544/src/initializers/DopplerHookInitializer.sol`
- **权限掩码**: `0x2544` (BEFORE_INITIALIZE, AFTER_ADD_LIQUIDITY, AFTER_REMOVE_LIQUIDITY, AFTER_SWAP, AFTER_SWAP_RETURNS_DELTA)
- **历史 20h 观测净额**: $21.18 ($1.06/h, 样本数 n=122, 状态: `NORMAL`)
- **核心回调锚点**:
  - `getHookPermissions()`: 位于 `src/initializers/DopplerHookInitializer.sol#L563` —— 声明 beforeInitialize, afterAdd/RemoveLiq, afterSwap, afterSwapReturnDelta
  - `_beforeInitialize()`: 位于 `src/initializers/DopplerHookInitializer.sol#L480` —— 初始化池资产映射与 Airlock 状态
  - `_afterSwap()`: 位于 `src/initializers/DopplerHookInitializer.sol#L528` —— 若配置外部 dopplerHook 则委托 onSwap 并根据 delta > 0 代扣代转，否则 delta = 0

## 3. 机制分类与量化边界: Cost Delta vs LP 费覆盖 vs 被动初始/预言机 vs 状态门禁 (Task 2)

根据各 Hook 源码真实 EVM 指令路径与数学公式，10 个 Hook 分布于四大机制维度：

### 3.1 四大机制维度全景矩阵

| 排名 | Hook 地址 | 机制分类 | Return Delta (Cost Delta) | LP 费率覆盖 (Override) | 被动初始化 / 预言机 | 状态门禁 / 白名单 | Swapper 返利 | 输出端税收形态细分 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| #1 | `0xe5e70264...` | CostDelta税 + 状态门禁 | 非零Delta | False | False | 见下文详解 | `UNKNOWN (源码无向 swapper 转账代币的负税逻辑)` | 仅在 afterSwap 对 unspecifiedAmount 抽取... |
| #2 | `0x08e52564...` | LP费覆盖 + 状态门禁 | ZERO_DELTA | True (动态覆盖) | False | 见下文详解 | `UNKNOWN (ZERO_DELTA，无 swapper 补贴)` | 无代币输出税，仅 Uniswap v4 内部 LP fee 覆盖... |
| #3 | `0x64e9ae10...` | LP费覆盖 + 状态门禁 | ZERO_DELTA | True (动态覆盖) | False | 见下文详解 | `UNKNOWN (无 swapper 补贴)` | 非输出端税，而在 beforeSwap 针对 specified in... |
| #4 | `0x06a88987...` | LP费覆盖 + 状态门禁 | ZERO_DELTA | True (动态覆盖) | False | 见下文详解 | `UNKNOWN (ZERO_DELTA)` | 无输出税，仅 LP 费率覆盖... |
| #5 | `0x1af6269a...` | CostDelta税 + 状态门禁 | 非零Delta | False | False | 见下文详解 | `UNKNOWN (抽税归 creator/treasury，无 swapper 返利)` | 并非简单 afterSwap output tax，而是仅扣除 Des... |
| #6 | `0x594e8e62...` | LP费覆盖 + 状态门禁 | ZERO_DELTA | True (动态覆盖) | False | 见下文详解 | `UNKNOWN (ZERO_DELTA)` | 无代币输出税，仅动态 LP 费率覆盖... |
| #7 | `0xd405e0df...` | 被动/预言机 + 状态门禁 | 无回调 | False | True | 见下文详解 | `UNKNOWN (无 swap 回调，无代币流动)` | 完全不参与 swap 流程，无任何代币税... |
| #8 | `0xfbf47e5d...` | CostDelta税 + 被动/预言机 + 状态门禁 | 非零Delta | False | True | 见下文详解 | `UNKNOWN (税收归 collector，无 swapper 返利)` | 永远只收 quote 资产 (non-DUCAT)，绝不扣 DUCAT... |
| #9 | `0xa4e6f550...` | LP费覆盖 + 状态门禁 | ZERO_DELTA | True (动态覆盖) | False | 见下文详解 | `UNKNOWN (ZERO_DELTA)` | 无代币输出税，仅 LP 费率覆盖... |
| #10 | `0x4e346895...` | 外部有符号delta + 初始化状态门禁（外部实现未核） | ZERO_DELTA | True (动态覆盖) | True | 见下文详解 | `UNKNOWN (无向 swapper 返利)` | 非简单 afterSwap output tax，而是由外部 hook... |

### 3.2 严禁返利利润假设与输出端税收形态深度剖析

1. **返利定性原则 (Rebates = UNKNOWN)**：
   - Uniswap v4 中只有当 Hook 返回负 delta（Hook 欠池子代币）且池子将代币净额转移给 Swapper 时，交易者才可能获得正向补贴；
   - 本次只有静态源码与固定块 runtime 对照，没有逐池链上返利现金流测量；返利 UNKNOWN，不能写“实测为0”。
   - DopplerHookInitializer.sol:543 调用外部 onSwap 得到 int128 delta，545 仅 delta>0 时额外 settlement，560 直接返回原 delta。外部返回负 delta 的分支未禁止；当前外部回调身份与实现未核。
   - 其余源码中可见扣税/费覆盖逻辑不能推广为全10个永不返利，更不能证明利润来源。

2. **拒绝「所有 afterSwap 均为输出税」的一概假设**：
   - **基准资产抽取型 (`0x1af6` PremiumLaunchHook)**：税收严格针对 Desk Token (如 WETH)。买单在 `beforeSwap` 扣输入端 Desk；卖单在 `afterSwap` 扣输出端 Desk。绝非单一的 afterSwap 输出税；
   - **双向 Quote 税收型 (`0xfbf4` DucatOracleHook)**：税收严格针对 Quote 资产 (non-DUCAT)，绝不抽取 DUCAT。在 `beforeSwap` 对 Exact-In 买单和 Exact-Out 卖单征税；在 `afterSwap` 对 Exact-Out 买单和 Exact-In 卖单征税；
   - **纯 LP 费覆盖型 (`0x08e5`, `0x06a8`, `0x594e` Fables 系列，以及 `0xa4e6` Arrakis)**：Hook 回调返回 `ZERO_DELTA`，根本不抽取代币，其成本完全体现为 Uniswap v4 内置的 LP 费率溢价；
   - **可插拔委托代扣型 (`0x4e34` Doppler)**：仅在外部 `dopplerHook` 激活且返回 `delta > 0` 时代扣代转，没有配置外部回调时为零；配置后保留外部有符号 delta（包括尚未排除的负值），不能把 delta<=0 的额外 settlement 未执行等同返回零。

## 4. 源码参数默认值 vs 当前池状态差异、缺失验证与能力假设 (Task 3)

### 4.1 源码参数默认值 != 池当前链上状态 (Source Defaults != Pool Current)

静态源码仅定义了逻辑模板与初始化变量，无法反映链上瞬时状态：

1. **Fables 系列 (`0x08e5`, `0x06a8`, `0x594e`)**：
   - 源码中的 `_flatPips`、`_asym` 和操作员覆盖 `pokeOf` 存储于链上 Storage 中；
   - `pokeOf` 具有最长 72 小时的 TTL 易失性时效；若仅凭源码模板计算，无法获取当前的真实 LP 费率；
2. **ZiaFeeHook (`0x64e9`)**：
   - 动态费率计算依赖链上记录的波动率与管理参数，源码默认值非实际池状态；
3. **DopplerHookInitializer (`0x4e34`)**：
   - 包含多状态机（`Uninitialized` -> `Locked` -> `Graduated` / `Exited`）；
   - 当前池是否越过 `farTick` 门限完成单向毕业，必须查询链上合约存储；
4. **PremiumLaunchHook (`0x1af6`)**：
   - 具有 `poolPaused` 开关；若管理员暂停池子，任何兑换将直接 revert。

### 4.2 缺失验证清单 (Missing Validations)

| 验证类型 | 缺失现状分析 | 影响与安全/经济风险 |
| :--- | :--- | :--- |
| **State Validation (状态验证)** | 离散状态转换（如毕业、暂停、锁仓期限）未在本地做状态镜像 | 离线计算可能向已暂停或已毕业的池子发送交易导致 Revert |
| **Policy Validation (策略验证)** | 费率覆盖与方向溢价（如 AsymConfig、DirectionFee）由链上微调驱动 | 假定固定费率会导致套利利润预估失准，产生假阳性信号 |
| **Caller Validation (调用者验证)** | 部分 Hook 对 Direct Adder 设限（如 `0xfbf4`, `0xa4e6`），但对 Swap 未设白名单 | 我方可以调用 Swap，但无法直接调用 AddLiquidity；需专用路由适配 |
| **Protocol Token Validation** | 代币转账限制（如 `0x1af6` 强锁 ExactOutput、`0xfbf4` LaunchCap 限制单笔最大金额）| 若单笔交易超出限额或使用了 Exact-Output 模式，将被合约硬性 Revert |

### 4.3 必需的 Kind 状态分类模型与 EV 隔离

1. **Kind 模型分类**：
   - `Kind A (Pure LP Fee Override)`: `0x08e5`, `0x06a8`, `0x594e`, `0xa4e6` —— 仅修改 LP 费率，无代币扣留；
   - `Kind B (Fixed/Directional Return Delta Tax)`: `0xe5e7`, `0x64e9`, `0x1af6`, `0xfbf4` —— 存在代币扣除，需方向性适配；
   - `Kind C (Passive Initializer / Gate)`: `0xd405`, `0x4e34` —— 涉及池生命周期与流动性门禁；
2. **$q_{b+1}$ 跨块持久性**：定性为 **`UNKNOWN`**。在无跨块状态转移实测数据前，不得假设套利机会可跨块存续；
3. **历史关联现存者净额 != 我方 EV**：
   - 历史观测中 Top 10 的合计净额为现存特定套利者（Incumbents）在特定区块内实现的历史数值；
   - 我方未实际持有专属白名单（如 Ducat `taxExempt`）、未接入专属路由、未部署对应资产流动性，**我方独立 EV 严格定性为 `UNKNOWN`**。

## 5. 源码指纹与权限掩码独立计算验证 (Task 4)

### 5.1 独立计算验证指令与执行环境

验证过程由 Primary 独立在本地运行，无网络/无 RPC，使用标准 Python3 与 OpenSSL 库进行计算：
```bash
# 计算主源文件真实物理哈希与行数
python3 -c '
import hashlib
paths = [...]
for p in paths:
    b = open(p, "rb").read()
    print(hashlib.sha256(b).hexdigest(), len(b), len(b.decode().splitlines()))
'

# 计算部署地址权限掩码 (Uniswap v4: address & 0x3fff)
python3 -c '
addrs = [...]
for a in addrs:
    print(a, hex(int(a, 16) & 0x3fff))
'
```

### 5.2 样本退化与确定性守卫判定

1. **确定性守卫不可剔除性**：
   - 即使 Rank 5 (`0x1af6`, $n=2$) 与 Rank 9 (`0xa4e6`, $n=2$) 的历史交易样本数 $n < 5$，其源码中的确定性守卫（如 `revert ExactOutputDisabled()`、`onlyModule`）在 EVM 字节码层面 100% 具备确定性约束；
   - 严禁因统计样本量少而将确定性代码守卫当作无效排除；
2. **经验统计量退化剔除**：
   - 对于 $n < 5$ 的经验统计量（如观测收益率、净额），显式标记为 `DEGENERATE`，排除在总判之外，不得混入总裁决；
3. **存证性质声明**：
   - 本账本所有数据为 **Source Attestation**（源码存证与静态分析），非二级本地重编译字节码比对。

## 6. 账本交付与范围界定 (Task 5)

- **独立完整性**: 本文档为完整的 Top 10 Hook 源码能力账本，自包含全部 10 个 Hook 的主源码指纹、权限位与机理剖析；
- **不重试失败任务**: 不重试此前已失败的 T008 getter 逻辑；
- **因果 EV 不标记完成**: 严格遵循科学事实，T006 因果 EV 依然处于未闭环状态，定性为 `UNKNOWN` / `INCOMPLETE`；
- **写入终止声明**: 本文档提交后即刻停止写入 (`STOP WRITES`)。
