# T046 独立原始报价来源契约与离线严格验证审计报告

## 1. 任务背景与核心原则

本项目针对三跳套利（Triangular Arbitrage）引擎的决策输出日志（`T025_run4_tri_decisions.jsonl`，共 56,354 行）及底层 Rust 源码（`tri_runner.rs`、`tri_size.rs`、`tri_quote.rs`、`quote_types.rs`、`two_leg.rs`），建立一套全新的独立原始报价溯源契约（Raw Quote Provenance Contract）与纯离线严格验证器。

审计全流程恪守以下准则：
1. **结论由判据拼装，拒绝粉饰**：不硬编码死结论，任何结论由判据变量实时计算生成；面对负面发现（如引擎毛利不同步、字段缺失），如实陈述。
2. **拒绝形容词替代计算**：所有评估必须由具体数字、比率与差值支撑。
3. **退化判据显式报告与排除**：针对小样本（$n < 10$）或分母为 0 的判据显式标为 `DEGENERATE`，不混入总判决。
4. **历史缺失字段一律判定为 `UNKNOWN`**：未持久化的历史字段（如 `quote_valid`、中间输入金额、费率等）严格标记为 `UNKNOWN`，不武断定性为 `INVALID` 或推断为 0 利润。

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

## 3. 源锚点（Source Anchors）与字段可恢复性剖析

根据对 `tri_runner.rs`、`tri_size.rs` 及 `tri_quote.rs` 的源码反查：

### 3.1 实际写入（Recorded）字段锚点
- `block`, `block_ts`, `trigger_pool`: `tri_runner.rs:360-362`
- `cycle.pools`, `cycle.tokens`, `cycle.zero_for_one`: `tri_runner.rs:363`
- `best_in`: `tri_runner.rs:366`（若 `!state_complete` 则固定赋 `"0"`，否则为 `best.optimal_amount_in.to_string()`）
- `legs_out`: `tri_runner.rs:367`（若 `!state_complete` 或 `best.quote == None` 则固定赋 `["0", "0", "0"]`，否则为 `[q.leg_outs[0], q.leg_outs[1], q.leg_outs[2]]`）
- `gross_raw`: `tri_runner.rs:368`（若 `!state_complete` 则赋 `"0"`，否则为 `format_signed_u256(best.gross_profit)`）
- `gross_usd`, `net_usd`: `tri_runner.rs:369-370`（`!state_complete` 时为 `None`）
- `state_complete`: `tri_runner.rs:371`（环境前提状态：需 ETH 价格、gas 参考、池子状态与 tick 窗口齐备）
- `state_incomplete_reason`: `tri_runner.rs:372`
- `gas_estimate`: `tri_runner.rs:374`（常量 `"ESTIMATE"`）

### 3.2 历史未记录且无法无损恢复（Missing & Unreconstructible）字段
1. `quote_valid`（严格布尔值）：`TriDecisionRecord` 结构体中未定义该字段，日志中完全缺失。
2. `amount_in_used`（各 Leg 实际消耗输入）：`CycleQuoteResult` 仅记录了 `leg_outs`，未持久化中间各跳输入。
3. `fees_pips`（各 Leg 有效费率）：`tri_quote.rs:CycleQuoteResult` 中存在 `fees_pips: [Option<u32>; 3]`，但在写入 `TriDecisionRecord` 时被丢弃。
4. `ticks_crossed`（各 Leg 跨 tick 数量）：`CycleQuoteResult` 中存在但在写入时被丢弃。
5. `binary_git_commit` / `binary_sha256`：日志中无行级二进制版本元数据，无法强绑定具体编译版本，状态判定为 `UNKNOWN`。
6. `quote_latency_us`：单次报价计算耗时被抛弃。

> **契约要求**：缺失字段在契约验证中一律保持 `UNKNOWN`，严禁判定为 `INVALID` 或推断为 0 利润。

---

## 4. 全量 56,354 行计数守恒分区（Counts Partition）

通过独立统计分析器对 `T025_run4_tri_decisions.jsonl` 全部 56,354 行进行绝对守恒分区，计算结果如下：

