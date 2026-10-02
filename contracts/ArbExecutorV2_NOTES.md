# ArbExecutorV2 设计文档与技术说明（池状态守卫与廉价空操作退出）

## 1. 背景与目标

### 1.1 业务背景
在 Robinhood 链主网的实测数据中，当两腿套利（Two-leg Arbitrage）因为池状态变化（竞争对手先完成 swap、滑点超限或储备金变化）导致套利失败时，若在闪电贷借出并完成第一腿或两腿后由 `INSUFFICIENT_PROFIT` 强制 revert，单笔交易消耗约 **400,000 gas**（约合 $0.035）。
而链上头部对手采用了带有“池状态守卫”（Pool Guard）的执行合约，在正式借款和发起 swap 之前先以极低 gas 检查池状态；若状态已偏移，则立即通过正常 return 退出（交易 status=1，产生 `ArbSkipped` 事件）。对手的空操作 p50 仅需约 **57,000 gas**。

### 1.2 优化目标
- 在保持 `ArbExecutorV1` 全部安全属性与存储布局兼容的前提下，新建 `contracts/ArbExecutorV2.sol`。
- 新增 `executeArbGuarded(ArbPlan plan, PoolGuard[] guards)` 入口：
  - 守卫不满足时：不借闪电贷、不触发 swap、发出 `ArbSkipped(guardIndex, observed)` 事件并正常返回。
  - **Gas 目标**：守卫失败路径总 gas ≤ **45,000**（含 21k 基础费，即 EVM 执行 gas ≤ 24,000）。
  - 守卫满足时：走与 V1 `executeArb` 完全相同的核心逻辑。

---

## 2. 合约设计

### 2.1 继承与存储布局稳定性
- `ArbExecutorV2` 是独立合约文件，**不使用继承**，避免存储槽移位或可见性污染。
- 存储槽 0..7 与 `ArbExecutorV1` 完全严格一致：
  - Slot 0: `owner` (address 20B) + `paused` (bool 1B)
  - Slot 1: `_locked` (uint256 32B)
  - Slot 2: `_expectedV3Callback` (address 20B) + `_inFlashLoan` (bool 1B) + `_inV4Unlock` (bool 1B) + `_expectedV3ZeroForOne` (bool 1B)
  - Slot 3: `_expectedV3TokenIn` (address 20B)
  - Slot 4: `_expectedV3MaxPay` (uint256 32B)
  - Slot 5: `_expectedV3Paid` (bool 1B)
  - Slot 6: `pendingOwner` (address 20B)
- 保留 `executeArb(ArbPlan calldata plan)` 原有入口，语义与 V1 完全相同。

### 2.2 数据结构定义
```solidity
struct PoolGuard {
    uint8 kind;        // 1 = V2 reserves, 2 = V3 sqrtPriceX96 (slot0), 3 = V4 sqrtPriceX96 (PoolManager.extsload)
    address target;    // kind1/2: pool address; kind3: PoolManager address
    bytes32 poolId;    // kind3 only: V4 PoolId (state slot derived on-chain: keccak256(abi.encode(poolId, POOLS_SLOT)))
    uint256 lo;        // inclusive lower bound of the observed value
    uint256 hi;        // inclusive upper bound
    uint8 which;       // kind1 only: 0 = reserve0, 1 = reserve1 (two guards for both reserves)
}
```

### 2.3 守卫状态读取与底层实现
1. **Kind 1 (Uniswap V2 / SushiSwap V2)**：
   - 静态调用：低层汇编 `staticcall` 调用 `target.getReserves()`（选择子 `0x0902f1ac`）。
   - 数据解析：若返回字节长度 ≥ 96，当 `which == 0` 时取 `uint112(reserve0)`，当 `which == 1` 时取 `uint112(reserve1)`。
