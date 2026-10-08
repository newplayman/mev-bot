# T007c 模拟执行 Root TraceGas 拦截器与离线关联规范说明

## 1. 任务背景与核心目标

在 T007 审计与机会普查序列中，填充模拟（fillsim）毛利必须与固定状态 Gas、每小时消耗（gas/hour）及净额（net）协同计量。
现有已冻结模拟器 `shadow_candidate_fillsim.py`（SHA-256: `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8`）在处理 `debug_traceCall` 时，通过 `rpc_summary()` 丢弃了根调用的 `gasUsed` 字段，仅保留了 `result_type: dict`，导致无法直接从主模拟日志中提取 Gas 数据。

本模块通过外层包装器 `ops/tri3/t007_fillsim_tracegas.py` 实现对冻结源脚本的零修改动态加载与透明截获，并在离线端提供严格的零信任独立解码、格式校验、碰撞判定与分档位独立计量工具。

---

## 2. 核心架构与技术实现

### 2.1 冻结源动态加载与哈希门禁
- **源文件完整性校验**：加载前必须校验字节 SHA-256，严格等于 `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8`。若哈希不符或被篡改，立即抛出 `ValueError` 并拒绝执行。
- **查找优先级（Adjacent First）**：
  1. 命令行显式指定的 `--source-fillsim`（若提供）
  2. 脚本所在相邻目录（Adjacent first）：`Path(__file__).resolve().parent / "shadow_candidate_fillsim.py"`
  3. 当前工作目录（CWD）：`Path.cwd() / "shadow_candidate_fillsim.py"`
  4. 环境变量：`SHADOW_CANDIDATE_FILLSIM_PATH`
  5. 默认仓库路径：`DEFAULT_FROZEN_PATH`
- **命令行接口与参数透传（Actual CLI Specification）**：
  ```bash
  python3 ops/tri3/t007_fillsim_tracegas.py \
      --tracegas-out /home/ubuntu/hotpath/t007_census_tracegas.jsonl \
      [--source-fillsim /path/to/shadow_candidate_fillsim.py] \
      --candidate <candidate_json> \
      --output <fillsim_result_jsonl> \
      --duration-s 3600
  ```
  包装器提取并处理 `--tracegas-out` 和 `--source-fillsim`，并保留已冻结模拟器的所有其余参数，原样透传交给被包装的 `main()` 执行。
- **生产环境严禁 `--allow-custom-path`**：
  在实际生产运行时，CLI 严禁使用 `--allow-custom-path`；若检测到此参数且非受控测试环境，包装器以退出码 2 直接拦截退出。仅测试工厂（fixture factory）可在单元测试内通过 Python 参数显式指定。
- **输出路径封闭解析（Confined & Resolved Output）**：
  输出路径必须通过 `.resolve()` 规范化解析，生产环境下必须处于 `/home/ubuntu/hotpath/t007_census_` 前缀下，严禁 `..` 路径遍历或软链接逃逸。

### 2.2 `Rpc.call` 透明包装器
- **零额外 RPC**：拦截器仅在现有 `debug_traceCall` 执行时傍路收集，严禁发起任何额外的网络请求或 RPC 调用。
- **对象身份完全保真（Object Identity Preservation）**：被包裹的 `call` 方法直接返回底层调用的原生对象（`return orig_res`，满足 `returned_res is orig_res`），严禁新建字典包装或篡改字段。
- **异常透明传播**：底层若抛出 Python 异常（网络重置、超时等），在记录异常摘要后必须原样向外 `raise`，绝不静默吞没。
- **写入失败严禁转化为合法 RPC（Fail-Closed Sidecar Write）**：
  若写入 sidecar 发生任何 I/O 或系统异常，异常必须立即向外抛出终止执行，绝不允许 sidecar 写入失败静默转为合法的 RPC 返回结果。
- **防大对象泄露（No Full Raw Trace Leaks）**：仅提取根节点元数据（`gasUsed`, `error`, `revertReason`, `type`），不保存或复制 `calls` 子调用树，避免内存膨胀。
- **运行终态统计**：退出时输出 `t007_tracegas_run_end_v1` 记录，包含调用统计与耗时。

---

## 3. 离线关联（Offline Joiner）与零信任校验规则

