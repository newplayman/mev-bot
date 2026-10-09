# T063 同币对跨场站与声明费率普查证据前沿 (T063 Pair Frontier)

## 1. 任务背景与普查目标

本报告建立全量同代币对（Same-Currency Pair）跨场站（Cross-Venue）与声明费率（Declared Fee）的完备证据前沿。此前 T026 仅覆盖 821 个行情候选子集，T052 拓扑切片与 T054 图过滤规则具有特定过滤约束；本项任务基于离线已供给证据执行独立穷举普查，严格只读引用，不依赖 RPC、网络或外部构建。

### 规则执行承诺与核心判据规范
1. **结论由判据变量驱动拼装**：严禁硬编码结论性话术，所有评判由统计变量与差值计算直接生成；结论为负或数据受限均属客观预期结果，绝不粉饰。
2. **计算替代形容词**：禁止使用无量化依据的形容词，所有对比均提供具体数值、差值与百分比。
3. **分母判据退化自检**：仅在分母为 0 时显式标记为 `DEGENERATE`。池计数与拓扑组合为离散图确定性事实，非金融独立同分布（i.i.d.）样本，彻底摒弃任意的 $n < 5$ 伪统计准入标签。
4. **物理池路径无收益声明**：同币对物理池组合（Same-pair routes）仅代表结构性套利候选拓扑，绝不代表可执行准入或正向预期收益（Zero Profit / EV Claim）。
5. **Worker 产出与 Primary 独立复评**：数据由 Worker 原生计算产出，由 Primary 独立复评核验（`produced_by_worker: true`, `primary_verification_ref: PENDING_PRIMARY_INDEPENDENT_RE_EVALUATION`）。

---

## 2. 证据源与输入 SHA-256 锚点

所有输入文件的哈希均通过本地真实字节动态计算（`compute_sha256`），无伪造哈希：

| 输入资产类别 | 路径 | SHA-256 校验和 | 样本规模 |
| :--- | :--- | :--- | :--- |
| Formal 规范全量输入 | `ops/t2/feed/T002-capture/formal-inputs.jsonl` (line 2) | `60a731a11c27353765ef7644ea5181cadbba0b7ae5fd912c2b34c1909ac816bb` | 3,023 pools |
| Focus 观察池名单 | `ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json` | `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f` | 1,080 pools |
| T059 场站标志位前沿 | `ops/t2/census/T059_primary_venue_flags.json` | `89e953b1719a2aca3aedaed6ea35305edff3d1cba4b839be6658a53cda5626bc` | 3,413 union |
| T051 实际 V2 费率表源 | `ops/t2/census/T051_build_inputs/v2_fee_table.toml` | `5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65` | 主归解来源 |
| 仓库自备备选配置 | `config/v2_fee_table.toml` | `3959436cbb8b4abd9b79beae4923b7548ad0f35b9e5e76a24d073aaf2dd92e13` | 仅作独立备选对比 |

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
定义代币对为无序二元组 $Pair(A, B) = (\min(token0, token1), \max(token0, token1))$（统一小写 20 字节十六进制规范地址，无代币别名）：

- **全量去重代币对总数**：$947$
- **代币对池数分布统计**：
  - 单池对（$m = 1$）：$302$ 个（无对内物理组合，组合数 $= 0$）
  - 双池对（$m = 2$）：$235$ 个（每个产生 $1$ 个组合，共 $235$ 个）
  - 三池对（$m = 3$）：$131$ 个（每个产生 $3$ 个组合，共 $393$ 个）
  - 四池及以上多池对（$m \ge 4$）：$279$ 个（共产生 $12,462$ 个组合）
