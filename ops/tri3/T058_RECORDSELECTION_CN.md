# T058 源码记录选择机制与区块级审查账本审计报告 (T058 Source Recording Selection Mechanism & Block Censoring Ledger)

> **审计执行规范**：纯前台执行（FOREGROUND ONLY）、严格只读/无外部网络与 RPC、严禁删除任何文件；所有结论由判据变量与数值计算动态装配（可随数据翻转）；严禁使用形容词替代计算（必须附带确切数值与差值，无法折算则明确说明原因）；判据退化显式标记为 `DEGENERATE` 并排除出总判；**明确声明：结论为负是基于证据的客观事实，不予粉饰**。

---

## 1. 审计背景与核心定位 (Context & Core Hypothesis)

本审计报告（T058）独立于 T025（简单三阶段计数）、T028（RPC 账本与时延基准）及 T050（时间窗口不相交验证），立足于**源码级记录选择机制（Recording Selection Mechanism）**与**区块级审查账本（Block-Level Censoring Ledger）**的第一性原理。

### 核心机制与审查漏斗定义
在三角套利（rh-tri）运行期内，观测到的记录产出受到源码约束控制流的审查：
1. **拓扑与枚举约束**：
   - 代币图构建 (`rh_tri/src/graph.rs`): 每个代币对仅保留按交易量排序的前 3 个流动性池（`top_k = 3`）。
   - 环枚举 (`rh_tri/src/cycle.rs`): 候选环由结构体 `Cycle { pools: [PoolId; 3], tokens: [[u8; 20]; 4], zero_for_one: [bool; 3] }` 严格定义。单池内通过 `BTreeSet<Cycle>` 字典序去重，并严格截取最多 12 个候选环（`DEFAULT_MAX_CYCLES_PER_POOL = 12`）。
2. **时间预算硬审查**：
   - 源码逻辑 (`tri_runner.rs`): 每块设定 2,000 微秒（`DEFAULT_TIME_BUDGET_US = 2000`）硬截止时间。在遍历池及环评估循环中检测到 `Instant::now() >= deadline` 即触发 `break`，累加 `stats.budget_truncated_blocks += 1`。
3. **单块容量截断审查**：
   - 源码逻辑 (`tri_runner.rs`): 默认上限为 50 条记录（`DEFAULT_MAX_RECORDS_PER_BLOCK = 50`）。决策记录按 `net_usd` 降序排序后截断至 50 条，溢出记录累加至 `stats.records_truncated`。
4. **去重与写入语义**：
   - 环内与跨池：单池内通过 `BTreeSet<Cycle>` 保证字典序去重；但同一区块内不同触达池（`touched_pools`）触达的完全有向环**未作块内去重**，直接追加保存。
   - 写入与错误：`writer.write_all(...)` 遇 I/O 错误直接通过 `?` 冒泡抛出，无独立重试计数器。
   - 外部参数：源码外的 `record_all` 参数语义在当前源码中无确定实现证明，客观标定为 `UNKNOWN`，不作臆测。

