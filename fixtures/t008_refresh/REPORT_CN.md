# T008 离线低竞争机会与可执行影子验证路线清单更新报告（第二次修正）

## 1. 任务背景与核心结论摘要

- **执行身份与环境**：t2-census 纯 Mac 离线执行，无 SSH / RPC / WS / 外部网络调用，符合强制纪律与节点磁盘护栏。
- **关键数据守恒性核验**：通过 (PASS)。原始 16 行 executed_events 守恒拆解为 2 行 legacy 与 14 行 block-final（7 个 q1 候选 + 7 个成对 q2 候选）。
- **物理拓扑收敛**：7 个 q1 模拟精确收敛为 4 条物理路线，全网去重路线数为 4 条。
- **q1/q2 互斥性与单边假设**：7 个 q1 候选单次条件毛利累计为 3.218674866342758997012800428 USD。由于串行区块链状态在 q+1 成交后发生改变，q+2 无法重复成交同一计划，**q1 与 q2 严格互斥，绝不可双计**；且该数字为无竞争对手介入时的单次模拟上限，**不能相加称为实际 $/h**。
- **双窗口彻底解耦（禁止交叉计频）**：历史 20h basis 窗口与 T018 模拟采样窗口完全独立。历史 exact poolset 在 20h (19.999837h) 内实际出现 0 次、41 次或 14 次；T018 模拟事件数仅在其有效运行起止 footer 可闭环确证时才可折算频次，由于缺少封闭 footer 证据，T018 频次分母缺失保留为 `UNKNOWN`，频次归为 `UNKNOWN`，严禁将 T018 事件数除以历史 19.999837h！
- **时间戳证据与短时事件假设 (Episode Hypothesis)**：去除 1s/block 假设！离线采样数据中缺少区块头真实时间戳 (header timestamp) 证据，物理时间跨度必须判定为 `UNKNOWN`。两个相邻 q1/q2 同 plan 正模拟只证明两个指定块末状态在独立本地模拟中满足正毛利条件，不证明完整两块持续可吃，更不证明无人竞争；跨候选采样间 gap 完全未观测，未见绝不等于无人区。
- **退化独立判定与用词规范**：历史 basis 退化项共 3 项（非退化 2 项）；T018 模拟退化项共 5 项（非退化 0 项）。样本量 n=3 严格符合 n<5 退化规则判定为 `DEGENERATE`，杜绝将校准样本误标为非退化机会证据。所有统计一律使用唯一 from 地址数 (unique from addresses)，杜绝将单一地址混同于多地址控制主体。
- **参数冻结边界与元数据缺失分类**：正式 A/B 影子验证仅锁定 T018 既有参数（amountIn、minProfit、direction、gasLimit 等）；三档 25%/100%/150% 额度仅作为额外诊断建议 (`extra_diagnostic_recommendations`)。缺少 tax/gas/capability 的目标一律显式标为 `typedUnknown`，不虚报为全有 metadata 或可执行。

---

## 2. SCOPE 1: T018 7个 q1 正模拟与 4 条精确物理路线深度核对

### 2.1 候选事件与成对偏移明细

| candidate_seq | quote_block | q1 target | q2 target | direction | amountIn | q1 gross USD | q2 gross USD | 偏移配对状态 |
|---|---|---|---|---|---|---|---|---|
| 4 | 82845404 | 82845405 | 82845406 | 1 | 300000000 | 0.2565340 | 0.2565340 | 成对存在 (PAIRED) |
| 5 | 82845420 | 82845421 | 82845422 | 1 | 300000000 | 0.2336180 | 0.2336180 | 成对存在 (PAIRED) |
| 6 | 82845432 | 82845433 | 82845434 | 1 | 300000000 | 0.2698760 | 0.2698760 | 成对存在 (PAIRED) |
| 7 | 82845449 | 82845450 | 82845451 | 2 | 38921685316686232 | 0.1895138663427589970128004275 | 0.1895138663427589970128004275 | 成对存在 (PAIRED) |
| 13 | 82857174 | 82857175 | 82857176 | 2 | 25000000 | 0.9734140 | 0.9154810 | 成对存在 (PAIRED) |
| 14 | 82857176 | 82857177 | 82857178 | 2 | 25000000 | 0.9154810 | 0.9154810 | 成对存在 (PAIRED) |
| 16 | 82857181 | 82857182 | 82857183 | 2 | 25000000 | 0.3802380 | 0.3804920 | 成对存在 (PAIRED) |

