# T058 源码记录选择机制与区块级审查账本审计报告 (T058 Source Recording Selection Mechanism & Block Censoring Ledger)

> **审计执行规范**：纯前台执行（FOREGROUND ONLY）、严格只读/无外部网络与 RPC、严禁删除任何文件；所有结论由判据变量与数值计算动态装配（可随数据翻转）；严禁使用形容词替代计算（必须附带确切数值与差值，无法折算则明确说明原因）；判据退化显式标记为 `DEGENERATE` 并排除出总判；**明确声明：结论为负是基于证据的客观事实，不予粉饰**。

---

## 1. 审计背景与核心定位 (Context & Core Hypothesis)

本审计报告（T058）独立于 T025（简单三阶段计数）、T028（RPC 账本与时延基准）及 T050（时间窗口不相交验证），立足于**源码级记录选择机制（Recording Selection Mechanism）**与**区块级审查账本（Block-Level Censoring Ledger）**的第一性原理。

### 核心假说与机制定义
在三角套利（rh-tri）运行期内，观测到的记录产出受到四重确定性源码约束的漏斗式审查：
1. **拓扑约束**：`build_token_graph` 仅保留按交易量排序的前 3 个池（`top_k = 3`）；`enumerate_cycles` 对中间代币候选仅保留前 3 个（`max_z = 3`）；每池候选环上限为 12（`DEFAULT_MAX_CYCLES_PER_POOL = 12`）。
2. **时间预算审查**：每块分配 2,000 微秒（`DEFAULT_TIME_BUDGET_US = 2000`，即 2ms）硬截止时间。一旦循环中检测到 `Instant::now() >= deadline`，立即 `break` 退出。
3. **容量截断审查**：每块最大写入 50 条决策（`DEFAULT_MAX_RECORDS_PER_BLOCK = 50`）。超出部分按 `net_usd` 降序截断，多余记录累加至 `records_truncated`。
4. **写入与去重语义**：单池候选环由 `BTreeSet<Cycle>` 字典序去重；但同一区块内由不同触发池（`touched_pools`）触达的相同物理环**未作块内去重**，直接追加输出。

```mermaid
flowchart TD
    subgraph S1 ["1. 拓扑与枚举 (Top-3 & Cap-12)"]
        P["Touched Pools"] --> G["TokenGraph (top_k=3)"]
        G --> E["enumerate_cycles (max_z=3, max=12)"]
        E --> C_ENUM["cycles_enumerated += cycles.len()"]
    end
    subgraph S2 ["2. 时间预算硬审查 (2ms Budget)"]
        C_ENUM --> T_CHK{"Instant::now() >= deadline?"}
        T_CHK -- "是 (Timeout)" --> B_HIT["budget_truncated_blocks += 1\nbreak 终止当前池与后续池"]
        T_CHK -- "否" --> Q["Local State & Sizing Quote"]
    end
    subgraph S3 ["3. 单块排序与容量截断 (Cap-50)"]
        Q --> S["sort_by net_usd 降序 (Some 前, None 后)"]
        S --> CAP_CHK{"records.len() > 50?"}
        CAP_CHK -- "是" --> TRUNC["records_truncated += excess\ntruncate(50)"]
        CAP_CHK -- "否" --> KEEP["保留全部记录"]
    end
    subgraph S4 ["4. 决策输出 (Decisions Writer)"]
        TRUNC --> W["writer.write_all(jsonl)"]
        KEEP --> W
        W --> D_PROD["total_decisions_produced += len"]
    end
```

---

## 2. 证据源清单与 SHA256 校验和 (Evidence Manifest)

本次审计的所有输入数据源均在本地计算 SHA256 校验和及文件长度，未进行任何外部网络请求：

