# T008 离线纯数据影子试验Manifest规范与完整性审计报告

**生成时间 (UTC)**: 2026-10-08T07:35:00Z  
**执行角色**: worker (Primary 独立复核)  
**执行模型**: gemini-3.8-flash-medium  
**运行状态**: `PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED`  
**负向结论政策**: `NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING` (负向结论为完全可接受甚至预期的客观结果，严禁粉饰)  
**指标退化政策**: `DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY` (小样本 $n < 5$ 显式标记 DEGENERATE 并排除出主偿付裁决)  

---

## 一、 背景与第一性原理设计边界

根据 T-008 试验变体离线规划以及 T-007 单影子进程监督器（`t007_single_shadow_supervisor.py`）的安全规范，本阶段任务为**纯数据离线影子试验 Manifest 物化与输入完整性校验**。

### 核心约束公理（Zero-Runtime / Zero-Secrets）：
1. **绝对离线与无进程启动**：严禁发起任何网络连接、RPC 请求、SSH、HTTP 抓取、子进程执行或真实节点探测。当前系统保持 `current_rpc_pause = True`，严禁自动恢复 RPC。
2. **零私钥与零钱包秘密**：执行身份仅采用只读公开执行器地址（`0x25fdb76eb2208a6f03231ef3fc8076cabd316726`），严禁包含任何私钥、签名凭据或 live 发送标志。
3. **隔离路径专有性**：所有目标试验执行路径严格限定于 `/data/census_work/t007_census_<trial_id>`，严禁指向 `~/hotpath` 或个人主目录。
4. **禁止文件删除**：测试与运行环境严格保留所有工件与夹具，严禁调用任何 unlink/rmtree/remove 清理逻辑。
5. **拒绝形容词，全面数值化**：所有断言必须紧跟实测数值与差值；无法折算的项目必须显式注明「无法折算，原因是 X」。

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

| 试验 ID (`trial_id`) | 试验角色定位 | 优先级 | 配对池地址清单 | Watchlist SHA256 (字节数) | Whitelist SHA256 (字节数) |
| :--- | :--- | :---: | :--- | :--- | :--- |
| `trial_01_seed_seq_4` | `baseline_seed_calibration` | 0 | `0x24107d15...379e`<br>`0x8132252b...792f` | `daa460fadf...3618` (2,411 B) | `cfa9d6437d...eb01` (122 B) |
| `trial_02_seed_seq_7` | `baseline_seed_calibration` | 0 | `0x0e40080f...3b39`<br>`0x39a20027...1953` | `75fdb74572...de66` (2,323 B) | `46303079e2...fa0e` (98 B) |
| `trial_03_seq_seq_13` | `baseline_seed_calibration` | 0 | `0x4e3c581d...914d`<br>`0x08c61bce...ab4b` | `d46df3dac6...98d6` (2,421 B) | `6ea0d80bd9...a4cb` (122 B) |
| `trial_04_seed_seq_16` | `baseline_seed_calibration` | 0 | `0x008d840b...9791`<br>`0x93cc54eb...ded` | `fbab9c0060...62a0` (2,417 B) | `e533a02bb9...15c0` (122 B) |
| `trial_05_cand_idx_21` | `endpoint_selected_diagnostic` | 1 | `0x52e65b17...71ca`<br>`0xe163485c...14fc` | `97bfaf347b...769f` (2,320 B) | `0774669279...ff60` (98 B) |
| `trial_06_cand_idx_15` | `endpoint_selected_diagnostic` | 1 | `0x51b6ca77...57a5`<br>`0x544e1492...20eb` | `cff0acd5b9...c128` (2,322 B) | `c57ccc5343...23fc` (98 B) |
| `trial_07_cand_idx_04` | `endpoint_selected_diagnostic` | 1 | `0x5eaed561...f316`<br>`0xd42a4910...2b09` | `44607fd570...afcf` (2,321 B) | `231a80c842...7734` (98 B) |
| `trial_08_cand_idx_06` | `small_sample_diagnostic` | 1 | `0x23760991...1c4c5`<br>`0x2aa3a242...7255` | `bb63b36075...e899` (2,326 B) | `b226055675...e89c` (98 B) |
| `trial_09_cand_idx_03` | `small_sample_diagnostic` | 1 | `0x75ee7173...902e`<br>`0xf2590eba...a28e` | `4a6bea63fa...cd37` (2,323 B) | `899969c425...60ac` (98 B) |
| `trial_10_cand_idx_24` | `small_sample_diagnostic` | 1 | `0x5da1aa1a...02e8`<br>`0xd42a4910...2b09` | `adc59175c1...27aa` (2,324 B) | `f1fa2862cd...88a1` (98 B) |

