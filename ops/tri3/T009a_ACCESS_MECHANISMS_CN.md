> 二级验收更正（最终口径）：三个已关联源码均按真实文件SHA复核；2 exact_match/1 match指Sourcify验证级别，三份服务onchainBytecode与固定块RPC均逐字节相等，不等于二级重编译证明。源码确定性保护条件不因某hook历史仅2样本而剔除。下文0/2和HYPOTHESIS_PARTIALLY_REFUTED不采作最终裁决；实际只确认源码层无按sender直接拒绝swap的分支（初始化、LP准入、状态未设、税/launch cap/代币gate另论），我方及历史具体caller可执行性UNKNOWN。无法量化税后利润，不能说税完全侵蚀了套利利润，动态override不等于已证明实际费率变化。

# T009a: Hook 调用者限制与预言机访问机制审计报告

> 遵循第一性原理与严格事实标准：
> 1. **脚本无写死结论**：所有结论句由判据变量拼装，随数据翻转；明确声明「结论为负是可接受、甚至预期的结果，不要粉饰。」
> 2. **禁止用形容词替代计算**：所有比对、差异与统计数值均精确展示数值与差值；无法折算处显式注明「无法折算，原因是 X」
> 3. **判据退化显式报告**：样本量 $n < 5$ 显式标注 `DEGENERATE` 并剔除总判
> 4. **收益与可捕获性约束**：$qb+1$ 与可捕获性（capturability）在缺乏无状态重放证据前严格标注为 `UNKNOWN`；合约源码防护不等于无套利空间；严禁自我推算 USD 利润

---

## 1. 核心判据与执行概要

- **审查 Hook 数量**: 3
- **现网运行时字节码一致性验证数**: 3 / 3 (100.0%)
  - `exact_match`: 2 / 3
  - `match` (Sourcify 标准匹配): 1 / 3
- **样本退化数 (历史样本数 $n < 5$)**: 1 / 3 (`a4e6f5` $n=2$，退化差值 $\Delta = 3$)
- **有效样本数**: 2 / 3
- **硬编码 Swap 调用者白名单阻断数**: 0 / 2
- **纪律声明**: `结论为负是可接受、甚至预期的结果，不要粉饰。`
- **综合裁决 (由判据拼装)**:
  `VERDICT: analyzed_hooks=3, valid_samples=2, degenerate_samples=1, source_exact_matches=2/3. HYPOTHESIS_CALLER_WHITELIST_REVERT_COUNT=0/2. STATUS=HYPOTHESIS_PARTIALLY_REFUTED.`

---

## 2. 待审计 Hook 证据与来源比对矩阵

| Hook 标签 | 合约名称 | 目标链上地址 | 权限位 (Flag) | 源码行数 | 源码 SHA256 (截取前 12 位) | 运行时字节大小 | 验证高度 | 历史样本数 ($n$) | 退化状态 | Swap回调权限 | 硬编码调用者拦截 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `d405e0` | `ClankInitializationGuardHook` | `0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000` | `0x2000` | 73 | `f107894233ec` | 1438 B | 82713717 | 84 | NORMAL | 无 (`False`) | 无 (`False`) |
| `fbf47e` | `DucatOracleHook` | `0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc` | `0x1ddc` | 1006 | `c73e807e961e` | 21503 B | 82713717 | 86 | NORMAL | 双向 (`before/after`) | 无直接拦截 (`False`) |
| `a4e6f5` | `ArrakisPrivateHook` | `0xa4e6f5500e88691fdcb289aa0e99067481434880` | `0x0880` | 396 | `440ba2097f64` | 6187 B | 82713717 | 2 | DEGENERATE | 单向 (`beforeSwap`) | 依赖存储状态 |

> [!NOTE]
> `a4e6f5` 样本历史命中次数仅为 $n=2 < 5$，置信度严重不足，判据判定为 `DEGENERATE`，其统计特性不混入全局结论裁决。

---

## 3. 逐 Hook 源码回调与访问控制审计

### 3.1 Hook #1: `d405e0` (`ClankInitializationGuardHook`)

- **源码绝对路径**:
  `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000/contracts/ClankInitializationGuardHook.sol`