| 证据输入文件 | 规范路径 | SHA256 校验和 | 文件大小 (Bytes) | 来源与角色说明 |
| :--- | :--- | :--- | :--- | :--- |
| `tri_runner.rs` | `.../T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | 17,535 | 三角套利运行器源码，定义预算、Cap与排序机制 |
| `cycle.rs` | 提取自 `.../T051_build_inputs/source_snapshot.tar` | `829aebfaefdcbe51b8a4f009f5fa453724c9c1b3ee6028a36d9428ea56f08ca7` | 11,273 | 环枚举源码，定义 `max_z = 3` 与每池 12 环截断 |
| `graph.rs` | 提取自 `.../T051_build_inputs/source_snapshot.tar` | `b99e74ce9550e68be9c20a169b5c3917d2a5cf388ea7b42551a37c4e511ebfba` | 8,922 | 代币图构建源码，定义 `top_k = 3` 池交易量排序 |
| `T025_run4_tri_decisions.jsonl` | `.../T025_run4_tri_decisions.jsonl` | `2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df` | 47,913,689 | Run4 产出的全量 56,354 条三角决策记录 |
| `T018_run4_final_metrics.json` | `.../T018_run4_final_metrics.json` | `2db25b01162b4f7f69631c2db4c9199f8212e2c1f86cadea28d25dbaa6b6e344` | 33,622 | Run4 运行期最终指标，提供 70,348 枚举计数基准 |
| `T025_primary_independent.json` | `.../T025_primary_independent.json` | `8379c3ba45d475ef9c80d467975fca0ee1d6c813ce82046ca9f665a5e305e589` | 3,124 | T025 独立状态原因分类基准 |

---

## 3. 源码约束参数与审查机制剖析 (Source Constraints Analysis)

经对 `tri_runner.rs`、`cycle.rs` 和 `graph.rs` 源码交叉提取，系统确立如下刚性约束：

1. **每池枚举上限 (`DEFAULT_MAX_CYCLES_PER_POOL = 12`)**：
   在 `rh_tri::cycle::enumerate_cycles` 中，`collected` 是一个 `BTreeSet<Cycle>`。在按 `(pools, tokens, zero_for_one)` 字典序去重后，执行 `.into_iter().take(max_cycles).collect()`，严格截取最多 12 个候选环。
2. **中间代币拓扑截断 (`max_z = 3`)**：
   在 `enumerate_cycles` 中，中间代币 $Y$ 按照相连两边的最大交易量之和（`score = vol_xy + vol_yb`）降序排序，仅保留前 3 个候选代币。
3. **图边池数截断 (`top_k = 3`)**：
   在 `rh_tri::graph::build_token_graph` 中，每个无序代币对仅保留按交易量降序排列的前 3 个流动性池（多余池计入 `excluded_volume_cap`）。
4. **单块时间预算 (`DEFAULT_TIME_BUDGET_US = 2000`)**：
   在 `on_block_end` 入口记录 `block_start`，截止时间 `deadline = block_start + 2000us`。在遍历 `touched_pools` 和内层遍历 `cycles` 以及调用 `best_size_with_deadline` 时均检查 `Instant::now() >= deadline`。若超时，设置 `budget_hit = true` 并直接 `break`，累加 `stats.budget_truncated_blocks += 1`。
5. **单块记录上限 (`DEFAULT_MAX_RECORDS_PER_BLOCK = 50`) 与排序机制**：
   收集本块所有决策记录后，执行 `block_records.sort_by`：按 `net_usd` 降序排列（`Some(va)` 优于 `Some(vb)`；`Some` 优于 `None`；`None` 之间等价）。随后执行 `if block_records.len() > 50`，超额部分累加至 `stats.records_truncated` 并直接截断为前 50 条。
6. **写入错误与 `record_all` 语义**：
   - `writer.write_all(...)` 遇 I/O 错误直接通过 `?` 向上抛出（中断 `on_block_end`），源码内无独立写入重试或错误计数器。
   - `record_all` 属于 `Pipeline` 影子重放中对额外估算的速率限制（500 笔/秒），与三角套利决策写入器互为独立模块；除上述事实外，源码外的其它外部语义标定为 `UNKNOWN`。

---

## 4. 真实运行数据与跨计数器审查对账 (Counter Mapping & Census Ledger)

### 4.1 核心计数器与非直接损失比对账
在 Run4 运行期指标与实际决策记录中，存在核心数据差异：
- **枚举环计数 (`cycles_enumerated`)** = `70,348`
- **实际产出决策记录 (`total_decisions_produced`)** = `56,354` 行
- **两数值差值** = `13,994` (70,348 - 56,354)
- **Cap 50 截断记录数 (`records_truncated`)** = `0`
- **时间预算截断块数 (`budget_truncated_blocks`)** = `2,596`
- **总处理块数 (`blocks`)** = `7,199` 块（产生决策记录的唯一定位区块数为 `4,543` 块，无决策产出区块数 = `2,656` 块）

> [!IMPORTANT]
> **70,348 cycles vs 56,354 rows 绝非直接记录损失比（NOT direct loss ratio）**：
> 1. `cycles_enumerated` 是在 `enumerate_cycles` 返回后立即按批次累加（`+= cycles.len()`，一次累加多达 12 环）；
> 2. 当某池在第 2 环评估时遭遇 2ms 预算超时（`budget_hit`），循环直接 `break`，导致该批次剩余环及该块后续 `touched_pools` **根本未进入决策记录列表**；
> 3. `records_truncated = 0` 铁证证明：**没有一条记录是因为单块超过 50 条 Cap 限制而被丢弃**；全部 13,994 条差额均由 2,596 个区块中 2ms 预算超时提前跳出（Break）引起。

### 4.2 区块级决策记录数分布 (Distribution of Records per Block)

经对 56,354 行真实决策记录的严格非布尔整数区块独立核算：
- **严格非布尔整数区块校验**：有效记录 `56,354 / 56,354`（占比 `100.00%`），非法或非整数记录 `0`。
- **唯一定位区块数**：`4,543` 块。
- **单块记录数统计**：
  - 最小值：`1` 条/块
  - 最大值：`48` 条/块（**未达 50 条上限，差值 = 2 条**）
  - 中位数 (P50)：`12` 条/块
  - P90 分位数：`12` 条/块
  - P99 分位数：`24` 条/块
  - 算术均值：`12.4046` 条/块
- **达上限块数 (`records == 50`)**：`0` 块
- **超上限块数 (`records > 50`)**：`0` 块

### 4.3 块内重复环比对：原始记录 vs 去重环 (Distinct Records vs Deduplication)

由于引擎在单块内遍历所有触达池（`for pool_str in touched_pools`），不同池可能包含相同的代币对并独立枚举出相同的三角环：
- **总产出记录数（原始决策记录）**：`56,354` 行
- **块内去重后的唯一定位 (block, cycle) 组合数**：`56,131` 组
- **块内重复记录数**：`223` 行（占比 `0.003957`，约 0.40%）
- **结论**：引擎源码采取保留全部触达记录（Distinct Records）策略，未在块内做后处理去重，223 行重复记录忠实反映了同一区块内多池并发触发的实际状态。

### 4.4 状态枚举与毛利-净利算术连贯性检验

对全量 56,354 行记录的状态枚举与数学算术进行独立审查：
- **状态枚举统计**：
  - `COMPLETE`（完整评估）：`1,144` 行
  - `INCOMPLETE`（状态不完整）：`55,210` 行
  - `UNKNOWN`（无效或字段矛盾）：`0` 行
- **毛利与净利算术连贯性**：
  - 已检验 Complete 记录数：`1,144` 行
  - 算术矛盾记录数（`net_usd > gross_usd`，即负 gas 悖论）：`0` 行
  - 连贯记录数：`1,144 / 1,144`（`100.00%`），所有评估记录均严格满足 $\text{gross\_usd} \ge \text{net\_usd}$。
- **已完成记录净利分布**：
  - 评估样本数：`1,144`
  - 净利范围：`[-0.037434, -0.030683]` USD
  - 中位数：`-0.036717` USD
  - 正收益记录数：`0` 笔
  - 零收益记录数：`0` 笔
  - 负收益记录数：`1,144` 笔（因无套利价差下扣除 712,251 gas 估算成本）

---

## 5. 偏差量化与不可知性披露 (Bias & Disclosures)

根据审计规则，对无法由数据证实的盲区作显式边界披露：

1. **Cap 50 排序偏差（Ordering Bias）**：
   - 机制设计：当单块候选超过 50 条时，引擎按 `net_usd` 降序截断，优先牺牲未完成状态（`net_usd = None`）和低净利记录。
   - 真实表现：在 Run4 中，最大单块记录数为 48（差值 2），达标块数为 0，因此 **Cap 50 在 Run4 中未对数据产生截断审查偏差**。
2. **行级超时披露缺失（Budget-Hit Non-Serialization）**：
   - `TriDecisionRecord` 结构体中**未序列化** `budget_hit` 字段。
   - 因此，在单行决策级别，某条记录所属区块是否遭遇超时在数据层为 **`UNKNOWN`**（仅能通过全局指标得知有 2,596 个区块遭遇超时）。
3. **未记录与被审查群体收益分布不可知性（Unrecorded Population Net Profit）**：
   - 13,994 个枚举后未入账的环，以及在 2,596 个超时块中根本未能枚举的候选环，均未经过本地状态求解与报价（`best_size_with_deadline` 未被调用）。
   - 其真实收益分布在数学上为 **`UNKNOWN`（绝对禁止粗暴假定为 0）**。

---

## 6. 单元测试与变异翻转验证 (Tests & Flipping Verification)

通过编写并在前台执行 `test_t058_recordselection.py`，8 项测试全部通过：

```
test_t058_recordselection.py::test_strict_non_bool_block PASSED          [ 12%]
test_t058_recordselection.py::test_state_enum_and_gross_arithmetic_coherence PASSED [ 25%]
test_t058_recordselection.py::test_source_constraints_extraction PASSED  [ 37%]
test_t058_recordselection.py::test_mutate_cap_flips_selection_and_conservation PASSED [ 50%]
test_t058_recordselection.py::test_mutate_timebudget_flips_cycle_evaluation PASSED [ 62%]
test_t058_recordselection.py::test_deduplication_within_block_distinction PASSED [ 75%]
test_t058_recordselection.py::test_dynamic_verdict_flipping PASSED       [ 87%]
test_t058_recordselection.py::test_degenerate_detection PASSED           [100%]
============================== 8 passed in 0.02s ===============================
```

### 守恒性与机制翻转证明
- **变异 Cap 翻转测试**：设置 20 个候选记录，在 Cap=50 时保留 20 条，截断 0 条；变异 Cap=5 时保留 5 条（最高净利者），截断 15 条。入选数（5）+ 截断数（15）= 候选总数（20），严格证明**守恒性成立**。
- **变异时间预算翻转测试**：设置单环评估 100us，在 2,000us 预算下 10 环全部完成；变异为 350us 紧俏预算时，仅评估 4 环即触发超时 break，翻转了审查结果。
- **退化判定测试**：空输入或分母为 0 时显式抛出 `DEGENERATE`，杜绝伪阳性结论。

---

## 7. 动态拼装裁决总表 (Dynamic Verdicts Summary)

本报告所有裁决句子均由代码根据实际计算变量拼装生成：
1. **严格非布尔整数区块校验**：有效行数=56,354/56,354（占比 1.000000），非法或非整数行数=0（差值=0）。
2. **单块记录数上限判定**：实际最大单块记录数=48，低于 Cap 50 阈值（差值=2），达上限块数=0，超上限块数=0。Cap 50 排序截断机制在 Run4 中未触发实际数据裁切。
3. **跨计数器审查对账**：枚举环数=70,348 vs 产出决策数=56,354，差值=13,994。其中 Cap 截断记录数=0（非主要差值因），时间预算截断块数=2,596。证实两者非直接损失比率，而是超时提前终止（Break）导致的未展开差额。
4. **毛利与净利算术连贯性检验**：已检验 Complete 记录=1,144，算术矛盾记录=0。所有评估记录满足 gross_usd >= net_usd（差值非负，因 gas_cost >= 0）。
5. **块内环去重比对**：总产出记录=56,354，块内唯一定位环数=56,131，跨池重复记录=223（占比 0.003957）。证实引擎对不同 touched_pools 触发的相同环采取保留全部（Distinct Records）而非块内去重策略。
6. **未记录与被审查群体收益判定**：因 13,994 个枚举未入账环及 2,596 个超时截断块的未评估候选环从未执行本地定价与规模求解，其收益分布数学上为 UNKNOWN（禁止假定为 0）。