- **最大单币对真实池数**：$44$ 个池（对应 $C(44, 2) = 946$ 个组合，对应代币对 `0x5fc5360d0400a0fd4f2af552add042d716f1d168 - 0x94641b97010608c3827fb058074889f19868ff33`，WETH 与代币 0x94641b...）。
- **包含原生零地址（0x00...00）的真实最大单币对**：$31$ 个池（对应 $C(31, 2) = 465$ 个组合，对应代币对 `0x0000000000000000000000000000000000000000 - 0x5fc5360d0400a0fd4f2af552add042d716f1d168`，原生零与 WETH）。先前草案手写之 USDG 44 确系误判，真实数据中无零地址 USDG 44 实体。

---

## 4. 同币对物理池组合全量枚举 (Combinations within Pair)

针对 947 个代币对，穷举对内所有相异物理池无序二元对 $\{P_i, P_j\} (i < j)$，组合总数严格满足：
$$\sum_{k=1}^{947} \frac{m_k(m_k - 1)}{2} = 13,090$$

### 4.1 协议族组合分段统计（Venue Families）
| 协议族二元组 | 组合计数 ($n$) | 占比 (%) | 守恒检验 |
| :--- | :--- | :--- | :--- |
| `(V4, V4)` | 9,134 | 69.78% | - |
| `(V3, V4)` | 2,438 | 18.62% | - |
| `(V3, V3)` | 1,255 | 9.59% | - |
| `(V2, V3)` | 153 | 1.17% | - |
| `(V2, V4)` | 104 | 0.79% | - |
| `(V2, V2)` | 6 | 0.05% | - |
| **全组合总计** | **13,090** | **100.00%** | $\Delta = 13090 - 13090 = 0$ |

### 4.2 场站拓扑关系分段（Same Venue vs Different Venue）
| 场站关系 | 组合计数 ($n$) | 占比 (%) | 结构特征 |
| :--- | :--- | :--- | :--- |
| **同场站内部组合 (`same_venue`)** | 9,264 | 70.77% | 同一 DEX 协议内的不同费率池或不同 Hook 配置池 |
| **跨场站物理组合 (`different_venue`)** | 3,826 | 29.23% | 跨 DEX 协议物理流动性边界，构成同币对空间套利拓扑前沿 |
| **求和守恒检验** | 13,090 | 100.00% | $\Delta = 9264 + 3826 - 13090 = 0$ |

### 4.3 观察池边界分母互斥划分（Distinct Denominators）
#### 组合级别分母划分 ($N_{comb} = 13,090$)：
1. **双池均在 Focus 内 (`both_inside_focus`)**：$2,210$ 个组合（占比 $16.88\%$）
2. **恰好单池在 Focus 外 (`one_pool_outside_focus`)**：$3,510$ 个组合（占比 $26.81\%$）
3. **双池均在 Focus 外 (`both_outside_focus`)**：$7,370$ 个组合（占比 $56.30\%$）
- *守恒验证*：$2,210 + 3,510 + 7,370 = 13,090$（差值 $\Delta = 0$）

#### 代币对级别分母划分 ($N_{pair} = 947$)：
1. **全对在 Focus 内 (`whole_pair_in_focus`)**：$275$ 个币对（占比 $29.04\%$）
2. **部分池在 Focus 内 (`partial_focus`)**：$264$ 个币对（占比 $27.88\%$）
3. **全对均不在 Focus 内 (`whole_pair_not_focus`)**：$408$ 个币对（占比 $43.08\%$）
- *守恒验证*：$275 + 264 + 408 = 947$（差值 $\Delta = 0$）

---

## 5. 声明费率可比性与 V2 归解机制 (Declared Fee Comparability)

### 5.1 V2 费率归解机制（Table-First 语义）
依照引擎源码 `rh_core/src/v2_math.rs`（第 135-188 行）确立的标准规范：
- **优先查表（Table-First）**：若 `factory` 命中费率表，无条件优先采纳表内定义的 `fee_numerator / fee_denominator`，即使注册表元数据中的 `pool_meta.fee == 0`，亦不得直接判定为 0 费率。
- **类型严格性**：表内记录必须具有合法的正整型分子与分母（`denominator > 0`）；若字段缺失，严格判定为 `field_invalid` 拒绝，严禁伪造虚假默认值 30（No fake 30）。
- **注册表回退（Registry Fallback）**：仅当 `factory` 未在费率表中定义时，才回退至注册表的 `pool_meta.fee`（bps，分母 10,000）。

