# T067 实际报价 RPC 状态覆盖与合成状态边界源码审计报告（修正重述版）

## 1. 核心纠偏与事实基准（Reject False Claims & Ground Truth）

在本次针对系统实际调用点（quote / boot / preflight）的源码审计与离线验证器重构中，彻底澄清并推翻以下前期错误主张：

1. **推翻 `window_state_overrides` 等同于合成储备的推断**：
   `T034_pipeline_source/pipeline.rs` 中的 `self.scheduler_stats.window_state_overrides += 1` 是在安装引导窗口快照（bootstrapped window snapshot）时执行的本地内存 Store 状态更新。其上游数据溯源为 `UPSTREAM_PROVENANCE_UNKNOWN`（来自于未归档的 `crate::window` 模块）。**本地内存缓存写入绝非 RPC 第三参数 `stateOverride`**，亦不能直接判定为数学模型推导的「合成储备（synthetic reserves）」。
2. **推翻 `live_rpc` 无状态覆盖的判定**：
   `T028_engine_source/live_rpc.rs` 中的 `call_raw` 采用透明参数传递（`params: &[Value]`），可直接装载并透传 3 个参数（含 `stateOverride`）。因此传输层状态覆盖状态必须确认为 `PASSTHROUGH_UNKNOWN`，严禁判定为 `has_state_override = false`。
3. **推翻数值块引用具有规范性证明的主张**：
   数值块引用（如 `"0x{:x}"` 或整数块号）**不包含任何独立的规范区块哈希证明**。夹具或日志中的标签 `REAL_FIXED_BLOCK` 或字段 `source = "node_rpc"` 仅为数据源声明（declaration ONLY），绝非真实数据认证（real data authentication）。
4. **验证器分类必须使用 `DECLARED_FIXED_BLOCK_STRUCTURALLY_VALID`**：
   除独立供给真实的区块头原始证明（`raw_header_proof`）外，所有固定块记录的链规范性一律判定为 `CANONICALITY_UNKNOWN`。严禁通过布尔字符串（如 `"true"`）、布尔标志（`requireCanonical: true`）或 `"node_rpc"` 来源标签自动认证为 `VERIFIED`。
5. **注入测试夹具全量标记为模型/声明数据（54 档全量 `model-only`）**：
   在标准注入测试夹具集（共 54 条记录）中，没有任何一条记录属于真实节点链上认证数据（真实认证数 = 0，与总量差值 $\Delta = -54$）。此前将 12 条结构有效的 EIP-1898 声明称为真实数据的表述已彻底废止，全量 54 条统一标记为 `is_model_only = True`。
6. **确定性测试夹具严禁假冒统计退化，无效守卫绝不排除**：
   确定性测试夹具中 $n = 1$ 或特定边界用例属于功能守卫验证，绝非统计采样退化（no DEGENERATE statistic test fake）。6 条无效用例（`INVALID_EVIDENCE`）是结构性防御守卫，永远处于激活状态并纳入总判，绝不排除出守卫汇报。
7. **隔离运行时作用域**：
   严格分离 BSC Python 客户端工具作用域（`BSC_PYTHON_TOOLING_SCOPE`）与 RH Rust 运行时作用域（`RH_ENGINE_RUST_RUNTIME`、`RH_PIPELINE_RUST_RUNTIME`、`RH_RUST_ATS_RUNTIME`）。

---

## 2. 源码调用点精确枚举（Exact Span, SHA, and Literal Containment）

### 2.1 源码锚点明细表

