# T046 独立原始报价来源契约与离线严格验证审计报告

## 1. 任务背景与核心原则

本项目针对三跳套利（Triangular Arbitrage）引擎的决策输出日志（`T025_run4_tri_decisions.jsonl`，共 56,354 行）及底层 Rust 源码（`tri_runner.rs`、`tri_size.rs`、`tri_quote.rs`、`quote_types.rs`、`two_leg.rs`），建立一套全新的独立原始报价溯源契约（Raw Quote Provenance Contract）与纯离线严格验证器。

审计全流程恪守以下准则：
1. **结论由判据拼装，拒绝粉饰**：不硬编码死结论，所有结论由判据变量实时计算生成；面对负面发现（如引擎毛利不同步、字段缺失），如实陈述。
2. **拒绝形容词替代计算**：所有评估必须由具体数字、比率与差值支撑。
3. **判据退化显式报告与排除**：针对小样本（$n < 10$）或分母为 0 的判据显式标为 `DEGENERATE`，排除出总判决，不得混入总体裁决。
4. **历史缺失字段一律判定为 `UNKNOWN`**：未持久化的历史字段（如 `quote_valid`、中间输入金额、费率等）严格标记为 `UNKNOWN`，不武断定性为 `INVALID` 或推断为 0 利润。
5. **算术事实与报价有效性严格分离**：算术守恒（$\text{final\_out} - \text{initial\_in} = \text{gross\_raw}$）仅反映数字关系，缺失 `quote_valid` 时报价有效性依然判定为 `UNKNOWN_VALIDITY`。

---

## 2. 源码与证据文件 SHA256 校验清单

所有分析均基于以下磁盘源文件，哈希值经 SHA256 校验 100% 吻合：

