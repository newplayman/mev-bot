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
依据 `diff -u contracts/ArbExecutorV1.sol contracts/ArbExecutorV2.sol`，所有逐处差异及理由如下：

1. **NatSpec 头部注释与安全设计决策**
   - **差异**：
     - 标题由 `ArbExecutorV1` 改为 `ArbExecutorV2: Hardened Flash-Loan Two-Leg Arbitrage Executor with Pool State Guards (V2 / V3 / V4)`；
     - 第 1、2 条安全设计说明中提及的合约名由 `ArbExecutorV1` 改为 `ArbExecutorV2`；
     - 第 5 条说明中的 owner 限制动作列表由 `executeArb, withdraw, ...` 增加 `executeArbGuarded`；
     - 新增第 9 条安全设计说明：`PRE-FLIGHT POOL STATE GUARDS (V2 ADDITION)`，解释守卫前置检查机制；
     - `ARBSYS` 预编译常量的 NatSpec 注释保持与 V1 原文 6 行说明完全一致（说明其为 0xfe precompile marker 且不可被 eth_call state override 覆盖）。
   - **理由**：准确记录 V2 新增的安全设计与接口变更，保持对 precompile 特性的准确描述。
2. **合约名声明**
   - **差异**：声明由 `contract ArbExecutorV1 is IMorphoFlashLoanCallback` 改为 `contract ArbExecutorV2 is IMorphoFlashLoanCallback`。
   - **理由**：标明合约版本。
3. **守卫相关常量新增**
   - **差异**：
     - 新增类型与守卫数上限常量：`GUARD_KIND_V2 = 1`, `GUARD_KIND_V3 = 2`, `GUARD_KIND_V4 = 3`, `MAX_GUARDS = 4`；
     - 新增静态调用 gas 限制常量：`GUARD_GAS_V2 = 30000`, `GUARD_GAS_V3 = 30000`, `GUARD_GAS_V4 = 15000`；
     - 新增底层静态调用选择子常量：`V2_GET_RESERVES_SELECTOR = 0x0902f1ac`, `V3_SLOT0_SELECTOR = 0x3850c7bd`, `V4_EXTSLOAD_SELECTOR = 0x1e2eaeaf`；
     - 新增 Uniswap V4 PoolManager `_pools` mapping 槽位常量：`POOLS_SLOT = bytes32(uint256(6))`。
   - **理由**：为 `executeArbGuarded` 提供类型枚举、最大守卫数限制、防恶意池消耗 gas DoS 的上限，以及 V4 槽位推导常量。
4. **状态变量注释修改（存储布局完全不变）**
   - **差异**：
     - `_locked` 注释由保护 owner entry points 补充了 `(executeArb, executeArbGuarded, withdraw)`；
     - `_inFlashLoan` 注释由 `executeArb has...` 改为 `executeArb or executeArbGuarded has...`；
     - 状态变量的定义、类型、顺序及插槽分布未作任何修改（严格保持与 V1 slot 0..5 相同）。
   - **理由**：文档注释与新入口保持同步。
5. **结构体与事件新增**
   - **差异**：
     - 新增 `struct PoolGuard { uint8 kind; address target; bytes32 poolId; uint256 lo; uint256 hi; uint8 which; }`；
     - 新增事件 `event ArbSkipped(uint8 guardIndex, uint256 observed)`。
   - **理由**：定义守卫输入参数格式及空操作跳过事件，便于链下与监控识别。
6. **修饰符与管理函数注释修改**
   - **差异**：
     - `nonReentrant` 注释由 `executeArb or withdraw` 修改为包含 `executeArbGuarded`；
     - `setPaused` 注释由 `restricting executeArb` 修改为包含 `executeArbGuarded`。
   - **理由**：说明重入锁与暂停开关对守卫入口同样生效。
7. **主执行入口重构与新增**
   - **差异**：
     - 节注释由 `Primary Arbitrage Entry Point` 修改为 `Primary Arbitrage Entry Points (Unguarded & Guarded)`；
     - 原 `executeArb` 校验 `deadline` 和 `maxBlockNumber` 后，内部闪电贷与执行逻辑委托给内部函数 `_executeArbCore(plan)`；
     - 新增外部入口 `executeArbGuarded(ArbPlan calldata plan, PoolGuard[] calldata guards)`：校验 `deadline` / `maxBlockNumber`，校验 guards 合规性（数量 <= 4、lo <= hi、target 存在于 plan 腿内），循环执行 `_checkGuard`，首个不满足即发出 `ArbSkipped(guardIndex, observed)` 并立即 return 正常退出；全满足后进入 `_executeArbCore(plan)`；
     - 新增内部函数 `_executeArbCore(ArbPlan calldata plan)`，包含原 `executeArb` 的完整执行逻辑。
   - **理由**：复用核心借贷与 swap 逻辑，确保无守卫与全满足守卫时的执行路径相同，同时提供低成本空操作退出。
