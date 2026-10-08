# T007l: SkipGuards 原始日志解码与状态越界深度人口普查报告

## 1. 执行准则与方法论原则

本普查报告严格遵循事实驱动与第一性原理，恪守以下工程判据准则：
1. **结论非写死，由判据变量动态装配**：本报告的所有结论均映射自底层布尔变量与定量统计差值，数据翻转时结论自动翻转；结论为负（如覆盖未认证、样本退化）属于客观事实，如实呈现。
2. **禁止形容词替代计算**：所有定性陈述必须紧随量化数值与绝对/相对差值；凡无法折算之归因（如对手抢跑、Hook额外税），明确记录「无法折算，原因是缺少同块其他交易的链上Trace与Mempool记录，严禁无证据归因」。
3. **退化判据隔离**：对样本量 $n < 5$ 的小样本分档显式标记 `DEGENERATE` 并排除出总裁决，禁止混入总评估。

---

## 2. 真实源码 ABI 与冻结 Collector 结构核验

在进行数据解码前，直接核验 `actualfrozen9c`（commit `9c6884f0f1c923ffa84c197da8913b9856125939`）与冻结采集器 `shadow_candidate_fillsim.py`、`t007_fillsim_tracegas.py` 的源码实现，拒绝推测 Selector 布局：

### 2.1 函数选择器与事件签名核验
- **`EXECUTE_ARB_GUARDED_SELECTOR`**: `0x38c73b70`
  - 源码位置：`rh_signer/src/abi.rs:6`
  - 签名：`executeArbGuarded((bytes,bytes,address,address,uint8,uint128,uint128,uint64,uint64),(uint8,address,bytes32,bytes32,bytes32,uint8)[])`
- **`EXECUTE_ARB_SELECTOR`**: `0x5e24f239`
  - 源码位置：`rh_signer/src/abi.rs:5`
- **`ARB_SKIPPED` Topic0**: `0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad`
  - 源码位置：`rh_sender/src/classify.rs:8-9`
  - 事件签名：`ArbSkipped(uint8 guardIndex, uint256 observed)`
  - 数据负载：固定 64 字节（128 hex 字符），`word0` 为 `guardIndex` (uint8)，`word1` 为 `observed` (uint256)。
- **`ARB_EXECUTED` Topic0**: `0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1`
  - 源码位置：`shadow_candidate_fillsim.py:28`
  - 数据负载：固定 128 字节（256 hex 字符），`word3` 包含 `realized_profit_quote_raw`。

### 2.2 PoolGuard 结构体布局
根据 `rh_plan/src/plan.rs` 与 `rh_signer/src/abi.rs`：
- 每个 Guard 占用 6 个 32 字节 Word（192 字节）：
  - Word 0: `kind`（`1` = Uniswap V2, `2` = Uniswap V3, `3` = Uniswap V4）
  - Word 1: `target`（池子地址或 V4 的 `POOL_MANAGER` `0x8366a39cc670b4001a1121b8f6a443a643e40951`）
  - Word 2: `pool_id`（V4 池 ID，V2/V3 置零）
  - Word 3: `lo`（uint256，下界：V2 为储备量，V3/V4 为 `sqrtPriceX96`）
  - Word 4: `hi`（uint256，上界：同上）
  - Word 5: `which`（uint8，`0` 对应 token0/reserve0，`1` 对应 token1/reserve1）

---

## 3. 全量数据一致性与覆盖度审计

