# T047 实际现金三腿路径精确有向代币环认证审计报告 (T047 Directed Token-Ring Authentication)

> **审计执行规范**：纯前台执行（FOREGROUND ONLY）、严格只读/无文件删除/无外部网络与 RPC、所有结论由判据变量与数值差值动态拼装；分母退化显式标记为 `DEGENERATE`；原生计价代币独立单次核算，严禁使用形容词替代计算。明确宣告：**结论为负是基于证据的客观事实，不予粉饰**。

---

## 1. 审计背景与核心分歧剖析 (First Principles & Problem Context)

在先前的 T039 拓扑暴露度审计中，对 146 条已确认实际现金流路径与 T025 Run4 观察到的三角套利决策（56,354 行）进行了无向池集合交集测量（`cash_poolset_intersection`），测得 37 条三腿现金路径中有 14 条与三角路径池集合重叠（37.84%），23 条未重叠（62.16%）。

然而，**单纯的无向池集合（Poolset）重叠并不等同于有向代币环路（Directed Token-Ring）覆盖**。在恒定乘积与集中流动性 AMM 中：
1. **流动性池的双向性**：同一池子支持双向交换（Token0 -> Token1 或 Token1 -> Token0），无向池集合相等可能对应相反方向的套利流向；
2. **锚定代币与触发货币**：套利必须从特定资本代币（如 USDG 或 WETH）出发并结算回同一种代币。若三角路径起点为 WETH，而现金路径起点为 USDG，即便二者处于同一拓扑环上，其资本占用与执行条件完全不同（循环锚点模糊性，Cycle Anchor Ambiguity）；
3. **元数据完备性约束**：必须基于链上元数据逐跳验证代币邻接性（Adjacency Directed Validity）与首尾闭合（Terminal Currency Equal Start），缺失元数据必须标注为 `UNKNOWN` 而非假设通过。

本审计任务 T047 实现了首个针对全部 146 条真实落地现金流的精确有向代币环重建引擎，并与三角套利引擎实际产出的有序环进行了严格认证。

---

## 2. 证据源与输入清单快照 (Input Manifest & Checksums)

所有输入数据源均在本地计算 SHA256 哈希及文件字节长度，未进行任何外部网络请求或动态篡改：

| 证据输入文件 | 规范路径 | SHA256 校验和 | 文件大小 (Bytes) | 来源说明 |
| :--- | :--- | :--- | :--- | :--- |
| `actual_spray_accounting.json` | `mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json` | `5fb3a56b5c71a65948c29c1175a9d7efda0803332ccae7a2879c6a34fd9e44cd` | 3,771,209 | T006e 产出的全量 146 条已确认现金流路径 |
| `T025_run4_tri_decisions.jsonl` | `mev-bot-artifacts/ops/t2/census/T025_run4_tri_decisions.jsonl` | `2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df` | 47,913,689 | Run4 产出的全量 56,354 条三角决策记录 |
| `formal-inputs.jsonl` | `mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl` | `ebc7479717b186064f2662c1bbd6c0a0c4f828a11e86dc79b9b1897c41eb40be` | 2,280,266 | 第 3 行 `value.pools` 包含 3,023 个池元数据 |
| `tri3_focus_watchlist.json` | `mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json` | `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f` | 747,408 | T031 静态关注清单，补充 1,080 个池元数据 |

元数据合并后共计覆盖 **3,023 个唯一定位池**，全量 146 条现金闭环路径中涉及的所有池地址在元数据中的命中率为 **100.0% (146/146)**，缺失元数据行数为 `0`。

---

## 3. 有向代币环映射与重构规则 (Directed Token-Ring Mapping)

针对每条现金流路径，给定有序池序列 $[P_0, P_1, \dots, P_{k-1}]$ 及其实际起始/终结代币 $T_{\text{start}}$（`cycle_token`）：

1. **元数据校验**：
   - 若存在任一池 $P_i \notin \text{Metadata}$，判定为 `UNKNOWN_METADATA`；
