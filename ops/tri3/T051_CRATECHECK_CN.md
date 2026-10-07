# T051 Crate 离线构建检验与补丁验证报告（T051_CRATECHECK_CN）

## 1. 概述与核心规则遵循

本报告为针对 `T051_build_inputs` 下提供的固定原始源代码归档（`source_snapshot.tar`）与冻结补丁（`frozen_sizefix.patch`）执行的独立离线 Cargo 构建检查与静态 API 兼容性验证报告。本任务属于真实 Crate 编译与 API 证据收集（明确位于此前 T045 范畴之外），不修改历史 T045 实现，不扩充预算，不访问任何动态变更的工作区，不涉及任何远程或正在运行的节点。

### 规则执行记录
1. **结论动态拼装，禁止写死结论性语句**：
   - 裁决状态：`VERDICT_STATUS=BLOCKED`
   - 已评估检查项总数：`TOTAL_CHECKS=5`
   - 检查项通过：`PASSED_CHECKS=3/5`（`diff=actual-expected=3-5=-2`）
   - 检查项受阻：`BLOCKED_CHECKS=2/5`（`diff=actual-expected=2-0=+2`）
   - 检查项失败：`FAILED_CHECKS=0/5`（`diff=actual-expected=0-0=0`）
   - 退化判据项：`DEGENERATE_CHECKS=1`（样本量 `n=0`，显式隔离）
   - 显式声明：结论为负或受阻是可接受、甚至预期的结果，绝不粉饰。
2. **禁止使用形容词替代精确计算**：
   - 所有对比项均附带实际值（`actual`）、期望值（`expected`）与差值（`diff = actual - expected`）。无法折算的项目显式标注说明「无法折算，原因是 X」。
3. **判据退化显式报告与隔离**：
   - `rh_engine` 依赖清单 `rh_engine/Cargo.toml` 实际提供数量 `actual=0`，期望数量 `expected=1`，差值 `diff=-1`。因样本量 `n=0`，显式标明 `DEGENERATE` 并排除出总判，不混入总体裁决。

---

## 2. 原始输入源文件指纹与不可变包哈希

