# T039 三角套利路径拓扑暴露度与现金流交集审计报告 (T039 Route Exposure & Cash Intersection)

> **审计执行规范**：纯前台执行（FOREGROUND ONLY）、严格只读/无删除/无外部网络与RPC、所有结论由判据变量与数值差值动态拼装；分母退化显式标记为 `DEGENERATE`；非同质资产独立核算，严禁使用形容词替代计算。

---

## 1. 证据源与输入清单快照 (Input Manifest & Checksums)

所有输入数据源均在本地完整验证 SHA256 哈希及文件字节长度，未进行任何网络请求或动态篡改：

| 证据输入文件 | 规范路径 | SHA256 校验和 | 文件大小 (Bytes) | 来源说明 |
| :--- | :--- | :--- | :--- | :--- |
| `T025_run4_tri_decisions.jsonl` | `mev-bot-artifacts/ops/t2/census/T025_run4_tri_decisions.jsonl` | `2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df` | 47,913,689 | Run4 产出的全量 56,354 条三角套利决策记录 |
| `actual_spray_accounting.json` | `mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json` | `5fb3a56b5c71a65948c29c1175a9d7efda0803332ccae7a2879c6a34fd9e44cd` | 3,771,209 | T006e 产出的全量 146 条已确认现金流路径 |
| `tri3_focus_watchlist.json` | `mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json` | `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f` | 747,408 | 静态关注清单，包含 1,080 个拓扑池 |
| `tri_runner.rs` | `mev-bot-artifacts/ops/t2/census/T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | 17,535 | 引擎源码，定义闭环枚举及状态不完备判定规则 |
| `T018_run4_final_metrics.json` | `mev-bot-artifacts/ops/t2/census/T018_run4_final_metrics.json` | `2db25b01162b4f7f69631c2db4c9199f8212e2c1f86cadea28d25dbaa6b6e344` | 32,582 | Run4 运行时统计指标，记录 `cycles_enumerated=70348` |

---

## 2. 观察三角路径拓扑与独立分母核算 (Observed Tri Route Topology)

### 2.1 严格分母分离与全量守恒
在 T025 Run4 产生的全量决策记录中，各维度分母必须严格独立核算，严禁将决策输出行数、独立路径数与引擎内部枚举标量混淆：

- **全量决策记录总数 (Total Produced Decisions)**：`56,354` 行
  - **完备状态行数 (State Complete)**：`1,144` 行（占比 = 2.030024%）
  - **不完备状态行数 (State Incomplete)**：`55,210` 行（占比 = 97.969976%）
  - **行数守恒校验**：$1,144 + 55,210 = 56,354$（差值 = 0 行）
- **有序路径数 (Ordered Routes, tuple of pools)**：`2,387` 条独立路径
- **规范化无向池集合数 (Normalized Edge-sets, frozenset of pools)**：`1,127` 个独立池集合
- **区块与路径联合唯一计数**：
  - `unique(block, ordered_route)`：`56,131`
  - `unique(block, normalized_route)`：`37,769`
- **引擎枚举总闭环标量 (`cycles_enumerated`)**：`70,348`
  - 说明：70,348 包含因时间预算（`time_budget_us=2000`）截断前枚举出的全部候选闭环数，其中 56,354 条落入决策记录，记录丢失原因不等于利润被过滤为负（"no claim recording missing reasons equals filtered negative"）。
- **触发池与代币拓扑**：
  - 独立触发池数 (`distinct trigger_pools`)：`274` 个池
  - 独立触发代币配对数 (`distinct trigger_token_pairs`)：`192` 对
  - 路径中出现的全部唯一代币数 (`distinct unique tokens`)：`112` 个代币
  - 基准代币分布：`0x0bd7...` (WETH) 出现 32,045 次，`0x5fc5...` (USDG) 出现 24,309 次（总计 56,354 次）。

### 2.2 不完备原因分类与“池身份缺失”分析
55,210 条不完备记录的原因分布如下：

| 原因分类 (Reason Category) | 记录行数 | 占比 (%) | 是否包含池身份 (Has Pool Identity) | 归因裁决 (Attribution Verdict) |
| :--- | :--- | :--- | :--- | :--- |
| `TICKSPACING_CALL_FAILED` | 27,703 | 50.177504% | 否（仅历史状态哈希） | 致因池 UNKNOWN |
| `TICKS_CALL_FAILED` | 9,984 | 18.083681% | 否（仅历史状态哈希） | 致因池 UNKNOWN |
| `MISSING_POOL_STATE` | 9,857 | 17.853650% | 是（显式包含池地址） | 明确指明缺失状态的池 |
| `V4_SLOT0_EXTSLOAD_FAILED` | 5,991 | 10.851295% | 否（仅历史状态哈希） | 致因池 UNKNOWN |
| `MISSING_LOCAL_MARKET_REFERENCE` | 1,638 | 2.966854% | 否（缺少全局 ETH 价格或 base_fee） | 与路径内池无关 (UNKNOWN) |
| `LOCAL_STATE_NOT_INITIALIZED_OTHER` | 37 | 0.067017% | 否（未携带具体池） | 致因池 UNKNOWN |
| **总计不完备 (Total Incomplete)** | **55,210** | **100.0%** | **45,353 行无池身份 (82.15%)** | **主导演绎为 UNKNOWN** |

> [!CAUTION]
> **暴露度不等于致因故障 (Exposure Only, Not Culprit Attribution)**：
> 在 55,210 条不完备行中，**82.15% (45,353行)** 的报错信息完全不含池地址；而在 `MISSING_POOL_STATE` 的 9,857 行中，也仅是首个检查失败的池中断了判定。路径包含某个池仅仅是该池处于未就绪路径的**拓扑暴露（Exposure Only）**，绝不代表该池为致因故障池，更不代表修复该池能产生路径就绪收益。

---

## 3. 实际 146 条现金闭环交集审计 (Intersection with Actual 146 Cash Paths)

### 3.1 结构形态与腿数分桶
对 T006e 的 146 条已确认现金流路径进行逐条比对：

- **闭环总数**：146 条
  - **双腿闭环 (2 legs)**：108 条（占比 = 73.972603%）
  - **三腿闭环 (3 legs)**：37 条（占比 = 25.342466%）
  - **四腿闭环 (4 legs)**：1 条（占比 = 0.684932%）
- **形态不匹配说明 (Expected Shape Mismatch)**：
  - 108 条双腿闭环与 1 条四腿闭环（共计 109 条，占比 = 74.657534%）未在三角套利中出现，属于**预期的闭环拓扑形态不匹配**，绝非三角引擎的运行时漏单（"2leg cash absent from tri is expected shape mismatch not missed trade"）。
  - 双腿套利属于两池对冲，三腿套利为三池闭环，两者拓扑空间正交。

### 3.2 37 条三腿闭环拓扑与方向一致性测试
对 37 条三腿闭环在三角观测路径集合（1,127 个无向池集合，2,387 条有序路径）中进行匹配：

- **精确池集合匹配 (Exact Poolset Match)**：**14 条**（占比 = 37.837838%）
- **未匹配池集合 (Unmatched Poolset)**：**23 条**（占比 = 62.162162%）
- **代币环路一致性 (Token Cycle Consistency)**：
  - 全部 14 条匹配的闭环其 `cycle_token` 均为 `0x5fc5...` (USDG)；在观测决策中，这 14 条路径均连接 USDG 与 WETH 之间；
- **方向与轮换测试 (Orientation & Rotations)**：
  - 正反向双向均存在（Both Orientations）：`12 条`
  - 仅反向匹配（Reverse-Only）：`2 条`
  - 仅正向匹配（Forward-Only）：`0 条`
  - 未匹配（Neither）：`23 条`
  - 共有 14 条在考虑方向或轮换后在观测决策路径中得到验证。
- **时间交集与可见性警示**：
  - 共享池集合仅证明拓扑配置存在重叠，**绝不证明套利信号在交易所在区块时点对引擎可见**（历史窗口不同，时间交集无法推定）。

### 3.3 现金流分桶聚合与严格守恒表 (Cash Accounting per Structural Bucket)
按闭环结构桶独立核算原生代币现金（严禁计算所谓的 fill rate 或 profit rate）：

| 结构分桶 (Structural Bucket) | 底层计价代币 | 闭环条数 | 原生累加现金 (Raw Cash) | 守恒性校验 |
| :--- | :--- | :--- | :--- | :--- |
| **2leg 形态不匹配** | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG) | 99 | 2,856,225 | 一致 (差值=0) |
| **2leg 形态不匹配** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` (WETH) | 9 | 98,377,953,491,163 | 一致 (差值=0) |
| **3leg 精确池匹配** | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG) | 14 | 407,247 | 一致 (差值=0) |
| **3leg 精确池匹配** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` (WETH) | 0 | 0 | 一致 (差值=0) |
| **3leg 未匹配** | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG) | 21 | 715,145 | 一致 (差值=0) |
| **3leg 未匹配** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` (WETH) | 2 | 17,932,458,677,954 | 一致 (差值=0) |
| **4leg 形态不匹配** | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG) | 1 | 35,916 | 一致 (差值=0) |
| **总计 (Total USDG)** | `0x5fc5360d...` | **135** | **4,014,533** | **严格守恒 (差值=0)** |
| **总计 (Total WETH)** | `0x0bd7d308...` | **11** | **116,310,412,169,117** | **严格守恒 (差值=0)** |
| **全量闭环总计** | 全部底层代币 | **146** | — | **计数严格守恒 (差值=0)** |