2. **逐跳有向邻接性推导**：
   - 设当前输入代币为 $T_{\text{curr}}$（初始为 $T_{\text{start}}$）；
   - 对池 $P_i$，查询其配对代币 $(\text{token0}, \text{token1})$；
   - 若 $T_{\text{curr}} == \text{token0}$，则输出代币 $T_{\text{next}} = \text{token1}$；
   - 若 $T_{\text{curr}} == \text{token1}$，则输出代币 $T_{\text{next}} = \text{token0}$；
   - 若 $T_{\text{curr}} \notin \{\text{token0}, \text{token1}\}$，判定为 `ADJACENCY_DIRECTED_INVALID`（状态为 `INVALID`）；
   - 记录有向跳步 $(T_{\text{curr}}, P_i, T_{\text{next}})$，更新 $T_{\text{curr}} = T_{\text{next}}$；
3. **终端货币闭合性检验**：
   - 遍历完成后，检查终端代币 $T_{\text{terminal}} == T_{\text{start}}$；
   - 若不相等，判定为 `TERMINAL_CURRENCY_MISMATCH`（状态为 `INVALID`）；
   - 若相等，则判定为有效闭合有向代币环（`VALID`）。

### 全量 146 条路径重构分流统计：
- **有效闭合环路 (VALID)**：`146` 条（占比 = 100.0%）
- **元数据缺失 (UNKNOWN)**：`0` 条（占比 = 0.0%）
- **拓扑/终端无效 (INVALID)**：`0` 条（占比 = 0.0%）
- **重构守恒性校验**：$146 + 0 + 0 = 146$，守恒差值 $\Delta = 0$。

---

## 4. 三腿现金路径与三角套利覆盖认证分流 (Tri Coverage Authentication)

在 T025 Run4 全量 56,354 条决策记录中，包含 2,387 条独立有序有向路径（`unique_exact_tri_rings`）与 1,127 个独立池集合（`unique_tri_poolsets`）。

对重构出的 **37 条三腿现金路径** 进行精确有向环认证，分为以下 4 个互斥分桶：

### 4.1 认证分桶判据与统计

1. **严格计价货币对齐且正向完全匹配 (`3leg_verified_exact_ring`)**：
   - **判据**：现金路径的有序池与有序代币序列 $([P_0, P_1, P_2], [T_0, T_1, T_2, T_0])$ 精确出现在三角套利生成决策中，首尾代币与现金起点严格一致。
   - **闭环数**：**9 条**（占三腿闭环比例 = 24.324324%）
   - **涉及代币**：全部为 `0x5fc5...` (USDG)。
   - **统计性质**：样本量 $n = 9 \ge 5$，为有效统计样本 (`[VALID_COHORT]`)。

2. **有向轮换存在但锚点代币模糊 (`3leg_anchor_ambiguity_rotation`)**：
   - **判据**：该三腿有向闭环在三角决策中存在完全相同的有向跳步环，但起始锚定代币不同（轮换索引 1，即以 `0x0bd7...` WETH 为起点，而非现金路径的 `0x5fc5...` USDG）。
   - **闭环数**：**3 条**（占三腿闭环比例 = 8.108108%）
   - **涉及路径交易哈希**：
     - `0x2ca4a8a0836450040a3222fbaf2d9b88d3a535cd216d154747bc12d5afa53e1c` (USDG 45,157)
     - `0x594dbbdc6f4f2cf78b273b5cce838707bbd1b5a0cfb3f9fe5bf1db2225aeebe7` (USDG 27,001)
     - `0x69159eaf3c2a937a07fc2409749f7e03444e21d63d043d9c7e09641470404a3f` (USDG 29,658)
   - **判定结论**：货币对齐未获证实（Currency alignment unproven），三角引擎未曾从 USDG 发起该有向环路。
   - **统计性质**：样本量 $n = 3 < 5$，显式标记为退化分桶 (`[DEGENERATE]`)，排除出总判。

