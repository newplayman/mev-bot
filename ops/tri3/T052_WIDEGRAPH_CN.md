# T052 广义拓扑机会全图盘点与结构暴露普查报告

## 1. 任务背景与核心准则

本普查基于真实静态元数据输入，构建全量 3413 池条件图谱（Wide-Graph Topology），对标已有的 1080 池聚焦观察列表（Focus Watchlist），识别跨交易场所多池结构、无聚焦保护的普通双池对、代币三角形（Currency Rings）与池子三腿环路（Pool Cycles），并对标 T022（55 历史现金池）与 T047（37 独立三腿现金环）进行历史拓扑结构暴露标注。

### 规则与判据约束执行说明
1. **禁止写死静态结论**：所有结论性字段均由判据变量实时计算并拼装（例如基于 `conflicts_count == 0` 输出 `ZERO_CONFLICTS_VERIFIED`）。结论为负或拓扑存在缺口属于客观事实，不作粉饰。
2. **禁止形容词替代计算**：所有比较均提供明确数值与差值（例如全图 3413 池 vs 聚焦 1080 池，数值差值为 2333，扩张比率为 3.1602；T022 覆盖 55 vs 48，差值为 7）。无法换算收益时明确标注“无法折算为执行收益，原因为缺乏链上瞬时状态与深度”。
3. **判据退化自检**：设定最小统计样本阈值 $n < 5$ 或分母为 0 时显式标记 `DEGENERATE` 并排除出总判决。本普查中各主分类样本量均在有效统计区间内（$n \ge 37$）。

---

## 2. 真实输入来源与完整性验证 (Source Evidence & Integrity)

| 输入对象 | 文件路径 | SHA256 哈希值 | 池子记录数 | 校验状态 |
| :--- | :--- | :--- | :--- | :--- |
| **Formal Inputs** (Line 3 Watchlist) | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl` | `60a731a11c27353765ef7644ea5181cadbba0b7ae5fd912c2b34c1909ac816bb` | 3,023 | 格式合规 |
| **Focus Watchlist** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json` | `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f` | 1,080 | 格式合规 |
| **T022 Strictcash** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T022_poolfootprint/T022_poolfootprint_primary.json` | `905441d4ee09b9f5eef1a99564619b0bbdbbc9e05f0393f9c6d36e2f1dbcebb4` | 55 (Unique) | 已加载 |
| **T047 Strictcash** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T047_primary_independent.json` | `8c148ae8e453982df438340d024614e59f4d7b7ca022c0da467268d83935db5a` | 146 (37 Tri) | 已加载 |

### 数据合并与去重统计
- **Formal 独有池数**：2,333
- **Focus 独有池数**：390
- **双源交集池数**：690
- **全量并集池数 (Union Total)**：3,413
- **差值计算**：$3,413 - 1,080 = 2,333$（全图池子规模为聚焦表的 3.1602 倍）
- **冲突检测结果**：
  - 代币冲突 (Token Conflict)：0 处
  - 元数据冲突 (Metadata Conflict)：0 处
  - 非法池子 ID 或非法代币地址：0 处

---

## 3. 池类型、代币属性与费率结构分析

### 3.1 池标识与类型
- **20 字节地址池 (Uniswap V2 / V3 及兼容协议)**：803 个
- **32 字节 Pool ID (Uniswap V4)**：2,610 个
- **Hooks 挂载分布**：
  - 挂载 Hook 池（hooks 字段非零地址）：164 个
  - 无 Hook 普通池（plain pools）：3,249 个

### 3.2 代币节点与原生代币处理
- **全图独立代币节点总数**：572 个
- **原生货币零地址 (`0x0000000000000000000000000000000000000000`)**：
  - 严格视为有效结算货币（Native Currency），非用户钱包地址，不施加任何 ERC20 规范假设。
  - 关联资金池数量：744 个（全部作为 token0 出现在 V4 池中）。

### 3.3 费用单位与有效性
- **费率单位说明**：元数据中 `fee` 字段存储单位为 **pips**（1 bip = 100 pips；如 500 代表 500 pips 即 5 bps / 0.05%）。
- **Null 费用标记**：全量 3,413 个池中缺失 fee 字段的数量为 0，有效费率均显式给定。

---

## 4. 配对拓扑与 Focus 外部多池识别 (Token Pair Groups)

全图共包含 **947 个唯一无序代币对**。

### 4.1 多池与跨协议分布
- **单一池代币对**：302 对 (31.89%)
- **多池代币对 ($\ge 2$ 个池)**：645 对 (68.11%)
- **恰好 2 个池代币对**：235 对 (24.82%)
- **跨交易场所对 (Cross-Venue Pairs)**：423 对 (44.67%)
- **多费率档对 (Multi-Fee-Tier Pairs)**：542 对 (57.23%)
- **Hook 混杂对**：混合包含 Hook 与 Plain 池的代币对 111 对；纯 Hook 对 12 对；纯 Plain 对 824 对。

### 4.2 Focus 观察列表外部的普通双池对 (Outside Focus Counts)
- **聚焦表 (Focus 1080) 覆盖代币对数**：539 对
- **全图存在但聚焦表完全未包含的代币对数**：408 对
- **在聚焦表外部存在多池竞争 ($\ge 2$ 池) 的代币对数**：**317 对**
- **在聚焦表外部恰好有 2 个池的普通双池代币对数**：**145 对**
- **差值与比例**：全图 645 个多池对中，有 317 对不在聚焦观察列表中，差值比例为 $317 / 645 = 49.15\%$。这表明当前聚焦观察列表仅覆盖了 50.85% 的多池套利配对，存在显著的配对遗漏。

