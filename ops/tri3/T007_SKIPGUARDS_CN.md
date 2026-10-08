# T007l: SkipGuards 原始日志解码与状态越界深度人口普查报告

## 1. 执行准则与方法论原则

本普查报告严格遵循事实驱动与第一性原理，恪守以下工程判据准则：
1. **结论非写死，由判据变量动态装配**：本报告的所有结论均映射自底层布尔变量与定量统计差值，数据翻转时结论自动翻转；结论为负（如覆盖未认证、样本退化、存活期未达标）属于客观事实，如实呈现，绝不粉饰。
2. **禁止形容词替代计算**：所有定性陈述必须紧随量化数值与绝对/相对差值；凡无法折算之归因（如对手抢跑、Hook额外税、放宽安全带因果），明确记录「无法折算，原因是 X」。
3. **退化判据隔离**：对样本量 $n < 5$ 的小样本分档显式标记 `DEGENERATE` 并排除出总裁决，禁止混入总评估。

---

## 2. 真实 9c 源码 ABI 与冻结 Collector 结构核验

在进行数据解码前，逐字核验真实 9c Rust 源码（Commit `9c6884f0f1c923ffa84c197da8913b9856125939`）及冻结采集器：

### 2.1 源码文件 SHA-256 清单
| 源码文件路径 | SHA-256 校验和 | 核心定义内容 |
| :--- | :--- | :--- |
| `rh_plan/src/abi.rs` | `8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344` | `ArbPlan`、`PoolGuard` 结构体及 alloy sol! 宏定义 |
| `rh_plan/src/range_guard.rs` | `2e47204b7abad152afc90a659e81c3a3b2b08ab214f56ede82782987472994aa` | V2 储备量盒与 V3/V4 `sqrtPriceX96` 边界计算算法 |
| `rh_signer/src/abi.rs` | `09ea633f613b62ad3236b74521267a6df81a978d0beb742cb99bac7e24211326` | 裸字节手动 ABI 编码器与选择器常量定义 |

### 2.2 函数选择器、结构体布局与事件签名核验
- **`EXECUTE_ARB_GUARDED_SELECTOR`**: `0x38c73b70` (`rh_signer/src/abi.rs:6`)
  - 函数签名：`executeArbGuarded(ArbPlan plan, PoolGuard[] guards)`
- **`EXECUTE_ARB_SELECTOR`**: `0x5e24f239` (`rh_signer/src/abi.rs:5`)
  - 函数签名：`executeArb(ArbPlan plan)`
- **`ArbPlan` 结构体布局**（9 个 32 字节 Word，静态头部分 288 字节）：
  - Word 0: `offset_leg_a` (uint256, 动态 bytes 偏移量)
  - Word 1: `offset_leg_b` (uint256, 动态 bytes 偏移量)
  - Word 2: `tokenQuote` (address, 高 12 字节全零校验)
  - Word 3: `tokenBase` (address, 高 12 字节全零校验)
  - Word 4: `direction` (uint8, 高 31 字节全零校验，取值 0 或 1)
  - Word 5: `amountIn` (uint256, 输入代币量)
  - Word 6: `minProfit` (uint256, 最小利润阈值)
  - Word 7: `deadline` (uint256, Unix 时间戳截止线)
  - Word 8: `maxBlockNumber` (uint256, 最大有效区块高度)
- **`PoolGuard` 结构体布局**（每项 6 个 32 字节 Word，192 字节）：
  - Word 0: `kind` (uint8, 高 31 字节全零校验，`1` = V2, `2` = V3, `3` = V4)
  - Word 1: `target` (address, 高 12 字节全零校验，池地址或 PoolManager `0x8366a39cc670b4001a1121b8f6a443a643e40951`)
  - Word 2: `poolId` (bytes32, V4 池标识符，V2/V3 置零)
  - Word 3: `lo` (uint256, 下界：V2 为 reserves 储备量，V3/V4 为 `sqrtPriceX96`)
  - Word 4: `hi` (uint256, 上界：同上)
  - Word 5: `which` (uint8, 高 31 字节全零校验，`0` 对应 token0/reserve0，`1` 对应 token1/reserve1)
- **`ARB_SKIPPED` Topic0**: `0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad`
  - 事件签名：`ArbSkipped(uint8 guardIndex, uint256 observed)`
  - 数据负载：固定 64 字节（128 hex 字符），`word0` 为 `guardIndex` (uint8, 高 31 字节全零校验)，`word1` 为 `observed` (uint256)。