```mermaid
flowchart TD
    subgraph S1 ["1. 拓扑与枚举 (Top-3 & Cap-12)"]
        P["Touched Pools"] --> G["TokenGraph (top_k=3)"]
        G --> E["enumerate_cycles (BTreeSet & take 12)"]
        E --> C_ENUM["cycles_enumerated += cycles.len()"]
    end
    subgraph S2 ["2. 时间预算控制流 (2000us)"]
        C_ENUM --> T_CHK{"Instant::now() >= deadline?"}
        T_CHK -- "是 (Timeout)" --> B_HIT["budget_truncated_blocks += 1\nbreak 终止当前池与后续池"]
        T_CHK -- "否" --> Q["Local State & Sizing Quote"]
    end
    subgraph S3 ["3. 单块排序与容量截断 (Cap-50)"]
        Q --> S["sort_by net_usd 降序 (有效数值前, 无效后)"]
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

| 证据输入文件 | 规范路径 / 容器内路径 | SHA256 校验和 | 来源与角色说明 |
| :--- | :--- | :--- | :--- |
| `tri_runner.rs` | `.../T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | 运行器源码：定义时间预算、Cap 与排序截断控制流 |
| `cycle.rs` | `source_snapshot.tar:rh_tri/src/cycle.rs` | `507b08929d095d9a8ecfd7f30c4fc93d17d30377ceb2b3c5a689743092e99810` | 环枚举源码：定义 Cycle 结构与 BTreeSet 字典序去重 |
| `graph.rs` | `source_snapshot.tar:rh_tri/src/graph.rs` | `5cc82097f6f0c20487ffd3ef39c0010692950caa99fef250576fdf890fa18259` | 代币图源码：定义 top_k 邻居与池交易量过滤 |
| `T025_run4_tri_decisions.jsonl` | `.../T025_run4_tri_decisions.jsonl` | `2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df` | Run4 实际产出的 56,354 条三角决策记录 |
| `T018_run4_final_metrics.json` | `.../T018_run4_final_metrics.json` | `2db25b01162b4f7f69631c2db4c9199f8212e2c1f86cadea28d25dbaa6b6e344` | Run4 运行期指标：提供 70,348 枚举及 2,596 超时截断基准 |
| `T058_primary_block_counts.json` | `.../T058_primary_block_counts.json` | `75a7c2e3914a1e9447b9ffdfa824da6e37fe51eafe737c7ee6e7920dc7381cf1` | Primary 独立区块与有向环去重计数基准文件 |

---

## 3. 源码锚点与运行期配置默认值对照 (Source Anchors vs Runtime Defaults)

严格区分**源码锚点（Exact Source Anchors）**与**运行期配置默认值（Runtime Configs & Defaults）**，源码外未证实语义客观标定为 `UNKNOWN`：

### 3.1 明确源码锚点
1. **`tri_runner.rs`**:
   - `DEFAULT_MAX_CYCLES_PER_POOL: usize = 12;`
   - `DEFAULT_MAX_RECORDS_PER_BLOCK: usize = 50;`
   - `DEFAULT_TIME_BUDGET_US: u64 = 2000;`
   - `GRID_TIERS_USD: [u64; 5] = [30, 100, 300, 1000, 3000];`
   - `MEDIAN_GAS_USED as f64 * 1.5`
   - `block_records.sort_by(...)` 按 `net_usd` 降序排序
   - `block_records.truncate(self.config.max_records_per_block)`
   - `writer.write_all(line.as_bytes())?`（I/O 错误直接冒泡返回）
2. **`cycle.rs`**:
   - 结构体定义：`pub struct Cycle { pub pools: [PoolId; 3], pub tokens: [[u8; 20]; 4], pub zero_for_one: [bool; 3] }`，由池、代币序列及每腿方向三者唯一确定
   - 集合去重：`let mut collected = BTreeSet::new();`，利用 `Ord` 字典序去重
   - 枚举截取：`collected.into_iter().take(max_cycles).collect()`
3. **`graph.rs`**:
   - 结构体定义：`pub struct TokenGraph`
   - 邻居修剪：`top_k` 最大交易量池保留（默认 3）

### 3.2 运行期配置与语义状态
- `default_max_cycles_per_pool` = `12`
- `default_max_records_per_block` = `50`
- `default_time_budget_us` = `2000`
- `within_pool_dedup` = `BTREESET_LEXICOGRAPHICAL_PER_POOL`
- `across_pools_block_dedup` = `NONE_APPEND_ALL_TOUCHED_POOLS`
- `writer_error_handling` = `BUBBLE_UP_ERR_NO_RETRY_COUNTER`
- `record_all_semantics` = `OUTSIDE_SOURCE_UNKNOWN_NOT_IMPUTED`（源码外部语义未知，严禁虚构）

---

## 4. 区块级审查账本独立核算 (Census Ledger & Counter Mapping)