> [!WARNING]
> **拓扑免责声明（非利润证明）**：
> 拓扑中的多池同代币对仅证明静态元数据中存在多个兑换池，无法由此推导出即时报价（Spot Quote）、名义深度（Notional Depth）、滑点或套利利润率（Margin / Profit = UNKNOWN）。

---

## 5. 代币三角形与池子环路确定性枚举

### 5.1 环路统计指标

| 环路类型 | 统计口径 | 精确数量 | 采样上限与截断状态 |
| :--- | :--- | :--- | :--- |
| **代币三角形 (Currency Rings)** | 无向三元组 ($T_A < T_B < T_C$) | **493** | 完全枚举，无截断 |
| **有向代币环 (Directed Currency Rings)** | 规范旋转归一化 ($A \to B \to C$) | **986** | 完全枚举，无截断 |
| **池子三腿组合 (Pool Cycles - Unordered)** | 边上池子乘积之和 $\sum \|E_{AB}\| \cdot \|E_{BC}\| \cdot \|E_{CA}\|$ | **263,189** | 精确计数 263,189，样本采样上限 500 (`is_truncated=True`) |
| **有向池子环路 (Pool Cycles - Directed)** | 双向可达组合数 | **526,378** | 精确计数 526,378，样本采样上限 500 (`is_truncated=True`) |

### 5.2 确定性有界采样与截断规范
- 为防止四次幂爆炸与无界输出，对池子环路设置了确定性有限采样上限 `sample_cap = 500`。
- 实际采样输出池子组合数：500 组。
- 截断标记显式记录为：`is_truncated = True`。
- **计数守恒原则**：总环路数 263,189 是基于全图各边池子重数的精确笛卡尔积累加，**绝对禁止线性外推**。

---

## 6. 历史 Strictcash 结构重合度与暴露标注 (Historical Structural Exposure)

对标历史实际捕获记录（T022 与 T047），评估历史套利交易在本次 3413 池广义图中的拓扑存在性：

### 6.1 T022 历史现金池 (55 Cash Pools) 对标
- **T022 独立现金池总数**：55
- **Wide-Graph 全图覆盖数**：55 / 55 (100.00%)
- **Focus Watchlist 覆盖数**：48 / 55 (87.27%)
- **数值差值**：$55 - 48 = 7$ 个历史套利池存在于全图中，但在聚焦观察列表中缺失（缺失率 12.73%）。

### 6.2 T047 独立现金环 (37 3-Leg Cash Rings) 对标
在 T047 的 146 笔历史现金记录中，共有 37 笔属于三腿环路结构（Exact=9, Rotation=3, Reverse=2, Absent_poolset=23）：
- **Wide-Graph 全图代币边覆盖**：37 / 37 (100.00%)
- **Focus Watchlist 代币边覆盖**：37 / 37 (100.00%)
- **结构暴露解读**：
  - 虽然代币环的三条边在 Focus 和 Wide-Graph 中均可连通，但在历史 T047 普查中，有 23 笔交易因当时池子元数据缺失被标记为 `absent_poolset`。
  - 在 Wide-Graph 的 3413 池中，由于引入了更宽泛的 V4 与 V2/V3 池子，这些代币环具备了更多的池子重数选择。
  - **无法折算为执行收益**：由于缺乏当时区块的瞬时流动性储备、Hook 动态手续费率以及调用者准入机制，历史结构重叠仅作为拓扑连通性证据，无法折算为实际执行美元收益（no execution $/h claim）。

---

## 7. 判据退化检查与结论汇总

### 7.1 退化检测表
- **全量池合并队列**：$n = 3,413 \ge 5$，状态为 NORMAL。
- **代币三角形队列**：$n = 493 \ge 5$，状态为 NORMAL。
- **池子环路队列**：$n = 263,189 \ge 5$，状态为 NORMAL。
- **T022 重叠池队列**：$n = 55 \ge 5$，状态为 NORMAL。
- **T047 三腿环队列**：$n = 37 \ge 5$，状态为 NORMAL。
- 综合判定：**无 DEGENERATE 退化项混入裁决**。

### 7.2 动态生成裁决 (Dynamic Assembled Verdicts)
```json
{
  "merge_status": "ZERO_CONFLICTS_VERIFIED (conflicts=0, invalid=0, total=3413)",
  "graph_expansion": "union_total=3413 vs focus_total=1080, diff=2333",
  "outside_focus_samepair": "exact_2_pools_outside=145, ge_2_pools_outside=317, total_pairs=947",
  "enumeration": "rings=493, exact_pool_cycles=263189, sample_cap=500, is_truncated=True",
  "t022_verdict": "t022_in_union=55/55, in_focus=48/55, diff=7",
  "t047_verdict": "t047_tri_cases=37, bucket_counts={'absent_poolset': 23, 'rotation': 3, 'exact': 9, 'reverse': 2}",
  "negative_and_neutral_disclaimer": "TOPOLOGY_ONLY_NOT_PNL: All edges and cycles represent static pool metadata existence. Spot quote validity, liquidity depth, hook dynamic fee, caller accessibility, and execution profit are UNKNOWN and cannot be claimed from topology alone."
}
```

### 7.3 全链覆盖局限性
本项普查的所有分析严格限定于给定的数据快照窗口（`formal-inputs.jsonl` 中的 3,023 池与 `tri3_focus_watchlist.json` 中的 1,080 池）。全链实际存量及新增资金池总量仍为 **UNKNOWN**，本工具不作为链上实时池状态认证器。