所有输入文件均位于只读路径 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_build_inputs`：

| 输入文件标识 | 文件大小 (bytes) | 实际 SHA256 哈希值 | 期望 SHA256 哈希值 | 校验差值 (`diff`) | 状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `frozen_sizefix.patch` | 10,233 | `1ac479346129a37a903c2dc58ac4bf0b2320a9fdacc56d3fd51399d2155cccdd` | `1ac479346129a37a903c2dc58ac4bf0b2320a9fdacc56d3fd51399d2155cccdd` | 0 | PASSED |
| `source_snapshot.tar` | 389,120 | `8a89d6df46c08f6c3c6bd104f04316d4dd3946fd11492696b3e86b4d5e1ace1f` | `8a89d6df46c08f6c3c6bd104f04316d4dd3946fd11492696b3e86b4d5e1ace1f` | 0 | PASSED |
| `rh_tri.Cargo.toml` | 541 | `7b8b76ca98485cbf4dad12727dc23ceceb8ad4f31d4709c893ec68143b508aa8` | `7b8b76ca98485cbf4dad12727dc23ceceb8ad4f31d4709c893ec68143b508aa8` | 0 | PASSED |
| `rh_quote.Cargo.toml` | 522 | `8d958f1d7a1aaaa36e15ed9a6b6e725e0390d22dd213d3ad27839598b42739fe` | `8d958f1d7a1aaaa36e15ed9a6b6e725e0390d22dd213d3ad27839598b42739fe` | 0 | PASSED |
| `rh_core.Cargo.toml` | 414 | `e3f3b49ad636d229f0888c35ddcd85c1868bce574ef89d81b3cba33a32d7562a` | `e3f3b49ad636d229f0888c35ddcd85c1868bce574ef89d81b3cba33a32d7562a` | 0 | PASSED |

---

## 3. 安全归档检验与基准 SHA 溯源（Task 1）

### 3.1 归档安全性检验
归档文件安全检查严格在解压前完成，确保无恶意注入路径：
- **绝对路径检查**：实际违规 `actual=0`，期望 `expected=0`，差值 `diff=0`。
- **路径穿越检查 (`..`)**：实际违规 `actual=0`，期望 `expected=0`，差值 `diff=0`。
- **软链接 / 硬链接检查 (`symlink/hardlink`)**：实际违规 `actual=0`，期望 `expected=0`，差值 `diff=0`。
- **白名单前缀检查**：所有 36 个成员均位于授权前缀（`rh_tri/`, `rh_quote/`, `rh_core/`, `rust_fastpath/`, `rh_engine/`），实际未授权数 `actual=0`，期望 `expected=0`，差值 `diff=0`。
- **核心文件完整性**：15 个核心关键文件全部存在，缺失数 `actual=0`，期望 `expected=0`，差值 `diff=0`，状态为 `COMPLETE`。
- **Fixture 保留原则**：所有解压文件完整持久化于输出目录 `fixtures/baseline` 中，未执行任何删除（无 unlink / rmtree / rm 操作）。

### 3.2 历史指纹比对（T042 / T028 / Frozen Patch）
- **`rh_tri/src/size.rs`**：
  - 提取文件实际 SHA256：`8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d`
  - 历史基准 T042 SHA256：`8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d`
  - 匹配状态：`MATCH`（哈希差值比特 `diff=0`）
- **`rh_engine/src/tri_runner.rs`**：
  - 提取文件实际 SHA256：`14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6`
  - 历史基准 T028 SHA256：`14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6`
  - 匹配状态：`MATCH`（哈希差值比特 `diff=0`）
- **`frozen_sizefix.patch`**：
  - 实际输入 SHA256：`1ac479346129a37a903c2dc58ac4bf0b2320a9fdacc56d3fd51399d2155cccdd`
  - 规范要求 SHA256：`1ac479346129a37a903c2dc58ac4bf0b2320a9fdacc56d3fd51399d2155cccdd`
  - 匹配状态：`MATCH`（哈希差值比特 `diff=0`）

---

## 4. Cargo Manifest、Build Scripts 与 API 结构检验（Task 1 & 2）

### 4.1 Manifest 版本与自动构建脚本审计
- **Rust Edition**：
  - `rh_tri`：`edition = "2021"`（有效）
  - `rh_quote`：`edition = "2021"`（有效）
  - `rh_core`：`edition = "2021"`（有效）
  - `rust_fastpath`：`edition = "2021"`（有效）
  - 不合规数量：`actual=0`，期望 `expected=0`，差值 `diff=0`。
- **Rust Version**：
  - `rh_tri`、`rh_quote`、`rh_core` 显式声明 `rust-version = "1.85"`（满足 `>= 1.85`）。
  - `rust_fastpath` 缺省声明，继承 Rust 2021 工具链规范。
  - 当前本地 Rust 编译器版本：`rustc 1.93.0`，版本差值（相对于 1.85 规范）：`diff = 1.93.0 - 1.85.0 = +8 个次版本`，满足要求。
- **构建脚本安全性**：
  - 检查各 Crate 下是否存在 `build.rs`：实际发现 `actual=0`，期望 `expected=0`，差值 `diff=0`。
  - 检查 Cargo.toml 中是否有自定义 `build = "..."` 配置：实际发现 `actual=0`，期望 `expected=0`，差值 `diff=0`。
  - 确认无自动执行恶意外部脚本或 secrets / envdump 风险。

### 4.2 API 结构校验（`CycleQuoteResult` 无 `amount_in`）
在 `rh_tri/src/quote.rs` 行 38-49 提取的 `CycleQuoteResult` 字段定义：
```rust
pub struct CycleQuoteResult {
    pub leg_outs: [U256; 3],
    pub total_out: U256,
    pub gross_profit: SignedU256,
    pub fees_pips: [Option<u32>; 3],
    pub ticks_crossed: [Option<usize>; 3],
}
```
- 结构体中存在 `amount_in` 字段计数：`actual=0`，期望 `expected=0`，差值 `diff=0`。
- 确证结构体本身不携带输入本金，下游调用方必须显式传入并成对处理。

---

## 5. 离线锁定编译执行与诚实受阻记录（Task 2）

编译执行严格遵循离线与锁定依赖约束：
- 编译命令：`cargo check --offline --locked --manifest-path <MANIFEST> --target-dir <TARGET_DIR>`
- 环境变量：`CARGO_INCREMENTAL=0`
- 严禁执行 `cargo test`（防止临时文件删除或网络行为），严禁网络依赖拉取，严禁绕过 `--offline`。

### 5.1 Baseline 编译执行结果
- **执行目标**：`fixtures/baseline/rh_tri/Cargo.toml`
- **退出状态码**：实际 `actual=101`，期望 `expected=0`，差值 `diff=+101`
- **状态判定**：`BLOCKED`
- **实际 Stderr 输出记录**：
```text
   Checking rh_core v0.1.0 (/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_cratecheck/fixtures/baseline/rh_core)
error: couldn't read `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_cratecheck/fixtures/baseline/rh_core/src/../../config/v2_fee_table.toml`: No such file or directory (os error 2)
  --> /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_cratecheck/fixtures/baseline/rh_core/src/v2_math.rs:128:36
   |
128 | ...ML: &str = include_str!("../../config/v2_fee_table.toml");
   |               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

