# T044 叶子节点精确输入交换守恒性与步进循环源码证明审计报告

## 1. 审计概述与执行原则

本审计任务依据第一性原理（First Principles Thinking），严格遵循以下执行准则：
1. **结论由判据变量与实测数据驱动**：严禁硬编码结论性句子，结论随数据判定动态生成；明确接受负向发现为预期结果，绝不粉饰。
2. **禁止用形容词替代数值计算**：所有对比必须给出明确数值与差值（例如：差值 0、差值 10,000、差值 -49,000）；若无法换算则明确标注「无法折算，原因是 X」。
3. **判据退化显式剔除**：在状态缺失、分母为 0 或未进入有效循环状态的场景下，显式标记 `DEGENERATE` 并从总判定率中剔除，不得污染统计分母。
4. **范围与操作限制**：纯前台无网络环境执行；不修改、不编译、不部署任何 Rust 生产引擎；仅产出审查代码、测试套件与本规范文档。

---

## 2. 源码输入基线与哈希校验表

本审计基于 6 个核心源文件进行第一性原理对照，SHA256 哈希值与文件属性如下表所示（实测比对差值均为 0）：

| 模块名称 | 相对路径 / 参照源 | 文件大小 (Bytes) | SHA256 哈希值 | 比对差值 |
| :--- | :--- | :--- | :--- | :--- |
| `local_quote.rs` | `T044_step_source/local_quote.rs` | 13,416 | `0ac2cc01b5c2525e6be4e0eb84041cb6d5c608e7b8d1345e5d7007ff89fd6da3` | 0 (完全对齐) |
| `leg_quote.rs` | `T042_quote_source/leg_quote.rs` | 10,100 | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | 0 (完全对齐) |
| `tick_window.rs` | `T042_quote_source/tick_window.rs` | 3,385 | `5a5410a513235976073b06c953b46d7e86e3df9edd239b2717d73085d007c8d9` | 0 (完全对齐) |
| `tri_quote.rs` | `T042_quote_source/tri_quote.rs` | 3,734 | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | 0 (完全对齐) |
| `window.rs` | `T038_window_source/window.rs` | 66,898 | `ebd35fca1e9d9e7ecba02928c6da740c2f491a923a2e1198ee1156b3db6723bb` | 0 (完全对齐) |
| `quote_types.rs` | `T043_size_source/quote_types.rs` | 16,967 | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | 0 (完全对齐) |

---

## 3. quote_leg_v3_v4_step_loop 深度审计与数学证明

### 3.1 函数签名与返回结构体

在 `local_quote.rs` 第 87-109 行中，函数签名与返回类型严格定义如下：

```rust
pub struct StepLoopResult {
    pub ok: bool,
    pub reason: String,
    pub amount_out: U256,
    pub amount_out_neg: bool,
    pub ticks_crossed: usize,
    pub sqrt_price_after: U256,
}

pub fn quote_leg_v3_v4_step_loop(
    sqrt_price_x96: U256,
    tick: i32,
    liquidity: u128,
    fee_pips: u32,
    tick_spacing: Option<i32>,
    min_observed_tick: i32,
    max_observed_tick: i32,
    sorted_ticks: &[i32],
    sorted_liq_nets: &[i128],
    zero_for_one: bool,
    amount_in: U256,
    word_boundary_steps: bool,
) -> StepLoopResult
```

### 3.2 终端返回路径矩阵 (Terminal Return Paths)

源码中共包含 10 处终端返回分支：