3. **仅反向匹配 (`3leg_reversed_direction_only`)**：
   - **判据**：池集合在三角决策中出现，但在决策中记录的代币流动方向与实际发生的现金套利方向**完全相反**；正向及其所有轮换在三角决策中均无覆盖。
   - **闭环数**：**2 条**（占三腿闭环比例 = 5.405405%）
   - **涉及路径交易哈希**：
     - `0xf0d1cb11e40747283b07831653bfe16938cf485a51720b8b42c4720ecfbbb739` (USDG 30,936)
     - `0xa71e6a445d4a12398ee3144a141b7ddc5f03ff86ea8f46b288a87381eb20ee60` (USDG 41,651)
   - **判定结论**：三角引擎实际仅模拟了反向流动，对实际获利的流动方向属于**完全漏报**。
   - **统计性质**：样本量 $n = 2 < 5$，显式标记为退化分桶 (`[DEGENERATE]`)，排除出总判。

4. **池集合完全未覆盖 (`3leg_poolset_unmatched`)**：
   - **判据**：三腿池集合在三角套利 1,127 个池集合中未曾出现。
   - **闭环数**：**23 条**（占三腿闭环比例 = 62.162162%）
   - **涉及代币**：USDG 21 条，WETH 2 条。
   - **统计性质**：样本量 $n = 23 \ge 5$，为有效统计样本 (`[VALID_COHORT]`)。

---

## 5. 全量 146 条现金闭环单次计数与绝对守恒表 (Once-Only Cash Conservation)

严禁对重叠池进行重复累加，严禁将不同币种折算混合。每个闭环严格按其归属结构桶单次计数，原生代币累加金额如下：

| 结构分桶 (Structural Bucket) | 认证状态 | 样本性质 | 闭环条数 | 原生代币 (Native Token) | 累加原生现金 (Raw Cash) | 守恒差值 ($\Delta$) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **3leg 严格验证有向环** | `VERIFIED` | `VALID_COHORT` | 9 | `0x5fc5...` (USDG) | 232,844 | 0 |
| **3leg 锚点模糊轮换环** | `AMBIGUOUS` | `DEGENERATE` (n=3) | 3 | `0x5fc5...` (USDG) | 101,816 | 0 |
| **3leg 仅反向覆盖环** | `REVERSED` | `DEGENERATE` (n=2) | 2 | `0x5fc5...` (USDG) | 72,587 | 0 |
| **3leg 池集合完全未覆盖** | `UNMATCHED` | `VALID_COHORT` | 21 | `0x5fc5...` (USDG) | 715,145 | 0 |
| **3leg 池集合完全未覆盖** | `UNMATCHED` | `DEGENERATE` (n=2) | 2 | `0x0bd7...` (WETH) | 17,932,458,677,954 | 0 |
| **2leg 拓扑形态不匹配** | `SHAPE_MISMATCH` | `VALID_COHORT` | 99 | `0x5fc5...` (USDG) | 2,856,225 | 0 |
| **2leg 拓扑形态不匹配** | `SHAPE_MISMATCH` | `VALID_COHORT` | 9 | `0x0bd7...` (WETH) | 98,377,953,491,163 | 0 |
| **4leg 拓扑形态不匹配** | `SHAPE_MISMATCH` | `DEGENERATE` (n=1) | 1 | `0x5fc5...` (USDG) | 35,916 | 0 |

### 5.1 守恒性与跨审计比对校验
1. **闭环总数守恒**：
   $$9 + 3 + 2 + 23 + 108 + 1 = 146 \quad (\Delta = 0)$$
2. **三腿现金闭环拆解对比 (T039 vs T047)**：
   - T039 粗粒度池集合匹配报告 `3leg_poolset_matched` = 14 条（USDG 累加 = 407,247）；
   - T047 精确有向环拆解后：
     $$232,844 (\text{严格正向验证}) + 101,816 (\text{轮换锚点模糊}) + 72,587 (\text{仅反向覆盖}) = 407,247 \quad (\Delta = 0)$$
   - **穿透发现**：原 T039 所谓 14 条匹配中，**实际仅 9 条（64.29%）具备真实有向覆盖**；其余 5 条（35.71%）中 2 条流动方向完全相反、3 条锚定代币不一致，属于虚假拓扑匹配！