| 文件名称 | 相对路径 / 归属 | 预期与实测 SHA256 | 状态 |
| :--- | :--- | :--- | :--- |
| `tri_runner.rs` | `T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | MATCH |
| `tri_size.rs` | `T042_quote_source/tri_size.rs` | `8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d` | MATCH |
| `tri_quote.rs` | `T042_quote_source/tri_quote.rs` | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | MATCH |
| `quote_types.rs` | `T043_size_source/quote_types.rs` | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | MATCH |
| `two_leg.rs` | `T043_size_source/two_leg.rs` | `d43528480d273164c04c401595d1ff83ae58fdd5720b138c2cc218bda07be7e6` | MATCH |
| `T025_run4_tri_decisions.jsonl` | 根目录证据文件 | `2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df` | MATCH |

---

## 3. 严格契约规范定义

### 3.1 规范十进制字符串（Canonical Decimal Strings）
- **无符号（Unsigned）**：必须使用 ASCII `^(?:0|[1-9][0-9]*)$` 进行 `fullmatch`。拒绝 Unicode 数字（如 `１２３`）、前导零（如 `01`、`00`）、带尾部换行（如 `100\n`）、`-0` 以及浮点数。
- **严格正数（Positive）**：必须使用 ASCII `^[1-9][0-9]*$` 进行 `fullmatch`。仅允许大于 0 的纯数字。
- **有符号（Signed）**：必须使用 ASCII `^(?:0|-?[1-9][0-9]*)$` 进行 `fullmatch`。拒绝 `-0`、`+0` 及前导零。

### 3.2 Token 地址与环路 Shape 约束
- **地址规范**：必须为严格的 20 字节十六进制格式（`^0x[0-9a-fA-F]{40}$`），严禁任意对象转字符串（如 `str(None)`）。
- **Shape 约束**：`cycle.tokens` 必须为包含 4 个有效地址的列表，`cycle.pools` 必须为包含 3 个有效地址的列表。
- **闭合环路**：首尾 Token 地址大小写不敏感匹配（`tokens[0].lower() == tokens[3].lower()`）。

### 3.3 报价有效性（Quote Validity）语义与分离
- **`quote_valid = true`**：强制要求输入与各跳输出均为严格正数规范字符串（`> 0`）。若存在 0 或负数则判定为 `INVALID_QUOTE`。
- **`quote_valid = false`**：显式未报价，判定为 `EXPLICIT_UNQUOTED`，绝不能判定为 `VALID_QUOTE`。
- **缺失 `quote_valid`**：历史遗留缺失，状态判定为 `UNKNOWN_HISTORICAL_MISSING`，有效性为 `UNKNOWN_VALIDITY`。即便毛利计算公式成立，有效性依然为 `UNKNOWN`，彻底分离算术事实与报价有效性。

### 3.4 二进制与代码版本关联（Binary/Source Association）
- 行级日志中即使包含 `binary_hash`、`git_commit` 或有效 SHA 字符串，在缺乏独立验证的绑定协议时，仅代表字段存在，不构成版本归属证据。
- 状态严格判定为 `UNKNOWN_UNATTESTED`，绝不声明任何 `chainproof`。

### 3.5 每跳输入与顺序链（Sequential Amounts）
- 若缺失 `legs_in`，状态判定为 `UNKNOWN_ABSENT_INPUTS`，不得虚假判定为合法。
- 若存在 `legs_in`，必须满足：`legs_in[0] == best_in`、`legs_in[1] == legs_out[0]`、`legs_in[2] == legs_out[1]`，且全为严格正数规范字符串。出现断裂直接报错 `CHAIN_BROKEN`。

---

## 4. 源锚点与历史分支分析

### 4.1 源码实际记录锚点
- `best_in`: `tri_runner.rs:366`（`best.optimal_amount_in.to_string()` 或 `!state_complete` 时为 `"0"`）
- `legs_out`: `tri_runner.rs:367`（`q.leg_outs` 或 `!state_complete` / `best.quote.is_none()` 时为 `["0","0","0"]`）
- `gross_raw`: `tri_runner.rs:368`（`format_signed_u256(best.gross_profit)` 或 `!state_complete` 时为 `"0"`）
- `state_complete`: `tri_runner.rs:371`（环境依赖齐备标志）

### 4.2 纠正 `tri_size.rs` 源码分析与真实候选分支
- **网格探测（Step 1，`tri_size.rs:117-130`）**：
  ```rust
  if q.gross_profit > best_grid_profit || best_grid_quote.is_none() {
      best_grid_profit = q.gross_profit;
      best_grid_size = sz;
      best_grid_idx = i;
      best_grid_quote = Some(q);
  }
  ```
  **关键事实**：由于存在 `|| best_grid_quote.is_none()` 守卫，只要首次离散探测成功返回 `Ok(q)`，即使毛利为负，也会将其保留在 `best_grid_quote` 中。**绝不能声称负毛利网格会留空（None）**！
- **重新报价与超时缓存分支（Step 3，`tri_size.rs:165-182`）**：
  ```rust
  let (final_x, final_gross) = if refined_gross >= best_grid_profit {
      (refined_x, refined_gross)
  } else {
      (best_grid_size, best_grid_profit)
  };

  let final_quote = if deadline.is_some_and(|d| Instant::now() >= d) {
      best_grid_quote
  } else if let Some(ref bq) = best_grid_quote {
      if final_x == best_grid_size {
          Some(bq.clone())
      } else {
          quote_cycle(cycle, pool_metas, states, local_windows, v2_fee_table, final_x).ok()
      }
  } else {
      quote_cycle(cycle, pool_metas, states, local_windows, v2_fee_table, final_x).ok()
  };
  ```
- **历史分支状态（`historical_branch: UNKNOWN`）**：
  由于历史日志没有记录具体的二进制 Commit、构建哈希或探测中间过程，**现有的 1143 条数值不匹配事实（1127 条非零腿 + 16 条零腿）仅为纯数值事实（numeric facts），无法据此确定当时实际执行的历史代码分支**。
  因此，禁止使用任何“确认根因（root cause confirmed）”或“确认 16 条报价失败（definite 16 failed/null quote）”的主观定性，历史分支统一判定为 `UNKNOWN`。

---

## 5. 全量 56,354 行计数守恒分区（Counts Partition）

通过严格验证器对 `T025_run4_tri_decisions.jsonl` 全部 56,354 行进行绝对守恒分区，计算结果如下：

| 分区键（Partition Key） | 记录行数（Count） | 占比（Percentage） | 退化标记（Degenerate） | 首例行号及特征（First Example） |
| :--- | :--- | :--- | :--- | :--- |
| `STATE_INCOMPLETE_UNQUOTED` | 55,210 | 97.9700% | 否 ($n=55210 \ge 10$) | 行 1: `state_complete=false`, `best_in="0"`, `legs_out=["0","0","0"]`, `gross_raw="0"`, 报价未执行 |
| `ZERO_LEGS_QUOTE_VALIDITY_UNKNOWN` | 16 | 0.0284% | 否 ($n=16 \ge 10$) | 行 13956: `state_complete=true`, `best_in="15000000"`, `legs_out=["0","0","0"]`, `gross_raw="-1"` |
| `STATE_COMPLETE_MATH_MISMATCH_ARITHMETIC_DESYNC` | 1,127 | 1.9999% | 否 ($n=1127 \ge 10$) | 行 12326: `state_complete=true`, `best_in="5836692520541159"`, `legs_out[2]="11639017645253695"`, `gross_raw="-1"`, 差值 5802325124712537 |
| `STATE_COMPLETE_MATH_MATCHED_CONSISTENT` | 1 | 0.0018% | **是 (DEGENERATE: $n=1 < 10$)** | 行 31693: `state_complete=true`, `best_in="22393679397071569"`, `legs_out[2]="22396033003993277"`, `gross_raw="2353606921708"`, 差值 0 |

### 5.1 计数守恒检验（Count Conservation）
- 总检查行数：`56,354`
- 各分区合计：`55,210 + 16 + 1,127 + 1 = 56,354`
- 守恒差值（$\Delta$）：`56,354 - 56,354 = 0`（**完全守恒 PASS**）
- `state_complete == true` 下的数值不一致总数：`1,143`（1127 条非零腿差值 + 16 条零腿差值）

---

## 6. 核心负面发现与动态裁决

### 6.1 `state_complete` 绝不能替代 `quote_valid`
在 `state_complete == true` 的全部 1,144 行中：
- 存在数值不匹配（`final_out - best_in != gross_raw`）的行数：`1,143`（包含 16 条零腿与 1127 条非零腿）
- 数值一致匹配的行数：仅有 `1` 行
- 在 `state_complete == true` 条件下，数值不一致记录比例为：
  $$\frac{1143}{1144} \approx 99.9126\%$$
- **结论**：事实证明 `state_complete` 仅表示环境状态已加载，绝不能等价于报价计算有效性！

### 6.2 退化判据标记与总裁决装配
- 分区 `STATE_COMPLETE_MATH_MATCHED_CONSISTENT` 样本量 $n = 1 < 10$，显式标记为 `DEGENERATE` 并排除出总裁决。
- 动态装配的判决结果（无硬编码静态语句）：
```json
{
  "overall_verdict_code": "FINDING_NEGATIVE_ARITHMETIC_DESYNC_PRESENT",
  "overall_summary": "OVERALL_CONTRACT_STATUS=FINDING_NEGATIVE_ARITHMETIC_DESYNC_PRESENT: MATH_MISMATCH_COUNT=1127 (out of 1128 active quotes), MATCHED_COUNT=1 (DEGENERATE_EXCLUDED=True), ZERO_LEGS_COUNT=16, STATE_INCOMPLETE_COUNT=55210. Observed 1143 numeric mismatch facts (1127 active mismatch + 16 zero legs). Historical execution branch identified as UNKNOWN (source candidate branches tri_size.rs:165-182).",
  "count_conservation_verdict": "COUNT_CONSERVATION_STATUS: PASS, OBSERVED_TOTAL=56354, SUM_PARTITIONS=56354, DELTA=0",
  "missing_fields_verdict": "HISTORICAL_SCHEMA_FIELD_STATUS: MISSING_UNRECONSTRUCTIBLE_COUNT=7, STATUS='UNKNOWN', FIELDS=['quote_valid', 'legs_in / amount_in_used', 'fees_pips', 'ticks_crossed', 'binary_git_commit', 'binary_file_sha256', 'quote_latency_us']",
  "state_complete_verdict": "STATE_COMPLETE_SUBSTITUTION_EVALUATION: sc_total=1144, arithmetic_mismatch_under_sc=1143, mismatch_ratio=99.9126%. VERDICT='NEGATIVE_FINDING_CONFIRMED: state_complete CANNOT substitute quote_valid (mismatch_count=1143)'",
  "math_consistency_status": "RATIO=1/1128 (0.088652%), DISCREPANCY_COUNT=1127, DELTA=-1127",
  "degenerated_partitions": [
    "STATE_COMPLETE_MATH_MATCHED_CONSISTENT"
  ]
}
```

---

## 7. 交付文件与测试结果

### 7.1 交付文件列表（白名单限定）
1. `tools/chain_census/t046_quoteprovenance.py`：契约验证核心引擎与全量分析工具。
2. `test_t046_quoteprovenance.py`：测试套件，包含 11 项单元与回归测试。
3. `ops/tri3/T046_QUOTEPROVENANCE_CN.md`：本技术审计与溯源规格报告。

### 7.2 测试运行结果
执行命令：`python3 -m unittest test_t046_quoteprovenance.py -v`
结果：**11 个测试全部通过（Ran 11 tests in 0.194s, OK）**。
覆盖场景：
- 源码 SHA256 完整性验证
- 规范十进制字符串全向校验（Unicode 数字、前导零、-0、尾部换行、浮点数拦截）
- Token 地址 20 字节十六进制校验与 4 tokens 3 pools shape 结构校验（杜绝 `[None, None]` 强制转换伪闭合）
- 报价有效性语义校验与算术事实分离（`quote_valid=true` 必须正数、`quote_valid=false` 判定为 `EXPLICIT_UNQUOTED`、缺失判定为 `UNKNOWN_VALIDITY`）
- 伪造/有效二进制哈希严格判定为 `UNKNOWN_UNATTESTED`（不声明 chainproof）
- 每跳输入顺序链校验（缺失判定为 `UNKNOWN_ABSENT_INPUTS`、断裂报错拦截）
- 符号十进制毛利减法守恒严格校验
- 环境就绪与报价有效性脱节校验
- 动态判据拼装可翻转性验证
- 退化判据标记与隔离（$n < 10$）
- 56,354 行全量真实数据计数守恒验证
