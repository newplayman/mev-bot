# T048 手续费数学与取整语义契约分析 (compute_swap_step)

本分析基于第一性原理，对 `compute_swap_step` 的手续费计算、取整方向、账本扣除契约、边界行为及调用方链路进行严格的源码级度量与独立有界整数模拟。

> **边界与范围声明 (Scope & Assumptions)**：
> 1. 本分析基于独立 Python 有界整数模型对提供的 Rust 源码进行静态扫描与离线计算。
> 2. `ruint::aliases::{U256, U512}` 在大整数转换时的溢出语义（如 `U256::from(U512)` 当数值超过 $2^{256}-1$ 时）在缺少完整 crate 编译环境下无法外推，模型显式设定有界域假设并拒绝域外溢出，严禁静默等价假设。
> 3. 本测试仅为有限台账用例集（标准用例 $n=16$ 及 7 项边界/恶意集合）的离线整数演算，非全局全输入空间形式化证明，亦非真实 EVM / 链上运行实测；有限 fixture 表现绝不代表链上真实成交或期望收益（EV）。
> 4. 若源码文件发生任何哈希不匹配或文件缺失，分析框架实行**闭锁拒认（Fail-Closed）**，直接中止并裁定不合规，严禁在校验失效时得出守恒结论。

---

## 1. 源码锚点与文件 SHA256 完整性 (Task 1)

所有源码均来源于提供的归档文件，无任何网络拉取或外部环境修改：