3. **原生现金全量守恒**：
   - **USDG 全量总额**：$232,844 + 101,816 + 72,587 + 715,145 + 2,856,225 + 35,916 = 4,014,533$（与 T006e 严格一致，差值 $\Delta = 0$）；
   - **WETH 全量总额**：$17,932,458,677,954 + 98,377,953,491,163 = 116,310,412,169,117$（与 T006e 严格一致，差值 $\Delta = 0$）。

---

## 6. 测试套件与验证矩阵 (Test Suite & Verification Matrix)

自动化测试套件 `test_t047_cashring.py` 包含 10 项严苛的单元与端到端测试，全部通过（10 passed in 0.29s）：

| 测试项 | 验证目标 | 预期结果 | 实测状态 |
| :--- | :--- | :--- | :--- |
| `test_missing_metadata_results_in_unknown` | 池元数据缺失路径 | 状态必须为 `UNKNOWN`，绝不标记为 VERIFIED | PASSED |
| `test_pool_identity_and_adjacency_invalid` | 交换代币不属于池配对 | 状态必须为 `INVALID` (ADJACENCY_DIRECTED_INVALID) | PASSED |
| `test_terminal_currency_mismatch` | 路径未闭合回起点代币 | 状态必须为 `INVALID` (TERMINAL_CURRENCY_MISMATCH) | PASSED |
| `test_exact_forward_directed_match_verified` | 起始代币与方向完全一致 | 归入 `3leg_verified_exact_ring`, currency_aligned=True | PASSED |
| `test_cycle_anchor_ambiguity` | 有向闭环存在但起始代币不同 | 归入 `3leg_anchor_ambiguity_rotation`, currency_aligned=False | PASSED |
| `test_reversed_direction_only` | 三角决策仅包含反向交换流 | 归入 `3leg_reversed_direction_only`, currency_aligned=False | PASSED |
| `test_degenerate_cohort_detection` | 样本量 $n < 5$ | 自动标记 `[DEGENERATE]`，样本 $n \ge 5$ 标记 `[VALID_COHORT]` | PASSED |
| `test_once_only_counting_and_macro_conservation` | 全量闭环与分类守恒 | 守恒差值 $\Delta = 0$，无重复计数 | PASSED |
| `test_dynamic_verdict_reversal_when_zero_verified` | 数据翻转（验证数置0） | 结论代码翻转为 `ZERO_EXACT_COVERAGE_CONFIRMED` | PASSED |
| `test_actual_evidence_end_to_end` | 端到端真实证据链执行 | 146 条路径全部解析，指标与产物完全吻合 | PASSED |

---

## 7. 结论与工程意义 (Engineering Conclusions)

根据判据变量与数值计算动态装配的宏观结论：
> **宏观审计结论代码**：`AUTHENTICATED_WITH_EXACT_COVERAGE_SPLIT`
> 1. 在全量 146 条已确认现金流路径中，元数据重构有效闭环 146 条（差值 = 0），缺失元数据 0 条，无效路径 0 条。
> 2. 109 条双腿与四腿闭环为形态不匹配（预期现象，与三角套利正交）。
> 3. 在 37 条三腿现金路径中：
>    - **严格有向覆盖验证 (VERIFIED)**：仅 **9 条 (24.32%)**；
>    - **循环锚点模糊 (ANCHOR_AMBIGUITY)**：**3 条 (8.11%)**；
>    - **仅反向覆盖 (REVERSED_DIRECTION_ONLY)**：**2 条 (5.41%)**；
>    - **池集合未覆盖 (POOLSET_UNMATCHED)**：**23 条 (62.16%)**。
> 4. **客观事实定性**：三腿套利实际覆盖率仅为 24.32%，远低于池集合匹配推断的 37.84%。结论为负反映了当前三角决策在有向环生成与起点代币配置上的真实短板，不予粉饰。