**实测统计数值**：
- 阶段化试验总数：实测 10 组，预期 10 组（差值=+0）。
- 白名单缺失解析池数：0 处。
- 悬空索引（dangling index）数：0 处。
- 附带多余组合数：0 组（相较联合变体的 42 组附带组合，减少量为 -42 组，降幅 100%）。

---

## 三、 结构化运行前置条件与防衰退控制门禁

试验清单预注册严格定义后续若要执行试验必须满足的门禁规则（当前完全处于离线暂存状态，绝不自动放行）：

1. **显式窗口授权字段**：
   - 字段 `control_gate.futurewindowReleaseAuthorization` 默认值为 `None` (null)。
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
7. **历史修复补丁引用边界**：
   - 引用 T007m 修复补丁源 SHA（`e962f3aa0610e306ba1f85691413022ab9417f83`），但明确标注为 `NOT_DEPLOYED_REFERENCE_ONLY`，严禁宣称已部署或已上线认证。

---

## 四、 测量指标预注册与因果边界声明

### 1. 专属候选识别六字段规范
候选记录唯一性判定预注册由以下要素严格约束：
- 基础 6 字段元组：`(chain_id, block_number, tx_hash, pool_address, direction, candidate_type)`
- 附加排序标识：`orderId`
- 规范目标哈希：`canonicaltargethash`

### 2. 原始日志与状态解析分离
- 原始事件（E / Events）与状态差异（S / State diffs）解析：仅归入 `PARSED_KNOWN_EMITTER_ACTUAL_TOPICS`。
- RPC 网络探测异常与未识别事件：严格划入 `SEPARATED_UNKNOWN_RPC_FAILURES`，严禁混入已知发射源统计。

### 3. 成本核算与收益折算
- Gas 基础成本折算：$\text{all\_attempt\_root\_gas} \times \text{explicit\_gas\_price}$。
- 报价美元换算：$\text{ETHUSD} \times \text{declared\_quote\_price}$。
- **L1 实际支付费用**：判定为 `UNKNOWN`（无法折算，原因是缺少 L1 链上实际结算凭证，严禁假设为 0）。
- **正式净收益率 (formal net/h)**：判定为 `UNKNOWN`（无法折算，原因是缺少 L1 实际费用、借贷资金成本及多候选同时上链可行性数据）。
- **候选率 (candidate/h)**：仅在具备实际有效分母时计算，严禁伪造分母。

### 4. 禁止累加偏置现金（Anti-Summing Fixed-State Cash）
- 判据规则：`SUM_OFFSET_CASH_PROHIBITED`。
- 第一性原理：各独立试验或变体是在相互独立的固定状态重放中测得的理论收益，多笔交易之间存在流动性冲突与状态转移依赖，其代数和绝不等于真实可兑现现金；严禁直接将偏置收益相加作为净收益。

### 5. 样本量退化识别（Degeneration Handling）
分档分类严格按照样本量 $n$ 进行动态判定：
- **基准校准种子组**（4组：`trial_01` 至 `trial_04`）：用于基础校准，保留原种子成员资格。
- **非退化端点诊断组**（3组：`trial_05` 至 `trial_07`）：实测 $n$ 分别为 $14, 5, 7$，均满足 $n \ge 5$，纳入端点诊断裁决。
- **小样本退化探索组**（3组：`trial_08` 至 `trial_10`）：实测 $n = 4 < 5$，全部显式标记为 `DEGENERATE`，并严格排除出主偿付能力裁决（`primary_solvency_inclusion = False`）。

### 6. 两变体间差异性定义
- 变体对比性质严格定义为 `DESCRIPTIVE_ONLY`（描述性对比）。
- 明确声明：由于非同市场严格随机化对照试验，任何变体间差值均不能作为因果增量收益的估计值。
- 额外 3+ 环路路径在无实际执行器能力前禁止发起试验。

---

## 五、 测试验证套件与实测结果

在 `tools/chain_census/test_t008_offline_shadow_experiment_manifest.py` 中编写了 13 项独立单元与集成测试，覆盖用户指定的全部边界场景：

