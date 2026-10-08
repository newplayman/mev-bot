# T008 离线纯数据影子试验Manifest规范与完整性审计报告

**生成时间 (UTC)**: 2026-10-08T07:55:00Z  
**执行角色**: worker (Primary 独立复核)  
**执行模型**: gemini-3.8-flash-medium  
**运行状态**: `PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED`  
**负向结论政策**: `NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING` (负向结论为完全可接受甚至预期的客观结果，严禁粉饰)  
**指标退化政策**: `DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY` (小样本 $n < 5$ 显式标记 DEGENERATE 并排除出主偿付裁决)  
**样本认证政策**: `NO_FINANCIAL_CERT_FROM_SAMPLE_SIZE_ALONE` (单纯样本量 $n \ge 5$ 仅为描述性诊断样本，绝不据此授予财务偿付认证)  

---

## 一、 背景与第一性原理设计边界

根据 T-008 试验变体离线规划以及 T-007 单影子进程监督器（`t007_single_shadow_supervisor.py`）的安全规范，本阶段任务为**纯数据离线影子试验 Manifest 物化与输入完整性校验**。针对初次提交的 5 项反馈实施系统性修正与代码加固：

### 核心约束公理（Zero-Runtime / Zero-Secrets / Strict-Identity）：
1. **绝对离线与无进程启动**：严禁发起任何网络连接、RPC 请求、SSH、HTTP 抓取、子进程执行或真实节点探测。当前系统保持 `current_rpc_pause = True`，严禁自动恢复 RPC。
2. **所有者调用者与执行器合约严格解耦**：
   - 调用者所有者（`owner_address` / `call_from`）：`0x25fdb76eb2208a6f03231ef3fc8076cabd316726`。**绝对禁止将 0x25f... 标记为公共执行器**。
   - 实际执行器合约（`executor_contract_address` / `executor_to`）：`0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`。
   - 从实际配置与基准 fillsim 记录首行中动态派生与核验，严禁硬编码混淆；设立倒置检测测试夹具。
3. **历史二进制路径与未来规划二进制路径彻底分流**：
   - 历史二进制路径（`/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow`）：严格作为源引用（`SOURCE_REFERENCE_ONLY`）。
   - 未来规划目标二进制路径（`/data/hotpath_gates/9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow`）：默认状态为 `NOT_STAGED_NOT_RUNTIME_CERTIFIED`。
   - 规划执行参数 `planned_argv` 严格仅指向未来 `/data` 路径，且绝不在未认证前启动；严禁任何复制/SSH/部署操作。
4. **六字段调用连接键与 UTF-8 十六进制字符串哈希**：
   - 实际调用连接键六字段元组严格定义为：`(calldata_utf8_sha256, target_block_hash, from, to, gas, value)`。
   - 单独身份字段分离：`order_id`, `candidate_seq`, `quote_block`, `target_block`, `offset`。
   - 原始候选调用中绝无 `tx_hash` 与 `chain_id`（仅在广播后链上收据中存在）。
   - `calldata` 哈希严格定义为 UTF-8 十六进制字符序列哈希（`hashlib.sha256(calldata.encode("utf-8")).hexdigest()`），严禁使用解码后的原始字节（`bytes.fromhex`）。
5. **本地 M 源码动态哈希计算与独立引用保留**：
   - 动态读取本地 M 源码（`wt-census-t007m-cleanupsignals/tools/chain_census/t007_cleanup_signals.py`），计算其实测 SHA256 为 `2b7b81f94bab73e39ca16eade1bdd889463f8e89131d7a314352ecdeb44258ea`（45,191 字节）。
   - 独立保留 `T007m_cleanupsignals/primary_acceptance.json` 中的 `accepted_source_sha256`（`6c57749a3edb6570035772df00a04faf3b2f6adc2a224fb8f5dc77b6dfbf28ae`）与修复提交 `e962f3aa0610e306ba1f85691413022ab9417f83`。
6. **未来窗口授权状态与样本量偿付边界**：
   - 未来窗口授权字段 `control_gate.futurewindowReleaseAuthorization` 默认值为 `None`，状态为 `DATA_UNKNOWN`；必须依赖数据事实（Gate 健康且无 P4）明确授予，绝非独立用户审批请求。
   - 彻底废除仅凭样本量 $n \ge 5$ 即断言偿付性为 True 的假定；描述性 $n \ge 5$ 仅为样本诊断分类（descriptive n>=5 only），绝不授予任何财务认证（`financial_solvency_certified: False`）。
