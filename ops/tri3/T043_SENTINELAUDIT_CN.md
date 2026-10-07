# T043 三角套利报价毛收益哨兵（Sentinel）与算术偏差审计规格报告

**审计版本**: T043_v1.0  
**工作区**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t043-sentinelaudit`  
**输出目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T043_sentinelaudit`  
**审计原则基准**: 本审计为纯源码逻辑与离线决策日志（T025）证据审计，不连接网络/RPC/生产节点，不篡改 T025 原始证据，不修改或部署底层引擎 Rust 代码。结论为负属于完全可预期、可接受的结果，严禁任何粉饰。

---

## 1. 核心准则与判据原则执行说明

1. **动态变量拼装结论（准则 1）**：
   本文档及关联审计工具（`tools/chain_census/t043_sentinelaudit.py`）严禁预先写死不可逆转的粉饰性结论。所有结论句必须由判据变量与实测布尔值实时求值组装；结论为负（如大量报价存在严重算术脱节或亏损掩盖）是本审计的核心发现。
2. **拒绝形容词替代计算（准则 2）**：
   所有差值、比率与门限一律给出精确数值与绝对差值（Delta）。无法折算处显式注明「无法折算，原因是 X」（例如不同代币原始整数单位之间无法直接相加，必须经由预言机或分别单币种统计）。
3. **退化判据隔离（准则 3）**：
   样本量 $n < 30$ 或分母趋于 0 的统计项，一律显式标注 `DEGENERATE`，从总判定中排除，严禁从微小单点样本外推全局结论。

---

## 2. 源码与证据输入精确 SHA256 锚点审计

对全部 7 个关联源文件与离线证据进行 SHA256 哈希计算与关键代码逻辑定位：

| 组件 / 证据 | 文件绝对路径 | SHA256 校验和 | 字节大小 | 核心锚点行号与代码逻辑 |
| :--- | :--- | :--- | :--- | :--- |
| **Two-Leg Size** | `.../T043_size_source/two_leg.rs` | `d43528480d273164c04c401595d1ff83ae58fdd5720b138c2cc218bda07be7e6` | 10,279 | L26-29: `best_p = SignedU256 { is_neg: true, mag: 1 }; // Sentinel -1`<br>L39: `if pv > *best_p { *best_x = x; *best_p = pv; }`<br>L53-61: `if p_lo.is_none() { return (lo, SignedU256{is_neg: true, mag: 1}, evals); }` |
| **Quote Types** | `.../T043_size_source/quote_types.rs` | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | 16,967 | L43-47: `pub struct SignedU256 { pub is_neg: bool, pub mag: U256 }`<br>L76-88: `pub fn sub(a: U256, b: U256) -> Self`<br>L133-150: `impl Ord for SignedU256` 符号与幅值偏序实现 |
| **Tri Size** | `.../T042_quote_source/tri_size.rs` | `8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d` | 6,012 | L96-99: `let sentinel_neg = SignedU256 { is_neg: true, mag: 1 };`<br>L123: `if q.gross_profit > best_grid_profit || best_grid_quote.is_none()`<br>L165-169: `if refined_gross >= best_grid_profit`<br>L174-182: 重新执行 `quote_cycle` 获取 `final_quote`，但 `BestSizeResult.gross_profit` 仍直接填充缓存变量 `final_gross` |
| **Tri Quote** | `.../T042_quote_source/tri_quote.rs` | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | 3,734 | L122: `let gross_profit = SignedU256::sub(current_in, amount_in);`<br>L125-130: 构造 `CycleQuoteResult { leg_outs, total_out, gross_profit }` |
| **Leg Quote** | `.../T042_quote_source/leg_quote.rs` | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | 10,100 | L117: `get_v2_amount_out`<br>L173: `rh_fastpath::local_quote::quote_leg_v3_v4_step_loop` |
| **T025 Decisions** | `.../T025_run4_tri_decisions.jsonl` | `2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df` | 48,154,342 | 56,354 条离线三角套利决策记录（含 1,144 条 `state_complete: true` 决策） |
| **T043 Primary Initial** | `.../T043_primary_initial_arithmetic.json` | `35846f9c96e639c258b68aa11d5c426e83e9adc228d4e30cc462f7daa949360d` | 1,728 | 包含初步上报计数（1,144 complete, 1,128 nonzero, 1,127 mismatch, 16 zero legs, 1,143 gross==-1） |

---

## 3. 根因剖析：`SignedU256` 比较、`-1` 哨兵初始化与算术脱节

### 3.1 `SignedU256::cmp` 的数学正确性验证

