# T007c 模拟执行 Root TraceGas 拦截器与离线关联规范说明

## 1. 任务背景与核心目标

在 T007 审计与机会普查序列中，填充模拟（fillsim）毛利必须与固定状态 Gas、每小时消耗（gas/hour）及净额（net）协同计量。
现有已冻结模拟器 `shadow_candidate_fillsim.py`（SHA-256: `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8`）在处理 `debug_traceCall` 时，通过 `rpc_summary()` 丢弃了根调用的 `gasUsed` 字段，仅保留了 `result_type: dict`，导致无法直接从主模拟日志中提取 Gas 数据。

本模块通过外层包装器 `ops/tri3/t007_fillsim_tracegas.py` 实现对冻结源脚本的零修改动态加载与透明截获，并在离线端提供严格的多维度对齐、碰撞判定与分档位独立计量工具。

---

## 2. 核心架构与技术实现

### 2.1 冻结源动态加载与哈希门禁
- **源文件完整性校验**：加载前必须校验字节 SHA-256，严格等于 `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8`。若哈希不符或被篡改，立即抛出 `ValueError` 并拒绝执行。
- **命令行参数透传**：包装器拦截 `--tracegas-out`、`--source-fillsim` 及测试标记，剥离后将原标准参数（如 `--candidate`, `--output`, `--duration-s` 等）原样交由原 `main()` 执行。
- **运行时路径约束**：生产运行时强制要求 `--tracegas-out` 处于 `/home/ubuntu/hotpath/t007_census_` 路径前缀下；离线测试模式支持显式参数或环境变量覆盖。

### 2.2 `Rpc.call` 透明包装器
- **零额外 RPC**：拦截器仅在现有 `debug_traceCall` 执行时傍路收集，严禁发起任何额外的网络请求或 RPC 调用。
- **对象身份完全保真（Object Identity Preservation）**：被包裹的 `call` 方法直接返回底层调用的原生对象（`return orig_res`，满足 `returned_res is orig_res`），严禁新建字典包装或篡改字段。
- **异常透明传播**：底层若抛出 Python 异常（网络重置、超时等），在记录异常摘要后必须原样向外 `raise`，绝不静默吞没。
- **防大对象泄露（No Full Raw Trace Leaks）**：仅提取根节点元数据（`gasUsed`, `error`, `revertReason`, `type`），不保存或复制 `calls` 子调用树，避免内存膨胀与大对象拷贝。
- **线程安全与 Fail-Closed 机制**：多线程写入使用 `threading.Lock()` 串行化追加写入 JSONL sidecar；若文件写入引发 I/O 异常，必须立即向外抛出（Fail-Closed），确保不产生静默覆盖率损失。
- **运行终态统计**：退出时输出 `t007_tracegas_run_end_v1` 记录，包含总调用数、成功数、RPC 错误数、有效 Gas 数、非法十六进制数及缺失字段计数。

### 2.3 严格类型与十六进制 Gas 验证
- **非 Bool 严格类型校验**：针对 Python 中 `isinstance(True, int) == True` 的隐式类型漏洞，通过 `type(val) is bool` 显式排查。若为布尔值，直接判定为 `INVALID_TYPE_BOOL` 并置解析值为 `None`。
- **十六进制格式校验**：必须满足 `0x` 前缀及有效十六进制字符，空体或非法字符标记为 `EMPTY_HEX_BODY` / `INVALID_HEX_STRING`。
- **原始证据保全**：无论解析结果如何，均完整保留 `root_gas_used_raw` 字符串字面量证据。

---

## 3. 离线关联（Offline Joiner）与计量规则

### 3.1 关联键定义与碰撞排查
- **对齐键（Join Key）**：
  $$\text{Key} = (\text{calldataSHA256}, \text{target\_block\_hash}, \text{from\_address}, \text{to\_address})$$
- **请求 Gas 身份校验（Request Gas Identity）**：对比 fillsim 记录的 `gas` 限额与 sidecar 记录的 `gas_limit_int`，若不一致标为 `UNKNOWN_GAS_IDENTITY_MISMATCH`。
- **严格禁止 Last-Wins 覆盖**：若同一候选在相同区块/地址下出现重复 calldata 碰撞，严格判定为歧义冲突 `UNKNOWN_AMBIGUOUS_COLLISION`，不可用 Gas 统一记录为 `"UNKNOWN"`。
- **缺失显式标记**：若 sidecar 中无匹配记录，判定为 `UNKNOWN_MISSING_TRACEGAS`，Gas 显式记录为 `"UNKNOWN"`，**严禁用 0 代替**。
- **GasCap 上限硬校验**：若模拟 `root_gas_used_int > gas_cap` 或大于请求 gas 限额，标记为 `GAS_EXCEEDS_CAP` 并归入 `UNKNOWN`。

### 3.2 经济学与成本定性规范
- **固定状态模拟本质**：`GasUsed` 仅代表固定区块状态下的模拟 Gas（simulated gas under fixedstate only），不代表真实交易收据（receipt）、不包含 L1 Rollup 提交费（L1 fees），亦非实际净现金流（actual net cash）。
- **L1 费用标注**：一律标记为 `"UNKNOWN"`。
- **报价条件成本说明**：报价价格与 max fee 属于条件估算成本而非实际发生成本。

### 3.3 Offset 独立测算与退化（DEGENERATE）处理
- 每个区块偏移量（Offset 1: `quote_block + 1`；Offset 2: `quote_block + 2`）必须独立输出完整统计指标，严禁混淆。
- **退化判定规则**：
  - 分母接近 0 或样本量 $n < 5$：显式标为 `is_degenerate = True`。
  - 有效 Gas 样本为 0：显式标为 `is_degenerate = True`。
- **总判排除机制**：
  - 退化档位的统计数据显式标明 `DEGENERATE: [原因]`，并**完全排除出总判决**，不得混入总裁决。
  - 总裁决仅能基于有效档位生成；若所有档位均退化，则总判决输出全退化结论。
- **动态结论拼装**：
  - 所有结论性语句必须由判据变量（样本数、有效率、均值、差值、缺失数）动态拼接，禁止硬编码固定结论句子，确保可随数据翻转。

---

## 4. 验证测试矩阵

所有测试用例均在 `test_t007_fillsim_tracegas.py` 中实现，并遵循无网络、保留 fixture 目录（`tempfile.mkdtemp` 不执行 unlink/rmtree）的离线前台执行约束：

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

---

## 5. 交付产物与哈希核验

本任务提交文件严格受控于允许列表，无任何多余文件变更：
- `ops/tri3/t007_fillsim_tracegas.py`
- `test_t007_fillsim_tracegas.py`
- `ops/tri3/T007_TRACEGAS_CN.md`