- **`ARB_EXECUTED` Topic0**: `0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1`
  - 数据负载：固定 128 字节（256 hex 字符），`word0` 为 `direction` (uint8, 高 31 字节全零校验)，`word3` 为 `realizedProfit` (uint256)。

> [!IMPORTANT]
> **关于 `sqrtPriceX96` 偏离的本质界定**：
> 在 Uniswap V3 (kind 2) 与 V4 (kind 3) 中，Guard 检查的是池子在执行前的初始状态 `slot0.sqrtPriceX96`。
> 当发生 `ArbSkipped` 时，`observed` 记录的是目标区块中池子的当前状态价格根，其偏离反映的是**池子初始状态偏离预设安全带**，**绝非实际成交执行价格滑点 (executed price slippage)**。

---

## 3. 全量数据一致性、停止事实与覆盖度审计

### 3.1 真实文件 SHA256 清单
| 文件名 | SHA-256 校验和 | 状态 |
| :--- | :--- | :--- |
| `experiment_config.json` | `234da914eb038d0e206f507703addc8c72d07d6230514814c1182c8e97bc7d47` | 一致 (差值 0) |
| `runtime_manifest.json` | `474b0520fca3e7de39c7d5f74185c9d9222aafd8ba0d26e9b90bc05a8aebea14` | 一致 (差值 0) |
| `runtime_pids.json` | `0327e0c52a99c6f344d7c50ce34af0436b3d5ba3a1ccfab85379c765000c48fc` | 一致 (差值 0) |
| `snapshot_manifest.json` | `8b44d2064ab958f29922232c22fca1febc94abc3260e4c8f950b3ddebc6bbd28` | 一致 (差值 0) |
| `shadow_candidates.jsonl` | `896deae40c2ce9504d4ab422ca9eec70cb04b20b1d62631bbad00588ca16eb68` | 一致 (差值 0) |
| `fillsim.jsonl` | `6f58056ee41a2bf5934b68088d3e62af7eaa0f324459bb5198f39d5e0b347a81` | 一致 (差值 0) |
| `tracegas.jsonl` | `71087924fb2cf441879c42d218297f51b6df634c085520b2cfab0a212999aff7` | 一致 (差值 0) |
| `plan_config.json` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | 一致 (差值 0) |
| `NEW_PRIMARY_STOP_FACTS.json` | `ebff73f009f44933930b50302b4d96a77e84a30e70a1a3e6e8bbbb7ba105a5a1` | 一致 (差值 0) |

### 3.2 停止事实（Stop Facts）与窗口边界量化
根据 `NEW_PRIMARY_STOP_FACTS.json` 实测数据：
- **存活下界**：`engine_valid_s` = 1,434.672 秒；
- **所需认证阈值**：`required_valid_seconds` = 3,600.000 秒；
- **时间差值**：差值达 **2,165.328 秒**（完成率仅 39.85%，未达标）；
- **文件与标记缺失**：`inner_final_missing = True`，`fillsim_footer_missing = True`；
- **观察窗口属性**：`actual_bounded_window_only = True`，停止原因为 `RuntimeError: P4_WINDOW`；
- **总评裁决**：标定为 **`UNCERTIFIED_PARTIAL`**。由于未达到 3600 秒存活要求且缺失 observer footer 校验 `records_dropped`，判定为**非 snapshot-ready 且仅属于部分观察 scope**。

---

## 4. 严格匹配与 Skipped 深度分解

### 4.1 候选身份绑定与 TraceGas 严格哈希对账
- **完整候选身份绑定**：按 `(pipeline, order_id, candidate_seq, quote_block)` 与 `offset` 复合键强绑定，杜绝“最后写入覆盖 (last-wins)”。若存在冲突数据显式标为 `UNKNOWN`。
- **TraceGas 语义对账**：依据冻结采集器 `t007_fillsim_tracegas.py` 的 UTF-8 字符串 SHA-256 语义（`hashlib.sha256(calldata.encode("utf-8")).hexdigest()`）重算，并以 `(cd_utf8_sha, block_hash, from, to, gas)` 五元组严格精确匹配。
- **杜绝 Zip 索引偷配**：彻底移除按索引 zip 配对的 fallback 逻辑；若无对应 tracegas 行或存在多歧义行，严格标记为 `UNKNOWN` 并不填 0。
- **仿真样本纯净度**：
  - 总仿真样本数：104
  - `ArbExecuted`: 71 (68.27%)
  - `ArbSkipped`: 33 (31.73%)
  - `UNKNOWN` 异常类别: 0 (0.00%) —— **未把任何 UNKNOWN 伪装为 Skipped，亦未将其负向路由为负收益**。
  - Calldata 解码失败数: 0 (0.00%)
  - 伪造/异常 Gas 事件: 0 (0.00%)