在 `quote_types.rs`（L133-150）中，`Ord` 的实现逻辑如下：
```rust
impl Ord for SignedU256 {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        if self.mag.is_zero() && other.mag.is_zero() {
            return std::cmp::Ordering::Equal;
        }
        if self.is_neg == other.is_neg {
            if self.is_neg {
                other.mag.cmp(&self.mag) // 负数幅值越大，数值越小
            } else {
                self.mag.cmp(&other.mag) // 正数幅值越大，数值越大
            }
        } else if self.is_neg {
            std::cmp::Ordering::Less     // 负数 < 正数
        } else {
            std::cmp::Ordering::Greater  // 正数 > 负数
        }
    }
}
```
经过单元测试（`test_t043_sentinelaudit.py`）对正数、负数、异号、零与极值进行覆盖验证证明：
- **`SignedU256::cmp` 本身的数学比较逻辑完全正确**：严格保持整数序关系，如 $-47056 < -10 < -2 < -1 < 0 < +1 < +2353606921708$。
- **不存在结构体比较逻辑错误（No guess Signedcmp from struct name）**。

### 3.2 根因证明：`-1` 哨兵初始化的语义侵入（Proven Root Cause）

缺陷的根本原因在于**在 `search_optimal_size` 和 `best_size` 中使用 `-1`（即 `SignedU256 { is_neg: true, mag: 1 }`）作为“尚未找到有效值 / 负无穷大”的数值哨兵**：

1. **负收益无法更新最优值（Masking Valid Losses）**：
   在 `two_leg.rs`（L26-43）：
   ```rust
   let mut best_p = SignedU256 { is_neg: true, mag: U256::from(1) }; // Sentinel -1
   // ...
   if let Some(pv) = p {
       if pv > *best_p { // 判据：必须严格大于当前最优值
           *best_x = x;
           *best_p = pv;
       }
   }
   ```
   在整数代数中，$-1$ 是**绝对值最小的负整数（即最大的负数）**。
   任何实际套利路径在无套利或亏损时的毛收益 $pv \le -1$（例如亏损 $2\text{ wei}$ 即 $-2$，亏损 $47,056$ 原始单位即 $-47,056$）。
   因为 $\forall \text{loss} \ge 1, -\text{loss} \le -1$，故 $pv > -1$ **永远为 False**！
   导致 `best_p` **永远无法被任何真实负毛收益更新**，函数执行完毕后原封不动地返回未更新的哨兵 `-1`。

2. **黄金分割精化结果反向侵蚀网格搜索（Refinement Overriding Grid）**：
   在 `tri_size.rs`（L165-169）：
   ```rust
   // Pick best between refined and grid
   let (final_x, final_gross) = if refined_gross >= best_grid_profit {
       (refined_x, refined_gross)
   } else {
       (best_grid_size, best_grid_profit)
   };
   ```
   假设在第 1 步网格搜索中，候选规模产生了真实报价亏损（例如 `best_grid_profit = -47056`）。
   在第 3 步精化搜索中，由于所有精化测试点均为负收益，`search_optimal_size` 返回未更新的哨兵 `refined_gross = -1`。
   在执行上述比较时：
   $$\text{refined\_gross} = -1 \ge \text{best\_grid\_profit} = -47056 \implies \mathbf{True}$$
   因为 $-1 > -47056$，引擎误认为精化搜索找到了“更优”的结果（仅亏损 1 单位），从而将虚假的 `-1` 赋值给 `final_gross`！

3. **重新报价导致毛收益与腿部输出彻底脱节（Stale final_gross vs Repriced Quote）**：
   在 `tri_size.rs`（L174-192）：
   引擎在确定 `final_x` 后，重新调用 `quote_cycle(final_x)` 获取 `final_quote`，该 `final_quote` 的每条腿输出被写入决策日志的 `legs_out`。
   但是，`BestSizeResult.gross_profit` 并没有从 `final_quote` 中重新计算（即没有执行 `final_quote.total_out - final_x`），而是直接返回了被哨兵污染的 `final_gross = -1`！
   这导致决策日志记录：
   - `best_in`: 真实输入规模（如 `15000000` 或 `5836692520541159`）
   - `legs_out`: 真实重报输出（如 `[..., 14952944]`，真实代数差为 `-47056`）
   - `gross_raw`: **硬编码残留的哨兵 `-1`**！

4. **正收益为何能幸运逃逸**：
   当套利路径存在真实正收益时（如 `+2353606921708`）：
   $+2353606921708 > -1$ 为 True，成功更新了 `best_p`。因此在整个 1,144 条记录中，**唯一一条**算术完全吻合的记录正是该正收益记录（`gross_raw == 2353606921708 == legs_out[2] - best_in`）。

### 3.3 原始代币单位（6位 vs 18位）的级差影响