### 1. 测试清单与覆盖项
1. `test_changed_watchlist_sha`：篡改 1 字节 watchlist 即刻导致散列不一致并被捕获。
2. `test_whitelist_missing_pool`：白名单缺失解析池即刻触发 `WHITELIST_MISSING_POOL` 拒绝。
3. `test_dangling_index`：`pair_index` 引用缺失池即刻触发 `DANGLING_INDEX_POOL` 拒绝。
4. `test_source_32byte_id`：20字节地址与32字节ID格式合法性，非法前缀/长度/非十六进制全部拒绝。
5. `test_nonunique_trial_paths`：重复路径或指向 hotpath 立即触发拒绝。
6. `test_unsigned_flags`：包含 `--private-key` / `--send` 等 live 危险参数立即拒绝。
7. `test_p4_default_paused`：验证 RPC 暂停默认为 True，P4 出现立即终止并标记 BLOCKED。
8. `test_min_3600_valid_not_bootstrap`：不足 3600 秒或计入引导耗时严格拒绝。
9. `test_footer_unknown`：无 Footer 严格标记 BLOCKED，绝不捏造 rc0 与时间。
10. `test_default_authorization_null`：未来窗口授权字段必须默认为 null。
11. `test_do_not_add_two_offset_cash`：禁止偏置收益代数相加规则生效。
12. `test_sample_degeneration_exclusion`：$n < 5$ 样本正确识别为 DEGENERATE 并排除出总判。
13. `test_all_10_manifests_materialized_and_supervisor_compatible`：10组物化配置全部严格通过监督器 `validate_config(enforce_paths=True)` 校验。

### 2. 实际测试输出 (pytest stdout)
```
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3
cachedir: .pytest_cache
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-offlineexperimentmanifest
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 13 items

tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_changed_watchlist_sha PASSED [  7%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_whitelist_missing_pool PASSED [ 15%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_dangling_index PASSED [ 23%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_source_32byte_id PASSED [ 30%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_nonunique_trial_paths PASSED [ 38%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_unsigned_flags PASSED [ 46%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_p4_default_paused PASSED [ 53%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_min_3600_valid_not_bootstrap PASSED [ 61%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_footer_unknown PASSED [ 69%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_default_authorization_null PASSED [ 76%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_do_not_add_two_offset_cash PASSED [ 84%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_sample_degeneration_exclusion PASSED [ 92%]
tools/chain_census/test_t008_offline_shadow_experiment_manifest.py::test_all_10_manifests_materialized_and_supervisor_compatible PASSED [100%]

============================== 13 passed in 0.18s ==============================
```

---

## 六、 交付物清单与散列验证

所有输出工件均已物化于允许目录中，严格遵循无 `primary_*` 写入与只提交白名单文件的规范：

| 文件路径 | 归属类型 | SHA256 散列值 | 大小 (Bytes) | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| `tools/chain_census/t008_offline_shadow_experiment_manifest.py` | 代码 | 见 Git 提交 | 20,443 | ALLOWED_REPO |
| `tools/chain_census/test_t008_offline_shadow_experiment_manifest.py` | 测试 | 见 Git 提交 | 10,753 | ALLOWED_REPO |
| `ops/tri3/T008_OFFLINE_SHADOW_EXPERIMENT_MANIFEST_CN.md` | 文档 | 见 Git 提交 | 本文档 | ALLOWED_REPO |
| `OUT_DIR/worker_delivery.json` | 工件 | `2ab1118384e037d4d9723c48e40250fd9cbc37707cc45a0882b3e31576394cd9` | 4,713 | OUT_ONLY |
| `OUT_DIR/t008_offline_experiment_manifests_summary.json` | 工件 | `ea19a7fcd42c8019b2d70af3914d6e019a09c75cce2336e373eb329cca3743f7` | 4,101 | OUT_ONLY |
| `OUT_DIR/manifests/*.json` (10份独立试验工件) | 工件 | 逐份独立验证 | 5,400~5,600 | OUT_ONLY |
| `OUT_DIR/trial_*/experiment_manifest.json` | 工件 | 与上一致 | 5,400~5,600 | OUT_ONLY |
| `OUT_DIR/trial_*/experiment_config.json` | 工件 | 逐份独立验证 | 980~1,020 | OUT_ONLY |

**最终裁决状态**：`PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED`。所有输入散列与字节均已实测闭环，前置条件与因果边界清晰完备，随时可供 Primary 独立复核。