### 4.2 按 Offset 与 Guard Index 分布矩阵
| Offset | 仿真总数 | ArbExecuted | ArbSkipped | Skipped (Guard 0) | Skipped (Guard 1) |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **+1** | 52 | 40 (76.92%) | 12 (23.08%) | 9 (17.31%) | 3 (5.77%) |
| **+2** | 52 | 31 (59.62%) | 21 (40.38%) | 15 (28.85%) | 6 (11.54%) |
| **合计** | 104 | 71 (68.27%) | 33 (31.73%) | 24 (23.08%) | 9 (8.65%) |

*量化差值：随区块延迟由 +1 增至 +2，Skipped 比例从 23.08% 上升至 40.38%（净增 17.30 个百分点），量化证实状态漂移随区块高度递增。*

### 4.3 越界方向与分档退化（DEGENERATE）分析
对 33 条 Skipped 记录的 `observed` 与 calldata 中的 `[lo, hi]` 逐字段差值核验：
- **越界方向**：
  - `ABOVE_HI`（高于上限）: 24 次 (72.73%)
  - `BELOW_LO`（低于下限）: 9 次 (27.27%)
  - `WITHIN_BOUNDS`（界内异常拦截）: 0 次 (0.00%) —— **所有 33 笔拦截均具备确凿越界数学证据**。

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

> [!WARNING]
> **判据退化声明**：全部 11 个分档中，9 个分档样本数 $n < 5$（最小档仅 $n=1$）。这 9 个分档已被明确标记为 `DEGENERATE` 并隔离出总裁决，仅样本量充裕的 2 个分档纳入核心统计。

---

## 5. 经济指标与 Gas 消耗对比

### 5.1 模拟样本组 Gas 消耗均值差
在已记录的 104 次模拟中：
- `ArbSkipped` 组 Gas 消耗：最小值 44,753，最大值 54,366，**平均 47,901.5**。
- `ArbExecuted` 组 Gas 消耗：最小值 286,232，最大值 540,405，**平均 418,322.7**。
- **样本组均值差**：`418,322.7 - 47,901.5 = 370,421.1 Gas`。

> [!IMPORTANT]
> **关于 Gas 差额的科学定义**：
> 上述 370,421.1 Gas **仅为模拟样本组间的均值差，绝非无保护强制成交的反事实因果节省**。在缺乏反事实强制执行（即移除 Guard 强制走完完整套利路径）的链上 trace 数据前，严禁宣称“调整 Guard 可使成交”、“放宽 Guard 直接导致亏损”或将组均值差包装为“单笔反事实节省”。

### 5.2 成功成交行的净利润率
- 在 71 次 `ArbExecuted` 中：
  - 扣除对应区块 `gas_price_wei` 与 `root_gas_used_int` 折算的 Gas 成本后，**71/71 (100.0%) 笔交易实际净收益为正**（`net_usd > 0`）。
  - 证实池子状态维持在 Guard 边界以内时，策略在该批模拟样本中净利为正。

---

## 6. 失败归因与证据边界陈述

根据实测数据，对 33 次 Skipped 失败原因进行严格的证据分类：

1. **确证状态漂移事实**：
   - 链上在目标区块高度所观测到的池子状态（`slot0.sqrtPriceX96` 或 `reserves`）越过预设安全带，这是确凿的静态状态证据（33/33）。
2. **竞争对手抢跑 / Hook 费用归因判定**：
   - **无法折算归因，原因是缺少同块其他交易的链上 Trace、Transaction Receipts 及 Mempool 原始信号记录。**
   - 没有任何数据可证明该池子价格变化是由于对手套利吃走、散户交易、流动性增减或 Hook 收税所致。在没有交易级证据时，严禁主观臆断。
3. **放宽安全带因果证据判定**：
   - **无法折算归因，原因是缺少未拦截反事实执行记录，严禁推断放宽必然导致亏损成交。**

---

## 7. 独立自动化验证执行输出