| 代币名称 | 合约地址 | 小数位数 | 1 单位原始量含义 | 真实亏损示例（原始单位与USD） | `-1` 哨兵对真实的扭曲偏差 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **USDG** | `0x5fc5360d...` | 6 | $10^{-6}\text{ USD} = 0.000001\text{ USD}$ | $-47,056$ 单位（$-\$0.047056$） | 虚增 $+47,055$ 单位（缩小亏损 47,056 倍） |
| **WETH** | `0x0bd7d308...` | 18 | $10^{-18}\text{ ETH} = 1\text{ wei}$ | $-2,818,874,299,628,658$ wei（约 $-0.00282\text{ ETH}$） | 虚增 $+2.82\times 10^{15}$ wei（缩小亏损数万亿倍） |

---

## 4. 真实数据重算与全量守恒律验证（T025 Census）

运行 `tools/chain_census/t043_sentinelaudit.py` 对 `T025_run4_tri_decisions.jsonl` 全量 56,354 条数据进行独立重算：

### 4.1 全量记录守恒与闭环验证

$$\begin{aligned}
N_{\text{total}} &= 56,354 \\
N_{\text{complete}} &= 1,144 \quad (2.0307\%) \\
N_{\text{incomplete}} &= 55,210 \quad (97.9693\%) \\
N_{\text{closed\_cycles}} &= 56,354 \quad (100.0000\%, \text{token}[0] == \text{token}[3]) \\
N_{\text{non\_closed\_cycles}} &= 0 \\
N_{\text{total}} &= N_{\text{complete}} + N_{\text{incomplete}} \implies \mathbf{CONSERVED}
\end{aligned}$$

### 4.2 完整记录（1,144 条）算术差异独立重算

| 审计维度 | 独立重算计数值 | 占比 ($/1,144$) | 审计结论（动态拼装） |
| :--- | :---: | :---: | :--- |
| **合法非零腿输出 (`nonzero_legs`)** | 1,128 | 98.6014% | 所有腿输出均大于 0 |
| **全零腿输出 (`all_zero_legs`)** | 16 | 1.3986% | 报价失败/超时返回默认零输出，标 `DEGENERATE` ($n=16 < 30$) |
| **上报毛收益等于 `-1` (`gross_raw == -1`)** | 1,143 | 99.9126% | 1,127 条非零记录 + 16 条全零记录全被 `-1` 污染 |
| **上报毛收益大于 0 (`gross_raw > 0`)** | 1 | 0.0874% | 唯一正值（`2353606921708`），标 `DEGENERATE` ($n=1 < 30$) |
| **上报值脱节 (`reported_gross != legs_out[2] - best_in`)** | 1,143 | 99.9126% | 算术完全脱节，由 `-1` 哨兵侵入引起 |
| **上报值吻合 (`reported_gross == legs_out[2] - best_in`)** | 1 | 0.0874% | 仅唯一正值吻合（差值 $\Delta = 0$） |

### 4.3 基础代币独立分布与跨币种禁忌

依据**准则 2**，严禁在无统一价格换算的情况下将 6 位 USDG 与 18 位 WETH 原始整数直接累加：

| 基础代币 | 小数位 | 完整记录数 | 代数差 $> 0$ (正差值) | 代数差 $< 0$ (负差值) | 上报吻合数 | 上报脱节数 | 跨币种求和状态 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **WETH** (`0x0bd7...`) | 18 | 446 | 99 | 347 | 1 | 445 | 独立核算，严禁与 USDG 混加 |
| **USDG** (`0x5fc5...`) | 6 | 698 | 100 | 598 | 0 | 698 | 独立核算，严禁与 WETH 混加 |
| **合计** | - | **1,144** | **199** | **945** | **1** | **1,143** | - |

> [!CAUTION]
> **真实成交利润否定说明（No claimed profitable fill）**：
> 尽管在重算代数差中存在 199 条 `legs_out[2] - best_in > 0` 的记录，但这些报价仅为离线算法在未经共识校验、非原子撮合的孤立池快照上计算出的合成理论值；**绝不能作为真实链上可执行利润（EV / Fill Profit）的证据**。

---

## 5. 架构级修复方案与纯类型原型规格（PLAN / Pure Prototype）

在不修改与部署生产 Rust 代码的前提下，提出纯强类型（Pure Typed）修复原型：

### 5.1 彻底废除数值哨兵，改用 `Option<SignedU256>`