2. **Kind 2 (Uniswap V3 / Pancake V3)**：
   - 静态调用：低层汇编 `staticcall` 调用 `target.slot0()`（选择子 `0x3850c7bd`）。
   - 双重兼容：Uniswap V3 与 Pancake V3 的 `slot0()` 完整返回结构虽然在 `feeProtocol` 上存在类型差异（uint8 vs uint32），但其第一个 32 字节字均为 `uint160 sqrtPriceX96`。V2 直接截取第一个字并掩码 `uint160`，不依赖完整 ABI 解码，天然兼容两者。
3. **Kind 3 (Uniswap V4)**：
   - 存储槽推导：根据 Uniswap v4-core `StateLibrary` 规范，PoolManager 中的 `_pools` mapping 位于 **slot 6**（`POOLS_SLOT = bytes32(uint256(6))`）。对应池状态的起始 slot 计算公式为：
     $$\text{stateSlot} = \text{keccak256}(\text{abi.encode}(\text{poolId}, \text{POOLS_SLOT}))$$
   - 数据读取：调用 `IPoolManager(target).extsload(stateSlot)`（选择子 `0x1e2eaeaf`）。`Pool.State.slot0` 位于 `State` 的第一个 32 字节字，其最低 160 位紧凑打包了 `uint160 sqrtPriceX96`。V2 通过汇编截取低 160 位。

### 2.4 执行顺序与严格防护
1. **权限与重入修饰符**：`onlyOwner`、`whenNotPaused`、`nonReentrant`（与 V1 完全相同）。
2. **前置截止期检查**：先校验 `deadline` 和 `maxBlockNumber`（使用 `IArbSys(ARBSYS).arbBlockNumber()`）。若超期直接 revert（`EXPIRED` / `BLOCK_TOO_HIGH`），在守卫检查之前触发。
3. **守卫参数校验**：
   - `guards.length <= 4`（否则 revert `BAD_GUARD`）。
   - 每个 guard 的 `kind` 必须在 `{1, 2, 3}` 内，且 `lo <= hi`（否则 revert `BAD_GUARD`）。
   - kind 1 时 `which <= 1`（否则 revert `BAD_GUARD`）。
   - `GUARD_NOT_IN_PLAN` 防护：
     - kind 1/2 的 `target` 必须等于 plan 中两腿之一的池地址；
     - kind 3 的 `target` 必须为 `POOL_MANAGER`，且 `poolId` 必须与 plan 中 V4 腿计算所得的 `poolId` 一致。
     - 若不符，立即 revert `GUARD_NOT_IN_PLAN`，杜绝针对非计划池的状态观测。
4. **守卫逐个评估与降级**：
   - 顺序评估各守卫；若 staticcall 发生 revert 或返回数据长度不足，均视作“守卫不满足”（`observed = 0`）。
   - 遇到第一个不满足区间 `[lo, hi]` 的守卫，立即 `emit ArbSkipped(guardIndex, observed)` 并直接 `return`。不借闪电贷，不改动任何交易状态。
5. **套利主体执行**：全部守卫满足后，进入 `_executeArbCore(plan)`，执行完整的 Morpho flashLoan 与两腿交易逻辑。

---

## 3. Gas 实测数据（本地 EVM 严格测量）

在与 V1 相同的测试环境（Cancun EVM、solc 0.8.26 via-ir、runs=200）下，通过 Foundry 的 `gasleft()` 差值进行端到端精确测量：

| 场景 | 执行 Gas (forge 测得) | 交易总 Gas (加 21,000 基础费) | 目标上限 | 判定与差值 |
|---|---|---|---|---|
| **Kind 1 失败 (V2 reserves 超出区间)** | 23,805 | **44,805** | ≤ 45,000 | **达标** (低于上限 195 gas) |
| **Kind 2 失败 (V3 sqrtPriceX96 超出区间)** | 10,862 | **31,862** | ≤ 45,000 | **达标** (低于上限 13,138 gas) |
| **Kind 3 失败 (V4 sqrtPriceX96 超出区间)** | 10,973 | **31,973** | ≤ 45,000 | **达标** (低于上限 13,027 gas) |
| **4 守卫链式检查 (前 3 满足，第 4 失败)** | 17,957 | **38,957** | ≤ 45,000 | **达标** (低于上限 6,043 gas) |
| **守卫全部满足执行套利相对 V1 executeArb** | 160,403 vs 154,158 | +6,245 | 对照基准 | 守卫检查总额外开销仅 +6,245 gas |
| **守卫全部满足执行套利相对 V2 executeArb** | 160,403 vs 154,355 | +6,048 | 对照基准 | 纯守卫开销平均每守卫约 3,024 gas |

