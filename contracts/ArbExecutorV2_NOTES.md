# ArbExecutorV2 设计文档与技术说明（池状态守卫与廉价空操作退出）

## 1. 背景与目标

### 1.1 业务背景
在 Robinhood 链主网的实测数据中，当两腿套利（Two-leg Arbitrage）因为池状态变化（竞争对手先完成 swap、滑点超限或储备金变化）导致套利失败时，若在闪电贷借出并完成第一腿或两腿后由 `INSUFFICIENT_PROFIT` 强制 revert，单笔交易消耗约 **400,000 gas**。
而链上头部对手采用了带有“池状态守卫”（Pool Guard）的执行合约，在正式借款和发起 swap 之前先以极低 gas 检查池状态；若状态已偏移，则立即通过正常 return 退出（交易 status=1，产生 `ArbSkipped` 事件）。对手的空操作 p50 约 **57,000 gas**。

### 1.2 优化目标
- 在保持 `ArbExecutorV1` 全部安全属性与存储布局兼容的前提下，实现 `contracts/ArbExecutorV2.sol`。
- 新增 `executeArbGuarded(ArbPlan plan, PoolGuard[] guards)` 入口：
  - 守卫不满足时：不借闪电贷、不触发 swap、发出 `ArbSkipped(guardIndex, observed)` 事件并正常返回。
  - **防退化阈值**：单守卫 ≤ 50,000 gas、四守卫 ≤ 70,000 gas（注：此为上限防退化测试阈值，非验收目标）。
  - 守卫满足时：走与 V1 `executeArb` 完全相同的核心逻辑。

---

## 2. 合约设计与 V1↔V2 Diff 逐项说明

### 2.1 存储布局稳定性
`ArbExecutorV2` 存储布局与 `ArbExecutorV1` 保持严格一致（见 `contracts/build/ArbExecutorV1.storage_layout.json`）：
- Slot 0 offset 0: `owner` (address, 20 字节)
- Slot 0 offset 20: `paused` (bool, 1 字节)
- Slot 1 offset 0: `_locked` (uint256, 32 字节)
- Slot 2 offset 0: `_expectedV3Callback` (address, 20 字节)
- Slot 2 offset 20: `_inFlashLoan` (bool, 1 字节)
- Slot 2 offset 21: `_inV4Unlock` (bool, 1 字节)
- Slot 2 offset 22: `_expectedV3ZeroForOne` (bool, 1 字节)
- Slot 3 offset 0: `_expectedV3TokenIn` (address, 20 字节)
- Slot 4 offset 0: `_expectedV3MaxPay` (uint256, 32 字节)
- Slot 5 offset 0: `_expectedV3Paid` (bool, 1 字节)
- Slot 5 offset 1: `pendingOwner` (address, 20 字节)

### 2.2 V1 与 V2 源码 Diff 逐处差异及设计理由
依据 `diff contracts/ArbExecutorV1.sol contracts/ArbExecutorV2.sol`，所有差异及理由如下：

1. **合约声明与 NatSpec 头部**
   - **差异**：标题改为 `ArbExecutorV2`，说明文档中增加了第 9 条安全决策说明（守卫前置检查机制）。
   - **理由**：文档完整性，说明 V2 的守卫特性，同时 100% 保留 V1 的 F1/F2/F5/F6 全部安全审核理由。
2. **守卫常量新增**
   - **差异**：新增 `GUARD_KIND_V2` (1), `GUARD_KIND_V3` (2), `GUARD_KIND_V4` (3), `MAX_GUARDS` (4)，静态调用 gas 限制常量 `GUARD_GAS_V2` (30,000), `GUARD_GAS_V3` (30,000), `GUARD_GAS_V4` (15,000)，静态调用选择子常量及 `POOLS_SLOT` (slot 6)。
   - **理由**：为 `executeArbGuarded` 提供类型枚举、最大守卫数限制、防恶意池 DoS 的 gas 上限，以及 V4 槽位推导常量。