7. **禁止将偏置变体模拟利润累加为现金**：
   - 模拟执行燃气（E / eth_call, S / debug_trace_call / root_gas_used）按 offset 单独评估；严禁直接相加求和折算为净现金。
8. **隔离路径专有性与禁止删除**：
   - 所有目标试验执行路径严格限定于 `/data/census_work/t007_census_<trial_id>`，严禁指向 `~/hotpath`。
   - 测试环境严格保留所有工件与夹具，严禁删除任何文件。

---

## 二、 10组阶段化单对试验 Manifest 物化清单与输入散列

针对已阶段化的 10 组单声明对试验输入，逐项核验其 `trial_manifest.json`、`trial_whitelist.json`、`trial_watchlist.json` 以及共享冻结基准 `plan_config.json`、`pair_persistence.json`、`tax_cache.json`。

### 1. 冻结基准输入散列与字节验证
| 输入文件名称 | 来源位置 | SHA256 散列值 (64位十六进制) | 字节大小 (Bytes) | 校验状态 |
| :--- | :--- | :--- | :--- | :--- |
| `plan_config.json` | `T007b_shadowinputs` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | 797 | 匹配 (差值=0) |
| `tax_cache.json` | `T007b_shadowinputs` | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | 600,536 | 匹配 (差值=0) |
| `pair_persistence.json` | `T007b_shadowinputs` | `ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61` | 54,230,145 | 匹配 (差值=0) |
| `pool_whitelist.json` | `T007b_shadowinputs` | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | 236,828 | 匹配 (差值=0) |

### 2. 10 组单对试验输入实测与散列映射
各单对试验严格限定池数量为 2、pair_index 包含 1 组配对、启用组合为 1、附带多余组合严格为 0。

| 试验 ID (`trial_id`) | 试验角色定位 | 样本量状态 ($n$) | 配对池地址清单 | Watchlist SHA256 (字节数) | Whitelist SHA256 (字节数) |
| :--- | :--- | :---: | :--- | :--- | :--- |
| `trial_01_seed_seq_4` | `baseline_seed_calibration` | 种子校准 (旧声明) | `0x24107d15...379e`<br>`0x8132252b...792f` | `daa460fadf...3618` (2,411 B) | `cfa9d6437d...eb01` (122 B) |
| `trial_02_seed_seq_7` | `baseline_seed_calibration` | 种子校准 (旧声明) | `0x0e40080f...3b39`<br>`0x39a20027...1953` | `75fdb74572...de66` (2,323 B) | `46303079e2...fa0e` (98 B) |
| `trial_03_seed_seq_13` | `baseline_seed_calibration` | 种子校准 (旧声明) | `0x4e3c581d...914d`<br>`0x08c61bce...ab4b` | `d46df3dac6...98d6` (2,421 B) | `6ea0d80bd9...a4cb` (122 B) |
| `trial_04_seed_seq_16` | `baseline_seed_calibration` | 种子校准 (旧声明) | `0x008d840b...9791`<br>`0x93cc54eb...ded` | `fbab9c0060...62a0` (2,417 B) | `e533a02bb9...15c0` (122 B) |
| `trial_05_cand_idx_21` | `endpoint_selected_diagnostic` | 非退化 ($n=14 \ge 5$) | `0x52e65b17...71ca`<br>`0xe163485c...14fc` | `97bfaf347b...769f` (2,320 B) | `0774669279...ff60` (98 B) |
| `trial_06_cand_idx_15` | `endpoint_selected_diagnostic` | 非退化 ($n=5 \ge 5$) | `0x51b6ca77...57a5`<br>`0x544e1492...20eb` | `cff0acd5b9...c128` (2,322 B) | `c57ccc5343...23fc` (98 B) |
| `trial_07_cand_idx_04` | `endpoint_selected_diagnostic` | 非退化 ($n=7 \ge 5$) | `0x5eaed561...f316`<br>`0xd42a4910...2b09` | `44607fd570...afcf` (2,321 B) | `231a80c842...7734` (98 B) |
| `trial_08_cand_idx_06` | `small_sample_diagnostic` | DEGENERATE ($n=4 < 5$) | `0x23760991...1c4c5`<br>`0x2aa3a242...7255` | `bb63b36075...e899` (2,326 B) | `b226055675...e89c` (98 B) |
| `trial_09_cand_idx_03` | `small_sample_diagnostic` | DEGENERATE ($n=4 < 5$) | `0x75ee7173...902e`<br>`0xf2590eba...a28e` | `4a6bea63fa...cd37` (2,323 B) | `899969c425...60ac` (98 B) |
| `trial_10_cand_idx_24` | `small_sample_diagnostic` | DEGENERATE ($n=4 < 5$) | `0x5da1aa1a...02e8`<br>`0xd42a4910...2b09` | `adc59175c1...27aa` (2,324 B) | `f1fa2862cd...88a1` (98 B) |

