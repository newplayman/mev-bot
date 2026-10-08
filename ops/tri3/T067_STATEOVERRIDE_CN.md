# T067 实际报价 RPC 状态覆盖与合成状态边界源码审计报告

## 1. 审计范围与首要原则

本审计对系统的实际调用点（quote / boot / preflight）进行 RPC `stateOverride`、EIP-1898 块选择器及本地合成状态（synthetic state）边界的静态源码审查，并建立离线证据验证器（Offline Evidence Validator）。审查对象为冻结制品 `T028_engine_source`、`T034_pipeline_source`、`T051_build_inputs/source_snapshot.tar` 中选定的 `.rs` 源码文件，以及自有源码 `rh_quote`、`rh_engine`、`rust/src/request.rs` 与 Python 报价探测工具。

遵循的核心审计准则：
1. **无死硬编码结论句**：所有结论句由判据变量与统计数值动态拼装，能随输入数据翻转。明确「结论为负是可接受、甚至预期的结果，绝不粉饰」。
2. **严禁形容词替代计算**：所有比对分析紧跟精确数值与差值（$\Delta$）。
3. **退化判据显式隔离**：当某分区样本量 $n < 10$ 时，显式标注 `DEGENERATE` 并排除出总裁决。
4. **状态类型化溯源与分界**：严谨分离真实固定块状态（`REAL_FIXED_BLOCK`）、注入状态覆盖（`INJECTED_STATE_OVERRIDE`）、本地合成储备（`SYNTHETIC_RESERVES`）与最新块回退（`LATEST_FALLBACK`）。
5. **铁律声明**：本地模型正确性绝不能作为历史已执行成交（executed fill）的认证证据（`LOCAL_MODEL_CANNOT_AUTHENTICATE_HISTORICAL_FILL`）。
6. **未解析模块标记 UNKNOWN**：禁止因字面量缺失妄断为全程序缺失；外部或动态辅助模块明确标记为 `UNKNOWN`。

---

## 2. 源码调用点精确枚举（Exact SHA / Line / Function Body）

### 2.1 锚点与调用点明细表

| 锚点标识 | 源码文件路径 | 文件 SHA256 | 行号范围 | RPC 方法 / 机制 | 块选择器类型 | 状态覆盖 (`stateOverride`) | 业务用途 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `T028_main_probe_rpc_calls` | `T028_engine_source/main.rs` | `2ff1feb06d4e12a2b4c4fc2850f945d3688d8ec529073d321d4a05b46c575d1b` | 行 523–535 | `eth_call` | `LATEST_LITERAL` (`"latest"`) | 无 (参数长度为 2) | 节点启动探针预检 (`probe_rpc_calls`) |
| `T028_live_rpc_call_raw` | `T028_engine_source/live_rpc.rs` | `9bea5f480b15022adce362179fb758ce34d7150205d4dc6826d4b2da1e879d7a` | 行 365–380 | 动态透传 | `PASSTHROUGH` | 无 (保持原 params 数组) | 底层 HTTP 传输重发与统计 |
| `T034_pipeline_bootstrap_block_ref` | `T034_pipeline_source/pipeline.rs` | `373ec49a764d410a202a49a7699de520af80eac4cf68f2b9f441d86dcfe6e95b` | 行 193–205 | 外部模块子调用 | `NUMERIC_HEX_BLOCK` (`0x{:x}`) | 无 | 启动初始化 (`init_v3/v4_window`) |
| `T034_pipeline_window_state_overrides` | `T034_pipeline_source/pipeline.rs` | `373ec49a764d410a202a49a7699de520af80eac4cf68f2b9f441d86dcfe6e95b` | 行 1121–1139 | 内存状态写入 | 不适用 (内存) | 是 (`SYNTHETIC_LOCAL_OVERRIDE`) | 本地 store 状态覆盖 (`window_state_overrides`) |
| `rust_request_call_at_eip1898` | `rust/src/request.rs` | `5bc853e9293f66d85f59b88f690dbd75172742e24d1c318342e644cc9b626b0e` | 行 95–105 | `eth_call` | `EIP1898_CANONICAL_BLOCK_HASH` | 无 (严格固定 2 参数) | 规范固定块归档调用 (`archive_eip1898`) |
| `tools_bsc_alchemy_client_eth_call` | `tools/bsc_alchemy_client.py` | `2c95ae62d797effa777d13abdf0061ea7115c81ff88a93300f081eaeb777e6f2` | 行 372–376 | `eth_call` | `PARAM_BLOCK_REF` (动态传参) | 可选第 3 参数 (`state_override`) | 链上 RPC 客户端接口定义 |
| `tools_bsc_radar_scanner_quote_override` | `tools/bsc_radar_scanner.py` | `9129b7f84d26df4c19fb34fa889186001560bacec566809c32d622cc963c1079` | 行 831–835 | `eth_call` | `EIP1898_BLOCK_HASH` | 是 (`INJECTED_BYTECODE_OVERRIDE`) | 链下 Quoter 字节码注入探测 |