3. **结构体与事件新增**
   - **差异**：新增 `struct PoolGuard` 与 `event ArbSkipped(uint8 guardIndex, uint256 observed)`。
   - **理由**：定义守卫参数格式及跳过事件。事件签名严格保持 `ArbSkipped(uint8,uint256)`，不对外暴露破坏性修改。
4. **`executeArb` 委托与 `_executeArbCore` 抽取**
   - **差异**：原有 `executeArb` 保留不变，其内部 flashLoan 与两腿执行抽取为内部函数 `_executeArbCore(plan)`，`executeArb` 直接调用该函数。
   - **理由**：实现代码复用，确保 `executeArbGuarded` 在守卫全部满足时执行的逻辑与 `executeArb` 100% 完全相同。
5. **新增 `executeArbGuarded`**
   - **差异**：新增修饰符完全一致的守卫入口。首先检查 `deadline` 和 `maxBlockNumber`，再校验守卫参数合法性（数量、区间、目标必须在 plan 腿中），随后循环执行 `_checkGuard`，遇到不满足即发出 `ArbSkipped` 并 return 退出，全部满足后进入 `_executeArbCore`。
   - **理由**：核心业务功能，提供低成本空操作退出路径。
6. **新增守卫读取函数 `_checkGuard`**
   - **差异**：针对 V2/V3/V4 执行带 gas 上限（30k/30k/15k）的 `staticcall`。
   - **理由**：
     - **m1**：设 30,000/30,000/15,000 gas limit，防止恶意池消耗多余 gas；
     - **m4**：静态调用失败或数据截断时返回哨兵值 `type(uint256).max`，与合法的 0 值严格区分；
     - **m8**：kind1 返回值大于 uint112 时判定为不满足，不做静默截断；
     - **m9**：汇编块使用 `memory-safe` 注解，通过推进 0x40 空闲内存指针分配 scratch buffer 并加注说明。
     - **池兼容性注意**：Algebra 池由于状态接口不同，不得使用 kind2，由链下构建器负责拦截。
7. **新增目标解析函数 `_extractLegTarget`**
   - **差异**：从 `legA`/`legB` 解析池地址与 V4 PoolId。
   - **理由**：
     - **m2**：V4 腿解码与 `_executeLeg` 保持完全一致，先通过 `abi.decode(legData, (PoolKey))` 再 `keccak256(abi.encode(key))`，避免 192 字节尾部填充腿产生 poolId 歧义；汇编块使用 `memory-safe` 注解。

---

## 3. Gas 实测数据与对比重算

### 3.1 测量口径说明
- **测试环境**：Foundry 本地测试套件，Solc 0.8.26 (`--via-ir --optimize --optimize-runs 200`)，EVM 版本 Cancun。
- **测量方法**：通过 `forge test --isolate --match-contract GasReal -vv`，使用 `vm.lastCallGas().gasTotalUsed` 测量单笔冷交易。
- **费用构成**：包含 21,000 基础交易费 + calldata 内在 gas（非零字节 16 gas/B，零字节 4 gas/B）+ 合约执行 gas。
- **排除成分**：**不含** Arbitrum L1 poster 成分，**不含** 真实 ArbSys 预编译（0x64）的额外 gas 开销。

### 3.2 实测单笔 Gas 数据