| 文件名 | 物理路径 | 期望 SHA256 | 实际计算 SHA256 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| `swapmath.rs` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T048_math_source/swapmath.rs` | `6a967d30e389b56c5907e87898891435e80b4bbfae8911b88bed458118c54545` | `6a967d30e389b56c5907e87898891435e80b4bbfae8911b88bed458118c54545` | 吻合 (MATCH) |
| `tickmath.rs` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T048_math_source/tickmath.rs` | `6c3d13f20c208951ff1853712c140e6356a2b85934c545059ace9f5acd791e6b` | `6c3d13f20c208951ff1853712c140e6356a2b85934c545059ace9f5acd791e6b` | 吻合 (MATCH) |
| `local_quote.rs` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T044_step_source/local_quote.rs` | `0ac2cc01b5c2525e6be4e0eb84041cb6d5c608e7b8d1345e5d7007ff89fd6da3` | `0ac2cc01b5c2525e6be4e0eb84041cb6d5c608e7b8d1345e5d7007ff89fd6da3` | 吻合 (MATCH) |
| `leg_quote.rs` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T042_quote_source/leg_quote.rs` | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | 吻合 (MATCH) |
| `tri_quote.rs` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T042_quote_source/tri_quote.rs` | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | 吻合 (MATCH) |

### 显式缺失依赖识别 (Narrow Missing Dependencies)
1. **`ruint::aliases::{U256, U512}`**：
   - 状态：`UNCOMPILED_EXTERNAL_CRATE`。
   - 影响：`U256::from(U512)` 转换时若数值超过 $2^{256}-1$ 的溢出语义（panic 还是截断）未在源码中内嵌定义。Python 整数模型建立显式有界假设：仅允许 $[0, 2^{256}-1]$ 范围内映射，超出即报错 `U256CastOverflowError`，绝不在模型内静默取模掩码。
2. **`cargo_toolchain` / 编译配置**：
   - 状态：`OMITTED_BY_POLICY`。
   - 影响：Rust 中无符号整数减法下溢（如 $\text{fee\_pips} > 1{,}000{,}000$ 时的 `1_000_000u64 - fee_pips as u64`）在 debug 模式下触发 panic，而在 release 模式且 `overflow-checks = false` 时会发生环绕回绕（wrap）。在缺少 `Cargo.toml` 编译配置时，该行为标记为 `UNKNOWN_OVERFLOW_SETTING`，不武断断言线上必然 panic。

---

## 2. compute_swap_step 函数语义与实际源码度量 (Task 1 & Task 4)

源码度量模式：`MEASURED_SOURCE_EXTRACTION`（直接由源码解析提取，非硬编码口径）：

```rust
// swapmath.rs 第 102-154 行
pub fn compute_swap_step(
    sqrt_price_current: U256,
    sqrt_price_target: U256,
    liquidity: u128,
    amount_remaining: U256,
    fee_pips: u32,
    zero_for_one: bool,
) -> (U256, U256, U256, U256)
```

### 返回元组与分支度量
- 返回元组项数（Arity）：**4**，格式为 `(sqrt_price_next, amount_in_used, amount_out, fee_amount)`。
- 源码返回分支数：**2**。

#### 分支 1：目标价格达成 (`amount_remaining_less_fee >= amount_in_to_target`)
- 源码片段（swapmath.rs 第 121-137 行）：
  ```rust
  let den = 1_000_000u64 - fee_pips as u64;
  let num: U512 = U512::from(amount_in_to_target) * U512::from(fee_pips);
  let fee_amount: U512 = if num > U512::ZERO {
      (num + U512::from(den - 1)) / U512::from(den)
  } else {
      U512::ZERO
  };
  let fee_amount: U256 = U256::from(fee_amount);
  let amount_in_used = (amount_in_to_target + fee_amount).min(amount_remaining);
  (sqrt_price_next, amount_in_used, amount_out, fee_amount)
  ```
- **核心事实**：`amount_in_used` **显式包含手续费**（`amount_in_to_target + fee_amount`）。

#### 分支 2：目标价格未达成 (`amount_remaining_less_fee < amount_in_to_target`)
- 源码片段（swapmath.rs 第 138-153 行）：
  ```rust
  let sqrt_price_next = get_next_sqrt_price_from_input(...);
  ...
  let amount_in_used = amount_remaining;
  let fee_amount = amount_remaining - amount_remaining_less_fee;
  (sqrt_price_next, amount_in_used, amount_out, fee_amount)
  ```
- **核心事实**：`amount_in_used` **显式包含手续费**（直接耗尽当前剩余的全部输入 `amount_remaining`，手续费已含在其中）。

### 调用方 `local_quote.rs` 与 `tri_quote.rs` 契约链路
1. **调用方对 `_fee_amount` 的使用（local_quote.rs 第 345-353 行）**：
   ```rust
   let (sqrt_price_next, amount_in_used, amount_out, _fee_amount) = compute_swap_step(...);
   rem -= amount_in_used;
   total_out = total_out.add_u256(amount_out);
   ```
   - 提取度量显示：`_fee_amount` 在绑定后被下划线前缀忽略，在后续代码中的显式引用次数为 **0**。
   - 调用方账本扣减仅执行 `rem -= amount_in_used`。因为 `amount_in_used` 已经包含了手续费，忽略 `_fee_amount` 恰好保证输入账本不被二次扣费。
2. **三腿循环报价消费端（tri_quote.rs 第 104-114 行）**：
   ```rust
   if !leg_res.ok || leg_res.amount_out == U256::ZERO {
       return Err(QuoteError {
           leg: i,
           pool: pool_id,
           reason: if !leg_res.ok {
               leg_res.reason
           } else {
               "ZERO_AMOUNT_OUT".to_string()
           },
       });
   }
   ```
   若单腿产出为 0，消费端直接返回 `QuoteError { reason: "ZERO_AMOUNT_OUT" }` 拦截。

---

## 3. 手续费边界行为与真实源码语义剖析 (Task 1 & Task 2)

针对费率边界，真实 Rust 源码存在客观确凿的数学逻辑：

1. **合法区间 $0 \le \text{fee\_pips} < 1{,}000{,}000$**：
   - 覆盖费率：0（零费率）、100（1 bps）、3000（30 bps）、999999（99.9999% 极限值）。
   - 两个分支均正常运行，手续费向上取整或按比例全额切分。
2. **极值边界 $\text{fee\_pips} = 1{,}000{,}000$（严格按源码执行，并无人工 Guard）**：
   - 源码 `compute_swap_step` **本身没有任何人工防御性 guard（无 fee >= 1m 检查）**。
   - 计算：`amount_remaining_less_fee = (amount_remaining * 0) / 1_000_000 = 0`。
   - **子情况 A（$\text{amount\_in\_to\_target} > 0$）**：
     - `amount_remaining_less_fee < amount_in_to_target`（$0 < \text{target}$），必然进入**分支 2**；
     - `amount_in_used = amount_remaining`，`fee_amount = amount_remaining`；
     - `amount_remaining_less_fee = 0` 传入 `get_next_sqrt_price_from_input`，价格无位移，计算得 $\text{amount\_out} = 0$；
     - **消费端真实行为**：`local_quote.rs` 扣光输入并产出 0 输出；`tri_quote.rs` 捕获 `amount_out == U256::ZERO` 并报出 `ZERO_AMOUNT_OUT`。**绝无除零 Panic**。
   - **子情况 B（$\text{amount\_in\_to\_target} == 0$，即当前价格已等于目标价格）**：
     - `amount_remaining_less_fee >= amount_in_to_target`（$0 \ge 0$），进入**分支 1**；
     - `num = 0 * 1_000_000 = 0`；
     - 关键源码：`if num > U512::ZERO { ... / den } else { U512::ZERO }`。由于 `num == 0`，**直接进入 else 分支返回 ZERO，根本不执行除以 `den` 的运算**！
     - 因此 $\text{fee\_amount} = 0$、$\text{amount\_in\_used} = 0$、$\text{amount\_out} = 0$，**同样不会发生除零 Panic**。
3. **超界费率 $\text{fee\_pips} > 1{,}000{,}000$**：
   - 源码计算 `1_000_000u64 - fee_pips as u64`。由于 `fee_pips: u32` 强转为 `u64`，将引发无符号整数下溢。
   - 在未提供 Cargo 构建标志的前提下，标记为 `UNKNOWN_OVERFLOW_SETTING`（debug 下 panic，release 下回绕 wrap）。模型对此显式抛出 `RustUnderflowUnknownError` 隔离，不伪称线上必然 panic。

---

## 4. 独立整数台账测试与分歧实现对比 (Task 2 & Task 3)

使用纯 Python 整数逻辑（无浮点数、无外部网络、无 Cargo 依赖）对 16 个标准测试场景及 7 个边界/异常场景进行数值检验：

### 模式定义与测试结果（标准测试集 $n=16$）
1. **Canonical 契约（源码正统实现）**：
   - 账本扣减：`rem -= amount_in_used`。
   - 样本数：$n = 16$（覆盖 4 种费率 $\times$ 2 种方向 $\times$ 2 种目标达成状态）。
   - 守恒差值：$\Delta = \text{rem\_before} - (\text{rem\_after} + \text{amount\_in\_used}) = 0$。
   - 破缺数：$0$。
   - 判据：`MODEL_VERIFIED_ON_FINITE_FIXTURES`（在有限测试集上验证守恒）。
2. **Double Charged 分歧（重复扣除手续费）**：
   - 假定调用方误认为 `amount_in_used` 未含手续费，额外执行 `rem -= _fee_amount`。
   - 结果：在有效费率测试中，产生超额扣除破缺，累计偏差 $|\Delta| = 5{,}999{,}996$。
3. **Omitted Fee 分歧（手续费漏扣）**：
   - 假定调用方误从 `amount_in_used` 中减去 `fee_amount`。
   - 结果：产生严重未扣除破缺，累计偏差 $|\Delta| = 1{,}026{,}314{,}766{,}348{,}748{,}584{,}408{,}142{,}763{,}581$。

### 边界与恶意测试用例清单（通过率 7/7，100%）
1. `EXACT_1M_TARGET_IN_POSITIVE`：$\text{fee} = 10^6$ 且 $\text{targetin} > 0 \implies \text{in\_used} = 5000, \text{fee} = 5000, \text{out} = 0$，触发 `ZERO_AMOUNT_OUT`。通过。
2. `EXACT_1M_TARGET_IN_ZERO`：$\text{fee} = 10^6$ 且 $\text{targetin} = 0 \implies \text{in\_used} = 0, \text{fee} = 0, \text{out} = 0$，规避除零。通过。
3. `FEE_GREATER_THAN_1M_UNDERFLOW`：$\text{fee} = 1{,}000{,}001 \implies$ 识别 Rust u64 减法下溢（未知编译配置）。通过。
4. `MALICIOUS_BOOL_AS_INT`：布尔值传参拦截（`OutOfDomainInputError`）。通过。
5. `MALICIOUS_NEGATIVE_FEE`：负数费率拦截（`OutOfDomainInputError`）。通过。
6. `MALICIOUS_EXCEEDS_U256`：输入超过 $2^{256}-1$ 拦截（`OutOfDomainInputError`）。通过。
7. `ZERO_LIQUIDITY_STEP`：零流动性单步运算通过。

### 负流动性隔离分析 (Negative Signed Liquidity Path)
在 `local_quote.rs` 第 289-341 行，当 `curr_liq.is_negative()` 为真时，执行独立的流动性处理逻辑，直接反向调用 `get_amount0_delta` 与 `get_amount1_delta`，**并不进入 `compute_swap_step`**。该分支在架构上与单步手续费计算完全解耦，独立流转。

---

## 5. 源码分支与度量台账 (Task 4)

| 统计指标项 | 度量值 | 提取口径 | 说明 |
| :--- | :--- | :--- | :--- |
| `compute_swap_step` 返回分支数 | 2 | `MEASURED_SOURCE_EXTRACTION` | 分支 1：Target Reached；分支 2：Target Not Reached |
| `compute_swap_step` 返回元组项数 | 4 | `MEASURED_SOURCE_EXTRACTION` | `(sqrt_price_next, amount_in_used, amount_out, fee_amount)` |
| `local_quote` 忽略 `_fee_amount` 引用数 | 0 | `MEASURED_SOURCE_EXTRACTION` | 绑定第 4 项后后续引用数为 0 |
| 负流动性独立处理分支数 | 1 | `MEASURED_SOURCE_EXTRACTION` | `local_quote.rs` 第 289-341 行独立反向分支 |
| 零流动性处理分支数 | 1 | `MEASURED_SOURCE_EXTRACTION` | `local_quote.rs` 第 261-287 行 |
| 无进展守卫（No-Progress Guard） | 1 | `MEASURED_SOURCE_EXTRACTION` | `local_quote.rs` 第 391-400 行防御分支 |
| Canonical 守恒测试总数 | 16 | 运行统计 | 覆盖 4 费率 $\times$ 2 方向 $\times$ 2 达成状态 |
| Canonical 守恒通过数 | 16 | 运行统计 | 守恒差值 $\Delta = 0$ |
| 边界与恶意测试通过数 | 7 / 7 | 运行统计 | 覆盖 1m、>1m、类型校验、溢出等 |
| 退化标记 (Degenerate) | False | 运行时判据 | 样本有效，无除以 0 退化 |
| 文件哈希完整性校验 | 5 / 5 MATCH | SHA256 比对 | 全部 5 个源文件哈希完全吻合 |

---

## 6. 最终结论

1. `compute_swap_step` 返回的 `amount_in_used` 在**所有分支（Target Reached 与 Target Not Reached）中均已显式包含手续费**。
2. 调用方 `local_quote.rs` 忽略 `_fee_amount` 并直接执行 `rem -= amount_in_used` 是契约相符的实现，在离线有限整数台账测试（$n=16$）中守恒差值均为 0（$\Delta = 0$）。
3. 真实源码中对于 $\text{fee} = 1{,}000{,}000$ 并不存在硬编码 Guard，代码依靠数学路径在 $\text{targetin} > 0$ 时产生 0 输出（由消费端 `tri_quote.rs` 拦截为 `ZERO_AMOUNT_OUT`），在 $\text{targetin} == 0$ 时通过条件规避除零；对于 $\text{fee} > 1{,}000{,}000$，属于 Rust u64 减法下溢，线上行为取决于编译器 overflow 设置。
4. 机器可读 JSON 报告已持久化写入：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T048_feemath/census_t048_feemath.json`。