```text
=== T007L SKIPGUARDS CENSUS EXECUTION COMPLETE ===
[*] 总体覆盖状态: UNCERTIFIED_PARTIAL (candidate_seen=52, plan_built=52, footer_present=False, snapshot_ready=False, 差值: 缺少observer_footer与存活时间未达标导致总容量上限无法认证).
[*] Calldata与ABI核验: CLEAN (成功解码数=104/104, 错误数=0, 9c源码SHA=9c6884f0f1c9).
[*] 仿真结果纯净度: VERIFIED_ZERO (ArbExecuted=71, ArbSkipped=33, UNKNOWN=0, 未把UNKNOWN伪装为Skipped或负收益).
[*] Guard边界拦截有效性: ALL_LEGITIMATE_BREACHES (有效越界拦截=33/33, 其中ABOVE_HI=24, BELOW_LO=9, 界内异常=0; 注: guard2/3 observed为池前sqrtPriceX96预设边界偏离，并非成交滑点).
[*] 成交行净利润率: ALL_NET_POSITIVE (净利为正=71/71, 净利为负=0).
[*] 拦截组与成交组Gas对比: GAS_DIFF_OBSERVED (Skipped组平均Gas=47901.5, Executed组平均Gas=418322.7, 样本组均值差=370421.1; 注: 仅为模拟样本组间均值差，非反事实单笔因果节省).
[*] 分档判据退化检测: DEGENERATE分档数=9/11 (样本量n<5已显式隔离出总裁决).
[*] 进程存活与停止事实: P4_WINDOW_STOPPED (存活下界engine_valid_s=1434.672s, 所需阈值=3600.0s, 差值=2165.328s未达标, inner_final缺失=True, fillsim_footer缺失=True, 判定为非snapshot-ready且仅属于部分观察scope).
[*] 失败归因证据边界: 状态漂移证据充分=33/33; 竞争吃走/Hook税费证据: 无法折算，原因是缺少同块其他交易的链上Trace与Mempool记录，严禁无证据归因; 放宽安全带因果证据: 无法折算，原因是缺少未拦截反事实执行记录，严禁推断放宽必然导致亏损成交.
[+] Output JSON written to /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007l_skipguards/t007l_skipguards_summary.json
```

单元测试执行结果（17 项全部通过）：
```text
test_absent_offset_and_partial_fixture (test_t007_skipguards.TestT007SkipGuards.test_absent_offset_and_partial_fixture) ... ok
test_arb_executed_log_clean (test_t007_skipguards.TestT007SkipGuards.test_arb_executed_log_clean) ... ok
test_arb_skipped_log_clean (test_t007_skipguards.TestT007SkipGuards.test_arb_skipped_log_clean) ... ok
test_arb_skipped_log_mismatched_length (test_t007_skipguards.TestT007SkipGuards.test_arb_skipped_log_mismatched_length) ... ok
test_calldata_decoding_clean (test_t007_skipguards.TestT007SkipGuards.test_calldata_decoding_clean) ... ok
test_duplicate_candidate_conflict_no_last_wins (test_t007_skipguards.TestT007SkipGuards.test_duplicate_candidate_conflict_no_last_wins) ... ok
test_fake_executor_rejected (test_t007_skipguards.TestT007SkipGuards.test_fake_executor_rejected) ... ok
test_forgedgas_detection (test_t007_skipguards.TestT007SkipGuards.test_forgedgas_detection) ... ok
test_malformed_calldata_dirty_upper_address (test_t007_skipguards.TestT007SkipGuards.test_malformed_calldata_dirty_upper_address) ... ok
test_malformed_calldata_dirty_upper_uint8 (test_t007_skipguards.TestT007SkipGuards.test_malformed_calldata_dirty_upper_uint8) ... ok
test_malformed_calldata_padding (test_t007_skipguards.TestT007SkipGuards.test_malformed_calldata_padding) ... ok
test_malformed_calldata_selector (test_t007_skipguards.TestT007SkipGuards.test_malformed_calldata_selector) ... ok
test_malformed_calldata_truncated_guards (test_t007_skipguards.TestT007SkipGuards.test_malformed_calldata_truncated_guards) ... ok
test_observer_footer_detection (test_t007_skipguards.TestT007SkipGuards.test_observer_footer_detection) ... ok
test_real_all_rows_analysis (test_t007_skipguards.TestT007SkipGuards.test_real_all_rows_analysis) ... ok
test_sha_convention_no_zip_fallback (test_t007_skipguards.TestT007SkipGuards.test_sha_convention_no_zip_fallback) ... ok
test_typed_bool_validation (test_t007_skipguards.TestT007SkipGuards.test_typed_bool_validation) ... ok

----------------------------------------------------------------------
Ran 17 tests in 0.082s

OK
```
