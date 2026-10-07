# T048 手续费数学与取整语义契约分析 (compute_swap_step)

本报告立足于第一性原理，对 `compute_swap_step` 的手续费计算、取整方向、账本扣除契约及调用方边界进行了严格的离线静态与整数模拟分析。

---

## 1. 源码锚点与文件 SHA256 完整性 (Task 1)

所有源码均来源于提供的归档文件，无任何网络拉取或外部环境修改：

| 文件名 | 物理路径 | 期望 SHA256 | 实际计算 SHA256 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| `swapmath.rs` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T048_math_source/swapmath.rs` | `6a967d30e389b56c5907e87898891435e80b4bbfae8911b88bed458118c54545` | `6a967d30e389b56c5907e87898891435e80b4bbfae8911b88bed458118c54545` | 吻合 |
| `tickmath.rs` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T048_math_source/tickmath.rs` | `6c3d13f20c208951ff1853712c140e6356a2b85934c545059ace9f5acd791e6b` | `6c3d13f20c208951ff1853712c140e6356a2b85934c545059ace9f5acd791e6b` | 吻合 |
| `local_quote.rs` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T044_step_source/local_quote.rs` | `0ac2cc01b5c2525e6be4e0eb84041cb6d5c608e7b8d1345e5d7007ff89fd6da3` | `0ac2cc01b5c2525e6be4e0eb84041cb6d5c608e7b8d1345e5d7007ff89fd6da3` | 吻合 |
| `leg_quote.rs` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T042_quote_source/leg_quote.rs` | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | 吻合 |
| `tri_quote.rs` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T042_quote_source/tri_quote.rs` | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | 吻合 |

### 显式缺失依赖识别 (Narrow Missing Dependencies)
1. **`ruint::aliases::{U256, U512}`**：Rust 外部大整数库。在未执行 `cargo build` 的纯离线评估环境下，512 位溢出与算术语义通过 Python 内置任意精度整数（`int`）做数学同构映射，任何超出 U512 的未知边界标记为 `UNKNOWN`。
2. **`cargo` 编译工具链**：受执行环境约束，纯离线静态解析，不发起编译过程。

---

## 2. compute_swap_step 函数语义与返回分支分析 (Task 1 & Task 3)

### 函数签名与返回元组
```rust
pub fn compute_swap_step(
    sqrt_price_current: U256,
    sqrt_price_target: U256,
    liquidity: u128,
    amount_remaining: U256,
    fee_pips: u32,
    zero_for_one: bool,
) -> (U256, U256, U256, U256)
```
函数严格返回 4 元组：`(sqrt_price_next, amount_in_used, amount_out, fee_amount)`。

### 源码返回分支计数（共 2 个分支）
源码内分支数精确为 2：

1. **分支 1：目标价格达成 (`amount_remaining_less_fee >= amount_in_to_target`)**：
   - `sqrt_price_next = sqrt_price_target`
   - 手续费向上取整计算：
     $$\text{fee\_amount} = \left\lceil \frac{\text{amount\_in\_to\_target} \times \text{fee\_pips}}{1{,}000{,}000 - \text{fee\_pips}} \right\rceil$$
   - 消耗输入金额：
     $$\text{amount\_in\_used} = \min(\text{amount\_in\_to\_target} + \text{fee\_amount},\ \text{amount\_remaining})$$
   - **事实裁决**：`amount_in_used` **显式包含手续费**（`amount_in_to_target + fee_amount`）。

2. **分支 2：目标价格未达成 (`amount_remaining_less_fee < amount_in_to_target`)**：
   - `sqrt_price_next = get_next_sqrt_price_from_input(...)`（通过预扣费后的 `amount_remaining_less_fee` 计算）
   - 消耗输入金额：
     $$\text{amount\_in\_used} = \text{amount\_remaining}$$
   - 手续费金额：
     $$\text{fee\_amount} = \text{amount\_remaining} - \text{amount\_remaining\_less\_fee}$$
   - **事实裁决**：`amount_in_used` **显式包含手续费**（直接耗尽当前剩余的全部输入 `amount_remaining`）。

### 调用方 `local_quote.rs` 对 `_fee_amount` 的使用分析
在 `local_quote.rs` 第 345-354 行：
```rust
let (sqrt_price_next, amount_in_used, amount_out, _fee_amount) = compute_swap_step(
    curr_price,
    next_price,
    pos_liq,
    rem,
    fee_pips,
    zero_for_one,
);
rem -= amount_in_used;
total_out = total_out.add_u256(amount_out);
```
- 调用方将第 4 项绑定为带下划线的 `_fee_amount`，在后续代码中**完全未使用**。
- 账本扣除仅执行 `rem -= amount_in_used`。
- **因果关系证明**：因为 `amount_in_used` 已经包含了手续费，所以调用方直接扣减 `amount_in_used` 使得输入总账本完全守恒。忽略 `_fee_amount` 是正确的实现契约。

---

## 3. 手续费率范围、约束与异常行为分析 (Task 1 & Task 2)

1. **合法费率区间**：$0 \le \text{fee\_pips} < 1{,}000{,}000$。
   - 费率测试覆盖：0（零费率）、100（1 bps）、3000（30 bps）、999999（99.9999% 极限值）。
2. **非法费率区间**：$\text{fee\_pips} \ge 1{,}000{,}000$。
   - 当 $\text{fee\_pips} = 1{,}000{,}000$ 时，分支 1 中分母 $\text{den} = 1{,}000{,}000 - \text{fee\_pips} = 0$，将引发除以 0 致命崩溃（Panic）；
   - 当 $\text{fee\_pips} > 1{,}000{,}000$ 时，无符号整数减法发生下溢 Panic。
   - 在测试用例中对 $\text{fee\_pips} \in \{1{,}000{,}000,\ 1{,}000{,}001\}$ 执行严格拦截，拒收通过率为 100%（2/2）。
3. **No-Progress 防御守卫**：
   - 在 `local_quote.rs` 第 391-400 行：若 `amount_in_used == 0 && amount_out == 0`，返回 `NO_PROGRESS_INSUFFICIENT_LIQUIDITY`。
   - 这是典型的状态步进守卫，非代码逻辑缺陷，严禁草率定性为 bug。

---

## 4. 独立整数有限 Helper 与分歧实现测试台账 (Task 2 & Task 3)

使用纯 Python 整数逻辑（拒绝浮点数近似，不伪造 EVM 等价性，不将有限 fixture 利润标为 fills/EV）对以下三种调用方账本模式进行量化比对：

### 模式定义与测试结果
1. **Canonical 契约（源码正统实现）**：
   - 账本扣减：`rem -= amount_in_used`。
   - 守恒测试样本数：$n = 16$。
   - 守恒破缺数：$0$。守恒差值 $\Delta = 0$。
   - 判据裁决：`VERIFIED_CONSERVED`。
2. **Double Charged 分歧（重复扣除手续费）**：
   - 假设调用方误认为 `amount_in_used` 不包含手续费，额外执行 `rem -= _fee_amount`。
   - 测试结果：在 16 个有效费率测试场景中，产生超额扣除，累计守恒偏差 $|\Delta| = 5{,}999{,}996$。
3. **Omitted Fee 分歧（手续费漏扣）**：
   - 假设调用方仅扣除扣费后的净输入 `amount_in_to_target`。
   - 测试结果：产生严重未扣除偏差，累计守恒偏差 $|\Delta| = 1{,}026{,}314{,}766{,}348{,}748{,}584{,}408{,}142{,}763{,}581$。

### 负流动性隔离分析 (Negative Signed Liquidity Path)
在 `local_quote.rs` 第 289-341 行，当 `curr_liq.is_negative()` 为真时，执行独立的流动性处理逻辑，直接反向调用 `get_amount0_delta` 与 `get_amount1_delta`，**并不进入 `compute_swap_step`**。该分支在架构上与单步手续费计算完全解耦，独立流转。

---

## 5. 源码分支与关键计数台账 (Task 4)

| 统计指标项 | 统计值 | 说明 |
| :--- | :--- | :--- |
| `compute_swap_step` 返回分支数 | 2 | 分支 1：Target Reached；分支 2：Target Not Reached |
| `compute_swap_step` 返回元组项数 | 4 | `(sqrt_price_next, amount_in_used, amount_out, fee_amount)` |
| `local_quote` 忽略 `_fee_amount` 引用数 | 0 | 调用方忽略第 4 项返回值，无任何显式引用 |
| 负流动性独立处理分支数 | 1 | `local_quote.rs` 289-341 行独立反向分支 |
| 零流动性跳过分支数 | 1 | `local_quote.rs` 261-287 行 |
| 无进展守卫（No-Progress Guard） | 1 | `local_quote.rs` 391-400 行防御分支 |
| Canonical 守恒场景测试总数 | 16 | 覆盖 4 种费率 $\times$ 2 种方向 $\times$ 2 种目标达成状态 |
| Canonical 守恒通过数 | 16 | 守恒差值均为 0 |
| 退化标记 (Degenerate) | False | 样本 $n=16 > 0$，无除以 0 退化 |
| 非法费率拒收检验数 | 2 | 1_000_000 与 1_000_001 均正常拦截 |

---

## 6. 结论

1. `compute_swap_step` 返回的 `amount_in_used` 在**所有分支（Target Reached 与 Target Not Reached）中均已包含手续费**。
2. 调用方 `local_quote.rs` 忽略 `_fee_amount` 并直接执行 `rem -= amount_in_used` 是准确无误的，且在离线整数台账测试中证明了输入总量的守恒差值为 0（$\Delta = 0$）。
3. 任何在外部再次扣除 `_fee_amount` 的改动都会造成重复扣费（Double Charged）；而若从 `amount_in_used` 中剔除手续费则会导致漏扣（Omitted）。
4. 完整的机器可读报告已生成至 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T048_feemath/census_t048_feemath.json`。