- **源码文件 SHA256**:
  `f107894233eca5b5944afc955a1a899b3476f9d7daa2c57a5080ff4b545e719d`
- **运行时字节码 SHA256**:
  `51be7d04e8cf575afb0a26e029edd6059705ef9df24ac40c77c84c95515dc178`
- **Provenance 验证状态**:
  `source_match`: `exact_match`, `runtimeMatch`: `exact_match`, `source_runtime_byte_for_byte_matches_fresh`: `true`

#### (1) 回调函数实现与访问修饰符
- **声明权限 (`getHookPermissions`, Lines 40-57)**:
  - `beforeInitialize: true` (Flag `0x2000`)
  - 其余 13 项权限均为 `false`（无 `beforeSwap`、无 `afterSwap`、无流动性添加回调等）。
- **实际实现回调**:
  - 仅实现 `beforeInitialize` (Lines 68-72)：
    ```solidity
    function beforeInitialize(address sender, PoolKey calldata, uint160) external view returns (bytes4)
    ```
  - 未实现任何 Swap 或 Liquidity 回调。

#### (2) 依赖与防护行号精确审查
- **Lines 69-70**:
  - `if (msg.sender != address(poolManager)) revert NotPoolManager();` (Line 69)
  - `if (sender != factory) revert NotFactory();` (Line 70)
- **依赖关系**:
  - 调用者依赖: `msg.sender` 必须是不可变变量 `poolManager`（构造函数 Line 30 注入）。
  - 池创建发起者依赖: `sender` 必须是 `factory` 地址（Line 24，由 `owner` 在部署后通过 `setFactory` 单次绑定，Lines 60-65）。
  - Owner 依赖: `setFactory` 受 `onlyOwner` 约束；`renounceOwnership` 被覆写为强制 revert（Line 36 `OwnershipCannotBeRenounced`）。
  - 预言机依赖: **无（0 个预言机接口或依赖）**。
- **对假说的判据分析**:
  - 假说提出「Hook 调用者限制可解释历史报价不可执行」。
  - 事实代码证明：该 Hook **完全不参与 Swap 阶段**（权限位 `0x2000` 无 Swap 拦截位）。Swaps 由 Uniswap V4 PoolManager 直接处理，不触发任何 Hook 逻辑。
  - 结论：**该 Hook 的调用者限制仅存在于初始化阶段，完全不能解释 Swap 期间的不可执行性（假说在此 Hook 上为负）**。

---

### 3.2 Hook #2: `fbf47e` (`DucatOracleHook`)

- **源码绝对路径**:
  `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc/src/oracle/v4/DucatOracleHook.sol`
- **源码文件 SHA256**:
  `c73e807e961eb023826f2cd0b59a9db9764bd098018111a78d99637689d86a31`
- **运行时字节码 SHA256**:
  `39fc99721a45bdaaa3ee6e46d24155b15c0aac20665edf5a362e74946fbd15a7`
- **Provenance 验证状态**:
  `source_match`: `match`, `runtimeMatch`: `match`, `source_runtime_byte_for_byte_matches_fresh`: `true`

#### (1) 回调函数实现与访问修饰符
- **声明权限位 (`REQUIRED_FLAGS`, Lines 172-175)**:
  - `0x1ddc` (`AFTER_INITIALIZE`, `BEFORE_ADD_LIQUIDITY`, `AFTER_ADD_LIQUIDITY`, `AFTER_REMOVE_LIQUIDITY`, `BEFORE_SWAP`, `BEFORE_SWAP_RETURNS_DELTA`, `AFTER_SWAP`, `AFTER_SWAP_RETURNS_DELTA`, `AFTER_DONATE`)。
- **实际实现回调**:
  - `afterInitialize` (Lines 649-665): `external onlyPoolManager returns (bytes4)`
  - `beforeSwap` (Lines 674-721): `external onlyPoolManager returns (bytes4, BeforeSwapDelta, uint24)`
  - `afterSwap` (Lines 765-807): `external onlyPoolManager returns (bytes4, int128)`
  - `beforeAddLiquidity` (Lines 828-844): `external view onlyPoolManager returns (bytes4)`
  - `afterAddLiquidity` (Lines 848-858): `external onlyPoolManager returns (bytes4, BalanceDelta)`
  - `afterRemoveLiquidity` (Lines 869-879): `external onlyPoolManager returns (bytes4, BalanceDelta)`
  - `afterDonate` (Lines 889-898): `external onlyPoolManager returns (bytes4)`
  - 未启用但显式 `revert HookNotImplemented()` 的占位: `beforeInitialize` (Line 818), `beforeRemoveLiquidity` (Line 866), `beforeDonate` (Line 882)。