8. **辅助内部函数新增**
   - **差异**：
     - 新增 `_checkGuard(PoolGuard calldata g)`：对 V2/V3/V4 执行带 gas 上限（30k/30k/15k）的底层 `staticcall`，并校验范围 `[lo, hi]`；
     - 新增 `_extractLegTarget(bytes calldata legData)`：从 `legA`/`legB` 解析 pool 地址及 V4 poolId。
   - **理由**：
     - **m1**：限制 staticcall gas，防止恶意池消耗大量 gas；
     - **m4**：静态调用失败或数据截断时返回哨兵值 `type(uint256).max`，与合法的 0 值严格区分；
     - **m8**：kind1 返回值大于 `type(uint112).max` 时判定为不满足，不做静默截断；等于 `type(uint112).max` 时正常比较；
     - **m9**：汇编块使用 `memory-safe` 注解，通过推进 0x40 空闲内存指针分配 scratch buffer 并加注说明；
     - **m2**：V4 腿解码与 `_executeLeg` 保持一致，先 `abi.decode(legData, (PoolKey))` 再 `keccak256(abi.encode(key))`，避免 192 字节尾部填充腿产生 poolId 歧义。

---

## 3. Gas 实测数据与对比重算

### 3.1 测量口径说明
- **测试环境**：Foundry 本地测试套件，Solc 0.8.26 (`--via-ir --optimize --optimize-runs 200`)，EVM 版本 Cancun。
- **测量方法**：通过 `forge test --isolate --match-contract GasReal -vv`，使用 `vm.lastCallGas().gasTotalUsed` 测量单笔冷交易。同状态对比采用 `vm.snapshotState()` / `vm.revertToState()` 确保 V1、V2 无守卫、V2 守卫通过运行在完全相同的初始状态上。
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
| **两守卫全部通过执行套利** | 964 B | 27,184 | **314,991** | 对照基准 | 包含 2 个守卫验证的完整套利（同状态口径） |
| **V1 executeArb 执行套利** | 516 B | 25,456 | **306,409** | 对照基准 | V1 executeArb 基准（同状态 snapshot 口径） |
| **V2 executeArb (无守卫)** | 516 B | 25,456 | **306,543** | 对照基准 | V2 executeArb 基准（同状态 snapshot 口径） |
| **守卫通过额外开销 (相对 V1)** | - | - | **+8,582** | - | 守卫 calldata 解码与两次 staticcall 开销（同状态 314,991 - 306,409；相对 V2 无守卫为 +8,448） |

### 3.3 数据支撑的对比结论

1. **对比 V1 失败 Revert 成本（约 400,000 gas）**：
   - Kind 1 单守卫失败（45,197 gas）：节省 354,803 gas，为 V1 revert 开销的 11.30%（降低至约 1/8.85）。
   - Kind 2 单守卫失败（45,103 gas）：节省 354,897 gas，为 V1 revert 开销的 11.28%（降低至约 1/8.87）。
   - Kind 3 单守卫失败（47,040 gas）：节省 352,960 gas，为 V1 revert 开销的 11.76%（降低至约 1/8.50）。
   - 两守卫失败（53,270 gas）：节省 346,730 gas，为 V1 revert 开销的 13.32%（降低至约 1/7.51）。
   - 四守卫失败（60,234 gas）：节省 339,766 gas，为 V1 revert 开销的 15.06%（降低至约 1/6.64）。
2. **对比链上头部对手空操作 p50（约 57,000 gas）**：
   - **口径说明**：对手的 ~57,000 gas 来自 Arbitrum/Robinhood 链上实际交易收据（receipt），可能包含 Arbitrum Sequencer 收取的 L1 poster（发布 calldata 到 L1 的费用折算成 L2 gas）成分；而本测试套件为 Foundry 本地 `--isolate` 纯 EVM 计费（21,000 base + calldata intrinsic + EVM opcode execution），两者口径不可直接绝对对比。
   - 在纯执行层面参考对比：
     - Kind 1 单守卫失败（45,197 gas）：较对手参考值低 11,803 gas。
     - Kind 2 单守卫失败（45,103 gas）：较对手参考值低 11,897 gas。
     - Kind 3 单守卫失败（47,040 gas）：较对手参考值低 9,960 gas。
     - 两守卫失败（53,270 gas）：较对手参考值低 3,730 gas。
     - 四守卫失败（60,234 gas）：较对手参考值高 3,234 gas（4 守卫包含较多 calldata 与 4 次 staticcall 检查）。

---

## 4. 编译产物与防漂移钉住

- 编译器：`solc 0.8.26+commit.8a97fa7a` (`--via-ir --optimize --optimize-runs 200`)
- 官方 solc sha256 (macosx-amd64): `0ff016aef2396b12d1fc65429d8ea6cf53c2ee4b041bb8925644615ee1c30ab9`
- 产物 SHA256：
  - **Creation Bytecode** (15,512 字节):
    - `sha256_of_bytes`: `bd08c6e67ba33938cfa981f3c8a76e1196976ad09e117a7b4f6a6f5fb3d69246`
    - `sha256_of_file`: `d0caae6f7d8d719bf4d7267584ff932a5124e7031b12caf589c75a4d7db1ba55`
  - **Runtime Bytecode** (15,426 字节):
    - `sha256_of_bytes`: `9675976418b9fe141587523699b925b22c4e9eece66894a507439cbf0853b396`
    - `sha256_of_file`: `251334edd1b6b35994c73b1bd20672b41cb6549b31a75cf4e9ee514e41cc7434`
- 字节码去元数据比对：去掉末尾 53 字节 CBOR 元数据后，runtime EVM 字节码（15,373 字节）与 `f808f6d` 版 100% 逐字节完全相同（sha256: `f800a4ea26239789b6e9029acaaad6e1392024be0df9b539aef61e92e9264908`）。
- 防漂移验证：`contracts/foundry/test/ArtifactV2.t.sol` 测试钉住上述 bytecode 与 `BUILD_INFO_V2.json`。