### 4.1 区块级记录与独立去重对账（与 Primary 独立基准完全吻合）
依据 `T058_primary_block_counts.json` 及全量 56,354 行决策日志：
- **总行数 (`total_rows`)**：`56,354` 行
- **严格非布尔整数有效区块行数**：`56,354 / 56,354`（占比 `100.00%`，非法行数 `0`）
- **产生决策的唯一定位区块数**：`4,543` 块
- **单块记录数分布 (`records_per_block`)**：
  - 最小值：`1`
  - 最大值：`48`（**低于 Cap 50，差值 = 2**）
  - 达到 Cap 50 的区块数：`0`（`blocks_at_cap_50 = 0`）
  - 超出 Cap 50 的区块数：`0`
  - 包含 Complete 记录的区块数：`527` 块
- **完全有向环去重统计 (`Exact Directed Cycle`)**：
  - 单块完全有向环去重数 (`unique_block_exactdirectedcycle`)：`56,131` 组
  - 单块重复有向环行数 (`extra_same_blockcycle_rows`)：`223` 行（`56,354 - 56,131 = 223`）
  - 引入触发池联合去重数 (`unique_block_cycle_trigger`)：`56,354` 组
  - 联合去重重复行数 (`extra_same_block_cycle_trigger_rows`)：`0` 行
  - 单块环最大重数 (`blockcycle_maxmultiplicity`)：`2`
- **结论**：
  1. 真实运行中 Cap 50 未发生任何命中（0 hits），源码默认 Cap 50 不能作为历史配置证明；
  2. 223 笔重合记录源于同一区块中不同 `trigger_pool` 分别触达了相同的完全有向环（`pools + tokens + zero_for_one`），引擎如实记录了每一次触发。

### 4.2 双重算术检验：USD 排序不等式 vs 底层原始现金恒等式
必须严格区分两个独立维度的数学与现金检验，杜绝混淆：

1. **类型化有限 USD 排序不等式 (`typed_finite_usd_ordering`)**：
   - 规则：检查 Complete 记录中 $\text{gross\_usd} \ge \text{net\_usd}$（允许 1e-6 浮点误差）。
   - 统计：`1,144` 笔 Complete 记录中，`1,144` 笔完全满足，矛盾记录为 `0`（矛盾差值 = 0）。
2. **底层原始现金恒等式 (`raw_cash_identity`)**：
   - 规则：检查终点腿实际产出与起点腿输入的差值是否等于原始毛利，即 $\text{legs\_out}[2] - \text{best\_in} \equiv \text{gross\_raw}$。
   - 统计：`1,144` 笔 Complete 记录中：
     - **匹配记录**：`1` 笔（如区块 82792329：$\text{legs\_out}[2]=22396033003993277$，$best\_in=22393679397071569$，差值与 $gross\_raw$ 均为 $2353606921708$）。
     - **不匹配记录**：`1,143` 笔（**不匹配占比 99.91%**，来自 T043 Primary 发现的事实：历史引擎在无套利或估算状态下将 `gross_raw` 写入 `-1`，而底层终点腿差值不为 `-1`）。
   - **结论**：不能因为 USD 排序不等式满足就粉饰为“0 矛盾”。底层原始现金恒等式存在 `1143/1144` 的脱节，客观记录负面发现。

### 4.3 跨计数器对账与去因果归因声明 (Counter Mapping & Non-Causal Facts)
对比运行期指标（`T018_run4_final_metrics.json`）与账本数据：
- 枚举环数 (`cycles_enumerated`) = `70,348`
- 产出决策数 (`total_decisions_produced`) = `56,354`
- 两者计数器差值 = `13,994`
- 指标处理块数 (`blocks`) = `7,199`
- 账本有记录区块数 = `4,543`
- 两者区块差值 = `2,656`
- 超时截断块数 (`budget_truncated_blocks`) = `2,596`（在指标块中占比 `2596/7199 = 36.0606%`）
- 容量截断记录数 (`records_truncated`) = `0`

> [!CAUTION]
> **移除所有直接全量因果断言声明**：
> 1. 13,994 的计数器差额**不可断言为全部由时间预算造成**。虽然源码存在 2000us 超时 break 控制流，且运行期记录了 2,596 次超时截断，但历史分支的完整执行路径与源码二进制映射关系未知；可能存在串行 I/O 异常、未枚举总体差异等复合因素。
> 2. `7,199 != 4,543` 的 2,656 块数差异仅为计数器算术差异，在未证实调用闭包前不能建立直接等价映射。
> 3. 未入账候选环从未经过完整规模求解与本地定价，其收益分布在数学上为 **`UNKNOWN`（严格禁止假定为 0）**。