**结构实测值与差值校验**：
- 阶段化试验总数：实测 10 组，预期 10 组（差值=+0）。
- 基础校准种子试验：实测 4 组，预期 4 组（差值=+0）。
- 非退化端点诊断试验：实测 3 组，预期 3 组（差值=+0，描述性样本诊断，财务偿付认证未授权）。
- 小样本退化探索试验：实测 3 组，预期 3 组（差值=+0，显式标记 DEGENERATE 并排除出主偿付裁决）。
- 白名单缺失解析池数：0 处。
- 悬空索引（dangling index）数：0 处。

---

## 三、 结构化运行前置条件与防衰退控制门禁

试验清单预注册严格定义后续若要执行试验必须满足的门禁规则（当前完全处于离线暂存状态，绝不自动放行）：

1. **显式窗口授权字段**：
   - 字段 `control_gate.futurewindowReleaseAuthorization` 默认值为 `None` (null)，状态为 `DATA_UNKNOWN`。
   - 此项为数据前置条件，非单纯询问确认；必须在全量前置检查通过后显式赋值，否则任何执行尝试必须拒绝。
2. **P4 窗口排他性检测**：
   - 目标路径 `/data/census_work/P4_WINDOW` 必须不存在；若检测到 P4 标记文件，监督器立即 fail-stop 并将试验状态标记为 `BLOCKED`。
3. **Guard 实时健康度硬约束**：
   - 最大时间戳新鲜度偏差 $\le 1.0\text{ s}$。
   - `feed_age_s` $\le 1.0\text{ s}$（监督器物理上限 3.0s）。
   - `node_age_s` $\le 1.0\text{ s}$（监督器物理上限 3.0s）。
   - 持续滞后时长 `oldest_unreached_wait_s` $\le 1.0\text{ s}$。
   - 出现任何异常即刻 fail-stop 退出并标记为 `BLOCKED`。
4. **单节点影子组并发限制**：
   - 节点影子并发数严格限制为 1 组（`max_concurrent_shadow_groups = 1`），严禁多试验交叉并发。
5. **纯有效时长严格要求**：
   - 节点纯有效运行时间要求：`observed_ingest_valid_seconds_required = 3600.0` 秒。
   - 启动引导与追赶耗时（startup / bootstrap）严格剔除，不计入 3600 秒窗口。
   - 规划引擎运行配置时长：3900 秒（$\ge 3600$ 秒）。
   - 监督器物理硬上限时间：4800 秒（标注为 `ASSUMPTION_NOT_CERTIFIED`，仅为容忍预热的运行假设，非确定性认证）。
6. **无完成证明绝不伪造**：
   - 若缺失进程正常退出证明（Footer / completion proof），监督器与结果裁决保持 `BLOCKED` / `UNKNOWN`，严禁伪造 `rc = 0` 或捏造运行时间。

---

## 四、 测量指标预注册与因果边界声明

### 1. 专属候选识别六字段连接键规范
候选记录唯一性判定预注册由以下要素严格约束：
- 实际调用连接键六字段元组：`(calldata_utf8_sha256, target_block_hash, from, to, gas, value)`
- 单独身份字段：`order_id`, `candidate_seq`, `quote_block`, `target_block`, `offset`
- 原始候选调用中绝无 `tx_hash` 与 `chain_id`。
- `calldata` 哈希严格定义为 UTF-8 十六进制字符序列哈希（`hashlib.sha256(calldata.encode("utf-8")).hexdigest()`），严禁使用解码后的原始十六进制字节（`bytes.fromhex`）。