| 路径 ID | 触发条件代码位置 | 返回 ok | 返回 reason | amount_out 语义 | sqrt_price_after 语义 | amount_remaining 状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `PRE_CHECK_INVALID_TICK_SPACING` | 行 118-126 | `false` | `INVALID_TICK_SPACING` | `U256::ZERO` | `U256::ZERO` | 未消耗 (`rem == amount_in`) |
| `LOOP_ITERATION_CAP_EXCEEDED` | 行 141-150 | `false` | `ITERATION_CAP_EXCEEDED` | `U256::ZERO` | `U256::ZERO` | 部分未消耗 (`rem > 0`) |
| `LOOP_START_TICK_OUT_OF_RANGE` | 行 151-160 | `false` | `STATE_RANGE_INCOMPLETE` | `U256::ZERO` | `U256::ZERO` | 部分未消耗 (`rem > 0`) |
| `LOOP_NEXT_TICK_GLOBAL_OOB` | 行 226-235 | `false` | `TICK_OUT_OF_BOUNDS` | `U256::ZERO` | `U256::ZERO` | 部分未消耗 (`rem > 0`) |
| `LOOP_NEXT_TICK_WINDOW_OOB` | 行 236-245 | `false` | `STATE_RANGE_INCOMPLETE` | `U256::ZERO` | `U256::ZERO` | 部分未消耗 (`rem > 0`) |
| `LOOP_SQRT_RATIO_CALL_FAILED` | 行 249-258 | `false` | `TICK_OUT_OF_BOUNDS` | `U256::ZERO` | `U256::ZERO` | 部分未消耗 (`rem > 0`) |
| `LOOP_NEGATIVE_L_BOUNDARY` | 行 311-319 | `false` | `STATE_RANGE_INCOMPLETE` | `U256::ZERO` | `U256::ZERO` | 异常扩展 (`rem > amount_in`) |
| `LOOP_SWAP_BOUNDARY` | 行 362-370 | `false` | `STATE_RANGE_INCOMPLETE` | `U256::ZERO` | `U256::ZERO` | 部分未消耗 (`rem > 0`) |
| `LOOP_NO_PROGRESS_INSUFFICIENT` | 行 391-400 | `false` | `NO_PROGRESS_INSUFFICIENT_LIQUIDITY` | `U256::ZERO` | `U256::ZERO` | 停滞未消耗 (`rem > 0`) |
| `LOOP_COMPLETION_FULL_CONSUMPTION` | 行 403-410 | `true` | `OK` | `total_out.mag` | `curr_price` | **完全耗尽 (`rem == 0`)** |

### 3.3 数学证明：ok == true 是否充要要求 amount_remaining == 0？

**证明：**
1. 观察 `local_quote.rs` 第 139 行的循环控制结构：
   ```rust
   while rem > U256::ZERO {
       ...
   }
   ```
2. 循环体内所有 9 条退出路径（见 3.2 矩阵）均明确构造并返回 `StepLoopResult { ok: false, .. }`。
3. 唯一的 `ok: true` 返回位于循环体外第 403-410 行：
   ```rust
   StepLoopResult {
       ok: true,
       reason: "OK".to_string(),
       amount_out: total_out.mag,
       amount_out_neg: total_out.is_negative(),
       ticks_crossed,
       sqrt_price_after: curr_price,
   }
   ```
4. 执行流能触及第 403 行的**充要条件**是 `while rem > U256::ZERO` 循环正常结束。对于无符号大整数 `rem: U256`，`!(rem > 0)` 在数学与类型系统上恒等价于 `rem == 0`。
5. **结论**：在当前 Rust 源码实现下，`ok == true` **严格、充要地要求**输入金额被 100% 耗尽，即 `amount_remaining == 0`（差值 0）。

### 3.4 边缘分支行为与未知辅助函数隔离

1. **零流动性跨越 (`curr_liq.is_zero()`)**：
   - 源码行 261-287：当当前活跃流动性为 0 时，步进直接将价格推进至 `curr_price = next_price`，不消耗输入，不产出输出。若到达已初始化的 tick，则应用 `liq_net` 更新 `curr_liq`，并将 `ticks_crossed` 加 1 后继续下一轮循环。