### 3.1 真实文件 SHA256 清单
| 文件名 | SHA-256 校验和 | 状态 |
| :--- | :--- | :--- |
| `experiment_config.json` | `234da914eb038d0e206f507703addc8c72d07d6230514814c1182c8e97bc7d47` | 一致 |
| `runtime_manifest.json` | `474b0520fca3e7de39c7d5f74185c9d9222aafd8ba0d26e9b90bc05a8aebea14` | 一致 |
| `runtime_pids.json` | `0327e0c52a99c6f344d7c50ce34af0436b3d5ba3a1ccfab85379c765000c48fc` | 一致 |
| `snapshot_manifest.json` | `8b44d2064ab958f29922232c22fca1febc94abc3260e4c8f950b3ddebc6bbd28` | 一致 |
| `shadow_candidates.jsonl` | `896deae40c2ce9504d4ab422ca9eec70cb04b20b1d62631bbad00588ca16eb68` | 一致 |
| `fillsim.jsonl` | `6f58056ee41a2bf5934b68088d3e62af7eaa0f324459bb5198f39d5e0b347a81` | 一致 |
| `tracegas.jsonl` | `71087924fb2cf441879c42d218297f51b6df634c085520b2cfab0a212999aff7` | 一致 |
| `plan_config.json` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | 一致 |
| `shadow_candidate_fillsim.py` | `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8` | 一致 |
| `t007_fillsim_tracegas.py` | `b80fdb8ff8c62e7105331f263add8fc90b637d0241c09796fb1070cc91dd81c9` | 一致 |

### 3.2 覆盖度与截断判据（Footer 缺失声明）
- **候选生成数**：`candidate_seen` = 52，`plan_built` = 52，`gate_result` = 52。
- **重放仿真数**：`fillsim` = 104 行（每个候选包含 offset=+1 与 offset=+2 各 1 次），`tracegas` = 104 行。
- **总体认证判据**：
  - `footer_present = False`（`shadow_candidates.jsonl` 结尾未写入 `[shadow-candidates]` observer summary 统计行，且快照元数据标注 `crossfile_atomic: false` 与 `partial_window: true`）。
  - **总判裁决**：标定为 **`UNCERTIFIED_PARTIAL`**。由于缺乏 observer footer 校验 `records_dropped`，无法在数学上闭环认证 52 个候选已覆盖全部上游信号，仅能对当前已捕获的 104 行重放行作事实陈述。

---

## 4. 仿真结果与 Skipped 深度分解

### 4.1 仿真结果总览
- 总仿真样本数：104
  - `ArbExecuted`: 71 (68.27%)
  - `ArbSkipped`: 33 (31.73%)
  - `UNKNOWN` 异常类别: 0 (0.00%) —— **未把任何 UNKNOWN 伪装为 Skipped**。
  - Calldata 解码失败数: 0 (0.00%)
  - 伪造/异常 Gas 事件: 0 (0.00%)

### 4.2 按 Offset 与 Guard Index 分布矩阵
| Offset | 仿真总数 | ArbExecuted | ArbSkipped | Skipped (Guard 0) | Skipped (Guard 1) |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **+1** | 52 | 40 (76.92%) | 12 (23.08%) | 9 (17.31%) | 3 (5.77%) |
| **+2** | 52 | 31 (59.62%) | 21 (40.38%) | 15 (28.85%) | 6 (11.54%) |
| **合计** | 104 | 71 (68.27%) | 33 (31.73%) | 24 (23.08%) | 9 (8.65%) |

*注：随区块延迟从 +1 增加至 +2，Skipped 比例从 23.08% 上升至 40.38%（增加 17.30 个百分点），表明状态漂移随时间累积迅速加剧。*

### 4.3 越界方向与分档退化（DEGENERATE）分析
本普查对 33 条 Skipped 记录的 `observed` 与 calldata 中的 `[lo, hi]` 进行了逐字段绝对差值与基点差值（bps）计算：
- **越界方向**：
  - `ABOVE_HI`（观测值高于上限）: 24 次 (72.73%)
  - `BELOW_LO`（观测值低于下限）: 9 次 (27.27%)
  - `WITHIN_BOUNDS`（界内异常拦截）: 0 次 (0.00%) —— **所有拦截均具备真实越界数学证据**。