---

## 4. 冻结诊断优先级与池暴露去重合集 (Top Pool Exposures & Union Dedup)

### 4.1 Top 10 与 Top 20 池暴露度排序
统计在 55,210 条不完备决策行中出现频次最高的前 20 个池：

| 排名 | 池地址 (Pool Address) | 涉及不完备行数 | 涉及独立路径数 | 首要不完备原因及行数 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` | 32,391 | 317 | TICKSPACING_CALL_FAILED: 14,327 |
| 2 | `0x2f393b60ef0cfaf669af63284e5592dc3a657b73` | 10,393 | 12 | TICKSPACING_CALL_FAILED: 6,961 |
| 3 | `0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a` | 9,580 | 299 | TICKSPACING_CALL_FAILED: 6,965 |
| 4 | `0x10cc6bd38112cac182db90b6a71d8bb5939526ba` | 8,424 | 10 | TICKSPACING_CALL_FAILED: 7,823 |
| 5 | `0x51b6ca77deae9f17c1d89edfb301ae50053c57a5` | 7,081 | 10 | TICKS_CALL_FAILED: 4,240 |
| 6 | `0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0` | 6,415 | 199 | TICKSPACING_CALL_FAILED: 4,554 |
| 7 | `0x1dc1ff0e15f95ebbe6f065b2bd08865cb5f8872c` | 5,550 | 10 | MISSING_POOL_STATE: 5,117 |
| 8 | `0x34f73f488309208b8cb6012eb47ffeb086ca1c2d` | 4,384 | 10 | TICKSPACING_CALL_FAILED: 4,252 |
| 9 | `0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269` | 4,106 | 11 | TICKSPACING_CALL_FAILED: 2,269 |
| 10 | `0x4be9657ec9002e528f4f17a5c43edc525a07f888f7b180c2afbf75e096c4f38a` | 3,981 | 7 | TICKSPACING_CALL_FAILED: 2,009 |
| 11 | `0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e` | 3,732 | 93 | V4_SLOT0_EXTSLOAD_FAILED: 1,546 |
| 12 | `0x40521592c1698c730b85f2e0f3c1a59b33ae2f98` | 3,328 | 9 | TICKSPACING_CALL_FAILED: 2,389 |
| 13 | `0xc61284332117c3fb23a2a56cceffd07f7af60029` | 2,824 | 9 | MISSING_POOL_STATE: 1,933 |
| 14 | `0x207783b44fcb4359b281e8040bf476b69cfebf1c93021a11923277ced238d1bc` | 2,555 | 66 | V4_SLOT0_EXTSLOAD_FAILED: 1,167 |
| 15 | `0xed50bdeea8adc232f159486192a4157281d722ff` | 2,526 | 6 | TICKSPACING_CALL_FAILED: 2,215 |
| 16 | `0x647d6b700c120398dbbff556abce98c35c192e77` | 2,040 | 9 | TICKSPACING_CALL_FAILED: 1,439 |
| 17 | `0x54f7883914619af9105355bf83ed678bcf9f63560218ac61c9963b9503d0ba32` | 1,912 | 80 | V4_SLOT0_EXTSLOAD_FAILED: 962 |
| 18 | `0xfbc47e0b533fb83e4de65c4a192d85395da62c78fe20365aa237cc25445e610e` | 1,733 | 7 | MISSING_POOL_STATE: 1,602 |
| 19 | `0xeb07d9587efd1778dfb9c385ec43ef6d5f9fe401` | 1,693 | 8 | MISSING_POOL_STATE: 1,601 |
| 20 | `0x714442e9a611f8561a7df108d6d925132937cfb8` | 1,597 | 3 | TICKSPACING_CALL_FAILED: 779 |

### 4.2 去重合集 (Union Dedup) vs 边际累加过计数
三腿闭环每条包含 3 个池，不同池频繁在同一闭环中共现。若将各池暴露数直接相加，会导致严重的重叠过计数：

- **Top 10 池**：
  - **边际简单累加和 (Marginal Sum)**：`92,305`
  - **真实去重行数 (Exact Unique Rows Union)**：`49,173`（覆盖全部不完备行的 89.065387%）
  - **边际过计数差值 (Overcount Delta)**：`43,132` 行
  - **膨胀系数 (Inflation Ratio)**：`1.877148x`
- **Top 20 池**：
  - **边际简单累加和 (Marginal Sum)**：`116,245`
  - **真实去重行数 (Exact Unique Rows Union)**：`53,946`（覆盖全部不完备行的 97.710560%）
  - **边际过计数差值 (Overcount Delta)**：`62,299` 行
  - **膨胀系数 (Inflation Ratio)**：`2.154840x`

> [!IMPORTANT]
> **严禁声称修复单池可解决路径故障**：
> 排名第一的池 `0x52e65b...` 为 Uniswap v3 的主流 WETH/USDG 1bps 池，该池本身在大量其它路径中正常工作；它出现在 32,391 条不完备记录中是因为它是大多数三角闭环的枢纽。若另一条腿（例如池 2 或池 3）发生 `TICKSPACING_CALL_FAILED`，整条路径即标记为不完备。**断言修复池 1 能恢复 32,391 行决策在逻辑与因果上均不成立**。实际各池就绪性与因果根因在当前数据维度下判定为 **`UNKNOWN`**。

---

## 5. 动态裁决汇总表 (Audit Verdicts Summary)

所有裁决代码与说明语句均由代码动态装配，杜绝人工硬编码修饰：

| 审计维度 | 动态裁决代码 (Verdict Code) | 数值依据与差值说明 | 退化检测 (Degenerate) |
| :--- | :--- | :--- | :--- |
| **拓扑状态分布** | `DOMINANT_STATE_INCOMPLETE_OBSERVED` | 不完备行数=55,210 (97.97%), 完备行数=1,144 (2.03%), 差值=54,066 行; 独立规范化路径=1,127, 有序路径=2,387, 枚举标量=70,348 | `VALID_SAMPLE` (n=56,354) |
| **现金闭环交集** | `PARTIAL_3LEG_STRUCTURAL_MATCH_WITH_SHAPE_MISMATCH` | 双腿+四腿=109条 (74.66%) 属形态不匹配; 三腿37条中精确匹配=14条 (37.84%), 未匹配=23条 (差值=23条); 共享池非可见性凭证 | `VALID_SAMPLE` (n=146) |
| **现金流守恒性** | `CASH_STRICTLY_CONSERVED_PER_TOKEN_ZERO_DELTA` | 路径计数差值=0 (总计=146); USDG分桶现金差值=0, WETH分桶现金差值=0; 严格按代币独立核算 | `VALID_SAMPLE` |
| **去重暴露合集** | `MARGINAL_SUM_OVERCOUNT_CONFIRMED_UNION_EXACT` | Top10累加=92,305 vs 真实去重=49,173 (过计数差值=43,132, 膨胀=1.88x); Top20累加=116,245 vs 真实去重=53,946 (过计数差值=62,299, 膨胀=2.15x) | `VALID_SAMPLE` |
| **因果归因判定** | `CULPRIT_UNKNOWN_DUE_TO_LACK_OF_POOL_IDENTITY` | 45,353行 (82.15%) 错误不含池身份 (差值=35,496行); 无法将失败归咎于路径内特定池，根因判定为 UNKNOWN | `VALID_SAMPLE` |

---

## 6. 自动化测试验证清单 (Test Suite Results)

测试套件 `test_t039_routeexposure.py` 覆盖规格要求的全部 9 项严苛维度（另包含退化检测测试），执行结果全量通过（10 passed in 0.47s）：

1. `test_bool_state`: 状态完备性布尔值解析与动态裁决状态翻转逻辑；
2. `test_empty_route`: 空闭环/无池列表的容错与边界处理；
3. `test_invalid_pool`: 42/66 字符十六进制地址有效性校验与异常地址拦截；
4. `test_duplicate_pool`: 路径内包含重复池地址时的规范化集合去重；
5. `test_quote_units`: 有符号 U256、浮点 USD 报价单位、空值与异常字符解析；
6. `test_ordered_reversed_route_and_token_rings`: 正向轮换、反向轮换以及不匹配代币环路验证；
7. `test_exposure_union_dedup`: 边际累加与真实去重合集差值、膨胀系数计算正确性；
8. `test_2leg_shape_exclusion_not_runtime_failure`: 2腿与4腿结构形态不匹配归类（排除出运行时故障）；
9. `test_count_conservation_whole_56354`: 基于生产级数据全量 56,354 行与 146 条现金闭环的全流程守恒集成测试；
10. `test_degenerate_detection`: 小样本 ($n < 5$) 与分母为 0 场景下的 `DEGENERATE` 标志与独立判定。

---
**报告归档状态**：前台独立执行完毕，无网络、无RPC、无文件删除，已生成确定性主产物 JSON 与完整测试用例。
