# T045 跨腿三元套利定长/报价自洽性修复报告 (T045 Sizefix)

## 1. 概述与核心目标

在 T043 哨兵审计与历史记录回溯中发现，三元套利引擎在特定执行边界下存在 `gross_reported` 与实际探测数据 `last_out - best_in` 脱节的不一致现象（T043 记录中 `reported_gross_differs_from_lastout_minus_input` 达到 1127 笔，例如 `best_in=5836692520541159, last_out=11639017645253695` 时 `gross_reported` 记录为 `-1`）。

本补丁（`tools/chain_census/t045_sizefix.patch`）基于第一性原理彻底修复了 `rh_tri/src/size.rs` 与 `rh_engine/src/tri_runner.rs` 中的定长优化决策与结果绑定逻辑：
1. **网格有效报价自洽保留**：网格探测所得的有效报价必须严格保留其自身的 `amount_in`、`gross_profit` 与各腿输出；
2. **哨兵值不得覆盖真实实测**：黄金分割细化阶段若超时或未探测出有效点返回的哨兵 `-1`，绝对禁止作为实测利润击败任何已测得的合法负利润（例如 `-100`）；
3. **细化候选严格实测校验**：细化候选点只有在实际 `quote_cycle` 成功、输入匹配、且毛利润严格优于网格候选时方可采纳；采纳后报告的毛利润直接源于该实际报价对象，禁止从未验证的中间变量捏造；
4. **失效回退保持原网格候选**：若细化无效或超时，必须回退并保持此前完全自洽的网格候选，严防 `final_x` 变为细化下界 `lo` 而 `final_quote` 却回退到网格 `best_grid_size` 的错位；
5. **显式 `quote_valid` 字段**：在决策记录 `TriDecisionRecord` 中新增序列化的 `quote_valid: bool` 标识，推导自 `Some(quote)`、输入一致性与算术自洽性；无有效报价时显式标记 `false`，毛利润与净利润标记为 `None`，不声称任何经济收益；
6. **生产与共享代码零破坏**：不修改共享模块 `rh_quote::two_leg` 行为，不修改策略参数；补丁处于已评审未部署状态（reviewed-source patch only, keep patch not merged/applied to originals）。

---

## 2. 只读原始源文件校验 (Original Source SHA256)

对输入的所有原始只读文件进行 SHA256 完整性核对，字符不匹配数 `diff_chars = 0`：