| 分区键（Partition Key） | 记录行数（Count） | 占比（Percentage） | 退化标记（Degenerate） | 首例行号及特征（First Example） |
| :--- | :--- | :--- | :--- | :--- |
| `STATE_INCOMPLETE_UNQUOTED` | 55,210 | 97.9700% | 否 ($n=55210 \ge 10$) | 行 1: `state_complete=false`, `best_in="0"`, `legs_out=["0","0","0"]`, `gross_raw="0"`, 报价未执行 |
| `STATE_COMPLETE_QUOTE_NONE_ZERO_LEGS` | 16 | 0.0284% | 否 ($n=16 \ge 10$) | 行 13956: `state_complete=true`, `best_in="15000000"`, `legs_out=["0","0","0"]`, `gross_raw="-1"` |
| `STATE_COMPLETE_MATH_MISMATCH_ARITHMETIC_DESYNC` | 1,127 | 1.9999% | 否 ($n=1127 \ge 10$) | 行 12326: `state_complete=true`, `best_in="5836692520541159"`, `legs_out[2]="11639017645253695"`, `gross_raw="-1"`, 差值 5802325124712536 |
| `STATE_COMPLETE_MATH_MATCHED_CONSISTENT` | 1 | 0.0018% | **是 (DEGENERATE: $n=1 < 10$)** | 行 31693: `state_complete=true`, `best_in="22393679397071569"`, `legs_out[2]="22396033003993277"`, `gross_raw="2353606921708"`, 差值 0 |

### 4.1 计数守恒检验（Count Conservation）
- 总检查行数：`56,354`
- 各分区合计：`55,210 + 16 + 1,127 + 1 = 56,354`
- 守恒差值（$\Delta$）：`56,354 - 56,354 = 0`（**完全守恒 PASS**）

---

## 5. 核心负面发现：Rust 引擎脱节缺陷与根因定位

### 5.1 `state_complete` 绝不能替代 `quote_valid`
在 `state_complete == true` 的全部 1,144 行中：
- 报价完全失败但记录下 sentinel -1 的行数：`16`
- 产生输出但毛利记账脱节为 -1 的行数：`1,127`
- 真正数学闭环自洽的行数：仅有 `1` 行
- 在 `state_complete == true` 条件下，不符合契约规范的记录比例为：
  $$\frac{16 + 1127}{1144} = \frac{1143}{1144} \approx 99.9126\%$$
- **结论**：事实证明 `state_complete` 仅表示依赖状态已加载，绝不能等价于报价计算有效性！

### 5.2 算术不一致根因分析（Arithmetic Desync Root Cause）
在 1,127 行存在算术不一致的记录中，所有的 `gross_raw` 均固定为 `"-1"`。
审查 `T042_quote_source/tri_size.rs` 第 50-85 行代码，根因显现：
1. **网格探测阶段**（Step 1）：所有离散点若未产生正毛利，`best_grid_profit` 维持为初始哨兵值 `sentinel_neg = SignedU256 { is_neg: true, mag: 1 }`（即 `-1`），`best_grid_quote = None`。
2. **黄金分割搜索阶段**（Step 3）：在 `[lo, hi]` 范围内探测，若所有探测点依然无更优解，则 `refined_x = lo`, `refined_gross = -1`。
3. **选优逻辑**：
   ```rust
   let (final_x, final_gross) = if refined_gross >= best_grid_profit {
       (refined_x, refined_gross) // 此处 -1 >= -1 成立，故 final_gross = -1
   } else {
       (best_grid_size, best_grid_profit)
   };
   ```
4. **重新报价逻辑**：
   ```rust
   let final_quote = ... quote_cycle(..., final_x).ok();
   ```
   在这一步，虽然 `quote_cycle` 针对 `final_x` 执行成功并返回了合法的 `CycleQuoteResult`（包含了各 leg 的非零 `leg_outs`），但代码**未将 `final_quote.gross_profit` 回写覆盖 `final_gross`**！