| 锚点标识 | 源码文件路径 | 文件 SHA256 | 行号范围（跨度） | 运行时作用域 | RPC 方法 / 机制 | 块选择器类型 | 状态覆盖状态 | 业务用途 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `T028_main_probe_rpc_calls` | `T028_engine_source/main.rs` | `2ff1feb06d4e12a2b4c4fc2850f945d3688d8ec529073d321d4a05b46c575d1b` | 行 523–535 (13行) | `RH_ENGINE_RUST_RUNTIME` | `eth_call` | `LATEST_LITERAL` (`"latest"`) | 严格 2 参数，无覆盖 | 节点启动探针预检 (`probe_rpc_calls`) |
| `T028_live_rpc_call_raw` | `T028_engine_source/live_rpc.rs` | `9bea5f480b15022adce362179fb758ce34d7150205d4dc6826d4b2da1e879d7a` | 行 365–390 (26行) | `RH_ENGINE_RUST_RUNTIME` | `DYNAMIC_FORWARD` | `PASSTHROUGH` | `PASSTHROUGH_UNKNOWN` | 底层 JSON-RPC 透明透传传输层 |
| `T034_pipeline_bootstrap_block_ref` | `T034_pipeline_source/pipeline.rs` | `373ec49a764d410a202a49a7699de520af80eac4cf68f2b9f441d86dcfe6e95b` | 行 193–206 (14行) | `RH_PIPELINE_RUST_RUNTIME` | `DYNAMIC_BOOTSTRAP_SUBMODULE` | `NUMERIC_HEX_BLOCK` (`0x{:x}`) | 缺失或委托外部模块 | 启动初始化 (`init_v3/v4_window`) |
| `T034_pipeline_window_state_overrides` | `T034_pipeline_source/pipeline.rs` | `373ec49a764d410a202a49a7699de520af80eac4cf68f2b9f441d86dcfe6e95b` | 行 1121–1140 (20行) | `RH_PIPELINE_RUST_RUNTIME` | 本地内存缓存更新 | 不适用 (内存写入) | 非 RPC 参数 (来源 `UPSTREAM_UNKNOWN`) | 安装引导窗口快照 (`install_result`) |
| `rust_request_call_at_eip1898` | `rust/src/request.rs` | `5bc853e9293f66d85f59b88f690dbd75172742e24d1c318342e644cc9b626b0e` | 行 95–105 (11行) | `RH_RUST_ATS_RUNTIME` | `eth_call` | `EIP1898_CANONICAL_BLOCK_HASH` | 严格 2 项参数，无覆盖 | 历史固定块归档调用 (`archive_eip1898`) |
| `tools_bsc_alchemy_client_eth_call` | `tools/bsc_alchemy_client.py` | `2c95ae62d797effa777d13abdf0061ea7115c81ff88a93300f081eaeb777e6f2` | 行 372–377 (6行) | `BSC_PYTHON_TOOLING_SCOPE` | `eth_call` | `PARAM_BLOCK_REF` | 可选第三参数 (`state_override`) | Python RPC 客户端接口定义 |
| `tools_bsc_radar_scanner_quote_override` | `tools/bsc_radar_scanner.py` | `9129b7f84d26df4c19fb34fa889186001560bacec566809c32d622cc963c1079` | 行 831–836 (6行) | `BSC_PYTHON_TOOLING_SCOPE` | `eth_call` | `EIP1898_BLOCK_HASH` | 注入 Quoter 字节码覆盖 | 链下无 Gas 试探性报价 |

### 2.2 精确匹配字面量代码片段验证

1. **`T028_engine_source/main.rs:523-535`**：
```rust
fn probe_rpc_calls<R: RpcClient, W: Write>(rpc: &mut RecordingRpc<R, W>, pool_addr: &str) {
    let _ = rpc.call_raw("eth_blockNumber", &[]);
    let call_obj = json!({
        "to": pool_addr,
        "data": "0x3850c7bd",
    });
    let _ = rpc.call_raw("eth_call", &[call_obj, json!("latest")]);
}
```
*精确字面量匹配*：代码跨度包含 `let _ = rpc.call_raw("eth_call", &[call_obj, json!("latest")]);`。调用参数为严格 2 个元素，第二参数为字面量 `"latest"`，无第三参数。

2. **`T028_engine_source/live_rpc.rs:365-390`**：
```rust
        let json_req = serde_json::json!({
            "jsonrpc": "2.0",
            "id": self.id_counter,
            "method": method,
            "params": params,
        });
```
*精确字面量匹配*：代码跨度包含 `"method": method,\n            "params": params,`。`params` 是切片引用（`&[Value]`），可透明容纳 3 个参数，因此传输层覆盖状态为 `PASSTHROUGH_UNKNOWN`。