| 文件路径 | 预期 SHA256 | 实际 SHA256 | 匹配状态 | 字符差值 |
| :--- | :--- | :--- | :--- | :--- |
| `T042_quote_source/tri_size.rs` | `8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d` | `8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d` | PASS | 0 |
| `T042_quote_source/tri_quote.rs` | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | PASS | 0 |
| `T043_size_source/two_leg.rs` | `d43528480d273164c04c401595d1ff83ae58fdd5720b138c2cc218bda07be7e6` | `d43528480d273164c04c401595d1ff83ae58fdd5720b138c2cc218bda07be7e6` | PASS | 0 |
| `T043_size_source/quote_types.rs` | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | PASS | 0 |
| `T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | PASS | 0 |
| `T043_primary_initial_arithmetic.json` | `35846f9c96e639c258b68aa11d5c426e83e9adc228d4e30cc462f7daa949360d` | `35846f9c96e639c258b68aa11d5c426e83e9adc228d4e30cc462f7daa949360d` | PASS | 0 |

---

## 3. 补丁结构与应用校验 (Patch Summary & Clean Application)

补丁文件 `tools/chain_census/t045_sizefix.patch` 仅且仅针对以下两个源文件：
1. `b/rh_tri/src/size.rs`
2. `b/rh_engine/src/tri_runner.rs`

### 补丁核心修改摘要
- **`rh_tri/src/size.rs`**：
  - 检查网格搜索结果，若无任何有效报价（`best_grid_quote.is_none()`），立即返回显式失效结构体，不进入细化；
  - 仅在截止时间允许（`!deadline.is_some_and(|d| Instant::now() >= d)`）且 `max_evals > 0` 时执行黄金分割细化；
  - 细化候选 `refined_x` 若不等于网格输入，通过 `quote_cycle` 进行二次实测；仅当 `rq.gross_profit == rq.total_out - refined_x` 且严格优于原网格报价时，记录 `refined_quote_candidate = Some((refined_x, rq))`；
  - 最终结果在细化候选与有效网格候选之间严格一对一选择，`final_gross` 直接从选定实际报价中提取，彻底解决错位。
- **`rh_engine/src/tri_runner.rs`**：
  - 在 `TriDecisionRecord` 中增加 `pub quote_valid: bool` 序列化字段；
  - 在评估循环中，若 `state_complete` 为真但 `best.quote` 无效或输入为 0，设置 `quote_valid = false`，`gross_usd = None`, `net_usd = None`，`gross_raw = "0"`, `best_in = "0"`，杜绝虚假经济声明。

### 外部保留隔离目录应用测试
在隔离目录（`mkdtemp` 创建，不执行删除）中进行补丁应用测试：
- `patch -p1 --dry-run`: 退出码 `0`，无拒绝块（0 rejects）。
- `patch -p1`: 退出码 `0`，修补成功。
- 原始只读文件在测试后哈希值完全一致（字符差值 `0`），未发生任何原地修改。

---

## 4. 独立测试套件验证 (Rust Standalone Test Harness)

使用系统原生 `rustc --test tools/chain_census/t045_sizefix_harness.rs -o OUT_DIR/harness` 编译，不依赖 cargo 与外部网络 crate，纯 Rust 标准库运行。

### 6 项核心用例实测数值验证

1. **Case 1: 网格实测亏损 -100 vs 细化哨兵 -1**
   - 网格实测利润：`grid_profit = -100`（`amount_in = 100`, `total_out = 0`）
   - 细化阶段哨兵：`refinement_sentinel = -1`（无真实报价）
   - 差值计算：`sentinel - grid_profit = (-1) - (-100) = 99`
   - 决策结果：保持网格决策，`chosen_in = 100`, `chosen_profit = -100`, `quote_valid = true`
   - 判据：未实测的哨兵 `-1` 绝未覆盖实测亏损 `-100`。

2. **Case 2: 真实实测测得 -1 (与哨兵严格区分)**
   - 实测报价：`amount_in = 100`, `total_out = 99`, `gross = -1`
   - 算术检验：`expected_diff = 99 - 100 = -1`, `delta = (-1) - (-1) = 0`
   - 决策结果：`quote.is_some() = true`, `quote_valid = true`, `optimal_amount_in = 100`, `gross = -1`
   - 判据：实测负 1 单位利润被正确识别为有效报价，与无报价的哨兵明确区隔。

3. **Case 3: 截止时间超时缓存输入 30 vs 计算下界 lo 15**
   - 缓存网格尺寸：`grid_size = 30`, 实测利润 `5`
   - 计算细化下界：`computed_lo = 15`，触发 `deadline_hit = true`
   - 差值计算：`delta_in = chosen_in - grid_size = 30 - 30 = 0`
   - 决策结果：`chosen_in = 30`, `gross = 5`, `quote.amount_in = 30`, `quote_valid = true`
   - 判据：超时回退严格保证输入与报价对象一致为 30，未发生蜕变为 15 的错位。

4. **Case 4: 全部探测报错全为 None**
   - 网格档位：`[30, 100, 300]`，探测函数全返回 `None`
   - 决策结果：`optimal_in = 0`, `gross = -1`, `quote_is_some = false`, `quote_valid = false`
   - 判据：无虚假经济声明，所有字段处于显式失效状态。

5. **Case 5: 报价算术自洽性与篡改/不匹配拒绝**
   - 正利润实测：`in = 300`, `out = 350`, `gross = 50`, `delta = 50 - (350 - 300) = 0`（自洽）
   - 负利润实测：`in = 1000`, `out = 950`, `gross = -50`, `delta = (-50) - (950 - 1000) = 0`（自洽）
   - 输入不匹配报价：候选输入 `200`，返回报价输入 `150`。被决策逻辑拒绝并回退到原网格。
   - 利润篡改报价：输入 `200`，输出 `210`，声称利润 `500`。被一致性校验拒绝并回退。

6. **Case 6: 无记录哨兵不予采纳**
   - 空网格无记录输入，决策结果 `optimal_in = 0`, `quote = None`, `quote_valid = false`。

### Rust 测试套件真实标准输出 (Real Stdout)
```text
running 6 tests
Case 1: grid_profit=-100, sentinel=-1, delta=99, chosen_in=100, chosen_profit=-100
Case 2: amount_in=100, total_out=99, gross=-1, expected_diff=-1, delta=0
Case 5A: diff_pos=50, gross=50, delta=0
Case 5B: diff_neg=-50, gross=-50, delta=0
Case 6: optimal_in=0, gross=-1, quote_is_some=false, quote_valid=false
test tests::test_case_1_valid_losing_grid_vs_refinement_sentinel ... ok
test tests::test_case_2_zero_result_minus_one_actually_measured ... ok
test tests::test_case_5_arithmetic_consistency_and_mismatched_rejection ... ok
test tests::test_case_6_no_zero_record_sentinel_accepted ... ok
Case 4: evals=3, optimal_in=0, gross=-1, quote_is_some=false, quote_valid=false
Case 3: grid_size=30, computed_lo=15, chosen_in=30, delta_in=0
test tests::test_case_4_all_errors_none ... ok
test tests::test_case_3_deadline_cached_quote_30_vs_lo_15 ... ok

