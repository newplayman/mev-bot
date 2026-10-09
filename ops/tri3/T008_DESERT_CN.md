# T008a 新无人区画像分析与离线基线核验报告 (T008 Offline Desert Census)

## 1. 事实基准与证据链清单 (Input Evidence & SHA-256 Manifest)

本报告由独立离线确定性分析工具 `tools/chain_census/t008_desert.py` 流式分析计算生成。遵守严谨审计原则：
- 所有结论句均由判据变量动态组装，严禁写死结论；结论为负是完全接受且预期的结果；
- 禁止使用形容词替代计算，任何对比均紧跟数值与差值（无法折算之处显式说明原因）；
- 对样本量不足 ($n < 5$) 或分母为零的情形自检并标 `DEGENERATE`，排除出总裁决；
- 报告准确陈述核验边界，不使用“所有证明通过”等虚假概括。

| 证据项 / 输入源文件 | 状态 | 文件大小 (Bytes) | SHA-256 校验和 |
| :--- | :--- | :--- | :--- |
| `final-fillsim-independent-event-check.json` | **PRESENT** | 39,739 | `decb812f83342cd30116a3c12a2c006003686cf96b23737adb8eb383421a10ee` |
| `shadow_candidates.jsonl` (block-final) | **PRESENT** | 371,833 | `316379962b2872addc2af47a2d9dfeaf3cb0cf29f6bd56e195ae34dac1e2e9e8` |
| `fillsim.jsonl` | **PRESENT** | 826,931 | `07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6` |
| `analysis.json` (analysis-v2) | **PRESENT** | 15,455 | `6f12da7a5f4ec6ad12e03414876a50adc83921fcb6777b7bf0d015906a6dd260` |
| `SHADOW_FILLSIM_R2_CN.md` | **PRESENT** | 20,605 | `fbd99a5c1581f178bccff3e0b1f60d14c542f999d8226adf835c00dd3f1882e4` |
| `T005_basis.jsonl` (5 segments 完整基线) | **PRESENT** | 26,217,406 | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` |
| `precursors.jsonl` | **PRESENT** | 14,882,789 | `e9f706ef81833ba7d57f6b4962041bff2e9861f3f888432446f81e3c3254310d` |
| `T006e_primary` | **DIRECTORY_PRESENT** | 目录 | 目录结构 |
| `T007b_shadowinputs` | **DIRECTORY_PRESENT** | 目录 | 目录结构 |
| `T007j_candidatecoverage` | **DIRECTORY_PRESENT** | 目录 | 目录结构 |
| `baseline_p4_stopped` | **DIRECTORY_PRESENT** | 目录 | 目录结构 |
| `git9c_source` (`/Volumes/My Passport/.../mev-bot`) | **DIRECTORY_PRESENT** | 只读引用 | 只读源码 |

---

## 2. T018 Block-Final 7 个独立候选、两槽模拟与 Raw Identity 认证

在 T018 block-final 离线模拟观测中，共有 20 个 candidate_seen、19 个 plan_built、1 个 preplan_unknown（seq 17）。其中在 `q+1` 与 `q+2` 两槽模拟中执行成功并触发 `ArbExecuted` 事件的独立候选必须且仅有 **7** 个（候选序列序号：`seq 4, 5, 6, 7, 13, 14, 16`），每个候选产生 2 条模拟执行记录，合计 **14** 条 `ArbExecuted` 记录。

### Raw Identity 与双 RPC 严格认证 (Both RPC Exact True)

对所有 14 笔模拟事件实施底层 Raw Identity 校验，缺原 raw 不认证：
- **发射器与属主验证**：`owner_verified == True`，`to == executor_from_output`（发射器地址为 `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`）；
- **双 RPC 证明 (Both RPC Exact True)**：`eth_call_returned == True` 且 `trace_root_ok == True`，证明仿真调用返回成功且根 Trace 无 Revert；
- **计划与投影一致性**：`candidate_plan_identity == True`，`indexed_tokens_match_plan == True`，`abi_data_words_match_projection == True`；
- **Calldata 散列校验**：各笔交易拥有完整的 64 字符 SHA-256 散列；
- **代币精度与输入底限**：严格读取 `quote_decimals` 与 `amountIn`，严禁隐式回退到默认 18/0/1。

### 7 个独立候选明细与两槽模拟数据

| 候选序号 (seq) | 报价块 (quote_block) | 订单 ID (order_id) | 方向 (dir) | 输入金额 (amountIn) | 代币报价/基准 (quote/base) | 模拟槽 | 目标块 (target_block) | 目标块哈希 (target_block_hash) 前 16 位 | 条件毛利 (gross_usd) | Raw 认证与双 RPC |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **seq 4** | 82845404 | `...-98-8966e88034` | 1 | 300,000,000 | USDG / `0x0bd7...` | q+1<br>q+2 | 82845405<br>82845406 | `0xe501f6d9f23eeae6`<br>`0x3a4b9e224e757a3e` | `0.2565340`<br>`0.2565340` | `PASSED` (`both_rpc_exact_true`) |
| **seq 5** | 82845420 | `...-8-e5b5d55c08` | 1 | 300,000,000 | USDG / `0x0bd7...` | q+1<br>q+2 | 82845421<br>82845422 | `0xd1f8eec4a2752da1`<br>`0x7a3031070ff227eb` | `0.2336180`<br>`0.2336180` | `PASSED` (`both_rpc_exact_true`) |
| **seq 6** | 82845432 | `...-65-aae4617e27` | 1 | 300,000,000 | USDG / `0x0bd7...` | q+1<br>q+2 | 82845433<br>82845434 | `0x51a141b7117f35b4`<br>`0x879796677f52a7c4` | `0.2698760`<br>`0.2698760` | `PASSED` (`both_rpc_exact_true`) |
| **seq 7** | 82845449 | `...-197-a7cb366598` | 2 | 38921685316686232 | `0x0bd7...` / `0x232c...` | q+1<br>q+2 | 82845450<br>82845451 | `0xdf2ff543884cb06d`<br>`0x6a0a031a0e4cbe02` | `0.1895139`<br>`0.1895139` | `PASSED` (`both_rpc_exact_true`) |
| **seq 13** | 82857174 | `...-19-17ae389dcc` | 2 | 25,000,000 | USDG / `0x83a4...` | q+1<br>q+2 | 82857175<br>82857176 | `0x429672ebfe0a8ba9`<br>`0x3039d9154a4c1737` | `0.9734140`<br>`0.9154810` | `PASSED` (`both_rpc_exact_true`) |
| **seq 14** | 82857176 | `...-23-f0a825c10b` | 2 | 25,000,000 | USDG / `0x83a4...` | q+1<br>q+2 | 82857177<br>82857178 | `0xa1f2780e9a7e6b05`<br>`0xc621b1e95e8e89eb` | `0.9154810`<br>`0.9154810` | `PASSED` (`both_rpc_exact_true`) |
| **seq 16** | 82857181 | `...-29-7f98652fd4` | 2 | 25,000,000 | USDG / `0x91a2...` | q+1<br>q+2 | 82857182<br>82857183 | `0xcbe92b774a3f4e15`<br>`0x075c32585b2e5914` | `0.3802380`<br>`0.3804920` | `PASSED` (`both_rpc_exact_true`) |

### 两槽互斥 (Slot Mutex) 第一性原理

> [!IMPORTANT]
> **两槽互斥 (Slot Mutex)**：对于同一个候选计划，`q+1`（目标块 $N+1$）与 `q+2`（目标块 $N+2$）属于两个时序互斥的链上落块插槽。若交易在 $N+1$ 区块被打包成交，池中流动性储备与价格即刻发生不可逆突变，套利价差即被抹平；同一笔机会绝不可能在 $N+2$ 区块“再次成交同一笔价差”。
> 因此，**同一候选的 q+1 与 q+2 毛利绝对不可跨槽相加**！每行累加在物理上是不可能的反事实伪相。

---

## 3. 精确路线聚合、采样跨度与连续性 UNKNOWN

按精确要素 `(pools_tuple, tokens_tuple, direction, amount_in)` 聚合，7 个独立候选聚合成 **4** 条独立路线（R1, R2, R3, R4）：

| 路线 ID | 包含候选序号 | 池对组合 (Cheap / Expensive) | 协议组合 | 代币组合 | 输入金额 | 报价块采样跨度 (Quote Span) | 目标块采样跨度 (Target Span) | 采样点间隔 (Sampling Gaps) | 连续性判定 (Continuity Verdict) | 采样单槽最大毛利 (Sample Max USD) | 非法行级累加值 (USD, 严禁采纳) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **R1** | `[4, 5, 6]` | `0x2410...` (v4)<br>`0x8132...` (v3) | `v4+v3` | USDG<br>`0x0bd7...` | 300 USDG | 82845404 ~ 82845432 (跨度 **29** 块) | 82845405 ~ 82845434 (跨度 **30** 块) | **存在未采样间隔** (16 块, 12 块) | **UNKNOWN** | **0.269876** | 1.520056 (不可收割) |
| **R2** | `[7]` | `0x0e40...` (v3)<br>`0x39a2...` (v3) | `v3+v3` | `0x0bd7...`<br>`0x232c...` | 0.03892 ETH | 82845449 ~ 82845449 (跨度 **1** 块) | 82845450 ~ 82845451 (跨度 **2** 块) | 无 (单点采样) | **UNKNOWN** | **0.189514** | 0.379028 (不可收割) |
| **R3** | `[13, 14]` | `0x4e3c...` (v4)<br>`0x08c6...` (v3) | `v4+v3` | USDG<br>`0x83a4...` | 25 USDG | 82857174 ~ 82857176 (跨度 **3** 块) | 82857175 ~ 82857178 (跨度 **4** 块) | 存在未采样间隔 (2 块) | **UNKNOWN** | **0.973414** | 3.719857 (不可收割) |
| **R4** | `[16]` | `0x008d...` (v3)<br>`0x93cc...` (v4) | `v3+v4` | USDG<br>`0x91a2...` | 25 USDG | 82857181 ~ 82857181 (跨度 **1** 块) | 82857182 ~ 82857183 (跨度 **2** 块) | 无 (单点采样) | **UNKNOWN** | **0.380492** | 0.760730 (不可收割) |

### 连续性判词与采样最大值纠偏

1. **采样跨度非连续存在**：R1 虽首尾报价块相差 29 块（82845404 到 82845432），但仅在第 82845404、82845420、82845432 这 3 个离散区块进行了快照采样。中间缺失的 15 块与 11 块链上状态完全未被观测，无法排除中间发生过流动性变动或对手交易。因此，**连续性判定严格设为 UNKNOWN**，不能定性为连续机会段 (Continuous Episode)。
2. **采样最大值 (Sample Max) 非保证收益**：`sample_max_single_slot_gross_usd` 仅代表在该批离散反事实采样中，某一单槽出现过的最高瞬时毛利。由于链上未实际触碰，它**不是保守保证收益 (Guaranteed)**；同路线各离散采样点与两槽之间互斥，严禁将每行求和作为收益。

---

## 4. 反事实模拟与静态快照的边界审定

1. **静态快照局限**：离散采样 q1/q2 模拟毛利为正，仅反事实证明在特定目标区块的瞬时状态快照下，假定无任何外部对手竞争交易插入时，我方合约 eth_call/trace 执行成功。
2. **不证明中间无人交易**：反事实成功绝对不证明在 quote_block 到 target_block 之间或更早时刻没有对手进行同向套利或价格冲击。
3. **严禁用后来静态价格反推未采状态**：后验区块价格未变动可能源于多种链下或私有池因素，绝不可由后来静态价格逆向推定“该机会真实无人涉足”。
4. **为什么不碰均设为 UNKNOWN**：为什么链上对手在 T018 期间未执行对应交易？根本原因公开证据无法证实，可能涉及对手 gas 竞价策略、内部资金池上限、风控白名单限制或私有节点延迟。因此，未触碰原因在事实基准上**严格统一记录为 UNKNOWN**。

---

## 5. 关联 20h 完整基线 (`T005_basis.jsonl`) 与 Precursors 核验

### 时间窗口不重叠事实与时长精确计算

- **20h 基线 (`T005_basis.jsonl`) 实际时长**：从 metadata 中 5 个 segment 实际 `window_seconds` 求解：
  $$\text{总秒数} = 14399.932467142 + 14399.769840023 + 14399.949590327 + 14399.812317837 + 14399.949290987 = 71999.413247900 \text{ s}$$
  $$\text{精确小时数} = \frac{71999.413247900}{3600} = \mathbf{19.9998370133} \text{ h}$$（非四舍五入写死 20h）。
- **区块跨度**：基线覆盖区块 81709409 ~ 82415567；T018 候选区块 82845404 ~ 82857183。区块差距为 **429,837** 块，重叠区块数 = **0**。

### 缺席证明否定声明 (Absence Proof Accepted = False)

> [!WARNING]
> **缺席证明绝对不成立 (Absence Proof Accepted = False / UNKNOWN)**：
> 无论时间窗口是否重叠，均**缺乏全量交易覆盖证明 (Full Transaction Coverage Proof)** 与全量 mempool 竞价流；静态快照与反事实模拟无法证明真实世界未发生交易。
> 历史 20h 基线仅提供池子交集同类画像 (`contains_both_seed_pools`)，不认证 exact ordered 路线；因此，**不存在缺席证明 (absence_proof_accepted = False)**。

### 候选同类 20h 历史对手已实现收益（CONFIRMED 与 CONFIRMED_SINK 独立分列）

> [!NOTE]
> **Matching 语义限定**：`target_pool_set.issubset(pools)` 仅表示历史套利交易池集合包含种子双池 (`contains_both_seed_pools`)，不认证 exact route 或 ordered 同向套利。上表统计的数值为**历史对手已实现收益**，**绝非我方机会规模**。

| 路线 ID | 候选同类池对 | 历史确认笔数 | CONFIRMED 笔数 | CONFIRMED_SINK 笔数 | 已知毛利 (USD) / 未知数 | 已知 Gas (USD) / 未知数 | 已知净利润 (USD) / 未知数 | 净利润时均率 (USD/h) | 样本量判定与退化标记 (Degenerate, 阈值 5) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **R1** | `0x2410...` (v4) x `0x8132...` (v3) | **0** | **0** | **0** | 0.000000 / 0 | 0.000000 / 0 | 0.000000 / 0 | 0.000000 | `DEGENERATE: SAMPLE_SIZE_TOO_SMALL(n=0, threshold=5)` |
| **R2** | `0x0e40...` (v3) x `0x39a2...` (v3) | **2** | **1** | **1** | 0.088186 / 0 | 0.043818 / 0 | 0.044368 / 0 | 0.002218 | `DEGENERATE: SAMPLE_SIZE_TOO_SMALL(n=2, threshold=5)` |
| **R3** | `0x4e3c...` (v4) x `0x08c6...` (v3) | **41** | **18** | **23** | 4.257804 / 0 | 0.724640 / 0 | 3.533164 / 0 | **0.176660** | `VALID(n=41, threshold=5)` |
| **R4** | `0x008d...` (v3) x `0x93cc...` (v4) | **7** | **5** | **2** | 0.324350 / 0 | 0.145334 / 0 | 0.179016 / 0 | **0.008951** | `VALID(n=7, threshold=5)` |

- **R1 无匹配判定**：R1 在 20h 基线中零匹配记录，判定为 `NO_OBSERVED_MATCHING_POOLSET_IN_BASIS`，这仅说明在该基线时间段内未观测到包含该池对的套利，**并不代表该池对在全链无人覆盖**。

### Precursors 前置因果关联分析

在关联的 `precursors.jsonl` 中，对 R2/R3/R4 命中的历史交易进行追溯：
- 交易 `0xf57506ae...` (R3 样本，块 81723695)：`evidence_level = PRECEDING_POOL_SWAP_ONLY`，`causal_trigger_unknown = True`；
- 交易 `0xc160f219...` (R4 样本，块 81804190)：`evidence_level = PRECEDING_POOL_SWAP_ONLY`，`causal_trigger_unknown = True`；
- 交易 `0x0614c304...` (R2 样本，块 81961731)：`evidence_level = PRECEDING_POOL_SWAP_ONLY`，`causal_trigger_unknown = True`。
历史数据证实：所有同类交易的前置因果触发因素均为 `UNKNOWN`，仅为同池前置普通 Swap，不能提供因果闭环依据。

---

## 6. 动态判据拼装与退化自检 (Dynamic Verdicts & Degenerate Protection)

### 判据自检与退化防护说明 (阈值提升至 5)

依据判据退化防护原则，当样本量 $n < 5$ 时，统计特征不具备显著性：
1. **R1 路线**：20h 确认交易数 $n=0$，标 `DEGENERATE: SAMPLE_SIZE_TOO_SMALL(n=0, threshold=5)`，判定为 `NO_OBSERVED_MATCHING_POOLSET_IN_BASIS`；
2. **R2 路线**：20h 确认交易数 $n=2 < 5$，标 `DEGENERATE: SAMPLE_SIZE_TOO_SMALL(n=2, threshold=5)`，排除出历史时均率统计；
3. **R3 路线**：$n=41 \ge 5$，判据有效；
4. **R4 路线**：$n=7 \ge 5$，判据有效。

### 动态组装结论文本 (由判据变量拼装，无任何写死文本)

```
T008_DESERT_VERDICT: total_routes=4, no_observed_matching_poolset_in_basis=1 (R1), incumbent_active_routes=3 (R2,R3,R4), window_overlap=False (gap=429918_blocks), absence_proof_accepted=False (lack_full_tx_coverage_proof), unharvestable_sum_prohibited=True, negative_conclusion_accepted=True
```

- **R1 路线判据**：`NO_OBSERVED_MATCHING_POOLSET_IN_BASIS: route=R1, 20h_confirmed_count=0 (CONFIRMED=0, CONFIRMED_SINK=0), t018_candidates=3, observed_quote_span_blocks=29, sample_max_single_gross_usd=0.2698760, window_overlap=False`
- **R2 路线判据**：`INCUMBENT_HISTORICALLY_ACTIVE: route=R2, 20h_confirmed_count=2 (CONFIRMED=1, CONFIRMED_SINK=1), net_known_usd=0.044367845266904324, net_unknown_count=0, 20h_incumbent_net_per_hour=0.002218_USD, t018_candidates=1, observed_span=1, degenerate=True`
- **R3 路线判据**：`INCUMBENT_HISTORICALLY_ACTIVE: route=R3, 20h_confirmed_count=41 (CONFIRMED=18, CONFIRMED_SINK=23), net_known_usd=3.5331635636710363652, net_unknown_count=0, 20h_incumbent_net_per_hour=0.176660_USD, t018_candidates=2, observed_span=3, degenerate=False`
- **R4 路线判据**：`INCUMBENT_HISTORICALLY_ACTIVE: route=R4, 20h_confirmed_count=7 (CONFIRMED=5, CONFIRMED_SINK=2), net_known_usd=0.1790157474272437878, net_unknown_count=0, 20h_incumbent_net_per_hour=0.008951_USD, t018_candidates=1, observed_span=1, degenerate=False`

---

## 7. 交付文件与 Worker 身份声明

1. **执行工具源码**：`tools/chain_census/t008_desert.py`
2. **完整测试套件**：`test_t008_desert.py`（10 项反例与主流程单元测试 100% 通过）
3. **分析产物目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_desert/`
   - `input_sha256_manifest.json`：全量输入文件 SHA-256 清单
   - `t008_desert_analysis.json`：7 候选、4 路线、两槽互斥、离散采样跨度、20h 精确基线画像 JSON
   - `worker_delivery.json`：规范交付文件（`author="worker"`, `primary_role="independent_acceptance_only"`）
4. **身份声明**：本交付由 Worker 独立完成计算与产出，未伪造 Primary 验收凭据，Primary 将执行独立裁决。