### 3.1 零信任格式与数据契约校验（Zero-Trust Contract Verification）
在对齐进入 `MATCHED` 状态之前，必须执行独立且严格的契约验证：
1. **原始十六进制 Gas 独立解码（Strict Hex Raw RootGasUsed Decode）**：
   - 不得盲信 sidecar 声明的 `root_gas_used_int` 和 `gas_status: "VALID"`。
   - 必须独立从原始字符串 `root_gas_used_raw` 解析出 `derived_gas_int`，强制排除 bool、非 0x 前缀、空十六进制体、非法字符及负数。
   - 比较解码得出的 `derived_gas_int` 与声明的 `root_gas_used_int`（typed int non-bool）；若存在声明但不一致（如伪造标签），必须判定为 `UNKNOWN_DERIVED_GAS_MISMATCH` 并拒绝匹配。
2. **请求 Gas 限额双向完全匹配（Exact Request Gas Limit Match）**：
   - fillsim 与 sidecar 两端的请求 Gas 限额均必须为合法的正整数且 $\le 2\times 10^6$（排除 bool）。
   - 两者必须精确相等（`exact match`）；若任何一方缺失（Missing identity）或不匹配，绝不进入 MATCHED，标记为 `UNKNOWN_MISSING_GAS_LIMIT` 或 `UNKNOWN_GAS_IDENTITY_MISMATCH`。
3. **地址与哈希格式严格校验**：
   - `from` 与 `to` 必须为有效 20 字节十六进制地址（`0x` 前缀共 42 字符）。
   - `target_block_hash` 与 `block_hash` 必须为有效 32 字节十六进制哈希（`0x` 前缀共 66 字符）。
   - `calldata` 必须为有效偶数长度十六进制字符串（even-sized hex），且根据其计算出的 SHA-256 必须与 sidecar 中的 32 字节哈希完全匹配。
4. **规范链标识强制要求（Require Canonical）**：
   - sidecar 记录中的 `require_canonical` 必须严格为布尔值 `True`（排除 `False`、`None`、整数 `1` 等）。若非 True，判定为 `UNKNOWN_NON_CANONICAL`。
5. **拒绝布尔型区块偏移（Bool Block Offset Reject）**：
   - 针对 Python `isinstance(True, int) == True` 的隐式陷阱，`quote_block` 与 `target_block` 严格禁止布尔类型，非法者拒绝匹配。
6. **GasCap 严格类型约束**：
   - `gas_cap` 参数必须为非 bool 正整数且 $\le 2\times 10^6$。

### 3.2 仿真回退真实 Gas 与成本原因独立拆分报告
- **EVM 仿真回退性质**：
  在 EVM 模拟中，发生回退（revert / trace error / `outcome="ArbReverted"`）的交易依然消耗真实的 Gas（消耗至回退指令处）。
  因此，只要 Gas 数值合法且在限额内，回退仿真的 Gas 仍计入 `simulated_gas_used`。
- **状态与原因独立报告**：
  在行记录中通过 `execution_status`（`SUCCESS` / `REVERTED`）与 `cost_reason` 明确标注。
  在聚合汇总与结论文本中，分别统计正常执行与回退仿真的样本笔数及各自均值，明确计算差值；若无法折算则说明原因。

### 3.3 碰撞与缺失处理
- **严格禁止 Last-Wins 覆盖**：若出现重复键碰撞，标记为 `UNKNOWN_AMBIGUOUS_COLLISION`，Gas 设为 `"UNKNOWN"`。
- **缺失显式标记**：sidecar 中无匹配记录时标记为 `UNKNOWN_MISSING_TRACEGAS`，Gas 显式设为 `"UNKNOWN"`，**严禁使用 0 替代**。

### 3.4 Offset 独立测算、退化（DEGENERATE）处理与动态拼装
- **退化判定规则**：
  - 分母为 0 或样本量 $n < 5$：显式标为 `is_degenerate = True`。
  - 有效 Gas 样本为 0：显式标为 `is_degenerate = True`。
- **总判排除机制**：
  - 退化档位标明 `DEGENERATE: [原因]`，完全排除出总判决。
  - 总裁决仅基于有效档位生成；两档均有效时计算绝对差值。
- **禁止硬编码结论句子与形容词替代计算**：
  - 所有结论句由判据变量（样本数、有效率、均值、差值、缺失数）动态拼接，随数据自适应翻转。
  - 明确输出：结论为负是可接受甚至预期的结果，不得粉饰。

---

## 4. 验证测试矩阵

所有 22 项测试用例均在 `test_t007_fillsim_tracegas.py` 中实现，并遵循无网络、保留 fixture 目录（`tempfile.mkdtemp` 不执行 unlink/rmtree）的离线前台执行约束：