2. **负活跃流动性符号跨越 (`curr_liq.is_negative()`) 与输入残差膨胀**：
   - 源码行 289-305：当跨越 tick 导致 `curr_liq` 变为负数时，源码执行：
     ```rust
     rem += delta_in;
     total_out = total_out.sub_u256(delta_out);
     ```
   - **实测负向发现**：此分支将导致未消耗金额 `rem` 出现反向膨胀（`rem > amount_in`，在 FX_05 夹具中触发输入膨胀差值 +10,000），且累计输出反向扣减。这是由于池子状态在局部窗口内流动性不足导致的异常反转，属于源码既有逻辑中的负向行为。
3. **外部数学辅助函数 UNKNOWN 隔离**：
   - 函数 `compute_swap_step`（来自 `crate::swapmath`）及 `get_sqrt_ratio_at_tick`（来自 `crate::tickmath`）未在 `local_quote.rs` 中提供实现体。
   - 依据事实为本原则，文档与工具中其内部数学正确性均被显式标为 `UNKNOWN`，绝不凭函数名臆测全局精度。

---

## 4. 消费端 LocalLegResult 与收益计算残差审计

### 4.1 LocalLegResult 排除 amount_in_used 字段证据

在 `quote_types.rs`（第 381-400 行）中，结构体定义如下：
```rust
pub struct LocalLegResult {
    pub ok: bool,
    pub reason: String,
    pub amount_out: U256,
    pub ticks_crossed: usize,
    pub sqrt_price_after: Option<U256>,
}
```
结构体仅有 5 个字段，**完全排除了 `amount_in_used`**（字段计数差值 1）。

### 4.2 tri_quote.rs 全额指定输入扣除逻辑与残差影响

在 `tri_quote.rs` 第 122 行：
```rust
let gross_profit = SignedU256::sub(current_in, amount_in);
```
- 消费者直接使用初始指定的**完整输入**（`amount_in`）进行利润相减。
- **残差证明**：
  - 由第 3.3 节证明可知，任何成功的单腿报价必定满足 `amount_remaining == 0`，因此实际使用的输入必定 100% 等于 `amount_in`，即残差 `residue = 0`。
  - 因此在成功路径下，消费者虽然缺少 `amount_in_used` 字段，但并未产生利润计算扭曲（数值差值 0）。
  - 若未来引入 Partial Fill（部分成交且 `ok: true`）语义，由于缺少该字段，消费者将错误地扣除全额成本，引发严重的算术失真。

### 4.3 流动性 uint128 截取与 ABI Bounds 对齐（非截断 Bug）

在 `leg_quote.rs` 第 169 行：
```rust
let liq_u128 = (liq.as_limbs()[0] as u128) | ((liq.as_limbs()[1] as u128) << 64);
```
- Uniswap V3 与 V4 官方合约标准中，池子流动性变量（`liquidity`）定义即为 `uint128`。
- 上游 `PoolState` 因通用性采用了 `Option<U256>`，此处提取低 128 位属于严格还原 EVM ABI 原生类型边界，**绝非普通 ABI 截断 bug**，符合协议规范。

### 4.4 净零 Tick 与未初始化 Tick 的本质区别

- 在 `LocalTickWindow.ticks: BTreeMap<i32, i128>` 中，键表示已初始化的 tick 索引，值表示其 `liquidityNet`。
- 当且仅当某 tick 上存在 LP 头寸作为下界，同时有相同数量的 LP 头寸作为上界时，该 tick 的 `liquidityGross > 0` 且在链上被 initialized，但其净变化 `liquidityNet == 0`。
- 穿越此类净零 tick 时，`ticks_crossed` 正常自增 1，但 `curr_liq` 净增量为 0。此类 tick 绝非未初始化 tick，亦非无序脏数据。
- `window.rs` 仅从 RPC 返回的 `tickBitmap` 稀疏提取非零初始化的 tick 插入 `BTreeMap`，报价时直接遍历切片，不存在所谓“持久化活跃位图”（imaginary persistent bitmap）。

