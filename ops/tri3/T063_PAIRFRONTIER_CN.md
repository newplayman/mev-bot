# T063 同币对跨场站与声明费率普查证据前沿 (T063 Pair Frontier)

## 1. 任务背景与普查目标

本报告建立全量同代币对（Same-Currency Pair）跨场站（Cross-Venue）与声明费率（Declared Fee）的完备证据前沿。此前 T026 仅覆盖 821 个行情候选子集，T052 拓扑切片与 T054 图过滤规则具有特定过滤约束；本项任务基于离线已供给证据执行独立穷举普查，严格只读引用，不依赖 RPC、网络或外部构建。

### 规则执行承诺与核心判据规范
1. **结论由判据变量驱动拼装**：严禁硬编码结论性话术，所有评判由统计变量与差值计算直接生成；结论为负或数据受限均属客观预期结果，绝不粉饰。
2. **计算替代形容词**：禁止使用无量化依据的形容词，所有对比均提供具体数值、差值与百分比。
3. **退化判据隔离**：样本量 $n < 5$ 的切片显式标记为 `DEGENERATE`，从总体泛化裁决中剥离，严禁混入宏观结论。
4. **物理池路径无收益声明**：同币对物理池组合（Same-pair routes）仅代表结构性套利候选拓扑，绝不代表可执行准入或正向预期收益（Zero Profit / EV Claim）。

---

## 2. 证据源与输入 SHA-256 锚点

| 输入资产类别 | 路径 | SHA-256 校验和 | 样本规模 |
| :--- | :--- | :--- | :--- |
| Formal 规范全量输入 | `ops/t2/feed/T002-capture/formal-inputs.jsonl` (line 2) | `60a731a11c27353765ef7644ea5181cadbba0b7ae5fd912c2b34c1909ac816bb` | 3,023 pools |
| Focus 观察池名单 | `ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json` | `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f` | 1,080 pools |
| T059 场站标志位前沿 | `ops/t2/census/T059_primary_venue_flags.json` | `89e953b1719a2aca3aedaed6ea35305edff3d1cba4b839be6658a53cda5626bc` | 3,413 union |
| T059 V2 费率归解前沿 | `ops/t2/census/T059_primary_v2_feeresolution.json` | `abf1b3c4ab6d0a8ac7c4850996417e29e7021aef3b495f8075c5059691af6192` | 50 V2 pools |
| 运行时 V2 费率表 | `config/v2_fee_table.toml` | `3959436cbb8b4abd9b79beae4923b7548ad0f35b9e5e76a24d073aaf2dd92e13` | 13 factories |

---

## 3. 严格全集融合与代币对划分 (Strict Merge 3413 / Pairs 947)

### 3.1 集合论交并守恒验证
对 Formal (3023) 与 Focus (1080) 两个数据源进行逐池逐字段比对（覆盖字段：`factory`, `venue`, `is_v3`, `is_v4`, `token0`, `token1`, `fee`, `tick_spacing`, `hooks`）：

- **Formal 独占池数**：$|Formal \setminus Focus| = 2,333$
- **Focus 独占池数**：$|Focus \setminus Formal| = 390$
- **交集重叠池数**：$|Formal \cap Focus| = 690$
- **全集并集总数**：$|Union| = 3,413$
- **公式差值检验**：$|Formal| + |Focus| - |Formal \cap Focus| - |Union| = 3,023 + 1,080 - 690 - 3,413 = 0$
- **字段类型与数值冲突**：$0$ 处冲突（`TYPED_CONFLICT_UNKNOWN = 0`）

### 3.2 规范化无序代币对（Currency Pairs）
定义代币对为无序二元组 $Pair(A, B) = \min(token0, token1) \times \max(token0, token1)$（统一小写 20 字节十六进制）。

- **全量去重代币对总数**：$947$
- **代币对池数分布统计**：
  - 单池对（$m = 1$）：$302$ 个（无对内物理组合，组合数 $= 0$）
  - 双池对（$m = 2$）：$235$ 个（每个产生 $1$ 个组合，共 $235$ 个）
  - 三池对（$m = 3$）：$131$ 个（每个产生 $3$ 个组合，共 $393$ 个）
  - 四池及以上多池对（$m \ge 4$）：$279$ 个（共产生 $12,462$ 个组合）
  - 最大单币对池数：$44$ 个池（对应 $C(44, 2) = 946$ 个组合）

---

## 4. 同币对物理池组合全量枚举 (Combinations within Pair)

针对 947 个代币对，穷举对内所有相异物理池无序二元对 $\{P_i, P_j\} (i < j)$，组合总数严格满足：
$$\sum_{k=1}^{947} \frac{m_k(m_k - 1)}{2} = 13,090$$