| 测试项编号 | 测试函数名 | 验证目标与断言逻辑 |
| :--- | :--- | :--- |
| **TC-01** | `test_frozen_sourcehash_exact_and_mismatch` | 验证目标文件 SHA-256 必须严格等于 `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8`；修改单字节立即抛出 `ValueError`。 |
| **TC-02** | `test_actualreturnedobjectidentity_preservation` | 验证 `Rpc.call` 包装后返回的对象与底层返回值严格为同一对象实例（`res is orig_res`）。 |
| **TC-03** | `test_gashex_invalid_missing_bool` | 验证 bool 假冒、非法前缀、空十六进制体、负数及正常 Hex 的严格类型检查与 raw 原始字符串保全。 |
| **TC-04** | `test_rpc_error_preservation_and_recording` | 验证底层 JSON-RPC 错误及 Transport 异常均如实记录且向外透明抛出，不掩盖任何错误。 |
| **TC-05** | `test_output_failure_propagates_failclosed` | 验证 sidecar 写入发生 I/O 错误时向外抛出异常，满足 Fail-Closed 覆盖率不丢失原则。 |
| **TC-06** | `test_duplicate_conflict_ambiguous_unknown` | 验证重复碰撞记录判定为 `UNKNOWN_AMBIGUOUS_COLLISION` 且 Gas 存储为 `"UNKNOWN"`（非 last-wins、非 0 代替）。 |
| **TC-07** | `test_missing_tracegas_explicit_unknown` | 验证缺失记录标记为 `UNKNOWN_MISSING_TRACEGAS` 且 Gas 为 `"UNKNOWN"`，绝不替换为 0。 |
| **TC-08** | `test_gas_identity_mismatch_and_cap_exceeded` | 验证 Gas 限额身份不符及超出 GasCap 时的异常拦截与标记。 |
| **TC-09** | `test_independent_per_offset_measurement_and_degeneracy` | 验证 Offset 1 与 Offset 2 独立聚合，小样本（$n < 5$）触发 DEGENERATE 并从总判排除。 |
| **TC-10** | `test_verdict_sentences_dynamically_assembled` | 验证结论文本根据覆盖率与均值等变量动态拼装，数据翻转时结论自适应翻转。 |
| **TC-11** | `test_runtime_path_prefix_enforcement` | 验证未授权的非 `/home/ubuntu/hotpath/t007_census_` 路径在生产环境下被拒绝。 |
| **TC-12** | `test_passthrough_non_tracecall_methods` | 验证非 `debug_traceCall` 方法透明透传，不干扰 sidecar 计数。 |
| **TC-13** | `test_offline_join_cli_invocation` | 验证 `t007_fillsim_tracegas.py join` 命令行模式端到端输出 JSONL 及 Summary JSON。 |
| **TC-14** | `test_retains_fixtures_without_deletion` | 验证测试创建的临时 fixture 目录全部保留，无任何文件删除操作。 |
| **TC-15** | `test_fabricated_derived_gas_label_mismatch` | 验证独立解码 raw rootGasUsed 能检测并拒绝篡改的声明整数标签（`UNKNOWN_DERIVED_GAS_MISMATCH`）。 |
| **TC-16** | `test_missing_and_mismatched_request_limits` | 验证 fillsim 或 sidecar 缺失 Gas 限额时绝不匹配（Missing identity never match）。 |
| **TC-17** | `test_raw_hex_bool_and_bool_offset_rejected` | 验证布尔型伪装的 raw gas 或布尔型区块偏移被严格拒绝。 |
| **TC-18** | `test_non_canonical_rejected` | 验证 sidecar 中 `require_canonical` 非 True 时被拒绝并判定为 `UNKNOWN_NON_CANONICAL`。 |
| **TC-19** | `test_invalid_address_and_blockhash_formats` | 验证非 20 字节地址、非 32 字节哈希及奇数长度 calldata 被严格识别并拒绝。 |
| **TC-20** | `test_reverted_simulation_still_real_gas_with_separate_reporting` | 验证回退仿真计入模拟 Gas 用量，但执行状态与原因独立报告并在汇总中拆分统计。 |
| **TC-21** | `test_production_cli_forbids_allow_custom_path` | 验证生产环境 CLI 拦截 `--allow-custom-path` 并返回退出码 2。 |
| **TC-22** | `test_gas_cap_strict_type_and_bound` | 验证 `gas_cap` 参数必须为非 bool 正整数且 $\le 2\times 10^6$。 |

---

## 5. 交付产物与哈希核验

本任务提交文件严格受控于允许列表，无任何多余文件变更：
- `ops/tri3/t007_fillsim_tracegas.py`
- `test_t007_fillsim_tracegas.py`
- `ops/tri3/T007_TRACEGAS_CN.md`

二级小修：rpc_ok必须严格为布尔True，字符串false不放行；模拟gas不是实际付费。