#### (2) 依赖与防护行号精确审查
- **流动性准入防护 (Lines 828-844, `beforeAddLiquidity`)**:
  - Line 837: `if (_directAdders.contains(sender)) return IHooks.beforeAddLiquidity.selector;`
  - Lines 838-842: 若通过 `POSITION_MANAGER` 添加，检查 `IOwnerOf(POSITION_MANAGER).ownerOf(uint256(params.salt))` 是否在 `_lpOwners` 中；若否，`revert LiquidityNotAdmitted(sender, owner);`
  - Line 843: 非白名单直接添加者或非白名单仓位所有者直接 `revert LiquidityNotAdmitted(sender, address(0));`
  - **流动性添加存在绝对的调用者白名单限制**。
- **Swap 阶段调用者与税率逻辑 (Lines 674-721, Lines 765-807)**:
  - **调用者白名单阻断**: **无**。`beforeSwap` 与 `afterSwap` 并未对 `sender` 抛出无权限 revert，任何地址均可发起交易。
  - **调用者差异化税费待遇 (Lines 705, 780)**:
    `if (exactInput == sell || _taxExempt.contains(sender))` 与 `if (exactInput != sell || _taxExempt.contains(sender))`
    治理配置的 `_taxExempt` 地址免收交易税；普通权限交易者必须支付 `_taxBps` 交易税（最高达 `MAX_TAX_BPS = 700` 即 7.0%，或开盘初期由 `launchTaxBps` 决定的递减税率，最高可达 99.0%）。
  - **发射交易限额阻断 (Lines 772, 942-954, `_enforceLaunchCap`)**:
    Line 948-953: 读取 `ILaunchLimits(DUCAT).maxTxAmount()`。若 `amount > cap`，显式 `revert LaunchTxCapExceeded(amount, cap);`。在代币 Launch 窗口期内，单笔交易额超过阈值将直接 revert。
  - **代币网关授权依赖 (Lines 773, 960-982, `_authorize`)**:
    Line 966-971: 若池未在白名单挂牌（`!gated(key)`），标记 `ungatedHistory[key.toId()] = true` 且不进行授权。
    Line 978-981: 调用 `IPoolManagerGate(DUCAT).authorizePoolManagerTransfer(...)`。
    注意：Hook 内部使用 `try / catch` 捕获异常，Hook 本身不 revert，但若底层 `DucatToken` 合约对未授权的 PoolManager 划转进行拦截，则下游代币转账会回滚。
- **预言机依赖与访问机制 (Lines 402-411, Lines 692-697)**:
  - 预言机写入: Line 697 `s.write(_now(), tick, WRITE_INTERVAL);` 在每次 `beforeSwap` 中维护内部环形缓冲区（`Observations.State`）。
  - 预言机查询: Lines 402-411 `consult(PoolId id, uint32 window)` 属于外部只读函数，并不在 Swap 流程中阻断或强校验外部调用者的预言机权限。
  - 依赖关系: 无外部预言机（Chainlink 等）依赖，属于内置 TWAP 观测点。
- **对假说的判据分析**:
  - 该 Hook 没有在 Swap 上配置直接的「非白名单即 revert」的调用者拦截。
  - 但是，**普通调用者面临显著的经济与状态壁垒**：
    1. 非免税调用者需缴纳税费（0% vs $\le 7\%$ 或衰减期高额税率），对净利润的影响需要实际金额、成本和状态才能量化；
    2. 发射期存在 `LaunchTxCapExceeded` 额度回滚；
    3. 未网关化的池在代币层可能因缺乏授权额度而转账回滚。

---

### 3.3 Hook #3: `a4e6f5` (`ArrakisPrivateHook`)

