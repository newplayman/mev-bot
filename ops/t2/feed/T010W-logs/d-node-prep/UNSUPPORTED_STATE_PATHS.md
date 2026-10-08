# T010W-D1 受支持池型与不支持 State 路径边界清单

> **强制纪律**：若 ABI/fork/tick/state 未闭合，必须显式标为 `UNKNOWN` 或拒绝资格；严禁在未覆盖路径上臆测造数，严禁宣称 Nitro 8548 WebSocket 自带 `state_diff` 推送。

---

## 一、明确受支持池型与采集 Schema (Supported Paths)

| 池类型 (Pool Type) | 链上合约接口 (Selector) | 解码字段与规范 (Decoded Fields) | 准入判定条件 (Gate Invariants) |
| :--- | :--- | :--- | :--- |
| **Uniswap V2 / 标准克隆** | `getReserves()` (`0x0902f1ac`) | `reserve0 (uint112)`<br>`reserve1 (uint112)`<br>`blockTimestampLast (uint32)` | 1. 储备量 > 0<br>2. 必须绑定到与当前 Canonical Head 相同的 `block_hash`<br>3. 父状态继承深度 <= 500 块 |
| **Uniswap V3 (标准无 Hook)** | `slot0()` (`0x3850c7bd`)<br>`liquidity()` (`0x1a6842f4`)<br>`fee()` (`0xddca3f43`) | `sqrtPriceX96 (uint160)`<br>`tick (int24)` (signed 补码还原)<br>`liquidity (uint128)`<br>`fee (uint24)` | 1. 流动性 > 0<br>2. 必须通过动态必要 Tick 范围核验 (`calculate_required_tick_span`)<br>3. 同 Hash 校验通过 |

---

## 二、不支持的 State 路径与拒绝资格清单 (Unsupported Paths / UNKNOWN)

在以下任何一种路径下，系统必须显式输出拒绝状态码或 `UNKNOWN`，严禁合成假数据：

### 1. 虚构的 WebSocket State Diff
- **判定与拒绝**：Nitro 8548 单 WebSocket 仅开放 `logs` 与 `newHeads` 订阅通道，底层**绝无**全状态 storage diff 自动推送能力。
- **状态码**：`STATE_UNAVAILABLE` / `WS_NO_STATE_DIFF`
- **处理方式**：通过只读受控 `eth_call` (受限于每块 <= 2 次调用、QPS <= 10 预算) 增量拉取；若超出预算，该块超额路径全部放弃，记录 `budget_exceeded_blocks`。

### 2. Uniswap V4 复杂 Hook 逻辑
- **判定与拒绝**：包含动态费率 (`beforeSwap` / `afterSwap` 修改费率)、自定义滑点、权限 Hook 或非标准 accounting 的 V4 池。
- **状态码**：`UNSUPPORTED_VARIANT: V4_HOOK_DYNAMIC`
- **处理方式**：在三腿环路枚举阶段立即剔除，不进入报价与候选流。

### 3. Tick 覆盖不完整之 V3 池
- **判定与拒绝**：根据候选输入规模 $amount\_in$ 计算出的动态必要 Tick 区间 $[req\_min, req\_max]$，若缓存的已初始化 Tick 边界未能完全覆盖。
- **状态码**：`INSUFFICIENT_TICKS`
- **处理方式**：显式计算并输出缺失的 tick 跨度，绝对不在缺失区间假设流动性恒定或插值造数。

### 4. 未闭合税率与费用 (Unknown Tax / Dynamic Fee)
- **判定与拒绝**：对于带有转账税、买卖税未知、或带有动态税费合约的代币。
- **状态码**：`UNKNOWN_FEE_OR_TAX`
- **处理方式**：必须留空或标 `UNKNOWN`，直接剔除出有效分母，排除出总裁决。

### 5. 未知 Gas 消耗 (Unknown Execution Gas)
- **判定与拒绝**：无真实预估数据或无离线测试基准确认的复杂路径。
- **状态码**：`UNKNOWN_GAS`
- **处理方式**：直接剔除，严禁填写默认乐观常数（如机械填 150000）。

### 6. 短分叉与孤块状态 (Reorg / Orphan Block)
- **判定与拒绝**：接收到的新头 `parentHash != latest_block_hash` 触发短分叉。
- **状态码**：`REORG_OR_FORK`
- **处理方式**：放弃该孤块上的所有事件，不更新池状态版本，直至主链 Canonical 头部重新对齐。

### 7. 跨区块 Hash 状态混用 (Inconsistent State Hash)
- **判定与拒绝**：三池环路中，任意一个池的状态所绑定的 `block_hash` 与目标 Canonical Hash 不一致。
- **状态码**：`INCONSISTENT_BLOCK_HASH`
- **处理方式**：刚性拦截，判定不合格。

---

## 三、离线 Rust 三腿 Adapter 数据契约对接标准

与离线 Rust `rh-w3leg-shadow` 之间的批处理请求契约格式：
```json
{
  "id": "<block_hash>_<index>",
  "block": 1000,
  "block_hash": "0x1000000000000000000000000000000000000000000000000000000000000001",
  "touched": [
    "0x000000000000000000000000000000000000000a",
    "0x000000000000000000000000000000000000000b",
    "0x000000000000000000000000000000000000000c"
  ],
  "amount_in": "1000000000000000000"
}
```
- 所有候选毛利必须来源于真实 `rh_quote` Rust 引擎计算；
- 若输入状态缺失或未闭合，直接返回 `STATE_UNAVAILABLE`，不可在 Python 侧伪造毛利。