### 2.2 采样块间隙与 Episode Hypothesis（短时残余假设）

7 个候选的时间跨度分布表现出极度离散的分组特征（已去除 1s/block 假设）：

| 前序 seq | 后序 seq | 前序 quote_block | 后序 quote_block | 块间距 (Block Gap) | 物理持续时间证据 | 属性判定 |
|---|---|---|---|---|---|---|
| 4 | 5 | 82845404 | 82845420 | 16 | UNKNOWN (无header时间戳证据) | 同一活跃时间窗口聚集 (Burst) |
| 5 | 6 | 82845420 | 82845432 | 12 | UNKNOWN (无header时间戳证据) | 同一活跃时间窗口聚集 (Burst) |
| 6 | 7 | 82845432 | 82845449 | 17 | UNKNOWN (无header时间戳证据) | 同一活跃时间窗口聚集 (Burst) |
| 7 | 13 | 82845449 | 82857174 | 11725 | UNKNOWN (无header时间戳证据) | 跨窗口未采样区间 (Unobserved Gap) |
| 13 | 14 | 82857174 | 82857176 | 2 | UNKNOWN (无header时间戳证据) | 同一活跃时间窗口聚集 (Burst) |
| 14 | 16 | 82857176 | 82857181 | 5 | UNKNOWN (无header时间戳证据) | 同一活跃时间窗口聚集 (Burst) |

> **核心原理与判据澄清**：
> 1. **相邻 q1/q2 同 plan 正模拟的局限性**：证明同一价差在被观察到的单次事件中至少持续了 2 个块末状态（衰减较慢）。如果在 q+1 执行成功，池子状态改变，q+2 无法重复执行同一 plan。这是平行的两选一假设，不是两次收益；且两块中间并未监控对手交易，绝不证明两块期间持续可吃或无竞争。
> 2. **跨候选采样间未覆盖**：seq 7 到 seq 13 存在长达 11725 个块的断层，物理时间因缺少 header 时间戳为 UNKNOWN（严禁私自假设 1s/block 折算为 3.25h）。在此期间，影子引擎未捕获 candidate，并不代表链上处于“无人区”，而是由于采样条件未触发或未运行。未见绝不等于无人。

---

## 3. SCOPE 2: Top 3-5 候选深度画像与双窗口解耦台账

### 3.1 历史 20h Basis 观察窗口 (19.999837h) 指标台账

| 目标编号 | 角色属性 | 历史 basis 观察 n | basis 窗口分母 (h) | 历史 basis 频次 (/h) | 共享池历史对手频次 (tx / unique from) | basis 退化状态 |
|---|---|---|---|---|---|---|
| TARGET_01_CALIBRATION_USDG_WETH_V4_V3 | baseline_calibration | 0 | 19.999837 | 0.0 | 817 / 222 | DEGENERATE |
| TARGET_02_CALIBRATION_USDG_83A49B_V4_V3 | baseline_calibration | 41 | 19.999837 | 2.050017 | 41 / 30 | NORMAL |
| TARGET_03_EXPLORATION_9B2357_V3_V3 | low_observed_competition_exploration | typedUnknown: NOT_SAMPLED_IN_BASIS | 19.999837 | UNKNOWN | UNKNOWN / UNKNOWN | DEGENERATE |
| TARGET_04_EXPLORATION_238E40_V4_V4 | low_observed_competition_exploration | typedUnknown: NOT_SAMPLED_IN_BASIS | 19.999837 | UNKNOWN | UNKNOWN / UNKNOWN | DEGENERATE |
| TARGET_05_DIAGNOSTIC_CAND_21_52E65B_E16348 | endpoint_selected_diagnostic | 14 | 19.999837 | 0.700006 | 2171 / 556 | NORMAL |

### 3.2 T018 采样模拟窗口指标台账（与 Basis 彻底分离，严禁交叉混算）