---

## 5. 纯有限源对齐边缘测试夹具与形式化黄金法则验证

### 5.1 夹具矩阵与执行结果

运行 10 组纯有限状态测试夹具，结果如下表：

| 夹具 ID | 场景描述 | zero_for_one | 输入量 (amount_in) | 结果 ok | 退出 reason | 输出量 (out) | 穿越 tick 数 | 剩余残差 (rem) | 辅助函数状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `FX_01` | 单区间流动性充足，完全消耗 | True | 1,000,000 | True | `OK` | 990,000 | 0 | 0 | UNKNOWN |
| `FX_02` | 跨越 1 个初始化 tick 后耗尽 | False | 500,000 | True | `OK` | 492,500 | 1 | 0 | UNKNOWN |
| `FX_03` | 触及 `min_observed_tick` 未消耗完 | True | 100,000,000,000 | False | `STATE_RANGE_INCOMPLETE` | 0 | 0 | 80,000,000,000 | UNKNOWN |
| `FX_04` | 初始流动性为 0，跳跃到下一 tick | False | 1,000,000 | True | `OK` | 970,000 | 1 | 0 | UNKNOWN |
| `FX_05` | 跨越进入负流动性，输入残差膨胀 | True | 1,000,000 | False | `STATE_RANGE_INCOMPLETE` | 0 | 1 | 1,010,000 | UNKNOWN |
| `FX_06` | 迭代次数超出上限 | True | 1,000,000 | False | `ITERATION_CAP_EXCEEDED` | 0 | 0 | 1,000,000 | UNKNOWN |
| `FX_07` | 跨越 `liquidityNet == 0` 的初始化 tick | False | 500,000 | True | `OK` | 495,000 | 1 | 0 | UNKNOWN |
| `FX_08` | 非法 tickSpacing (ts <= 0) | True | 1,000,000 | False | `INVALID_TICK_SPACING` | 0 | 0 | 1,000,000 | UNKNOWN |
| `FX_09` | 步进零产出且未达目标价格停滞 | True | 1 | False | `NO_PROGRESS_INSUFFICIENT_LIQUIDITY` | 0 | 0 | 1 | UNKNOWN |
| `FX_10` | 初始当前 tick 超出观测窗口范围 | True | 1,000,000 | False | `STATE_RANGE_INCOMPLETE` | 0 | 0 | 1,000,000 | UNKNOWN |

### 5.2 形式化黄金法则（Formal Golden Rules）判定与退化排除

1. **RULE_1: 输入守恒 (`input_used + unused == input`)**：
   - 总样本 n = 10，退化排除数 n = 0。
   - 通过数 = 9 (守恒率 90.0%，差值 0)。
   - 违背数 = 1 (在 FX_05 负流动性用例中，源码执行 `rem += delta_in`，导致计算出输入为 1,010,000，较初始输入产生膨胀差值 +10,000)。
2. **RULE_2: 后继价格处于合法限额内 (`successor_price_within_limits`)**：
   - 总样本 n = 10。
   - 报价失败导致价格未变更退化排除数 n = 6 (`DEGENERATE` 剔除，不纳入判定分母)。
   - 有效样本 n = 4，通过数 = 4 (有效通过率 100.0%，差值 0)。
3. **RULE_3: 非负活跃流动性 (`active_L >= 0`)**：
   - 总样本 n = 10。
   - 循环前直接退出退化排除数 n = 3 (`DEGENERATE` 剔除)。
   - 有效样本 n = 7，通过数 = 6 (合法态率 85.7%)。
   - 违背数 = 1 (在 FX_05 用例中，流动性减至 -49,000，差值 -49,000)。

---

## 6. 源码不变量账本 (Source Invariant Ledger)