### 2.2 函数体代码片段审查

1. **`T028_engine_source/main.rs:523-535` (`probe_rpc_calls`)**：
```rust
fn probe_rpc_calls<R: RpcClient, W: Write>(rpc: &mut RecordingRpc<R, W>, pool_addr: &str) {
    // 1. eth_blockNumber
    let _ = rpc.call_raw("eth_blockNumber", &[]);

    // 2. eth_call slot0()
    // selector: keccak256("slot0()")[..4] = 0x3850c7bd
    let call_obj = json!({
        "to": pool_addr,
        "data": "0x3850c7bd",
    });
    let _ = rpc.call_raw("eth_call", &[call_obj, json!("latest")]);
}
```
*审查判定*：此处 `eth_call` 使用字面量 `"latest"` 作为第二个参数，未传入第三个参数 `stateOverride`。参数长度严格为 2。

2. **`T034_pipeline_source/pipeline.rs:193-205` (`execute_bootstrap_job_with_rpc`)**：
```rust
    let block_ref = format!("0x{:x}", pinned);
    let res: Result<LocalTickWindow, RpcError> = if meta.is_v4 {
        match (meta.fee, meta.tick_spacing) {
            (Some(fee), Some(ts)) => scratch.init_v4_window(
                &mut job,
                key,
                &format_address(&V4_POOL_MANAGER_ADDRESS),
                ts,
                fee,
                &block_ref,
                Some(pinned),
                now_ns,
            ),
            _ => Err(RpcError::RpcFailed("TypeError".to_string())),
        }
    }
```
*审查判定*：`block_ref` 为纯数值十六进制格式字符串，传递给 `scratch.init_v4_window` 与 `init_v3_window`。`window.rs` 未随 T034 归档，外部方法实现标为 `UNKNOWN_MODULE_UNRESOLVED`。

3. **`T034_pipeline_source/pipeline.rs:1121-1139` (`install_result`)**：
```rust
    // Window snapshot -> pool state override (Python: `st.block_number <= pinned`).
    if let Some(st) = self.store.states.get_mut(&pid) {
        if let Some(pinned) = win.pinned_block.filter(|&p| p > 0) {
            if st.block_number <= pinned {
                if win.sqrt_price_x96.is_some() && win.tick.is_some() {
                    st.sqrt_price_x96 = win.sqrt_price_x96;
                    st.tick = win.tick;
                    if win.liquidity.is_some() {
                        st.liquidity = win.liquidity;
                    }
                    st.block_number = pinned;
                    st.log_index = None;
                    self.scheduler_stats.window_state_overrides += 1;
                } else if win.liquidity.is_some() {
                    st.liquidity = win.liquidity;
                }
            }
        }
    }
```
*审查判定*：此处的 `window_state_overrides` 是**本地内存字典的状态覆盖（synthetic local state override）**，并非向节点发起的 RPC 调试参数 `stateOverride`。

4. **`rust/src/request.rs:95-105` (`call_at`)**：
```rust
        Ok(Self {
            method: "eth_call",
            params: json!([
                {"to":to,"data":data,"from":from},
                {"blockHash":anchor.block_hash,"requireCanonical":true}
            ]),
            anchor: Some(anchor),
            capability: "archive_eip1898",
            verification,
        })
```
*审查判定*：自有 Rust ATS 框架严格使用 EIP-1898 规范格式 `{"blockHash": anchor.block_hash, "requireCanonical": true}`，参数严格为 2 项，无 `stateOverride`。