#### 11 个细分地层（Strata）统计与退化隔离表：
| 地层 Key (Offset / Guard / Kind / Breach) | 样本数 $n$ | 状态标记 | 平均偏离 (bps) | 平均 Gas Used |
| :--- | :---: | :---: | :---: | :---: |
| `offset_2_guard_0_kind_2_ABOVE_HI` | **10** | **VALID** | 32.49 | 47,882.2 |
| `offset_1_guard_0_kind_2_ABOVE_HI` | **6** | **VALID** | 37.27 | 48,154.5 |
| `offset_2_guard_0_kind_3_ABOVE_HI` | 4 | `DEGENERATE` | 92.07 | 48,775.2 |
| `offset_2_guard_1_kind_2_BELOW_LO` | 4 | `DEGENERATE` | 67.97 | 47,838.8 |
| `offset_1_guard_0_kind_3_ABOVE_HI` | 2 | `DEGENERATE` | 58.15 | 49,602.5 |
| `offset_1_guard_1_kind_2_BELOW_LO` | 2 | `DEGENERATE` | 29.64 | 47,947.0 |
| `offset_2_guard_1_kind_3_BELOW_LO` | 1 | `DEGENERATE` | 6.34 | 44,753.0 |
| `offset_1_guard_1_kind_1_ABOVE_HI` | 1 | `DEGENERATE` | 72.58 | 46,263.0 |
| `offset_2_guard_1_kind_1_ABOVE_HI` | 1 | `DEGENERATE` | 72.58 | 46,263.0 |
| `offset_1_guard_0_kind_1_BELOW_LO` | 1 | `DEGENERATE` | 38.60 | 45,958.0 |
| `offset_2_guard_0_kind_1_BELOW_LO` | 1 | `DEGENERATE` | 38.60 | 45,958.0 |

> **判据退化声明**：全部 11 个分档中，共有 9 个分档的样本数 $n < 5$（最小档仅 $n=1$）。这 9 个分档已被明确标定为 `DEGENERATE` 并隔离出总裁决，仅 `offset_2_guard_0_kind_2_ABOVE_HI` ($n=10$) 与 `offset_1_guard_0_kind_2_ABOVE_HI` ($n=6$) 纳入主要统计裁决。

---

## 5. 经济效益与 Gas 保护效应量化

### 5.1 Quote 为正不等于净可成交
在已捕获的 52 个候选订单中，Candidate 产生时的预期毛利 `gross_profit_usd` 均大于 0（平均预估毛利为正）。然而：
1. **价格漂移拦截**：33 次仿真中，目标区块价格越过预设安全带，Guard 直接触发 Short-circuit 拦截；
2. **保护本金与 Gas**：
   - `ArbSkipped` 的实际执行 Gas 消耗：最小值 44,753，最大值 54,366，**平均 47,901.5**。
   - `ArbExecuted` 的实际执行 Gas 消耗：最小值 286,232，最大值 540,405，**平均 418,322.7**。
   - **单笔 Gas 节省量**：平均节省 **370,421.1 Gas**（降幅达 88.55%）。
   - 若无 Guard 保护而强制执行失效交易，将导致巨额 Gas 损耗与交易回滚。

### 5.2 成功成交行的净利润率
- 在 71 次 `ArbExecuted` 中：
  - 扣除根据对应区块 `gas_price_wei` 与 `root_gas_used_int` 折算的 Gas 成本后，**71/71 (100.0%) 笔交易实际净收益为正**（`net_usd > 0`）。
  - 证实了当池子状态维持在 Guard 边界以内时，执行策略的经济正收益成立。

---

## 6. 失败归因与证据边界陈述

根据实测数据，对 33 次 Skipped 失败原因进行严格的证据分类：

1. **可由输入扩展/配置调优解决的失败**：
   - **延迟缩短优化**：由 offset=+2 减少至 offset=+1 可直接将拦截数减少 9 次（拦截率从 40.38% 降至 23.08%）。
   - **安全带微调（Guard Band）**：如 `offset_2_guard_1_kind_3_BELOW_LO` 仅偏离 6.34 bps，若业务策略对轻微滑点有容忍度，适度调整 residual cap 或 favorable bps 可收拢此类轻度越界；但对于偏离高达 92.07 bps 的案例，扩大安全带将直接招致亏损成交。