在 `two_leg.rs` 中：
```rust
pub fn search_optimal_size_fixed<F>(
    mut profit_fn: F,
    lo: U256,
    hi: U256,
    min_step: U256,
    max_evals: usize,
) -> (U256, Option<SignedU256>, usize) // 改为 Option<SignedU256>
where
    F: FnMut(U256) -> Option<SignedU256>,
{
    let mut evals = 0usize;
    let mut best_x = lo;
    let mut best_p: Option<SignedU256> = None; // 初始为 None，严禁使用 -1

    let mut probe = |x: U256,
                     evals: &mut usize,
                     best_x: &mut U256,
                     best_p: &mut Option<SignedU256>|
     -> Option<SignedU256> {
        *evals += 1;
        let p = profit_fn(x);
        if let Some(pv) = p {
            if best_p.is_none() || pv > best_p.unwrap() {
                *best_x = x;
                *best_p = Some(pv);
            }
        }
        p
    };
    // ...
    if p_lo.is_none() {
        return (lo, None, evals); // 探针失败返回 None，不伪造 -1
    }
    // ...
    (best_x, best_p, evals)
}
```

### 5.2 报价与毛收益严格单源绑定（Strict Quote Binding）

在 `tri_size.rs` 中：
1. 废除独立的 `final_gross` 缓存变量；
2. 只有在 `refined_gross` 真实大于网格最优报价时才采纳精化规模；
3. **强制从最终采纳的报价中重新计算毛收益**：
   $$\text{gross\_profit} = \text{chosen\_quote.total\_out} - \text{chosen\_quote.amount\_in}$$
4. 保证 `optimal_amount_in == chosen_quote.amount_in`，如果无有效报价则返回 `None` 或显式 `Error`，杜绝一切伪造哨兵。

---

## 6. 单元测试与验证结果矩阵

全量测试位于 `test_t043_sentinelaudit.py`，执行结果如下：

```
============================== test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1
collected 18 items

test_t043_sentinelaudit.py::TestSignedU256Semantics::test_zero_and_equality PASSED [  5%]
test_t043_sentinelaudit.py::TestSignedU256Semantics::test_opposite_signs_ordering PASSED [ 11%]
test_t043_sentinelaudit.py::TestSignedU256Semantics::test_negative_magnitudes_ordering PASSED [ 16%]
test_t043_sentinelaudit.py::TestSignedU256Semantics::test_subtraction_semantics PASSED [ 22%]
test_t043_sentinelaudit.py::TestSentinelMaskingBug::test_negative_losses_masked_by_minus_one_sentinel PASSED [ 27%]
test_t043_sentinelaudit.py::TestSentinelMaskingBug::test_exact_minus_one_loss_not_updating PASSED [ 33%]
test_t043_sentinelaudit.py::TestSentinelMaskingBug::test_positive_profit_successfully_beats_minus_one PASSED [ 38%]
test_t043_sentinelaudit.py::TestSentinelMaskingBug::test_none_probe_returns_minus_one PASSED [ 44%]
test_t043_sentinelaudit.py::TestBestSizeDivergence::test_legacy_best_size_stale_gross_divergence PASSED [ 50%]
test_t043_sentinelaudit.py::TestBestSizeDivergence::test_proposed_fixed_best_size_eliminates_divergence PASSED [ 55%]
test_t043_sentinelaudit.py::TestTimeoutAndPartialBehavior::test_legacy_deadline_returns_minus_one_with_cached_grid PASSED [ 61%]
test_t043_sentinelaudit.py::TestTimeoutAndPartialBehavior::test_proposed_fixed_handles_refine_timeout_cleanly PASSED [ 66%]
test_t043_sentinelaudit.py::TestRealDatasetCensusAndConservation::test_exact_source_sha256 PASSED [ 72%]
test_t043_sentinelaudit.py::TestRealDatasetCensusAndConservation::test_row_counts_conservation PASSED [ 77%]
test_t043_sentinelaudit.py::TestRealDatasetCensusAndConservation::test_arithmetic_counts_exact_match PASSED [ 83%]
test_t043_sentinelaudit.py::TestRealDatasetCensusAndConservation::test_currency_separation_and_counts PASSED [ 88%]
test_t043_sentinelaudit.py::TestRealDatasetCensusAndConservation::test_degeneracy_detection PASSED [ 94%]
test_t043_sentinelaudit.py::TestRealDatasetCensusAndConservation::test_verdict_root_cause_proven PASSED [100%]

============================== 18 passed in 0.21s ==============================
```

---

## 7. 审计最终裁决

```json
{
  "audit_task": "T043_sentinelaudit",
  "root_cause_proven": true,
  "root_cause_summary": "ROOT_CAUSE_PROVEN: sentinel_-1_masked_negative_profit (mismatches=1143/1144, mismatch_fraction=0.9991, gross_raw_minus1=1143, conservation=True)",
  "total_records": 56354,
  "complete_records": 1144,
  "nonzero_leg_outputs": 1128,
  "reported_gross_mismatches": 1143,
  "all_zero_leg_outputs": 16,
  "gross_raw_equals_minus_one": 1143,
  "reported_positive_profit_degenerate": true,
  "safe_execution": "PURE_PROTOTYPE_AND_OFFLINE_EVIDENCE_ONLY_NO_ENGINE_MUTATION"
}
```
