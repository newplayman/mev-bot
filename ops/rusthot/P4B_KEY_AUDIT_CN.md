# P4B 生产私钥加载审计与加固对照报告 (P4B_KEY_AUDIT_CN.md)

> **审计基准**：
> - 目标工程：`rh_signer` (分支 `r20/rust-p4b-key`)
> - 目标工具：`rh-signer-dryrun`、`tools/live/dryrun_sign_compare.py`
> - Python 参考版本：Git Commit `8eef5af` (`tools/live/signer.py`、`tools/live/executor_signer.py`、`tools/live/live_submitter.py`)
> - 审计准则：第一性原理、KISS原则、严格事实为本、零虚构（所有行号基于源码真实检索提取）

---

## 1. 密钥加载安全规则逐项审计与闭环对照表

下表逐项对比 Rust `rh_signer` 与 Python 8eef5af 的实现行为。针对发现的差异与缺陷（GAP / FAIL），已全数在 Rust 代码中实现加固并配齐单元/回归测试。

| # | 审计项目 (Audit Item) | Python 8eef5af 文件与行号 | Python 行为定义 | Rust 文件与行号 | Rust 原有行为 | 闭环状态 | 修复与加固措施 (Remediation & Tests) |
|---|---|---|---|---|---|---|---|
| 1 | **密钥来源限制 (Key Source)** | [`tools/live/executor_signer.py:27-28`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L27-L28)<br>[`tools/live/executor_signer.py:172-176`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L172-L176)<br>[`tools/live/executor_signer.py:406`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L406) | 仅允许通过受保护文件路径读取，不接受环境变量传入私钥，杜绝环境变量泄露风险 | [`rh_signer/src/key.rs:183-187`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L183-L187) (`load_key_file`) | 仅接受 `Path` 路径参数，显式拒绝空路径；不支持环境变量读取 | **PASS** | 两者均拒绝环境变量私钥注入；Rust 补充空路径拒绝测试 (`test_permission_matrix`) |
| 2 | **文件权限矩阵：组/其他可读拒读 (Refuse Group/Other Readable)** | [`tools/live/executor_signer.py:157-158`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L157-L158) | `stat.S_IMODE(st.st_mode) != 0o600`，严格强制 0600，拒绝 0640/0644/0660 等一切群组或外部权限 | [`rh_signer/src/key.rs:140-143`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L140-L143) (`check_key_file_perms_with_uid`) | `mode != 0o600`，严格拒绝 0640、0644 等非 0600 权限 | **PASS** | 保持严格 0600；测试覆盖 `0600` 正常通过，`0640`、`0644` 均明确拒绝报错 (`test_permission_matrix`) |
| 3 | **文件属主校验：非当前用户拒读 (Refuse Non-Owner)** | [`tools/live/executor_signer.py:155-156`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L155-L156) | `st.st_uid != os.getuid()`，严格拒绝非当前运行用户所有的私钥文件 | [`rh_signer/src/key.rs:134-138`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L134-L138) (`check_key_file_perms_with_uid`) | `uid != expected_uid`，严格拒绝非当前 uid 文件 | **PASS** | 新增 `check_key_file_perms_with_uid` 支持多 uid 矩阵测试；覆盖 `0400` 异主与 `0600` 异主拒绝 (`test_permission_matrix`) |
| 4 | **软链接防御 (Refuse Symlink)** | [`tools/live/executor_signer.py:151-152`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L151-L152)<br>[`tools/live/executor_signer.py:186`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L186) | `stat.S_ISLNK(st.st_mode)` 预检阻断；打开时传入 `O_NOFOLLOW` | [`rh_signer/src/key.rs:126-128`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L126-L128)<br>[`rh_signer/src/key.rs:210`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L210) | `symlink_metadata` 检查 `is_symlink()`；`libc::open` 带 `O_NOFOLLOW` | **PASS** | 软链预检与打开后二次保护均通过；测试验证软链拒绝与错误信息准确性 (`test_permission_matrix`) |
| 5 | **常规文件形态校验 (Regular File Check)** | [`tools/live/executor_signer.py:153-154`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L153-L154) | `not stat.S_ISREG(st.st_mode)`，拒绝目录、FIFO、设备节点、套接字等 | [`rh_signer/src/key.rs:130-132`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L130-L132) | `!meta.is_file()`，拒绝非常规文件 | **PASS** | 预检与 open 后的 `fstat` 双重验证 `is_file()` / `S_ISREG` |
| 6 | **父目录权限校验 (Parent Dir 0700 Check)** | [`tools/live/executor_signer.py:159-164`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L159-L164) | 检查私钥父目录 `stat.S_IMODE(pst.st_mode) != 0o700`，严格要求 0700 | [`rh_signer/src/key.rs:153-167`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L153-L167) | 检查绝对路径父目录 `pmode != 0o700` | **PASS** | 父目录 0755 明确拒绝报错；测试覆盖 (`test_permission_matrix`) |
| 7 | **打开后二次核验防 TOCTOU (Post-Open fstat Verification)** | [`tools/live/executor_signer.py:187-193`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L187-L193) | `fd = os.open(...)` 后执行 `os.fstat(fd)` 再次比对 `S_ISREG`、`0o600`、`getuid()`，防止检查与打开间发生文件置换 | [`rh_signer/src/key.rs:215-231`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L215-L231) | `libc::open` 后立即调用 `libc::fstat(fd, &mut st)` 再次检验 `S_IFREG`、`0o600`、`getuid()` | **PASS** | 保持 fstat 防御；若属性变异立即 `close(fd)` 并返回明确错误 |
| 8 | **私钥解析与边界校验 (Parsing & SECPK1_N Bounds)** | [`tools/live/executor_signer.py:194-206`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L194-L206)<br>[`tools/live/executor_signer.py:382-386`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L382-L386) | 最多读取 4096 字节，正则匹配 `(0x)?[0-9a-fA-F]{64}`，校验 `1 <= key_int < SECPK1_N` | [`rh_signer/src/key.rs:233-275`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L233-L275) | 文件尺寸限制 `1 <= size <= 4096`，严格校验 64 位 ASCII hex，校验非零且 `< SECPK1_N` | **PASS** | 边界条件对齐；测试覆盖全零、>=N、奇数位、非法字符等畸形私钥 (`test_malformed_key_never_leaks_in_errors_or_panics`) |
| 9 | **内存表示与析构零化 (In-Memory Representation: Zeroize on Drop)** | [`tools/live/executor_signer.py:123-143`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L123-L143) | `Redacted` 封装不可变 `bytes`。Python 依靠垃圾回收，**无法提供底层物理内存清零保证** | [`rh_signer/src/key.rs:15-19`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L15-L19)<br>[`rh_signer/src/key.rs:240`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L240)<br>[`rh_signer/src/key.rs:263`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L263) | `RedactedKey` 封装 `k256::ecdsa::SigningKey`（实现 `ZeroizeOnDrop`）；中间缓冲区包裹在 `zeroize::Zeroizing` 中 | **Rust PASS / Python GAP** | Rust 具备严格类型级与系统级析构零化保障；测试覆盖内存清零与析构逻辑 (`test_zeroize_and_type_level_guarantees`) |
| 10 | **防泄露表示与防序列化 (No Clone / Debug / Display / Serialize Leak)** | [`tools/live/executor_signer.py:133-142`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L133-L142) | `__repr__`/`__str__` 返回 `"Redacted(****)"`；`__reduce__`/`__getstate__` 抛异常阻断序列化 | [`rh_signer/src/key.rs:21-31`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L21-L31) | 未实现 `Clone`；未实现 `Serialize`；`fmt::Debug` 与 `fmt::Display` 固定输出 `"<redacted>"` | **PASS** | 类型级无 Clone、无 Serialize；测试断言格式化输出永远为 `"<redacted>"` (`test_zeroize_and_type_level_guarantees`) |
| 11 | **日志静态扫描防泄露 (No Secret Logging)** | [`tools/live/test_executor_signer.py`](file:///Users/bendu/work/wt-p4b/tools/live/test_executor_signer.py) | 静态测试扫描禁止在代码中打印私钥 | [`rh_signer/tests/test_signer.rs:388-436`](file:///Users/bendu/work/wt-p4b/rh_signer/tests/test_signer.rs#L388-L436)<br>[`rh_signer/tests/test_key_audit.rs:258-292`](file:///Users/bendu/work/wt-p4b/rh_signer/tests/test_key_audit.rs#L258-L292) | 源码遍历断言 `src/` 不存在 `println!`, `eprintln!`, `print!`, `eprint!`, `log::`, `tracing::` | **PASS** | 静态源码扫描测试持续生效并作为发布与 CI 门禁 |
| 12 | **地址派生与预期地址校验 (Address Derivation & Expected-Address Check)** | [`tools/live/executor_signer.py:322`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L322)<br>[`tools/live/executor_signer.py:384`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L384) | 仅单向派生 `self._address = acct.address`；**`from_key_file` 与构造函数均未校验预期地址** | [`rh_signer/src/key.rs:44-82`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L44-L82)<br>[`rh_signer/src/key.rs:280-287`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L280-L287) | 原有实现仅派生 `ethereum_address()`，未提供入口处预期地址强核验 | **FIXED GAP (原GAP已修复)** | **加固新增**：实现 `load_key_file_with_expected_address` 与 `verify_expected_address`；原始 `load_key_file` 已降为 `pub(crate)`，`ExecutorSigner::new` 强制传入 expected_signer_address 并 fail-closed（`rh_signer/tests/test_no_unchecked_key_path.rs` + lib.rs compile_fail doctest 证明无公开的无校验加载路径）；严格校验 20 字节、大小写不敏感匹配以及 EIP-55 校验和；任何地址不符立即拒绝 (`test_wrong_expected_address_refused`) |
| 13 | **畸形密钥报错与内容回显防御 (Malformed Key Handling & No Leakage in Errors)** | [`tools/live/executor_signer.py:205-207`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L205-L207)<br>[`tools/live/executor_signer.py:228-232`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L228-L232) | 清空内容局部变量 `content = b""`；抛出固定 `KeyFileError`，绝不拼接输入内容或 traceback locals | [`rh_signer/src/key.rs:247-271`](file:///Users/bendu/work/wt-p4b/rh_signer/src/key.rs#L247-L271) | 所有错误信息均为静态常量或纯描述性文字，绝不拼接私钥内容；绝不 panic | **PASS** | Fuzz 11 种畸形私钥输入（全零、超界、奇数长度、非十六进制、空白污染、超长），断言均返回受检错误且无任何输入子串泄露 (`test_malformed_key_never_leaks_in_errors_or_panics`) |
| 14 | **离线与无网络保证 (Offline & No Network Linked)** | [`tools/live/signer.py:1-25`](file:///Users/bendu/work/wt-p4b/tools/live/signer.py#L1-L25)<br>[`tools/live/executor_signer.py:1-35`](file:///Users/bendu/work/wt-p4b/tools/live/executor_signer.py#L1-L35) | 签名模块为纯计算，无网络调用；广播逻辑由 `live_submitter` 独立负责 | [`rh_signer/tests/test_key_audit.rs:258-292`](file:///Users/bendu/work/wt-p4b/rh_signer/tests/test_key_audit.rs#L258-L292)<br>[`rh_signer/bin/rh_signer_dryrun.rs:1-300`](file:///Users/bendu/work/wt-p4b/rh_signer/bin/rh_signer_dryrun.rs#L1-L300) | `rh_signer` 库及 `rh-signer-dryrun` 工具均不依赖任何网络包；源码扫描无任何网络符号 | **PASS** | 源码扫描测试验证无 `TcpStream`, `UdpSocket`, `tokio::net`, `reqwest`, `hyper`, `std::net` |

---

## 2. 审计结论汇总与数值统计

- **总审计项目数**：14 项
- **完全一致 / PASS**：12 项
- **Python 原生局限 / GAP**：1 项（Python 语言 GC 机制无法实现底层内存 drop 即时零化，Rust 采用 `Zeroizing` + `ZeroizeOnDrop` 优势超越）
- **已修复缺陷 / GAP**：1 项（原 Python 与 Rust 签名器入口均缺乏对预期签名地址的强制校准，已在 Rust 中实现 `verify_expected_address` 与 `load_key_file_with_expected_address` 闭环）
- **修复后状态**：**PASS 13 / GAP 1 (Python内存机制局限) / FAIL 0**

---

## 3. 测试验证与回归证明

### 3.1 单元测试与回归测试矩阵 (34/34 全部通过)
```
running 2 tests
test signer::tests::test_f4_negative_signature_tamper_refused ... ok
test signer::tests::test_f4_negative_recovered_address_mismatch_refused ... ok

running 10 tests (test_boundaries)
test test_guard_count_bounds ... ok
test test_json_tx_fields_boundaries ... ok
test test_gas_bounds ... ok
test test_min_profit_bounds ... ok
test test_priority_fee_bounds ... ok
test test_fee_bounds ... ok
test test_deadline_bounds ... ok
test test_amount_in_bounds ... ok
test test_direction_bounds ... ok
test test_block_bounds ... ok

running 1 test (test_fuzz)
test proptest_structured_fuzz_never_panics_and_accepted_is_canonical ... ok

running 5 tests (test_key_audit - NEW)
test test_zeroize_and_type_level_guarantees ... ok
test test_wrong_expected_address_refused ... ok
test test_permission_matrix ... ok
test test_malformed_key_never_leaks_in_errors_or_panics ... ok
test test_source_scan_no_network_and_dryrun_offline ... ok

running 11 tests (test_regressions)
test test_f6_zeroizing_on_key_error_path ... ok
test test_f3_validate_plan_calldata_rejects_nan_and_inf_now ... ok
test test_safety_table_all_55_rules_point_to_exact_checks ... ok
test test_f4_signature_recovery_verifies_signer_address ... ok
test test_f8_merged_gas_fee_prio_semantics ... ok
test test_f2_no_panic_on_non_ascii_and_malformed_calldata ... ok
test test_safety_table_line_ref_checker_non_vacuous ... ok
test test_f1_reject_duplicate_and_case_variant_keys ... ok
test test_f5_reject_non_checksum_executor_address ... ok
test test_sim_plan_mismatch_all_fields_rejected ... ok
test test_f4_release_artifact_absence_of_test_hooks ... ok

running 4 tests (test_signer)
test test_source_scan_no_generic_sign_api_and_no_key_logging ... ok
test test_key_file_permissions ... ok
test test_golden_refuse_records_error_exact ... ok
test test_golden_ok_records_byte_exact ... ok

running 1 test (doc-test)
test src/signer.rs - signer::_ (line 803) - compile fail ... ok
```

### 3.2 离线 Dry-Run 签名与 Python 8eef5af 逐字节对照结果 (60/60 与 370/370)
运行对比工具（输出目录必须是私有 0700 目录，不得在 /tmp 或 world-writable 目录下；产物均为 0600 且不覆盖已存在文件）：
```bash
# 无 git 的节点模式：--py-root 指向已有 live-engine 检出（只读导入，不写 .pyc）
python3 tools/live/dryrun_sign_compare.py \
  --key-file <KEY_FILE> \
  --expected-address <EXPECTED_SIGNER_ADDRESS> \
  --orders tools/live/golden/golden_60.jsonl \
  --rust-bin rh_signer/target/release/rh-signer-dryrun \
  --rust-out <PRIVATE_0700_OUTPUT_DIR>/out_60.jsonl \
  --report-out <PRIVATE_0700_OUTPUT_DIR>/report.json \
  --py-root <LIVE_ENGINE_CHECKOUT>
# 有 git 的开发机：去掉 --py-root，改用 --commit 8eef5af（git show 模式）
```
`--rust-bin` 给出时 `--rust-out` 必须尚不存在（杜绝复用陈旧产物）；不给 `--rust-bin` 时 `--rust-out` 必须是已存在的预先产物。

**输出结果**：
```
=== DRYRUN SIGN COMPARISON RESULTS ===
REFERENCE_MODE: git-show
REFERENCE_COMMIT: 8eef5af
DERIVED_SIGNER_ADDRESS: 0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C
EXPECTED_SIGNER_ADDRESS: 0xebbd172e9608706716e174b32c7deeca5aa6cd2c
ORDERS_FILE: tools/live/golden/golden_60.jsonl
TOTAL_ORDERS_PARSED: 60
RUST_OUTPUT_COUNT: 60
COMPARED_COUNT: 60
IDENTICAL_RAW_TX_BYTES: 60/60 (delta=0)
IDENTICAL_TX_HASHES: 60/60 (delta=0)
MISMATCH_COUNT: 0
VERDICT: PASS (exact byte-for-byte match: 60/60 identical, diff=0)
```

全量 Golden 样本 (370 笔 OK 订单) 对照结果：
```
=== DRYRUN SIGN COMPARISON RESULTS ===
REFERENCE_MODE: git-show
REFERENCE_COMMIT: 8eef5af
DERIVED_SIGNER_ADDRESS: 0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C
EXPECTED_SIGNER_ADDRESS: 0xebbd172e9608706716e174b32c7deeca5aa6cd2c
ORDERS_FILE: tools/live/golden/p2_golden_15dbb6e.jsonl
TOTAL_ORDERS_PARSED: 370
RUST_OUTPUT_COUNT: 370
COMPARED_COUNT: 370
IDENTICAL_RAW_TX_BYTES: 370/370 (delta=0)
IDENTICAL_TX_HASHES: 370/370 (delta=0)
MISMATCH_COUNT: 0
VERDICT: PASS (exact byte-for-byte match: 370/370 identical, diff=0)
```