error: could not compile `rh_core` (lib) due to 1 previous error
```
- **原因剖析**：`source_snapshot.tar` 仅包含 5 个模块目录源码，未包含上层仓库的 `config/v2_fee_table.toml` 静态配置文件。`rh_core` 中的 `include_str!` 编译期宏读取失败导致编译受阻。按照规则，诚实记录实际 stderr，不篡改源代码逃避错误，判定为 `BLOCKED`。

### 5.2 补丁应用与 Patched 编译执行结果
- **补丁目标**：仅应用至持久化副本 `fixtures/patched` 中的 `rh_tri/src/size.rs` 与 `rh_engine/src/tri_runner.rs`。
- **补丁应用状态**：成功应用（`diff` 注入 0 错误）。
  - 打补丁后 `rh_tri/src/size.rs` SHA256：`f97b991b6a62acebb1ad4366e58d4a4e325c40d18c266ae62a0d3e0d54936cac`
  - 打补丁后 `rh_engine/src/tri_runner.rs` SHA256：`82f7061a8fc45417ae095e4d6135710c7a8bc5853e60a26d681e20b849d894fb`
- **执行目标**：`fixtures/patched/rh_tri/Cargo.toml`
- **退出状态码**：实际 `actual=101`，期望 `expected=0`，差值 `diff=+101`
- **状态判定**：`BLOCKED`
- **实际 Stderr 输出记录**：
```text
   Checking rh_core v0.1.0 (/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_cratecheck/fixtures/patched/rh_core)
error: couldn't read `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_cratecheck/fixtures/patched/rh_core/src/../../config/v2_fee_table.toml`: No such file or directory (os error 2)
  --> /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_cratecheck/fixtures/patched/rh_core/src/v2_math.rs:128:36
   |
128 | ...ML: &str = include_str!("../../config/v2_fee_table.toml");
   |               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

error: could not compile `rh_core` (lib) due to 1 previous error
```

---

## 6. 证据范围与限制声明（Task 3）

1. **实际 Crate U256 API 证据界限**：
   - 本检查仅作为实际 Crate U256 类型接口、结构体字段、补丁行文本匹配及依赖锁定关系的静态与离线构建证据。
2. **`rh_engine` 全量构建未执行**：
   - 归档中仅提供 `rh_engine/src/tri_runner.rs` 单一文件，未提供 `rh_engine/Cargo.toml` 及其独立依赖配置。样本量 `n=0`。
   - 显式声明：`rh_engine` 全量构建无法折算与执行，原因是「归档中未提供 rh_engine/Cargo.toml 及其依赖清单」。
   - 该项标为 `DEGENERATE` 并完全隔离出总判。
3. **无生产部署二进制，无数学定理证明，无实际期望值（EV）结论**：
   - 本任务不产生任何部署二进制文件；
   - 不提出数学充要条件定理；
   - 不做出任何 EV 收益估计或盈利承诺。

---

## 7. Python 单元与回归测试验证（Task 4）

针对工具逻辑编写了全覆盖单元测试 `test_t051_cratecheck.py`，包含 9 项严格测试点：
1. `test_01_safe_archive_validation_real`：真实归档安全与完整性校验（`PASSED`）
2. `test_02_safe_archive_rejects_absolute_path`：绝对路径注入拦截（`PASSED`）
3. `test_03_safe_archive_rejects_path_traversal`：路径穿越（`..`）拦截（`PASSED`）
4. `test_04_safe_archive_rejects_symlink`：软链接注入拦截（`PASSED`）
5. `test_05_safe_archive_incomplete_marks_unknown`：成员缺失标记 UNKNOWN（`PASSED`）
6. `test_06_sha_matching_exactness`：精确哈希一致性对比（`PASSED`）
7. `test_07_manifest_and_api_rules`：Cargo.toml 规范与 API 签名检查（`PASSED`）
8. `test_08_dynamic_verdict_assembly_flips_with_variables`：结论随变量翻转，无硬编码字符串（`PASSED`）
9. `test_09_no_files_deleted_retention`：测试 Fixture 保留不删除原则（`PASSED`）

**测试运行结果**：
- 运行测试用例数：`9/9`
- 失败测试数：`0`
- 错误测试数：`0`
- 测试状态：`OK`（执行耗时 0.003s）

---

## 8. 结论汇总

依据判据变量动态组装的总判结论：
```text
VERDICT_STATUS=BLOCKED | PASSED_CHECKS=3/5 | BLOCKED_CHECKS=2/5 | FAILED_CHECKS=0/5 | DEGENERATE_CHECKS=1 (isolated) | NOTE: 结论为负或受阻是可接受、甚至预期的结果，不进行粉饰。
```
- **归档安全检查**：通过（36 个成员无路径穿越/软链接/绝对路径）
- **哈希指纹对比**：通过（T042、T028、Frozen Patch 均为 100% 对应）
- **Manifest 与 API 形状**：通过（Rust 2021 >= 1.85，`CycleQuoteResult` 无 `amount_in`）
- **Cargo 编译执行**：受阻（因缺失 `../../config/v2_fee_table.toml`，诚实报告退出码 101 与 stderr，状态 `BLOCKED`）
- **引擎全量构建**：退化隔离（样本量 `n=0`，标为 `DEGENERATE` 隔离出总判）