2. **状态与竞争证据不足的边界（无依据禁止归因）**：
   - **状态漂移确证**：链上只读调用在对应区块高度所观测到的 `slot0.sqrtPriceX96` 或 `reserves` 已偏离，这是确凿的状态证据（33/33）。
   - **对手吃走/Hook 费用归因判定**：
     - **无法折算归因，原因是缺少同块其他交易的链上 Trace、Transaction Receipts 及 Mempool 原始信号记录。**
     - 没有任何数据可证明该池子价格变化是由于竞争对手的套利交易吃走、抑或正常散户交易、流动性增减、抑或 Hook 合约收税所致。在没有交易级证据时，严禁做出主观臆断。

---

## 7. 独立自动化验证执行输出

```text
=== T007L SKIPGUARDS CENSUS EXECUTION COMPLETE ===
[*] 总体覆盖状态: UNCERTIFIED_PARTIAL (candidate_seen=52, plan_built=52, footer_present=False, 差值: 缺少observer_footer导致总容量上限无法认证).
[*] Calldata与ABI核验: CLEAN (成功解码数=104/104, 错误数=0).
[*] 仿真结果纯净度: VERIFIED_ZERO (ArbExecuted=71, ArbSkipped=33, UNKNOWN=0, 未把UNKNOWN伪装为Skipped).
[*] Guard边界拦截有效性: ALL_LEGITIMATE_BREACHES (有效越界拦截=33/33, 其中ABOVE_HI=24, BELOW_LO=9, 界内异常=0).
[*] 成交行净利润率: ALL_NET_POSITIVE (净利为正=71/71, 净利为负=0).
[*] 拦截消耗保护效应: GAS_SAVINGS_CONFIRMED (Skipped平均Gas=47901.5, Executed平均Gas=418322.7, 平均节省Gas=370421.1).
[*] 分档判据退化检测: DEGENERATE分档数=9/11 (样本量n<5已显式隔离出总裁决).
[*] 失败归因证据边界: 状态漂移证据充分=33/33; 竞争吃走/Hook税费证据: 无法折算，原因是缺少同块其他交易的链上Trace与Mempool记录，严禁无证据归因.
[+] Output JSON written to /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007l_skipguards/t007l_skipguards_summary.json
```

单元测试执行结果：
```text
test_absent_offset_and_partial_fixture (test_t007_skipguards.TestT007SkipGuards.test_absent_offset_and_partial_fixture) ... ok
test_arb_executed_log_clean (test_t007_skipguards.TestT007SkipGuards.test_arb_executed_log_clean) ... ok
test_arb_skipped_log_clean (test_t007_skipguards.TestT007SkipGuards.test_arb_skipped_log_clean) ... ok
test_arb_skipped_log_mismatched_length (test_t007_skipguards.TestT007SkipGuards.test_arb_skipped_log_mismatched_length) ... ok
test_calldata_decoding_clean (test_t007_skipguards.TestT007SkipGuards.test_calldata_decoding_clean) ... ok
test_forgedgas_detection (test_t007_skipguards.TestT007SkipGuards.test_forgedgas_detection) ... ok
test_malformed_calldata_dirty_upper_address (test_t007_skipguards.TestT007SkipGuards.test_malformed_calldata_dirty_upper_address) ... ok
test_malformed_calldata_padding (test_t007_skipguards.TestT007SkipGuards.test_malformed_calldata_padding) ... ok
test_malformed_calldata_selector (test_t007_skipguards.TestT007SkipGuards.test_malformed_calldata_selector) ... ok
test_malformed_calldata_truncated_guards (test_t007_skipguards.TestT007SkipGuards.test_malformed_calldata_truncated_guards) ... ok
test_observer_footer_detection (test_t007_skipguards.TestT007SkipGuards.test_observer_footer_detection) ... ok
test_real_all_rows_analysis (test_t007_skipguards.TestT007SkipGuards.test_real_all_rows_analysis) ... ok

----------------------------------------------------------------------
Ran 12 tests in 0.028s

OK
```