test result: ok. 6 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
```

---

## 5. 验收脚本综合裁决矩阵 (`test_t045_sizefix.py`)

运行主测试脚本 `python3 test_t045_sizefix.py`，全量执行 21 项硬性指标核查：

```text
=== [5] Evaluation Matrix ===
[PASS] sha_T042_quote_source/tri_size.rs: diff_chars=0
[PASS] sha_T042_quote_source/tri_quote.rs: diff_chars=0
[PASS] sha_T043_size_source/two_leg.rs: diff_chars=0
[PASS] sha_T043_size_source/quote_types.rs: diff_chars=0
[PASS] sha_T028_engine_source/tri_runner.rs: diff_chars=0
[PASS] sha_T043_primary_initial_arithmetic.json: diff_chars=0
[PASS] patch_exists: size_bytes=8065
[PASS] patch_targets_match: found=['b/rh_tri/src/size.rs', 'b/rh_engine/src/tri_runner.rs'] expected=['b/rh_tri/src/size.rs', 'b/rh_engine/src/tri_runner.rs']
[PASS] patch_dry_run_ok: exit_code=0
[PASS] patch_apply_ok: exit_code=0
[PASS] orig_tri_unchanged: hash=8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d
[PASS] orig_eng_unchanged: hash=14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6
[PASS] rustc_available: path=/opt/homebrew/bin/rustc
[PASS] harness_compile_ok: exit_code=0
[PASS] harness_run_ok: exit_code=0
[PASS] case_1_losing_grid_vs_sentinel: status=ok
[PASS] case_2_measured_minus_one_valid: status=ok
[PASS] case_3_deadline_cached_quote_30: status=ok
[PASS] case_4_all_errors_none: status=ok
[PASS] case_5_arithmetic_consistency: status=ok
[PASS] case_6_no_zero_record_sentinel: status=ok

TOTAL=21 PASSED=21 FAILED=0 PASS_RATE=100.00% DEGENERATE=False VERDICT=POSITIVE
```

### 判据与退化检查
- 检查项总数 `TOTAL = 21`，通过数 `PASSED = 21`，失败数 `FAILED = 0`；
- 通过率 `PASS_RATE = 100.00%`；
- 分母退化标志 `DEGENERATE = False`（`TOTAL != 0`，样本无退化）；
- 最终裁决由布尔变量拼装输出：`VERDICT = POSITIVE`。

---

## 6. 文件与状态声明

- **允许修改文件名单约束**：本任务仅生成/修改了以下 4 个白名单文件：
  1. `tools/chain_census/t045_sizefix.patch`
  2. `tools/chain_census/t045_sizefix_harness.rs`
  3. `test_t045_sizefix.py`
  4. `ops/tri3/T045_SIZEFIX_CN.md`
- **只读原始文件完整性**：未修改任何只读源文件、未修改其他工作树、未修改二进制或远程检出；
- **生产环境状态**：生产与运行环境保持不变（`production/runtime UNCHANGED`），补丁保持未合入（`Keep patch not merged/applied to originals`），待评审后方可集成。