5. **`tools/bsc_radar_scanner.py:831-835`**：
```python
        rc = client.eth_call(STATE_OVERRIDE_ADDR, calldata, {"blockHash": b_hash}, state_override=quoter_state_override)
```
*审查判定*：Python 扫描器在向节点发起链下快速报价时，真实使用了 `stateOverride` 参数（注入编译好的字节码），并配合 EIP-1898 的 `{"blockHash": b_hash}`。

### 2.3 未解析模块状态标记

- `crate::window`（`window.rs`）：在 `T034_pipeline_source/pipeline.rs:32` 中被引用（`use crate::window::{...};`），但在只读制品中并未包含 `window.rs` 源文件。
- **状态评定**：严格标记为 `UNKNOWN_MODULE_UNRESOLVED`，遵守不将字面量缺失妄断为全程序缺失的规则。

---

## 3. 离线证据验证器与状态分界规范

验证器（`OfflineEvidenceValidator`）建立强类型溯源（Typed Provenance），区分以下四种状态：

1. **`REAL_FIXED_BLOCK`（真实固定块状态）**：
   - 必须具有真实节点 RPC 返回源。
   - 块选择器为规范十六进制块号（如 `"0x1f4"`）或合法 EIP-1898 对象（`{"blockHash": "0x...", "requireCanonical": true}`）。
   - 块哈希必须为 66 字符（含 0x）严格十六进制。
   - 块高度必须大于 0 且与锚点严格匹配。
   - 不包含 `state_override` 注入（即 override 参数为 null 或未提供）。
   - 赋予链规范性标志 `chain_canonical = True`。

2. **`INJECTED_STATE_OVERRIDE`（注入状态覆盖）**：
   - 调用中提供了第三参数 `state_override`（包含 `{addr: {"code": "0x..."}}` 字节码或存储覆盖）。
   - 即使配合了固定块号或 EIP-1898 哈希，因节点 EVM 执行环境已被人工修改，结果属于链下模拟/探针。
   - 必须标记 `chain_canonical = False`，绝不能认证为真实固定块。

3. **`SYNTHETIC_RESERVES`（本地合成/模拟储备）**：
   - 由本地管道或内存数学模型（如 `pipeline.rs` 的 `window_state_overrides` 或 fastpath 模拟）推导生成的有界状态。
   - 标记 `is_synthetic_model = True`，`chain_canonical = False`。
   - **铁律**：`LOCAL_MODEL_CANNOT_AUTHENTICATE_HISTORICAL_FILL = True`。本地模型数学上的正确性无法证明历史真实成交。

4. **`LATEST_FALLBACK`（最新块回退）**：
   - 块选择器为 `"latest"` 或 `None`。
   - 状态随节点链头前进存在重组与漂移风险，标记 `chain_canonical = False`。

### 3.1 异常与无效输入防御分流

- `WRONG_BLOCK`：块高度 $\le 0$ 或与锚点期望块高不一致。
- `MISSING_HASH`：EIP-1898 对象缺失 `blockHash` 或哈希格式不合法。
- `INVALID_BOOL_FLAGS`：EIP-1898 对象中 `requireCanonical` 缺失或非 `True`。
- `ZERO_LIQUIDITY`：储备量或流动性 $\le 0$。
- `MISSING_BYTECODE`：声明了 `state_override` 字典但缺失有效十六进制字节码 `code`。

---

## 4. 全量证据计数守恒与动态裁决