#### 50 个 V2 物理池归解分裂对比：
- **T051 实际源表（SHA `5595032f...`）**：
  - 命中费率表（Table Hit）：**42** 个池
  - 回退注册表（Registry Fallback）：**8** 个池
  - 总计：**50** 个池
- **本地备选配置 `config/v2_fee_table.toml`（SHA `3959436c...`）**：
  - 命中费率表：**33** 个池
  - 回退注册表：**17** 个池
  - 总计：**50** 个池（仅作为独立备选对比，不作运行时生产声明）

### 5.2 费率异构性与 Exact Fraction 精确分数
- **V2 费率**：分母 10,000（如 30 bps = `Fraction(30, 10000)` = `Fraction(3, 1000)`）。
- **V3 费率**：分母 1,000,000（如 3000 pips = `Fraction(3000, 1000000)` = `Fraction(3, 1000)`），具备 u24 与 `< 1,000,000` 守卫限制。
- **可比性限定**：仅在显式声明折算假定（`DECLARED ASSUMPTION: 30 bps == 3000 pips == 3/1000`）下数值相等。静态名义费率不等于链上实时有效执行费率（存在转账税、重入损耗或 LP 动态重写）。

### 5.3 双轨分类：互斥分类 vs 独立重叠标志位

#### 5.3.1 互斥分类体系（Disjoint Categories，求和守恒 3,413 / 13,090）
在单池层级，优先将带有非零 Hook 的池归入 `nonzero_hook`。全量 73 个置位动态费率标志（`0x800000`）的 V4 池均带有非零 Hook，因此在互斥分类中被 `nonzero_hook` 覆盖：

| 互斥分类名称 | 判定条件 | 单池计数 ($N_{pool}=3413$) |
| :--- | :--- | :--- |
| `metadata_fee_valued` | 合法静态费率且无 Hook、无动态标志 | 3,230 |
| `nonzero_hook` | Hook 地址非零（掩蔽其动态标志位） | 164 |
| `ZERO_DECLARED_FEE` | 静态声明费率为 0 且无 Hook | 19 |
| `dynamic_fee` | 仅有动态标志且无 Hook | 0 |
| `missing_fee` | 缺失费率字段且未在 V2 表中命中 | 0 |
| `field_invalid` | 字段超出上限或类型损坏 | 0 |
| **单池求和** | - | **3,413** ($\Delta = 0$) |

互斥分类组合分布（求和守恒 $N_{comb} = 13,090$）：
- `metadata_fee_valued` $\times$ `metadata_fee_valued`：$11,515$
- `metadata_fee_valued` $\times$ `nonzero_hook`：$1,302$
- `nonzero_hook` $\times$ `nonzero_hook`：$193$
- `ZERO_DECLARED_FEE` $\times$ `metadata_fee_valued`：$73$
- `ZERO_DECLARED_FEE` $\times$ `nonzero_hook`：$7$
- **组合求和**：$11515 + 1302 + 193 + 73 + 7 = 13,090$ ($\Delta = 0$)

#### 5.3.2 独立重叠特征统计（Independent Overlapping Flags）
独立于互斥分类，完整穿透统计各项特征，绝不因分类掩蔽而漏报：
- **涉及 ANY 动态费率标志（Dynamic Fee Flag 0x800000）**：
  - 单池计数：$73$ 个（全部 73 个均同时包含 Nonzero Hook）
  - 物理池组合数：**1,022** 个组合
- **涉及 ANY 非零 Hook（Nonzero Hooks）**：
  - 单池计数：$164$ 个
  - 物理池组合数：**1,502** 个组合
