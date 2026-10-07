# T049 生产 API 与集成构建兼容性清单（T049_APICOMPAT_CN）

## 1. 概述与核心规则遵循

本清单为针对提议的 `quote_valid` 字段以及 `cachepair` 缓存修复方案构建的独立生产 API 与集成构建兼容性清单。本评估严格基于提供的 7 个固定原始输入源文件，不涉及并发变更中的工作区，不部署任何生产二进制。

### 规则执行记录
1. **文本清单检查结果，不能代替真实编译**：
   - 文本检查状态：`VERDICT_STATUS=PASS`；API 编译对应仍 UNKNOWN
   - 检查项通过：`PASSED_CHECKS=3/3`（`diff=0`）
   - 检查项失败：`FAILED_CHECKS=0/3`（`diff=0`）
   - 显式通知：结论为负是可接受、甚至预期的结果，不进行粉饰。
2. **禁止使用形容词替代精确计算**：
   - 所有对比均标明实际值（`actual`）、期望值（`expected`）与差值（`diff = actual - expected`）。无法折算的项目显式说明原因。
3. **判据退化显式报告与隔离**：
   - 外部 Cargo.lock / Workspace Manifest 清单项实际提供数量 `actual=0`，期望数量 `expected=1`，差值 `diff=-1`。因样本量 `n=0`，显式标注 `DEGENERATE` 并排除出总裁决，不混入总体裁决。

---

## 2. 原始输入源文件指纹与行跨度

所有输入文件均来自固定原始源文件路径，提取的字节数、行数与 SHA256 指纹如下表所示：