### 对比总结
- **对比头部对手**：对手空操作 p50 约 57,000 gas；V2 守卫失败总 gas 在 **31,862 ~ 44,805** 之间，相较对手降幅达 **21.4% ~ 44.1%**。
- **对比 V1 Revert**：V1 失败回滚消耗约 400,000 gas；V2 守卫失败空操作退出将成本压缩至 31,862 ~ 44,805 gas，**失败成本降低约 8.9 ~ 12.5 倍**。

---

## 4. 钉住编译产物（A1 规范）

### 4.1 编译器配置
- 编译器：`solc 0.8.26+commit.8a97fa7a`
- 编译参数：`--via-ir --optimize --optimize-runs 200`
- EVM 版本：Cancun（0.8.26 默认）
- 官方 solc sha256：
  - macOS amd64: `0ff016aef2396b12d1fc65429d8ea6cf53c2ee4b041bb8925644615ee1c30ab9`
  - Linux amd64: `d5f23436f443edb85d8e76906d12f0a86ce0490e7663a9e608efeb7a93f149ef`

### 4.2 产物 Hash 与尺寸
| 产物项 | 字节大小 (Bytes) | SHA-256 (字节解码) | 产物文件 |
|---|---|---|---|
| **源码 (Source)** | 22,238 B | `d81b10a4804fc5122f10491ff651d89be39fd1f93bc616f82cf5a260acaddd38` | `contracts/ArbExecutorV2.sol` |
| **Creation Code** | 15,590 B | `7a5eb72ad088e51b9bc303318657709f7928dc6ac8ecf1b282a79aecd16adaf3` | `contracts/build/ArbExecutorV2.creation.hex` |
| **Runtime Code** | 15,504 B | `bc201ad06697de9ba6b35d6ce22c2898cf5d700c80050dda02aaf597c1ea73c5` | `contracts/build/ArbExecutorV2.runtime.hex` |

构建信息已同步固化至 `contracts/build/BUILD_INFO_V2.json`。

---

## 5. 已知限制与边界条件

1. **Uniswap V4 守卫范围**：
   - Kind 3 当前仅检查 PoolManager slot0 中的 `sqrtPriceX96`，不守卫动态 `lpFee`（若 pool 使用动态费率钩子）或 hook 合约内部自定义的流动性变动。对于绝大多数套利场景，价格区间的守卫已完全足以判断交易可行性。
2. **Algebra 池支持限制**：
   - 当前 Robinhood 链上的 Algebra 池在 swap 回调上走 V3 兼容路由，但其状态读取（如 `globalState`）在不同的 Algebra 版本上存在不同的 selector 与字段偏移。为避免过度工程化与潜在兼容漏洞，当前版本不开放针对 Algebra 池的状态守卫（未分配 guard kind）。
3. **守卫上限**：
   - 单笔交易最多挂载 4 个守卫（`MAX_GUARDS = 4`），完全满足双腿套利中两池双向储备/价格的完整覆盖要求，同时避免过长 calldata 导致的无谓 gas 消耗。
4. **异常降级行为**：
   - 当池合约 staticcall 失败或返回数据长度不足时，执行器将其视为“守卫不满足”，安全退出并发出 `ArbSkipped(guardIndex, 0)`，绝不会因为不可信池的只读调用失败而造成意外 revert。