- **涉及 ANY 零声明费率（ZERO_DECLARED_FEE）**：
  - 单池计数：$153$ 个（包含 V4 clean_fee == 0 的池与 V2 表/注册表为 0 的池）
  - 物理池组合数：**1,239** 个组合
- **涉及原生零地址代币（`native_currency_zero: 0x00...00`）**：
  - 单池计数：$744$ 个
  - 物理池组合数：**2,606** 个组合

> **代币解耦与转换说明**：`ZERO_DECLARED_FEE` 严格代表名义费率为 0，与原生零地址代币 `native_currency_zero` 完全解耦。ETH 与 WETH 仅在发生实际交叉流动性互换时进行 Wrap/Unwrap 转换，不做出所有原生路径必须强制包裹的假定。

---

## 6. 真实排序结构排查名册 (Priority Roster from Real JSON)

名册完全由运行时代数变量驱动生成，无任何人工猜测，按**结构性覆盖盲区**与**验证紧迫性**降序排列：

### 真实 Top 10 最高验证优先级代币对
1. **代币对 `0x0bd7d308f8e1639fab988df18a8011f41eacad73 - 0x5fc5360d0400a0fd4f2af552add042d716f1d168`**
   - 池数量：$42$（组合数：$861$）
   - Focus 状态：`partial_focus`
   - 结构缺口：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`, `DYNAMIC_FEE_REQUIRES_PROOF`
   - 证明优先级得分：$82$
2. **代币对 `0x5fc5360d0400a0fd4f2af552add042d716f1d168 - 0x94641b97010608c3827fb058074889f19868ff33`**
   - 池数量：$44$（组合数：$946$，全集单币对池数最多）
   - Focus 状态：`partial_focus`
   - 结构缺口：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`
   - 证明优先级得分：$74$
3. **代币对 `0x0000000000000000000000000000000000000000 - 0x5fc5360d0400a0fd4f2af552add042d716f1d168`**
   - 池数量：$31$（组合数：$465$，全集原生零地址池数最多）
   - Focus 状态：`partial_focus`
   - 结构缺口：`PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`, `DYNAMIC_FEE_REQUIRES_PROOF`, `NATIVE_ZERO_ROUTING_GAP`
   - 证明优先级得分：$71$
4. **代币对 `0x5fc5360d0400a0fd4f2af552add042d716f1d168 - 0xca9c78dd337a67f6e0077f65f5e9218719d30edf`**
   - 池数量：$30$（组合数：$435$）
   - Focus 状态：`partial_focus`
   - 结构缺口：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`, `DYNAMIC_FEE_REQUIRES_PROOF`
   - 证明优先级得分：$70$
5. **代币对 `0x5fc5360d0400a0fd4f2af552add042d716f1d168 - 0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec`**
   - 池数量：$25$（组合数：$300$）
   - Focus 状态：`partial_focus`
   - 结构缺口：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`, `DYNAMIC_FEE_REQUIRES_PROOF`
   - 证明优先级得分：$65$
6. **代币对 `0x0000000000000000000000000000000000000000 - 0x020bfc650a365f8bb26819deaabf3e21291018b4`**
   - 池数量：$21$（组合数：$210$）
   - Focus 状态：`partial_focus`
   - 结构缺口：`PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`, `DYNAMIC_FEE_REQUIRES_PROOF`, `NATIVE_ZERO_ROUTING_GAP`
   - 证明优先级得分：$61$
7. **代币对 `0x39dbed3a2bd333467115de45665cc57f813c4571 - 0x5fc5360d0400a0fd4f2af552add042d716f1d168`**
   - 池数量：$20$（组合数：$190$）
   - Focus 状态：`partial_focus`
   - 结构缺口：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`, `DYNAMIC_FEE_REQUIRES_PROOF`
   - 证明优先级得分：$60$
8. **代币对 `0x117cc2133c37b721f49de2a7a74833232b3b4c0c - 0x5fc5360d0400a0fd4f2af552add042d716f1d168`**
   - 池数量：$18$（组合数：$153$）
   - Focus 状态：`partial_focus`
   - 结构缺口：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`, `DYNAMIC_FEE_REQUIRES_PROOF`
   - 证明优先级得分：$58$