### 2. 原始日志与状态解析分离
- 原始事件（E / Events）与状态差异（S / State diffs）解析：仅归入 `PARSED_KNOWN_EMITTER_ACTUAL_TOPICS`。
- RPC 网络探测异常与未识别事件：严格划入 `SEPARATED_UNKNOWN_RPC_FAILURES`，严禁混入已知发射源统计。

### 3. 成本与估值模型
- 单笔尝试根调用燃气折算公式：$\text{attempt\_gas\_cost} = \text{root\_gas} \times \text{explicit\_gas\_price}$。
- 报价资产折算估值：$\text{valuation} = \text{ETHUSD} \times \text{declared\_quote\_price}$。
- L1 链上实际结算费用（`l1_actual_paid`）：判定为 `UNKNOWN`（无法折算，原因是缺少 L1 链上实际结算与多笔同时执行事实）。
- 严禁偏置变体模拟利润累加为现金：两组及以上固定状态变体模拟收益不可直接代数相加折算为真实可兑现净现金。

### 4. 统计退化与主偿付裁决边界
- 样本量判定规则：
  - 样本量 $n < 5$（如 `trial_08`, `trial_09`, `trial_10` 均为 $n=4$）：显式标记为 `DEGENERATE`，且状态标记为 `EXCLUDED_FROM_PRIMARY_SOLVENCY_DEGENERATE`，彻底排除出主偿付裁决。
  - 样本量 $n \ge 5$（如 `trial_05` $n=14$, `trial_06` $n=5$, `trial_07` $n=7$）：标记为 `NON_DEGENERATE`，但性质严格限定为描述性样本诊断（`DESCRIPTIVE_SAMPLE_ONLY_NO_FINANCIAL_CERT`），`financial_solvency_certified = False`。
  - 基础种子校准（`trial_01` 至 `trial_04`）：标记为 `EXPLICIT_SEED_CALIBRATION`，同样不构成财务认证。
- 候选生成速率与正式净收益率：
  - 候选生成速率（`candidate/h`）：仅在存在实际有效分母且排除引导期后计算。
  - 正式净收益率（`formal net/h`）：判定为 `UNKNOWN`。
- 变体间差异性声明：两变体间指标差异仅为描述性比较（`DESCRIPTIVE_ONLY`），绝非同市场随机化因果增量估算。

---

## 五、 工件交付与自动化校验结果

在输出目录 `OUT_DIR`（`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_offlineexperimentmanifest`）中物化并校验以下数据工件（绝不触碰任何 `primary_*` 文件）：

1. **10 组独立试验目录**：`trial_01_seed_seq_4` 至 `trial_10_cand_idx_24`，各包含 `experiment_manifest.json` 与 `experiment_config.json`。
2. **顶层试验 Manifest 归档**：`manifests/<trial_id>.json`（共 10 份）。
3. **试验物化总览清单**：`t008_offline_experiment_manifests_summary.json`。
4. **工作者交付声明文件**：`worker_delivery.json`。

### 自动化单元测试验证（18项全量通过）：
```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-offlineexperimentmanifest
collected 18 items

tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_sixfield_actualcall_join_key_and_utf8_hashing PASSED [  5%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_no_chain_id_or_tx_hash_in_raw_candidate PASSED [ 11%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_owner_vs_executor_distinction_and_inversion_fixture PASSED [ 16%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_historical_binary_vs_proposed_destination_path PASSED [ 22%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_compute_source_actual_sha_bytes_and_changed_reference_byte_hash PASSED [ 27%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_no_financial_cert_from_sample_size_alone PASSED [ 33%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_changed_watchlist_sha PASSED [ 38%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_whitelist_missing_pool PASSED [ 44%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_dangling_index PASSED [ 50%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_source_32byte_id PASSED [ 55%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_nonunique_trial_paths PASSED [ 61%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_unsigned_flags PASSED [ 66%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_p4_default_paused PASSED [ 72%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_min_3600_valid_not_bootstrap PASSED [ 77%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_footer_unknown PASSED [ 83%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_default_authorization_null PASSED [ 88%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_do_not_add_two_offset_cash PASSED [ 94%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_all_10_manifests_materialized_and_supervisor_compatible PASSED [100%]

============================== 18 passed in 0.32s ==============================
```

**就绪声明**：所有试验清单就绪状态严格保持为 `PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED`。未启动任何后台进程，未发起任何链上广播，系统处于确定性冻结状态。