### 4.1 协议族组合分段统计（Venue Families）
| 协议族二元组 | 组合计数 ($n$) | 占比 (%) | 守恒检验 | 退化标记 ($n < 5$) |
| :--- | :--- | :--- | :--- | :--- |
| `(V4, V4)` | 9,134 | 69.78% | - | 否 |
| `(V3, V4)` | 2,438 | 18.62% | - | 否 |
| `(V3, V3)` | 1,255 | 9.59% | - | 否 |
| `(V2, V3)` | 153 | 1.17% | - | 否 |
| `(V2, V4)` | 104 | 0.79% | - | 否 |
| `(V2, V2)` | 6 | 0.05% | - | 否 ($6 \ge 5$) |
| **全组合总计** | **13,090** | **100.00%** | $\Delta = 13090 - 13090 = 0$ | 宏观非退化 |

### 4.2 场站拓扑关系分段（Same Venue vs Different Venue）
| 场站关系 | 组合计数 ($n$) | 占比 (%) | 结构特征 |
| :--- | :--- | :--- | :--- |
| **同场站内部组合 (`same_venue`)** | 9,264 | 70.77% | 同一 DEX 协议内的不同费率池或不同 Hook 配置池 |
| **跨场站物理组合 (`different_venue`)** | 3,826 | 29.23% | 跨 DEX 协议物理流动性边界，构成同币对空间套利拓扑前沿 |
| **求和守恒检验** | 13,090 | 100.00% | $\Delta = 9264 + 3826 - 13090 = 0$ |

### 4.3 观察池边界分母互斥划分（Distinct Denominators）
为避免统计分母混淆，分别在组合级别与币对级别给出严格互斥（Disjoint）切片：

#### 组合级别分母划分 ($N_{comb} = 13,090$)：
1. **双池均在 Focus 内 (`both_inside_focus`)**：$2,210$ 个组合（占比 $16.88\%$）
2. **恰好单池在 Focus 外 (`one_pool_outside_focus`)**：$3,510$ 个组合（占比 $26.81\%$）
3. **双池均在 Focus 外 (`both_outside_focus`)**：$7,370$ 个组合（占比 $56.30\%$）
- *守恒验证*：$2,210 + 3,510 + 7,370 = 13,090$（公式差值 $\Delta = 0$）

#### 代币对级别分母划分 ($N_{pair} = 947$)：
1. **全对在 Focus 内 (`whole_pair_in_focus`)**：$275$ 个币对（占比 $29.04\%$）
2. **部分池在 Focus 内 (`partial_focus`)**：$264$ 个币对（占比 $27.88\%$）
3. **全对均不在 Focus 内 (`whole_pair_not_focus`)**：$408$ 个币对（占比 $43.08\%$）
- *守恒验证*：$275 + 264 + 408 = 947$（公式差值 $\Delta = 0$）

---

## 5. 声明费率可比性与语义断层分类 (Declared Fee Comparability)

### 5.1 原始费率编码的语义异构性
原始数据源中的 `fee` 字段在不同协议族中含义截然不同，无法直接进行原生二进制比较：
1. **V2 费率 (bps)**：分母为 $10,000$。注册表元数据中的 `fee`（如 25 或 30）与 `v2_fee_table.toml` 的分子分母（如 30/10000）均为静态声明费率，不等于链上实时有效执行费率（无法排除转账税或动态费率影响）。
2. **V3 费率 (pips)**：分母为 $1,000,000$（如 500 表示 0.05%，3000 表示 0.3%）。元数据中静态数值小于 1,000,000 仅为参数编码，不代表协议底层运行兼容。
3. **V4 费率标志与 Hook 干扰**：
   - 最高位掩码 `0x800000`（第 23 位）为动态费率标志（Dynamic Fee Flag）；若置位，静态费率失效。
   - 若关联 Hook 地址非零（`hooks != 0x00...00`），Hook 合约可在执行时动态重写费率或收取附加费，其实际费率结果在离线状态下完全为 `UNKNOWN`，绝不可作为普通 0 费率处理。
4. **原生零地址与 WETH 区分**：
   全集共有 744 个池涉及原生零地址 `0x0000000000000000000000000000000000000000`（产生 2,606 个相关物理组合），必须与 WETH/ERC20 封装代币（如 `0x5fc...`）严格隔离，其路由需专门的 Native Wrap/Unwrap 逻辑。

### 5.2 费率分类统计
| 费率分类状态 | 判定规则 | 物理池数量 ($N_{pool}=3413$) | 涉及物理组合数 ($N_{comb}=13090$) |
| :--- | :--- | :--- | :--- |
| `metadata_fee_valued` | 具有合法静态费率且无 Hook/动态标志 | 3,135 | 11,348 (双池均满足) |
| `nonzero_hook` | Hook 地址非零，链上执行费率未知 | 164 | 1,502 (涉及至少一池) |
| `dynamic_fee` | 显式置位 V4 动态费率标志 (`0x800000`) | 73 | 0 (在同币对组合中被包含或单独存在) |
| `raw_native_zero` | 静态声明费率为 0 且无 Hook | 114 | 266 (涉及至少一池) |
| `missing_fee` | 缺失 fee 且未在 V2 表中命中 | 0 | 0 |
| `field_invalid` | 字段类型损坏或负值 | 0 | 0 |