9. **代币对 `0x5fc5360d0400a0fd4f2af552add042d716f1d168 - 0x7dbf38976f6d3b9c529e7d9484a71898b409ee6a`**
   - 池数量：$17$（组合数：$136$）
   - Focus 状态：`partial_focus`
   - 结构缺口：`CROSS_VENUE_MULTI_POOL`, `PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`, `DYNAMIC_FEE_REQUIRES_PROOF`
   - 证明优先级得分：$57$
10. **代币对 `0x0000000000000000000000000000000000000000 - 0x2e8c31162b855a2ffa90f6f8634643ad6f111e18`**
    - 池数量：$17$（组合数：$136$）
    - Focus 状态：`partial_focus`
    - 结构缺口：`PARTIAL_FOCUS_COVERAGE_GAP`, `NONZERO_HOOK_REQUIRES_PROOF`, `DYNAMIC_FEE_REQUIRES_PROOF`, `NATIVE_ZERO_ROUTING_GAP`
    - 证明优先级得分：$57$

---

## 7. 动态裁决总览 (Dynamically Assembled Verdicts)

以下所有裁决由脚本完全根据运行时代数变量拼装生成：

```
[verdict_strict_merge]: STRICT_MERGE_CONSERVATION_VERDICT: formal_count=3023, focus_count=1080, intersection=690, union_total=3413 (formula_diff=0); typed_field_conflicts=0. Status=ZERO_CONFLICT.
[verdict_combinations_conservation]: COMBINATIONS_CONSERVATION_VERDICT: distinct_currency_pairs=947 (whole_in=275, partial=264, whole_out=408, pair_diff=0); unordered_physical_combinations=13090 (focus_segmented: both_in=2210, one_out=3510, both_out=7370, diff=0; venue_families_sum=13090, family_diff=0; venue_relation: same=9264, diff=3826, diff=0; disjoint_categories_sum=13090, diff=0). Conservation=EXACT_CONSERVED.
[verdict_fee_comparability]: DECLARED_FEE_COMPARABILITY_VERDICT: V2 resolution table-first semantics: T051 source (SHA 5595032f...) yields table_hit=42/registry=8 (total=50); Config alternative (SHA 3959436c...) yields table_hit=33/registry=17 (separate alternative only, not runtime production claim). Raw declared units are heterogeneous: V2 table bps (denominator 10000) vs V3/V4 pips (denominator 1000000). Numeric comparability holds ONLY under DECLARED ASSUMPTION (30 bps == 3000 pips == 3/1000 exact Fraction). Pools independent flags: dynamic_fee_flag=73, nonzero_hooks=164 (all 73 dynamic pools overlap with nonzero hooks, masking dynamic category in disjoint classification), zero_declared_fee=153, native_currency_zero=744. Combinations: metadata_both=11515; involving_any_dynamic=1022; involving_any_nonzero_hook=1502; involving_any_zero_declared_fee=1239; involving_native_currency_zero=2606. Dynamic flags and nonzero hooks render runtime fee outcomes UNKNOWN.
[verdict_operational_boundaries]: OPERATIONAL_BOUNDARIES_VERDICT: Combinations count 13090 represents exhaustive structural topology, carrying ZERO profit or positive EV claim. Declared fee numeric tiers reflect nominal metadata conditions, NOT chain-effective execution fee or EV. Native zero address tokens (pairs n=2606) require distinct wrapping/transfer handling when converting to/from WETH, but not all native paths must wrap. No graph topK runtime filtering applied here.
[verdict_degeneracy]: DEGENERACY_EVALUATION: is_degenerate=False; flags=NONE_DETECTED. All pool counts represent deterministic graph census data (arbitrary n<5 pseudo-statistical admission rejected).
```