| 场景 | Calldata 长度 | 21k + Calldata 内在 Gas | 单笔总 Gas (`lastCallGas.gasTotalUsed`) | 防退化阈值 | 判定与差值 |
|---|---|---|---|---|---|
| **Kind 1 单守卫失败 (V2 reserves)** | 772 B | 25,780 | **45,197** | ≤ 50,000 | 达标 (低于阈值 4,803 gas) |
| **Kind 2 单守卫失败 (V3 slot0)** | 772 B | 25,648 | **45,103** | ≤ 50,000 | 达标 (低于阈值 4,897 gas) |
| **Kind 3 单守卫失败 (V4 extsload)** | 900 B | 26,796 | **47,040** | ≤ 50,000 | 达标 (低于阈值 2,960 gas) |
| **两守卫失败 (第 1 个通过，第 2 个失败)** | 964 B | 27,184 | **53,270** | ≤ 60,000 | 达标 (低于阈值 6,730 gas) |
| **四守卫失败 (前 3 个通过，第 4 个失败)** | 1,348 B | 29,848 | **60,234** | ≤ 70,000 | 达标 (低于阈值 9,766 gas) |
| **两守卫全部通过执行套利** | 964 B | 27,184 | **314,991** | 对照基准 | 包含 2 个守卫验证的完整套利 |
| **V1 executeArb 执行套利** | 804 B | - | **249,449** | 对照基准 | V1 相同测试路径 baseline |
| **守卫通过额外开销 (相对 V1)** | - | - | **+65,542** | - | 守卫 calldata 解码与两次 staticcall 开销 |

### 3.3 数据支撑的对比结论

1. **对比 V1 失败 Revert 成本（约 400,000 gas）**：
   - Kind 1 单守卫失败（45,197 gas）：节省 354,803 gas，为 V1 revert 开销的 11.30%（降低至约 1/8.85）。
   - Kind 2 单守卫失败（45,103 gas）：节省 354,897 gas，为 V1 revert 开销的 11.28%（降低至约 1/8.87）。
   - Kind 3 单守卫失败（47,040 gas）：节省 352,960 gas，为 V1 revert 开销的 11.76%（降低至约 1/8.50）。
   - 两守卫失败（53,270 gas）：节省 346,730 gas，为 V1 revert 开销的 13.32%（降低至约 1/7.51）。
   - 四守卫失败（60,234 gas）：节省 339,766 gas，为 V1 revert 开销的 15.06%（降低至约 1/6.64）。
2. **对比链上头部对手空操作 p50（约 57,000 gas）**：
   - Kind 1 单守卫失败（45,197 gas）：较对手低 11,803 gas，降幅 20.71%。
   - Kind 2 单守卫失败（45,103 gas）：较对手低 11,897 gas，降幅 20.87%。
   - Kind 3 单守卫失败（47,040 gas）：较对手低 9,960 gas，降幅 17.47%。
   - 两守卫失败（53,270 gas）：较对手低 3,730 gas，降幅 6.54%。
   - 四守卫失败（60,234 gas）：**较对手高 3,234 gas，增幅 5.67%**（由于 4 个守卫包含较多 calldata 与 4 次 staticcall 检查）。

---

## 4. 编译产物与防漂移钉住

- 编译器：`solc 0.8.26+commit.8a97fa7a` (`--via-ir --optimize --optimize-runs 200`)
- 官方 solc sha256 (macosx-amd64): `0ff016aef2396b12d1fc65429d8ea6cf53c2ee4b041bb8925644615ee1c30ab9`
- 产物 SHA256：
  - **Creation Bytecode** (15,512 字节):
    - `sha256_of_bytes`: `085a4afb0505950d22bc4c259ffc890856739561919570bc6479789f536b5d78`
    - `sha256_of_file`: `ffe267d07a294c91d72f01624fa11e95a682620229e145195d281faa3c8c7f86`
  - **Runtime Bytecode** (15,426 字节):
    - `sha256_of_bytes`: `2fe90ff278e072e672416d53a10a46fb7ec247145efe4b2be8d4deae270980aa`
    - `sha256_of_file`: `57d57bf0b0f0cb120fcaf2d17206817c2f1b513a86adcd9f79e87394f5b38841`
- 防漂移验证：`contracts/foundry/test/ArtifactV2.t.sol` 测试钉住上述 bytecode 与 `BUILD_INFO_V2.json`。