*说明*：只有在明确的假定折算前提（DECLARED ASSUMPTION：$30 \text{ bps} \equiv 3000 \text{ pips} \equiv 0.003$）下，名义费率方可进行相对数值计算。

---

## 6. 结构性覆盖盲区优先级排查名册 (Priority Roster)

排查优先级完全依据**结构性覆盖缺口（Structural Coverage Gap）**与**链上验证必要性（Needs Proof）**排序，严禁使用任何未经证实的 EV 或预期收益作为权重：
- 评分规则：$\text{Proof Priority} = (\text{盲区标签数} \times 10) + \text{池数量 } m$
- 盲区标签包括：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `OUTSIDE_FOCUS_UNMONITORED`, `NONZERO_HOOK_REQUIRES_PROOF`, `DYNAMIC_FEE_REQUIRES_PROOF`, `NATIVE_ZERO_ROUTING_GAP`。

### 前 5 大最高验证优先级货币对
1. **代币对 `0x0000000000000000000000000000000000000000 - 0x5fc5360d0400a0fd4f2af552add042d716f1d168`**
   - 池数量：$44$（产生 $946$ 个物理组合）
   - Focus 状态：`partial_focus`
   - 盲区标签：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`, `NATIVE_ZERO_ROUTING_GAP`
   - 证明优先级得分：$84$
2. **代币对 `0x0bd7d308f8e1639fab988df18a8011f41eacad73 - 0x5fc5360d0400a0fd4f2af552add042d716f1d168`**
   - 池数量：$42$（产生 $861$ 个物理组合）
   - Focus 状态：`partial_focus`
   - 盲区标签：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`
   - 证明优先级得分：$72$
3. **代币对 `0x5fc5360d0400a0fd4f2af552add042d716f1d168 - 0x94641b97010608c3827fb058074889f19868ff33`**
   - 池数量：$31$（产生 $465$ 个物理组合）
   - Focus 状态：`partial_focus`
   - 盲区标签：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`
   - 证明优先级得分：$61$
4. **代币对 `0x39dbed3a2bd333467115de45665cc57f813c4571 - 0x5fc5360d0400a0fd4f2af552add042d716f1d168`**
   - 池数量：$30$（产生 $435$ 个物理组合）
   - Focus 状态：`partial_focus`
   - 盲区标签：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`
   - 证明优先级得分：$60$
5. **代币对 `0x5fc5360d0400a0fd4f2af552add042d716f1d168 - 0x6e7887e50529d2f2545d16cc56b50e056977df49`**
   - 池数量：$29$（产生 $406$ 个物理组合）
   - Focus 状态：`partial_focus`
   - 盲区标签：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`
   - 证明优先级得分：$59$

---

## 7. 动态裁决总览 (Dynamically Assembled Verdicts)

以下所有裁决均由运行时代数变量求值拼装，无任何静态句式：

```
[verdict_strict_merge]: STRICT_MERGE_CONSERVATION_VERDICT: formal_count=3023, focus_count=1080, intersection=690, union_total=3413 (formula_diff=0); typed_field_conflicts=0. Status=ZERO_CONFLICT.
[verdict_combinations_conservation]: COMBINATIONS_CONSERVATION_VERDICT: distinct_currency_pairs=947 (whole_in=275, partial=264, whole_out=408, pair_diff=0); unordered_physical_combinations=13090 (focus_segmented: both_in=2210, one_out=3510, both_out=7370, diff=0; venue_families_sum=13090, family_diff=0; venue_relation: same=9264, diff=3826, diff=0). Conservation=EXACT_CONSERVED.
[verdict_fee_comparability]: DECLARED_FEE_COMPARABILITY_VERDICT: Raw declared fee units are heterogeneous: V2 table bps (denominator 10000) vs V3 pips (denominator 1000000) vs V4 flag encoding. Direct byte/raw equality is invalid; comparability holds ONLY under DECLARED ASSUMPTION (30 bps == 3000 pips == 0.003). In pool combinations: fully_metadata_valued=11348, involves_nonzero_hook=1502, involves_dynamic_flag=0, involves_raw_native_zero_fee=266. Nonzero hooks and dynamic flags override or invalidate static fee assumptions; their runtime fee outcomes remain UNKNOWN.
[verdict_operational_boundaries]: OPERATIONAL_BOUNDARIES_VERDICT: Combinations count 13090 represents exhaustive structural cross-venue topology in supplied evidence, NOT executable admission or positive EV. Physical same-pair routes carry ZERO profit claim. Native zero address token pairs (n=2606) require distinct wrapping/transfer handling from WETH/ERC20. No graph topK runtime filtering applied here.
[verdict_degeneracy]: DEGENERACY_EVALUATION: macro_degenerate=False; detected_sub_bins=NONE. Sub-bins with n < 5 (e.g. V2-V2 n=6) isolated from aggregate statistical generalization.
```