| 目标编号 | 模拟事件数 n | 模拟起止可证状态 | 模拟频次 (/h) | 模拟毛利均值 (USD) | 来源记录 ID | sim 退化状态 | 对手成本可证状态 |
|---|---|---|---|---|---|---|---|
| TARGET_01_CALIBRATION_USDG_WETH_V4_V3 | 3 | 缺失封闭footer(分母UNKNOWN) | UNKNOWN | 0.2533 | fillsim_line_33,fillsim_line_35,fillsim_line_37 | DEGENERATE | PROOF_UNAVAILABLE |
| TARGET_02_CALIBRATION_USDG_83A49B_V4_V3 | 2 | 缺失封闭footer(分母UNKNOWN) | UNKNOWN | 0.9444 | fillsim_line_121,fillsim_line_123 | DEGENERATE | PROOF_UNAVAILABLE |
| TARGET_03_EXPLORATION_9B2357_V3_V3 | 0 | 缺失封闭footer(分母UNKNOWN) | UNKNOWN | UNKNOWN | NONE | DEGENERATE | PROOF_UNAVAILABLE |
| TARGET_04_EXPLORATION_238E40_V4_V4 | 0 | 缺失封闭footer(分母UNKNOWN) | UNKNOWN | UNKNOWN | NONE | DEGENERATE | PROOF_UNAVAILABLE |
| TARGET_05_DIAGNOSTIC_CAND_21_52E65B_E16348 | 0 | 缺失封闭footer(分母UNKNOWN) | UNKNOWN | UNKNOWN | NONE | DEGENERATE | PROOF_UNAVAILABLE |

> **双窗口与退化核心说明**：
> - **分子分母严格同窗**：TARGET_01 历史 basis 中精确池组出现 0 次 (0.00/h)，T018 模拟出现 3 次；TARGET_02 历史 basis 出现 41 次 (2.05/h)，T018 模拟出现 2 次。两窗口分母绝不互用。
> - **退化严格按 n<5 评判**：TARGET_01 的 sim n=3 判定为 `DEGENERATE`，不得作为非退化机会证据；TARGET_02 的 sim n=2 判定为 `DEGENERATE`，其 basis n=41 判定为 `NORMAL`。每类分开判定，不混入总裁决。
> - **真实 gas / tax 与执行能力**：来源不足者统一标为 `typedUnknown`，严禁假设为 0 或宣称全有 metadata。

---

## 4. SCOPE 3: 可执行影子验证注册表与参数锁定闭包

所有候选已在 `targets.json` 中完成输入参数、观察字段与成功/失败判据的严格闭包：

1. **正式 A/B 影子验证冻结范围 (Formal A/B Frozen Parameters)**：
   - 严格仅锁定 T018 输入的既有参数（amountIn、minProfit、direction、gasLimit 等）；
   - 三档设计（25%/100%/150%）仅作为额外诊断建议 (`extra_diagnostic_recommendations`)，不纳入正式 A/B 冻结范围。
2. **具体观测字段**：
   - `eth_call_returned`: 执行状态布尔值；
   - `realized_profit_quote_raw`: 原生代币利润；
   - `normalized_gross_usd`: 折算毛利；
   - `trace_root_ok`: 状态跟踪根状态；
   - `elapsed_ms`: 模拟往返时延。
3. **动态判据拼装逻辑**：
   - 成功判定：`eth_call_returned == true` 且 `realized_profit >= min_profit`；
   - 失败判定：调用 revert 或 `realized_profit < min_profit`；
   - 退化排除：当有效测试样本数 `n < 5` 时，强制标记 `DEGENERATE`，不计入全网扩张收益总决。
4. **与旧 32+ 猜想的边界划分**：
   - 旧猜想包含大量未经元数据过滤的假设性代币对，本清单严格收敛至具名双池、具备已知元数据/税快照的 5 条具体物理拓扑，杜绝无边界泛统计。

---

## 5. SCOPE 4: 守恒性与反例测试结果

自动化测试套件 `tests/test_t008_refresh.py` 已经完整运行，涵盖以下核心测试点：
1. **数据守恒测试**：16 原始事件 = 2 legacy + 14 block-final，7 个 q1 候选聚类为 4 条精确物理路线；
2. **q1/q2 互斥性反例测试**：断言 q1 与 q2 双计相加为非法逻辑，强制互斥；
3. **双窗口禁止交叉计频反例测试**：断言将 T018 分子除以历史 basis 分母属于非法逻辑，必须被捕获并拒绝；
4. **禁止 1s/block 假设反例测试**：断言在缺少区块头真实时间戳证据时，必须输出 UNKNOWN，禁止伪造 3.25h；
5. **退化独立发现与纠正测试**：断言 sim n=3 必须识别为 DEGENERATE，basis 与 sim 独立退化分析；
6. **typedUnknown 显式类型化缺失测试**：断言缺失元数据项标注为 typedUnknown，禁止假定全有 metadata；
7. **动态结论拼装测试**：断言所有结论句由判据变量动态生成，随数据翻转，无硬编码赞美词。