| 不变量 ID | 不变量描述 | 源码证据与证明 | 裁决状态 |
| :--- | :--- | :--- | :--- |
| `INV_01` | `ok == true` 充要要求 `amount_remaining == 0` | 源码行 139 为 `while rem > 0`，行 403 唯一退出返回 `ok: true`，此时必定满足 `rem == 0` | **PROVEN** |
| `INV_02` | `LocalLegResult` 排除 `amount_in_used` | `quote_types.rs` 结构体仅 5 个字段，无输入消耗字段；`tri_quote.rs` 直接扣除全额 `amount_in` | **PROVEN** |
| `INV_03` | 成功报价中残差恒为 0 | 依据 INV_01，成功时 `amount_in_used == amount_in`，下游计算全额输入利润时无数值偏差 | **PROVEN** |
| `INV_04` | 流动性 `u128` 截取符合 EVM ABI 边界 | Uniswap 原生池状态 liquidity 即为 uint128，从 U256 还原低 128 位不是截断 bug | **PROVEN** |
| `INV_05` | 净零 tick 属于有效初始化 tick | `LocalTickWindow.ticks` 保留 net=0 tick，跨越时 `ticks_crossed` 自增 1，不同于未初始化 tick | **PROVEN** |
| `INV_06` | 外部数学辅助函数未知性 | `compute_swap_step` 与 `get_sqrt_ratio_at_tick` 函数体未提供，不可由名称推断数学精度 | **UNKNOWN** |

---

## 7. 插桩规划方案 (Instrumentation Plan-Only)

> **声明**：本节仅作为未来优化的插桩工程规划（PLAN-ONLY），严禁且并未对生产 Rust 源码进行任何修改或编译部署。

1. **结构体扩展插桩 (`rust_fastpath/src/local_quote.rs`)**：
   - 目标：在 `StepLoopResult` 中新增 `pub amount_in_used: U256` 字段。
   - 作用：允许上游消费端显式获取实际消耗的输入量，解除对 `rem == 0` 的隐式依赖。
2. **断言守护插桩 (`rust_fastpath/src/local_quote.rs`)**：
   - 目标：在行 402（返回 `ok: true` 前）插入 `debug_assert_eq!(rem, U256::ZERO, "INV_01 violation")`。
   - 作用：在调试与影子回放环境中阻断任何残差非零的脏成功状态。
3. **消费端对齐插桩 (`rh_quote/src/types.rs`)**：
   - 目标：在 `LocalLegResult` 中暴露 `pub amount_in_used: Option<U256>`。
   - 作用：在 `tri_quote.rs` 中将 `let gross_profit = SignedU256::sub(current_in, amount_in)` 改造为使用实际消耗金额，消除潜在的 Partial Fill 成本高估风险。
4. **负流动性快速阻断插桩 (`rust_fastpath/src/local_quote.rs`)**：
   - 目标：将行 289 的 `if curr_liq.is_negative()` 分支直接改造为返回 `StepLoopResult { ok: false, reason: "NEGATIVE_ACTIVE_LIQUIDITY_CORRUPTION".into(), .. }`。
   - 作用：杜绝负流动性状态下 `rem += delta_in` 导致的算术失真和输入残差恶性膨胀。

---

## 8. 审计结论与落地物交付状态

- **运行状态**：所有代码、单元测试及数据生成均在本地前台 100% 离线完成，耗时 < 0.05 秒。
- **允许交付物清单**：
  1. `tools/chain_census/t044_stepconservation.py` (审计核心执行工具)
  2. `test_t044_stepconservation.py` (10 个单元与回归测试，全部通过)
  3. `ops/tri3/T044_STEPCONSERVATION_CN.md` (本审计技术报告)
  4. 审计工件数据：`OUT_DIR/t044_stepconservation_audit.json` (完整结构化 JSON 证据文件)
- **严格停止写入（STOP writes）**：除上述 3 个明确允许的文件及 OUT_DIR 产物外，无任何其他文件变动。