3. **`T034_pipeline_source/pipeline.rs:193-206`**：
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
```
*精确字面量匹配*：代码跨度包含 `let block_ref = format!("0x{:x}", pinned);`。`block_ref` 为纯数值十六进制字符串，无任何独立规范区块哈希证明。被调用的 `scratch.init_v4_window` 位于未归档模块 `crate::window`，标记为 `UNKNOWN_MODULE_UNRESOLVED`。

4. **`T034_pipeline_source/pipeline.rs:1121-1140`**：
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
*精确字面量匹配*：代码跨度包含 `self.scheduler_stats.window_state_overrides += 1;`。这是将引导窗口快照安装到本地内存 Store 中，上游数据溯源为 `UPSTREAM_PROVENANCE_UNKNOWN`。

5. **`rust/src/request.rs:95-105`**：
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
*精确字面量匹配*：代码跨度包含 `{"blockHash":anchor.block_hash,"requireCanonical":true}`。严格 2 个参数。

6. **`tools/bsc_alchemy_client.py:372-377`**：
```python
    def eth_call(self, to_addr: str, data_hex: str, block_ref: Any, state_override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        params: list = [{"to": to_addr.lower(), "data": data_hex}, block_ref]
        if state_override is not None:
            params.append(state_override)
        return self.call_raw("eth_call", params)
```
*精确字面量匹配*：代码跨度包含 `if state_override is not None:\n            params.append(state_override)`。

7. **`tools/bsc_radar_scanner.py:831-836`**：
```python
        rc = client.eth_call(STATE_OVERRIDE_ADDR, calldata, {"blockHash": b_hash}, state_override=quoter_state_override)
```
*精确字面量匹配*：代码跨度包含 `rc = client.eth_call(STATE_OVERRIDE_ADDR, calldata, {"blockHash": b_hash}, state_override=quoter_state_override)`。

---

## 3. 三层状态边界体系（Dynamic Source vs Bounded Declared Schema vs Unknown Execution）

系统状态区分为三层正交边界：

```mermaid
flowchart TD
    subgraph Layer1["1. 动态源码层 (Source Dynamic)"]
        A1["Rust Engine Preflight: probe_rpc_calls (latest, 2 params)"]
        A2["Rust LiveRpc: call_raw (params passthrough UNKNOWN)"]
        A3["Rust Pipeline: window_state_overrides (in-memory snapshot, UPSTREAM_UNKNOWN)"]
        A4["BSC Python Tooling: eth_call (optional state_override 3rd param)"]
    end

    subgraph Layer2["2. 有界声明模型层 (Bounded Declared Schema)"]
        B1["DECLARED_FIXED_BLOCK_STRUCTURALLY_VALID: EIP-1898 / Numeric Hex"]
        B2["INJECTED_STATE_OVERRIDE: Bytecode override injected (Non-Canonical)"]
        B3["SYNTHETIC_RESERVES: Bounded local mathematical model (Non-Canonical)"]
        B4["LATEST_FALLBACK: Tag 'latest' selector (Non-Canonical)"]
        B5["INVALID_EVIDENCE: Schema/type/block guard failures"]
    end

    subgraph Layer3["3. 运行执行真实性层 (Execution Authenticity)"]
        C1["raw_header_proof 存在且哈希校验一致 -> CANONICALITY_VERIFIED"]
        C2["无 raw_header_proof (仅含 requireCanonical: true 或 source: node_rpc) -> CANONICALITY_UNKNOWN"]
        C3["铁律: 本地模型正确性绝不能作为历史已执行成交的认证证据"]
    end

    Layer1 --> Layer2
    Layer2 --> Layer3
```

### 3.1 验证器强类型输入校验规则

1. **类型安全性防御**：
   - 记录必须为字典对象；若传入非字典直接判定 `WRONG_TYPE`。
   - `block_number` 必须为整型（布尔值 `True/False`、字符串、浮点数均判定为 `WRONG_TYPE`）。
   - `liquidity` 必须为数值类型且严格 $> 0$；若为负数或零判定为 `ZERO_LIQUIDITY`，若为非数字类型判定为 `WRONG_TYPE`。
   - `state_override` 必须为字典对象；若传入空字典 `{}`（第 3 参数空对象）或缺失有效十六进制字节码，判定为 `MISSING_BYTECODE`。
   - `block_selector`：
     - 若为字典（EIP-1898），`blockHash` 必须为 66 字符十六进制，`requireCanonical` 必须严格为布尔值 `True`（字符串 `"true"` 视为非法，判定为 `INVALID_BOOL_FLAGS`）。
     - 若为字符串，仅支持 `"latest"` 或十六进制块号 `"0x..."`；非十六进制或未识别类型判定为 `WRONG_TYPE` 或 `WRONG_BLOCK`。

2. **规范性评定准则**：
   - 即使记录声明了 `source = "node_rpc"` 或 `requireCanonical: true`，只要未附带且通过独立的 `raw_header_proof` 区块头校验，链规范性一律定级为 `CANONICALITY_UNKNOWN`，分类判定为 `DECLARED_FIXED_BLOCK_STRUCTURALLY_VALID`。

---

## 4. 全量证据计数守恒与动态裁决报告

### 4.1 运行时证据输入状态
- 外部输入文件：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T067_runtime_evidence.jsonl`
- 供给状态：`MISSING_INPUT`（未供给）。
- 执行策略：依据规则，运行注入测试夹具集（共 54 条记录）。全量标记为 `is_model_only = True`。

### 4.2 计数守恒分区表（Count Conservation Partition）

| 状态分区键（Partition Key） | 记录数（Count） | 占比（Percentage） | 规范性状态（`canonicality`） | 真实链上认证数 | 声明模型标记 (`model_only`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `DECLARED_FIXED_BLOCK_STRUCTURALLY_VALID` | 12 | 22.2222% | `CANONICALITY_UNKNOWN` (12 条) | 0 (diff = -12) | `True` |
| `INJECTED_STATE_OVERRIDE` | 12 | 22.2222% | `CANONICALITY_NON_CANONICAL` | 0 (diff = -12) | `True` |
| `SYNTHETIC_RESERVES` | 12 | 22.2222% | `CANONICALITY_NON_CANONICAL` | 0 (diff = -12) | `True` |
| `LATEST_FALLBACK` | 12 | 22.2222% | `CANONICALITY_NON_CANONICAL` | 0 (diff = -12) | `True` |
| `INVALID_EVIDENCE` (防御守卫) | 6 | 11.1111% | `CANONICALITY_UNKNOWN` | 0 (diff = -6) | `True` |

- **总处理行数**：`54`
- **分区合计**：`12 + 12 + 12 + 12 + 6 = 54`
- **守恒差值**：$\Delta = 54 - 54 = 0$（完全守恒 PASS）。
- **真实链上数据认证数**：`real_authenticated_count = 0`，与总处理数差值 $\Delta_{\text{auth}} = 0 - 54 = -54$。
- **结构有效声明块数**：`declared_fixed_block_structurally_valid = 12`，与总处理数差值 $\Delta_{\text{decl}} = 12 - 54 = -42$。
- **守卫状态**：6 条无效记录全部为防御守卫（`invalid_guards=6 (active_guard=True)`），未假冒为统计退化，全部如实纳入总汇报。

### 4.3 动态拼装裁决文本输出

```json
{
  "overall_verdict_code": "BOUNDARY_CONFIRMED_DECLARED_AND_INJECTED_OVERRIDE_ALL_MODEL_ONLY",
  "overall_summary": "OVERALL_STATUS=BOUNDARY_CONFIRMED_DECLARED_AND_INJECTED_OVERRIDE_ALL_MODEL_ONLY: total=54, declared_fixed_block_structurally_valid=12 (diff=-42 vs total), canonicality_unknown=12, real_authenticated=0 (diff=-54 vs total), injected_override=12, synthetic_reserves=12, latest_fallback=12, invalid_guards=6 (active_guard=True). All 54 records are model-only. Local model correctness CANNOT authenticate historical executed fill.",
  "is_model_only_all": true,
  "real_authenticated_count": 0,
  "delta_conservation": 0,
  "is_count_conserved": true,
  "degenerate_partitions": [],
  "missing_inputs_reported": [
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T067_runtime_evidence.jsonl"
  ]
}
```

---

## 5. 测试套件验证结果（13 项全量通过）

### 5.1 交付文件列表（白名单限定）
1. `tools/chain_census/t067_stateoverride.py`：源码审计与离线验证器核心引擎。
2. `test_t067_stateoverride.py`：13 项包含类型、规范性、边界与反转逻辑的单元测试。
3. `ops/tri3/T067_STATEOVERRIDE_CN.md`：本技术审计与规格报告。

### 5.2 单元测试覆盖矩阵

| 测试方法名称 | 验证目标 | 预期行为与判据 | 结果 |
| :--- | :--- | :--- | :--- |
| `test_source_audit_exact_literal_and_runtime_scopes` | 7 处源码锚点精确匹配 | SHA 一致、行跨度准确、函数体包含精确字面量；BSC 作用域分离；未归档模块标 UNKNOWN；`live_rpc` 标 `PASSTHROUGH_UNKNOWN`；Store 状态更新标记 `UPSTREAM_PROVENANCE_UNKNOWN` | PASS |
| `test_typed_input_wrong_types` | 强类型输入校验 | 非字典、非整数块号、布尔块号、非数字流动性、非字典覆盖、原始数字选择器均拦截报错 `WRONG_TYPE` | PASS |
| `test_fake_node_rpc_declaration_canonicality_unknown` | 伪造节点来源声明 | `source = "node_rpc"` 仅为声明，规范性严格保持 `CANONICALITY_UNKNOWN`；仅当供给 `raw_header_proof` 时认证为 `VERIFIED` | PASS |
| `test_nohash_numeric_block_ref` | 十六进制块号缺乏哈希证明 | 结构有效但无独立区块哈希证明，规范性严格保持 `CANONICALITY_UNKNOWN` | PASS |
| `test_mismatched_anchor_detection` | 块号与锚点不一致 / 负块号 | 拦截报错 `WRONG_BLOCK` | PASS |
| `test_missinghash_detection` | EIP-1898 哈希缺失或长度非法 | 拦截报错 `MISSING_HASH` | PASS |
| `test_bool_flags_detection` | 布尔标志严格校验 | `requireCanonical` 缺失、`False` 或字符串 `"true"` 均拦截报错 `INVALID_BOOL_FLAGS` | PASS |
| `test_zero_liquidity_detection` | 流动性非正数 | $\le 0$ 流动性拦截报错 `ZERO_LIQUIDITY` | PASS |
| `test_param3_empty_object_and_missing_bytecode` | 第三参数空对象 / 字节码缺失 | `{}` 或无字节码拦截报错 `MISSING_BYTECODE` | PASS |
| `test_override_present_classification` | 注入状态覆盖定级 | 存在有效字节码覆盖时定级为 `INJECTED_STATE_OVERRIDE`，非规范性 | PASS |
| `test_valid_bounded_synthetic_inputs_remain_model_only` | 合成储备模型定级 | 定级为 `SYNTHETIC_RESERVES`，绝不能认证历史成交 | PASS |
| `test_fixtures_all_54_model_only_and_invalid_never_excluded` | 54 夹具全量模型数据及守卫 | 54 条全部 `is_model_only = True`，真实认证数为 0；6 条无效守卫永不排除；计数守恒 $\Delta = 0$ | PASS |
| `test_dynamic_verdict_flippability_and_degenerate_isolation` | 动态裁决装配与统计退化隔离 | 裁决随变量干净翻转；统计采样模式下小样本分区隔离为 `DEGENERATE` | PASS |

### 5.3 测试执行日志

```text
============================= test session starts ==============================
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t067-stateoverride
collected 13 items

test_t067_stateoverride.py::TestT067StateOverride::test_bool_flags_detection PASSED [  7%]
test_t067_stateoverride.py::TestT067StateOverride::test_dynamic_verdict_flippability_and_degenerate_isolation PASSED [ 15%]
test_t067_stateoverride.py::TestT067StateOverride::test_fake_node_rpc_declaration_canonicality_unknown PASSED [ 23%]
test_t067_stateoverride.py::TestT067StateOverride::test_fixtures_all_54_model_only_and_invalid_never_excluded PASSED [ 30%]
test_t067_stateoverride.py::TestT067StateOverride::test_mismatched_anchor_detection PASSED [ 38%]
test_t067_stateoverride.py::TestT067StateOverride::test_missinghash_detection PASSED [ 46%]
test_t067_stateoverride.py::TestT067StateOverride::test_nohash_numeric_block_ref PASSED [ 53%]
test_t067_stateoverride.py::TestT067StateOverride::test_override_present_classification PASSED [ 61%]
test_t067_stateoverride.py::TestT067StateOverride::test_param3_empty_object_and_missing_bytecode PASSED [ 69%]
test_t067_stateoverride.py::TestT067StateOverride::test_source_audit_exact_literal_and_runtime_scopes PASSED [ 76%]
test_t067_stateoverride.py::TestT067StateOverride::test_typed_input_wrong_types PASSED [ 84%]
test_t067_stateoverride.py::TestT067StateOverride::test_valid_bounded_synthetic_inputs_remain_model_only PASSED [ 92%]
test_t067_stateoverride.py::TestT067StateOverride::test_zero_liquidity_detection PASSED [100%]

============================== 13 passed in 0.02s ==============================
```