5. **落盘输出**：
   `tri_runner.rs` 将 `final_gross`（即 `-1`）序列化写入 `gross_raw`，同时将 `final_quote.leg_outs` 写入 `legs_out`。
   直接导致 `legs_out[2] - best_in` 与 `gross_raw`（`-1`）产生高达数十亿甚至上万亿的记账脱节。

---

## 6. 判据退化声明与总判决装配

### 6.1 退化判据标记
- 分区 `STATE_COMPLETE_MATH_MATCHED_CONSISTENT` 的样本量为 $n = 1$。
- 根据安全门限标准（$n \ge 10$），该分区样本量过小，容易产生统计假象，故显式标记为：
  `DEGENERATE: SAMPLE_SIZE_BELOW_MIN_THRESHOLD (n=1 < 10)`
- 按照规则要求，该项被排除出总判决的代表性裁决，不得混淆总体结论。

### 6.2 动态拼装总判决（无预设硬编码语句）
```json
{
  "overall_verdict_code": "FINDING_NEGATIVE_ARITHMETIC_DESYNC_PRESENT",
  "overall_summary": "OVERALL_CONTRACT_STATUS=FINDING_NEGATIVE_ARITHMETIC_DESYNC_PRESENT: MATH_MISMATCH_COUNT=1127 (out of 1128 active quotes), MATCHED_COUNT=1 (DEGENERATE_EXCLUDED=True), STATE_INCOMPLETE_COUNT=55210, ZERO_LEGS_COUNT=16. Source defect identified at tri_size.rs:65-82 where final_gross holds sentinel_neg=-1 while leg_outs populated.",
  "count_conservation_verdict": "COUNT_CONSERVATION_STATUS: PASS, OBSERVED_TOTAL=56354, SUM_PARTITIONS=56354, DELTA=0",
  "missing_fields_verdict": "HISTORICAL_SCHEMA_FIELD_STATUS: MISSING_UNRECONSTRUCTIBLE_COUNT=7, STATUS='UNKNOWN', FIELDS=['quote_valid', 'legs_in / amount_in_used', 'fees_pips', 'ticks_crossed', 'binary_git_commit', 'binary_file_sha256', 'quote_latency_us']",
  "state_complete_verdict": "STATE_COMPLETE_SUBSTITUTION_EVALUATION: sc_total=1144, non_conforming_quotes_under_sc=1143, non_conforming_ratio=99.9126%. VERDICT='NEGATIVE_FINDING_CONFIRMED: state_complete CANNOT substitute quote_valid (mismatch=1143)'",
  "math_consistency_status": "RATIO=1/1128 (0.088652%), DISCREPANCY_COUNT=1127, DELTA=-1127",
  "degenerated_partitions": [
    "STATE_COMPLETE_MATH_MATCHED_CONSISTENT"
  ]
}
```

---

## 7. 交付物文件与测试汇总

### 7.1 交付文件列表（严格限制范围）
1. `tools/chain_census/t046_quoteprovenance.py`：契约验证核心引擎与全量分析工具。
2. `test_t046_quoteprovenance.py`：测试套件，包含 10 项单元与回归测试。
3. `ops/tri3/T046_QUOTEPROVENANCE_CN.md`：本技术审计与溯源规格报告。

### 7.2 测试运行结果
执行命令：`python3 -m unittest test_t046_quoteprovenance.py -v`
结果：**10 个测试全部通过（Ran 10 tests in 0.216s, OK）**。
覆盖场景：
- 源码 SHA256 完整性验证
- 严格布尔字段校验与畸变类型（字符串 "true"、整数 1、null/None）拦截
- 非规范十进制（浮点数、科学计数法、负输入、结构破损）拦截
- 环路闭合与中间 Leg 零输出断裂校验
- 符号十进制毛利减法守恒严格校验
- 环境就绪与报价有效性脱节校验
- 缺失字段 UNKNOWN 处理及无证据源关联 UNKNOWN 校验
- 动态判据拼装可翻转性验证（确保无写死硬编码语句）
- 退化判据标记与隔离
- 56,354 行全量真实数据计数守恒验证