---

## 5. 单元测试与数据翻转验证 (Tests & Flipping Verification)

前台执行 `pytest -v test_t058_recordselection.py`，7 项单元测试全部通过：

```
test_t058_recordselection.py::test_strict_non_bool_block_and_canonical_int PASSED [ 14%]
test_t058_recordselection.py::test_typed_finite_numbers_and_bool_rejection PASSED [ 28%]
test_t058_recordselection.py::test_gross_cash_mismatch_and_typed_usd_ordering PASSED [ 42%]
test_t058_recordselection.py::test_direction_key_flips_and_exact_directed_cycle PASSED [ 57%]
test_t058_recordselection.py::test_source_anchors_and_outside_semantics_unknown PASSED [ 71%]
test_t058_recordselection.py::test_simulation_typed_net_and_flip_selection PASSED [ 85%]
test_t058_recordselection.py::test_dynamic_verdicts_and_degenerate_handling PASSED [100%]
============================== 7 passed in 0.08s ===============================
```

### 覆盖特性与验证点
1. **类型化非布尔与规范整数**：严格拦截 `True/False`、`float`、`NaN/Inf` 等非法输入。
2. **1143/1144 现金恒等式脱节复现**：精确验证满足 USD 排序但 cash identity 发生 mismatch 以及 missing inputs 时的判定。
3. **完全有向环方向翻转**：验证相同 pools 在 tokens 倒序或 zero_for_one 翻转时独立识别，异常环标 UNKNOWN。
4. **源码快照 tar 锚点提取**：从 `source_snapshot.tar` 提取 `cycle.rs` 和 `graph.rs` 验证 SHA 与结构锚点，未证实语义标 UNKNOWN。
5. **机制变异翻转与守恒性**：在模拟中变异 Cap 与时间预算，验证保留记录与截断记录之和严格等于候选总数；未评估净利与非有限值隔离在后。
6. **动态判据与退化处理**：空样本或分母为 0 时显式抛出 `DEGENERATE`。

---

## 6. 动态判据组装输出 (Dynamic Assembled Verdicts)

以下结论句全部由审计脚本运行时基于实际判据变量动态拼接生成（随数据翻转，无硬编码结论句）：

```
- 严格非布尔整数区块校验：有效行数=56354/56354（占比 1.000000），非法或非整数行数=0（差值=0）。
- 单块记录数上限判定：实际最大单块记录数=48，低于 Cap 50（差值=2），达上限块数=0。证实运行期 Cap 50 无命中（0 hits），源码默认 Cap 无法证明历史配置。
- 完全有向环去重判定：块内独立有向环数=56131，同块重复环行数=223；引入触发池后独立记录数=56354，同块重复行数=0。证实 223 笔差额源于不同 touched_pools 触发了相同的完全有向环，引擎采取保留全部（Distinct Records）策略。
- 类型化有限 USD 排序不等式检验：检验 Complete 记录=1144，满足 gross_usd >= net_usd 记录=1144，矛盾记录=0（矛盾差值=0）。
- 底层原始现金恒等式检验（terminal legs_out[2] - best_in == gross_raw）：检验 Complete 记录=1144，匹配记录=1，不匹配记录=1143（不匹配占比 0.999126）。证实底层存在 1143/1144 现金恒等式脱节（历史 gross_raw 填入 -1），两者不可混淆。
- 跨计数器审查对账：枚举环数=70348 vs 产出决策数=56354，差值=13994。指标区块数=7199 vs 账本区块数=4543，差值=2656。运行期超时截断块数=2596（在指标块中占比 36.0606%）。移除所有直接因果归因声明：该差额系超时 break 控制流、可能存在的串行IO异常及未闭合调用的综合算术差，不可等同于单纯损失比。
- 未记录与被审查群体收益判定：未入账候选环从未执行完整报价与规模求解，其收益分布在数学上为 UNKNOWN（严格禁止假定为 0）。
```