- **源码绝对路径**:
  `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/0xa4e6f5500e88691fdcb289aa0e99067481434880/src/hooks/ArrakisPrivateHook.sol`
- **源码文件 SHA256**:
  `440ba2097f6436c717c08775bc4d15246d41439bf7451d67076f952868c9dd53`
- **运行时字节码 SHA256**:
  `777931bbbf055ed042ec19ee2a58080676640965588cd510899860472ee7802f`
- **Provenance 验证状态**:
  `source_match`: `exact_match`, `runtimeMatch`: `exact_match`, `source_runtime_byte_for_byte_matches_fresh`: `true`

#### (1) 回调函数实现与访问修饰符
- **声明权限位 (`getHookPermissions`, Lines 342-364)**:
  - `0x0880` (`beforeAddLiquidity: true`, `beforeSwap: true`)。
  - 其余 12 项权限位全为 `false`。
- **实际实现回调**:
  - `beforeAddLiquidity` (Lines 216-223):
    ```solidity
    function beforeAddLiquidity(
        address sender,
        PoolKey calldata poolKey_,
        IPoolManager.ModifyLiquidityParams calldata,
        bytes calldata
    ) external virtual onlyModule(poolKey_, sender) returns (bytes4)
    ```
    修饰符: `onlyModule(poolKey_, sender)` (Lines 58-69)。
  - `beforeSwap` (Lines 262-280):
    ```solidity
    function beforeSwap(
        address,
        PoolKey calldata poolKey_,
        IPoolManager.SwapParams calldata swapParams_,
        bytes calldata
    ) external virtual returns (bytes4 funcSelector, BeforeSwapDelta, uint24 lpFeeOverride)
    ```
  - 未启用但显式 `revert NotImplemented()` 的占位: `beforeInitialize`, `afterInitialize`, `afterAddLiquidity`, `beforeRemoveLiquidity`, `afterRemoveLiquidity`, `afterSwap`, `beforeDonate`, `afterDonate` (Lines 195-212, 225-259, 282-317)。

#### (2) 依赖与防护行号精确审查
- **流动性添加限制 (Lines 216-223, Lines 58-69)**:
  - Line 62: `FeesData memory _feesData = feesData[poolKey_.toId()];`
  - Lines 64-66: `if (_feesData.module != sender_) revert OnlyModule();`
  - **流动性添加具有绝对的调用者限制**：只有该池绑定的专用 Arrakis Module 地址才能添加流动性。
- **Swap 阶段拦截与费率覆盖 (Lines 262-280, Lines 372-385)**:
  - Line 278-279: `lpFeeOverride = _overrideFees(poolKey_, swapParams_.zeroForOne);`
  - Lines 376-385 (`_overrideFees`):
    ```solidity
    FeesData memory _feesData = feesData[poolKey_.toId()];
    if (_feesData.module == address(0)) {
        revert ModuleNotSet();
    }
    lpFeeOverride = zeroForOne_ ? _feesData.zeroForOneFee : _feesData.oneForZeroFee;
    ```
  - **关键机制审查**:
    1. Swap 调用者参数本身未受校验（函数签名第 1 个参数匿名 `address,`）。
    2. **但是存在致命的前置状态条件**：若该池尚未在 Hook 中由 Executor 设定模块参数（即 `feesData[poolId].module == address(0)`），**该分支将触发 `revert ModuleNotSet()`，实际该slot取值未知**。
    3. 费率设置入口 `setFees` (Lines 90-191):
       - Line 123-125: 仅允许私有金库的执行者调用 (`if (msg.sender != executor) revert OnlyVaultExecutor();`)。
       - Line 162-165: 金库必须在工厂登记为私有金库 (`if (!IArrakisMetaVaultFactory(factory).isPrivateVault(_vault)) revert OnlyPrivateVault();`)。
- **预言机依赖**: **无（0 个预言机接口或依赖）**。
- **对假说的判据分析**:
  - 该 Hook 对流动性添加有硬性调用者白名单限制 (`onlyModule`)。
  - 对 Swap 而言，表面无调用者白名单，但**完全依赖合约内部状态 `module != address(0)`**。若模块未完成私有金库联动初始化，任何交易均会被 `ModuleNotSet()` 阻断；若已初始化，则由私有金库控制动态费率覆写。