### 4.1 运行时证据输入状态
- 外部输入文件：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T067_runtime_evidence.jsonl`
- 供给状态：`MISSING_INPUT`（当前未供给）。
- 执行策略：根据规则「If a runtime file not yet supplied, implement injected fixtures and run existing evidence, report missing input, do not wait」，立即运行标准注入夹具（共 54 条记录）。

### 4.2 计数守恒分区（Count Conservation Partition）

| 状态分区键（Partition Key） | 记录数（Count） | 占比（Percentage） | 退化标记（$n < 10$） | 规范链标记 (`chain_canonical`) |
| :--- | :--- | :--- | :--- | :--- |
| `REAL_FIXED_BLOCK` | 12 | 22.2222% | 否 ($n = 12 \ge 10$) | `True` |
| `INJECTED_STATE_OVERRIDE` | 12 | 22.2222% | 否 ($n = 12 \ge 10$) | `False` |
| `SYNTHETIC_RESERVES` | 12 | 22.2222% | 否 ($n = 12 \ge 10$) | `False` |
| `LATEST_FALLBACK` | 12 | 22.2222% | 否 ($n = 12 \ge 10$) | `False` |
| `INVALID_EVIDENCE` | 6 | 11.1111% | **是 (DEGENERATE: $n = 6 < 10$)** | `False` |

- **总处理行数**：`54`
- **分区合计**：`12 + 12 + 12 + 12 + 6 = 54`
- **守恒差值**：$\Delta = 54 - 54 = 0$（完全守恒 PASS）。
- **退化分区隔离**：`INVALID_EVIDENCE` 样本量为 6，低于 10 条阈值，显式隔离为 `DEGENERATE`。

### 4.3 动态装配的裁决文本

```json
{
  "overall_verdict_code": "BOUNDARY_CONFIRMED_MIXED_FIXED_AND_INJECTED_OVERRIDE",
  "overall_summary": "OVERALL_STATUS=BOUNDARY_CONFIRMED_MIXED_FIXED_AND_INJECTED_OVERRIDE: total=54, real_fixed_block=12, injected_override=12, synthetic_reserves=12, latest_fallback=12, invalid=6. Degenerate partitions=['INVALID_EVIDENCE'].",
  "delta_conservation": 0,
  "is_count_conserved": true,
  "missing_inputs_reported": [
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T067_runtime_evidence.jsonl"
  ]
}
```

---

## 5. 测试套件与验证结果

### 5.1 交付文件列表（白名单限定）
1. `tools/chain_census/t067_stateoverride.py`：源码审计与离线验证器核心引擎。
2. `test_t067_stateoverride.py`：13 项覆盖边界与反转逻辑的单元测试。
3. `ops/tri3/T067_STATEOVERRIDE_CN.md`：本技术审计与规格报告。

### 5.2 测试运行命令与结果
执行命令：
```bash
python3 -m unittest test_t067_stateoverride.py -v
```
结果输出：
```text
test_bool_flags_detection (test_t067_stateoverride.TestT067StateOverride.test_bool_flags_detection) ... ok
test_count_conservation_and_delta (test_t067_stateoverride.TestT067StateOverride.test_count_conservation_and_delta) ... ok
test_degenerate_handling (test_t067_stateoverride.TestT067StateOverride.test_degenerate_handling) ... ok
test_dynamic_verdict_flippability (test_t067_stateoverride.TestT067StateOverride.test_dynamic_verdict_flippability) ... ok
test_latest_fallback_classification (test_t067_stateoverride.TestT067StateOverride.test_latest_fallback_classification) ... ok
test_missing_bytecode_detection (test_t067_stateoverride.TestT067StateOverride.test_missing_bytecode_detection) ... ok
test_missinghash_detection (test_t067_stateoverride.TestT067StateOverride.test_missinghash_detection) ... ok
test_override_present_classification (test_t067_stateoverride.TestT067StateOverride.test_override_present_classification) ... ok
test_real_fixed_block_verification (test_t067_stateoverride.TestT067StateOverride.test_real_fixed_block_verification) ... ok
test_source_audit_and_anchor_shas (test_t067_stateoverride.TestT067StateOverride.test_source_audit_and_anchor_shas) ... ok
test_valid_bounded_synthetic_inputs_remain_model_only (test_t067_stateoverride.TestT067StateOverride.test_valid_bounded_synthetic_inputs_remain_model_only) ... ok
test_wrongblock_detection (test_t067_stateoverride.TestT067StateOverride.test_wrongblock_detection) ... ok
test_zero_liquidity_detection (test_t067_stateoverride.TestT067StateOverride.test_zero_liquidity_detection) ... ok

----------------------------------------------------------------------
Ran 13 tests in 0.006s

OK
```
13 项测试全部通过，无任何失败或跳过项。