| 文件标识 | 相对输入路径 | 字节数 (bytes) | 物理行数 (lines) | SHA256 哈希值 |
| :--- | :--- | :--- | :--- | :--- |
| `tri_runner` | `T028_engine_source/tri_runner.rs` | 17,535 | 444 | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` |
| `main` | `T028_engine_source/main.rs` | 67,730 | 1,772 | `2ff1feb06d4e12a2b4c4fc2850f945d3688d8ec529073d321d4a05b46c575d1b` |
| `worker_pool` | `T028_engine_source/worker_pool.rs` | 12,010 | 315 | `83c84e10466aa804d20b5aff72c2dc71e33f24e6c8f24174790a323090aaca25` |
| `tri_size` | `T042_quote_source/tri_size.rs` | 6,012 | 193 | `8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d` |
| `tri_quote` | `T042_quote_source/tri_quote.rs` | 3,734 | 131 | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` |
| `quote_types` | `T043_size_source/quote_types.rs` | 16,967 | 602 | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` |
| `two_leg` | `T043_size_source/two_leg.rs` | 10,279 | 363 | `d43528480d273164c04c401595d1ff83ae58fdd5720b138c2cc218bda07be7e6` |

---

## 3. 核心结构体 API 映射与初始化器统计

### 3.1 `CycleQuoteResult`
- **定义位置**：`tri_quote.rs` 行跨度 `[38, 49]`
- **结构体字段**：
  1. `leg_outs: [ruint::aliases::U256; 3]`
  2. `total_out: ruint::aliases::U256`
  3. `gross_profit: rh_quote::types::SignedU256`
  4. `fees_pips: [Option<u32>; 3]`
  5. `ticks_crossed: [Option<usize>; 3]`
- **`amount_in` 存在性检验**：
  - `actual_present = False`，`expected_present = False`，`diff = 0`。
  - **重要事实**：`CycleQuoteResult` **不包含 `amount_in` 字段**。在下游使用中，任何试图访问 `quote.amount_in` 的操作均属于捏造字段（Fabricated Field），会导致编译报错（Rust E0609）。下游消费必须跟踪配对的调用方输入（Caller Input，如 `best.optimal_amount_in`）。
- **初始化器位置**：
  - 数量：`1` 处
  - 详情：`tri_quote.rs` 行跨度 `[124, 130]`（字段：`leg_outs`, `total_out`, `gross_profit`, `fees_pips`, `ticks_crossed`）

### 3.2 `BestSizeResult`
- **定义位置**：`tri_size.rs` 行跨度 `[18, 24]`
- **结构体字段**：
  1. `optimal_amount_in: ruint::aliases::U256`
  2. `gross_profit: rh_quote::types::SignedU256`
  3. `net_profit: rh_quote::types::SignedU256`
  4. `evals: usize`
  5. `quote: Option<CycleQuoteResult>`
- **初始化器位置**：
  - 数量：`2` 处
  - 详情 1：`tri_size.rs` 行跨度 `[102, 108]`（网格为空早期返回哨兵）
  - 详情 2：`tri_size.rs` 行跨度 `[186, 192]`（黄金分割搜索最优收敛结果）

### 3.3 `TriDecisionRecord`
- **定义位置**：`tri_runner.rs` 行跨度 `[59, 74]`
- **结构体字段**：
  1. `block: u64`
  2. `block_ts: f64`
  3. `trigger_pool: String`
  4. `cycle: TriCycleJson`
  5. `best_in: String`
  6. `legs_out: [String; 3]`
  7. `gross_raw: String`
  8. `gross_usd: Option<f64>`
  9. `net_usd: Option<f64>`
  10. `state_complete: bool`
  11. `state_incomplete_reason: Option<String>`
  12. `hooked_skipped: usize`
  13. `gas_estimate: String`
- **`quote_valid` 存在性与变更影响**：
  - 基线现状：`actual_present = False`，`expected_present = False`，`diff = 0`。
  - 初始化器计数：在提供的源文件中仅有 `1` 处初始化（`tri_runner.rs` 行跨度 `[348, 372]`）。
  - 若向 `TriDecisionRecord` 增加 `quote_valid: bool` 字段：
    - 已提供源文件中需更新初始化器：`actual=1, matching=0, diff=1`。若未在 `tri_runner.rs:348` 显式初始化，Rust 编译器将报 `E0063: missing field quote_valid`。
    - 外部未知 crate（如 `rh_replay`、未提供的测试文件等）：标记为 `UNKNOWN_EXTERNAL`。

---

## 4. 缓存 Quote 的所有权与函数参数类型分析

### 4.1 所有权语义
- 在 `tri_size.rs` 中：
  - 网格探测时记录 `best_grid_quote: Option<CycleQuoteResult> = None`。
  - 最终赋值：
    ```rust
    let final_quote: Option<CycleQuoteResult> = if final_x == best_grid_size {
        best_grid_quote
    } else {
        quote_cycle(cycle, pool_metas, states, local_windows, v2_fee_table, final_x).ok()
    };
    ```
  - `BestSizeResult` 持有 `quote: Option<CycleQuoteResult>` 的所有权（Value-Moved，生命周期参数标注数 `0`）。
- 在 `tri_runner.rs` 中：
  - 调用端借用读取：`match &best.quote { Some(q) => ... q.leg_outs ... None => ... }`。
  - 读取模式为不可变借用（`&Option<CycleQuoteResult>`），无所有权争用。

### 4.2 配对验证约束（Cachepair Validation）
- 由于 `CycleQuoteResult` 不存储输入的 `amount_in`，因此 `quote` 的合法性依赖于与 `optimal_amount_in`（即 `final_x`）的同步配对。
- 如果在中间逻辑仅传递缓存的 `CycleQuoteResult` 而丢弃了对应的 `amount_in`，下游无法反推输入规模。因此缓存必须以元组 `(U256, CycleQuoteResult)` 或依托外层容器 `BestSizeResult` 进行整体配对管理。

---

## 5. 依赖要求与离线集成构建计划

### 5.1 依赖环境与构建剖析
当前仅提供了 7 个松散 Rust 源码片段，缺少完整的上游环境配置文件：
- `workspace_cargo_lock`：`MISSING_FROM_SUPPLIED_INPUTS`（未提供）
- 关键外部依赖 crate：`rh_core`, `rh_quote`, `rh_engine`, `rh_replay`, `ruint`, `serde`
- `compiler_profile`：`UNKNOWN_UNPROVIDED_MANIFESTS`（未提供）
- `rust_edition`：`UNKNOWN_UNPROVIDED_MANIFESTS`（未提供）

### 5.2 构建状态与防伪造声明
- **严禁伪造 Cargo 构建环境**：在 std-only harness 下通过 mock trait/types 进行编译，**不能证明**真实生产 crate 的 API 兼容性。
- **总体编译状态**：`compile_status = UNKNOWN_NOT_EXECUTED`。
- **生产二进制部署**：`binaries_deployed_count = 0`。

### 5.3 后续集成构建计划步骤
1. **环境快照锁定**：获取包含完整工作区依赖树的真实 `Cargo.lock`，锁定依赖版本（如 `ruint` 版本、`serde` 版本）。
2. **源码树同步**：引入完整 `rh_core`、`rh_quote` 等内部 crate 源码，配置外部离线只读 target 目录（`offline locked target external`）。
3. **字段变更同步**：
   - 在 `TriDecisionRecord` 添加 `pub quote_valid: bool`。
   - 同步修改 `tri_runner.rs:348` 处结构体实例化，仅将真实 quote 与请求输入成对核对，并验证 gross==total_out-input、terminalout==lastleg、各腿正输出后赋值 quote_valid；Some 本身不足。
   - 检查并适配 `rh_replay` 等外部 crate 中关于 `TriDecisionRecord` 的反序列化或构造点。
4. **编译告警与兼容性验证**：
   - 运行真实 `cargo check --offline`，确认无 `E0063`（缺少字段）、无 `E0609`（未知字段）编译错误。
   - 检查编译警告并保持零破坏性。

---

## 6. 自动化检验判据与测试套件汇总

自动化测试脚本 `test_t049_apicompat.py` 执行情况如下：

| 测试用例名称 | 检验目标 | 判据与差值 | 结果状态 |
| :--- | :--- | :--- | :--- |
| `test_e2e_real_sources_fingerprints` | 端到端验证提供源码的存在性与指纹 | 7 个文件全部存在，指纹匹配，diff=0 | PASS |
| `test_cycle_quote_result_no_amount_in_and_fake_field_negative` | 验证 `CycleQuoteResult` 无 `amount_in`，且伪造字段被检出 | 真实无 `amount_in` (diff=0)；注入字段后触发 FAIL (diff=1) | PASS |
| `test_quote_valid_addition_initializer_impact` | 验证新增 `quote_valid` 需更新所有已提供初始化点 | 当前存在 1 处初始化点未匹配新增字段，diff=1 | PASS |
| `test_missing_field_detection` | 验证删除必选字段（如 `quote`）能被准确识别 | 缺少字段时准确报警，diff=1 | PASS |
| `test_malformed_snapshot_handling` | 验证输入源缺失或畸变时的防御行为 | 文件不存在时标识 `NONE_FILE_NOT_FOUND` | PASS |
| `test_mock_types_cannot_prove_real_crate_api_compat` | 验证 mock 无法代表真实编译状态 | `compile_status = UNKNOWN_NOT_EXECUTED`，无伪造 cargo | PASS |
| `test_degeneracy_detection_and_isolation` | 验证退化指标（n=0）被识别并排除 | 1 项退化指标标为 DEGENERATE 并排除出总判 | PASS |

- **总计测试用例数**：7
- **通过测试数**：7
- **失败测试数**：0
- **测试执行耗时**：0.022s