---

## 4. 证据三元分类：源码独有 / 清单完全匹配 / 缺失历史状态

根据第一性原理与证据严格界定，将所有事实清晰划分为三类，严禁推测混淆：

| 证据维度 | 分类归属 | 具体事实清单与证明来源 | 确定性评级 |
|---|---|---|---|
| **源码静态结构** | 源码独有事实 (Source-Only) | 1. `d405e0`: 仅有 `beforeInitialize`，无 Swap 回调（Lines 40-57, 68-72）。<br>2. `fbf47e`: 包含 `beforeSwap`/`afterSwap`，实现 `_taxExempt`（Lines 705, 780）及 `LaunchTxCapExceeded`（Line 953）与 `_authorize`（Line 960）。<br>3. `a4e6f5`: 包含 `onlyModule`（Line 64）及 `ModuleNotSet` 阻断逻辑（Line 379）。 | 确定性事实 (PROVEN) |
| **字节码与哈希** | 清单运行时完全匹配 (Source-Runtime Exact Match) | 1. 3 个 Hook 均在 `manifest.json` 中通过链上区块 `82713717` 字节码验证，`source_runtime_byte_for_byte_matches_fresh = true`。<br>2. `d405e0`: SHA256=`51be7d04e8cf...`，字节数 1438 B。<br>3. `fbf47e`: SHA256=`39fc99721a45...`，字节数 21503 B。<br>4. `a4e6f5`: SHA256=`777931bbbf05...`，字节数 6187 B。 | 确定性事实 (PROVEN) |
| **历史运行时状态** | 缺失的历史状态事实 (Absent Historical State) | 1. **历史 Slot 存储值不可知**: 无 RPC 下无法获取历史普查区块点上 `fbf47e` 的 `_taxExempt` 成员列表、`launchedAt[id]` 衰减进度、`venuePool[id]` 挂牌状态；亦无法获取 `a4e6f5` 的 `feesData[id].module` 是否为 `address(0)`。<br>2. **代币合约状态不可知**: `DucatToken` 的 `maxTxAmount()` 及 `authorizePoolManagerTransfer` 的具体实现代码未包含在本次 3 个 Hook 的源码目录中，运行时交互结果无法直接折算。 | 缺失/未提供 (ABSENT) |

---

## 5. 收益与可捕获性（$qb+1$ / Capturability）严格评估

1. **可捕获性裁决**:
   - 现网存在报价（historically quoteable）并不等价于无许可可执行（permissionless executable）。
   - **在缺乏各普查区块精确状态快照（State Dump / Trace Replay）前，套利机会的可捕获性严格归类为 `UNKNOWN`**。
2. **源码防护不证明不存在套利**:
   - 静态源码中的权限修饰符与 revert 分支证明了访问约束的存在机制，但**无法证明具体交易在历史时刻是否一定会回滚**（因其取决于当时存储插槽的具体数值）。
3. **收益折算声明**:
   - 本报告**严禁且不包含任何自我推算的 USD 期望收益（own USD estimates = 0）**。
   - 无法折算原因：缺少历史区块状态（Absent Historical State），且禁止基于未证实的返利或免税假设进行估值。

---

## 6. 任务核验与命令证据链

```bash
# 验证脚本运行命令与退出状态 (rc=0)
python3 /Users/bendu/.gemini/antigravity-cli/brain/d87d7e45-62c9-473a-95e7-59c1d008c958/scratch/verify_access_mechanisms.py

# 源码 SHA256 校验链
d405e0 ClankInitializationGuardHook.sol: f107894233eca5b5944afc955a1a899b3476f9d7daa2c57a5080ff4b545e719d
fbf47e DucatOracleHook.sol:              c73e807e961eb023826f2cd0b59a9db9764bd098018111a78d99637689d86a31
a4e6f5 ArrakisPrivateHook.sol:           440ba2097f6436c717c08775bc4d15246d41439bf7451d67076f952868c9dd53
```

- **Clean Working Tree**: 仅变更允许交付的文件 `ops/tri3/T009a_ACCESS_MECHANISMS_CN.md`。
- **Stop Writes**: 交付完毕后停止写操作。
