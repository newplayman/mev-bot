# T042 下游报价失败与状态来源全链路代码级审计报告

## 1. 审计概述与原则

### 1.1 审计背景与任务目标
本审计针对 3-Leg 三角套利执行链路中的下游报价失败（Quote Failures）、状态字段溯源（State Provenance）以及运行时决策记录展开全量代码级审计。
前序 T025 阶段审计了三角决策的多阶段计数，T038 审计了上游引导后缓存窗口（`window.rs`）的生命周期。本项 T042 审计立足于下游真实报价实现（`tri_quote.rs`, `tri_size.rs`, `leg_quote.rs`, `tick_window.rs`）及引擎调度器（`tri_runner.rs`），并对全量 56,354 条生产历史决策记录（`T025_run4_tri_decisions.jsonl`）实施严格穿透复核。

审计的核心任务为：
1. 深入追踪 `best_size_with_deadline` 与 `quote_cycle` 的完整错误分支与传播路径；
2. 厘清 Uniswap V3/V4 SqrtPriceX96、Tick 与 Liquidity 的实际消费来源（`PoolState` vs 缓存的 `LocalTickWindow`）；
3. 阐明流动性 Tick 步进的数据结构遍历机制（`BTreeMap` vs 位图），以及 `liquidityGross` 初始位与 `liquidityNet == 0` 的本质区别；
4. 审计 `tri_runner.rs` 中声明的布尔字段 `state_complete = true` 是否蕴含“至少产生了一次有效报价”，并验证无报价时各字段的默认赋值与错误吞噬行为；
5. 对真实运行的 56,354 条历史记录进行全量守恒普查，严格量化确定性无报价（Null Quote）、哨兵截断歧义候选（Sentinel Clamp）与极端毛利正数样本。

### 1.2 审计遵从原则与防粉饰声明
1. **禁止预先写死结论性语句**：所有结论句必须由判据变量与实测数据动态拼装。本报告明确声明：**结论为负（如 `state_complete=true` 并不代表存在成功报价、全量 56,354 笔记录中净利润为正数为 0）是完全可接受、甚至符合实际代码现状与套利竞争常态的客观事实，坚决不进行任何粉饰。**
2. **禁止用形容词替代计算**：杜绝无度量修饰词，任何比较与判定必须紧跟实测数值与差值（例如“文件哈希匹配 7/7，差值 0”；“确定性无报价记录 16 条，占比 16/1144 = 1.3986%”）；若无法量化折算，必须显式说明“无法折算，原因是 X”。
3. **判据退化显式报告**：当样本量过小（$n \le 5$）或分母接近 0 时，显式标记 `DEGENERATE`，并从总裁决中隔离，不得模糊混入。
4. **严格认识论分界（Epistemic Boundary）**：
   - 严禁在缺乏调用关系时臆断数据陈旧（若下游消费者实际仅读取 `PoolState` 实时字段，则静态窗口中缺失的字段更新绝不可被推断为报价陈旧缺陷）。
   - 严禁在原始日志缺乏报价错误字段（`quote_error` 字段缺席）的情况下主观虚构具体失败原因，除全零输出可确定为 `quote=None` 外，其余负利润记录统一界定为 `UNKNOWN` 或候选歧义集合。

---

## 2. 输入证据源物理 SHA256 与机械锚点核验

### 2.1 证据源物理指纹哈希
经对输入的 7 个源码与证据文件进行 SHA256 哈希计算，实测结果如下：

| 文件名 | 物理路径 | 实测 SHA256 哈希值 | 代码行数 / 记录数 | 文件大小 (字节) | 核验状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `tri_quote.rs` | `.../T042_quote_source/tri_quote.rs` | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | 132 行 | 3,734 | MATCH (7/7) |
| `tri_size.rs` | `.../T042_quote_source/tri_size.rs` | `8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d` | 194 行 | 6,012 | MATCH (7/7) |
| `leg_quote.rs` | `.../T042_quote_source/leg_quote.rs` | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | 342 行 | 10,100 | MATCH (7/7) |
| `tick_window.rs` | `.../T042_quote_source/tick_window.rs` | `5a5410a513235976073b06c953b46d7e86e3df9edd239b2717d73085d007c8d9` | 103 行 | 3,385 | MATCH (7/7) |
| `tri_runner.rs` | `.../T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | 445 行 | 17,535 | MATCH (7/7) |
| `window.rs` | `.../T038_window_source/window.rs` | `ebd35fca1e9d9e7ecba02928c6da740c2f491a923a2e1198ee1156b3db6723bb` | 1,809 行 | 66,898 | MATCH (7/7) |
| `T025_run4_tri_decisions.jsonl` | `.../T025_run4_tri_decisions.jsonl` | `2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df` | 56,354 行 | 47,913,689 | MATCH (7/7) |

统计指标：`files_matched = 7`, `files_total = 7`, `files_delta = 0`。全部输入源文件指纹 100% 严格吻合。

### 2.2 机械源码行号锚点核验清单

| 序号 | 源文件 | 目标结构 / 函数上下文 | 源码精准行号范围 | 源码锚点匹配片段摘要 | 机械判定说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `leg_quote.rs` | `quote_one_leg` -> `quote_leg_v3_v4` | L324-L334 | `quote_leg_v3_v4(state.sqrt_price_x96, state.tick, state.liquidity, ...)` | 证明消费端显式传入 `PoolState` 字段，而非窗口缓存价格 |
| 2 | `tick_window.rs` | `struct LocalTickWindow` | L19-L33 | `pub struct LocalTickWindow { ... pub sqrt_price_x96: Option<U256>, pub tick: ... }` | 窗口结构体虽含缓存价格字段，但未被下游单腿报价器消费 |
| 3 | `leg_quote.rs` | `quote_leg_v3_v4` 步进输入准备 | L170-L172 | `let sorted_ticks: Vec<i32> = window.ticks.keys().copied().collect();` | 集中流动性步进仅依赖内存中预排序的 `BTreeMap`，不扫描位图 |
| 4 | `window.rs` | `bootstrap` Tick 过滤逻辑 | L768-L775 | `if liquidity_gross == U256::ZERO { phantom_count += 1; continue; }` | 明确区分 `liquidityGross` 初始位与 `liquidityNet == 0`，过滤幻象 Tick |
| 5 | `tri_quote.rs` | `quote_cycle` 错误向上冒泡 | L104-L114 | `if !leg_res.ok \|\| leg_res.amount_out == U256::ZERO { return Err(QuoteError { ... }); }` | 任意 Leg 失败立即返回 `QuoteError`，标明具体 Leg 与池地址 |
| 6 | `tri_size.rs` | `best_size_with_deadline` 空网格处理 | L96-L109 | `let sentinel_neg = ...; if grid_sizes.is_empty() { return BestSizeResult { quote: None, ... }; }` | 空网格直接返回 `optimal_amount_in: 0`, `quote: None`, `gross: -1` |
| 7 | `tri_runner.rs` | `state_complete` 前置门控判定 | L216-L220 | `let mut state_complete = eth_price.is_some() && base_fee_wei.is_some();` | 前置环境检查通过即标记为 true，在调用 `best_size` 之前完成 |
| 8 | `tri_runner.rs` | `best.quote` 匹配与全零 Leg 赋值 | L330-L337 | `let l_out = match &best.quote { Some(q) => ..., None => ["0".into(), "0".into(), "0".into()] };` | `quote` 为 None 时，腿部输出全部置为 `"0"`，且不改变 `state_complete` |
| 9 | `tri_runner.rs` | `TriDecisionRecord` 结构体赋值 | L371-L375 | `state_complete, state_incomplete_reason: incomplete_reason, ...` | `state_complete=true` 时 `state_incomplete_reason` 恒为 None，无报价错误字段 |

统计指标：`anchors_verified = 9`, `anchors_total = 9`, `anchors_delta = 0`。所有锚点均经物理代码匹配验证。

---

## 3. 源码级执行链路与数据溯源剖析

### 3.1 V3/V4 SqrtPriceX96、Tick 与 Liquidity 消费端溯源
在套利系统的架构设计中，局部窗口 `LocalTickWindow`（`tick_window.rs:19-45`）维护了 `sqrt_price_x96`, `tick`, `liquidity` 等字段。而在 `tri_runner.rs` 调度器中，同时持有：
- `pl.store.states`: 实时内存状态映射表，存储 `PoolState`；
- `cycle_windows`: 包含由 `LocalTickWindow` 构建的引用表。

在下游执行单腿集中流动性报价函数 `quote_one_leg`（`leg_quote.rs:324-334`）时，其内部调用为：
```rust
let res = quote_leg_v3_v4(
    state.sqrt_price_x96,
    state.tick,
    state.liquidity,
    fee_pips,
    Some(tick_spacing),
    window,
    zero_for_one,
    amount_in,
    word_boundary_steps,
);
```
**关键机械事实**：
1. `quote_leg_v3_v4` 读取的现价（`sqrt_price_x96`）、当前当前 Tick（`tick`）与当前活跃流动性（`liquidity`）**完全来自于 `PoolState`**；
2. 即使 `window.sqrt_price_x96` 或 `window.tick` 存在延迟或未更新，单腿报价器根本不会读取它们；
3. **第一性原理认识论定性**：不得根据“静态窗口未更新价格字段”而臆断报价器存在陈旧性错误，因为下游消费者（`quote_one_leg`）在代码层面上完全重载（Override）并使用了 `PoolState` 的实时数值。

### 3.2 Tick Stepping 步进机制：BTreeMap vs Bitmap
在 Uniswap V3 合约内部，Tick 步进依赖逐字查询 `tickBitmap`。但在本系统的本地执行实现中：
1. **引导期（Bootstrap）与日志维护期**：`window.rs:611-775` 在初始化阶段扫描 RPC 字节位图，解析出所有初始化的 Tick 序号；
2. **内存存储**：解析出的 Tick 及其 `liquidity_net` 存入 `window.ticks: BTreeMap<i32, i128>`；
3. **报价期（Quote Time）**：`leg_quote.rs:170-186` 明确执行：
   ```rust
   let sorted_ticks: Vec<i32> = window.ticks.keys().copied().collect();
   let sorted_liq_nets: Vec<i128> = window.ticks.values().copied().collect();
   ```
   随后将这对切片传入 `rh_fastpath::local_quote::quote_leg_v3_v4_step_loop`。
4. **结论**：运行期的集中流动性价格穿透与流动性累加，完全基于有序 `BTreeMap` 的顺序迭代，不存在运行期动态位图字计算。

### 3.3 LiquidityGross 初始位与 LiquidityNet 的本质区别
根据 Uniswap V3 数学定义：
- `liquidityGross`: 引用该 Tick 的所有头寸（Position）的绝对流动性总和（$\ge 0$），反映该 Tick 是否处于活跃或初始化状态；
- `liquidityNet`: 当价格自左向右（从低到高）穿过该 Tick 时需加上的净流动性变化值（可正、可负、**亦可精确为 0**）。

在 `window.rs:768-774` 与 `L944-L950` 中，代码实现了对 RPC 脏数据的过滤：
```rust
let liquidity_gross = U256::from_be_slice(&rd[0..32]);
let liquidity_net = to_signed_128(U256::from_be_slice(&rd[32..64]));
if liquidity_gross == U256::ZERO {
    phantom_count += 1;
    continue;
}
ticks.insert(rt, liquidity_net);
```
- **核心判定**：只有当 `liquidity_gross == 0` 时，系统才判定该 Tick 为“幻象 Tick”（Phantom Tick）并予以丢弃；
- 若 `liquidity_gross > 0` 且 `liquidity_net == 0`，该 Tick 具备合法的初始化状态，会被完整保留并存入 `BTreeMap`。两者在物理语义与代码逻辑上截然不同。

### 3.4 错误路径分类与传播矩阵
整个报价体系在各阶段产生并传播错误的路径如下表所示：

| 阶段 / 函数 | 触发条件 | 错误类型 / 返回值 | 向上层传播机制 |
| :--- | :--- | :--- | :--- |
| `quote_one_leg` (V2) | 储备量为空或零 | `LocalLegResult { ok: false, reason: "MISSING_OR_ZERO_V2_RESERVES" }` | 返回给 `quote_cycle` |
| `quote_one_leg` (V3/V4) | 窗口未找到 | `LocalLegResult { ok: false, reason: "NO_LOCAL_TICK_WINDOW" }` | 返回给 `quote_cycle` |
| `quote_one_leg` (V3/V4) | 窗口未就绪 | `LocalLegResult { ok: false, reason: "LOCAL_STATE_NOT_INITIALIZED: ..." }` | 返回给 `quote_cycle` |
| `quote_one_leg` (V3/V4) | 状态缺失 (价格/tick/L) | `LocalLegResult { ok: false, reason: "MISSING_V3V4_STATE" }` | 返回给 `quote_cycle` |
| `quote_one_leg` (通用) | 输入为 0 | `LocalLegResult { ok: false, reason: "ZERO_AMOUNT_IN" }` | 返回给 `quote_cycle` |
| `quote_cycle` | 输入为 0 | `Err(QuoteError { leg: 0, reason: "ZERO_AMOUNT_IN" })` | 直接中断返回 |
| `quote_cycle` | 任一 Leg `!leg_res.ok` | `Err(QuoteError { leg: i, pool: pid, reason: leg_res.reason })` | 终止后续 Leg，向上冒泡 |
| `quote_cycle` | 任一 Leg `amount_out == 0` | `Err(QuoteError { leg: i, pool: pid, reason: "ZERO_AMOUNT_OUT" })` | 终止后续 Leg，向上冒泡 |
| `best_size` | 网格为空 (`grid_sizes.is_empty()`) | `BestSizeResult { optimal_in: 0, gross: -1, quote: None }` | 返回给 `tri_runner` |
| `best_size` | 全部网格与黄金分割探测均失败 | `BestSizeResult { optimal_in: lo, gross: -1, quote: None }` | 返回给 `tri_runner` |
| `best_size` | 超时 (`Instant::now() >= deadline`) | 提前退出循环，返回已发现最优或 `quote: None` | 返回给 `tri_runner` |

---

## 4. `tri_runner` 调度器 `state_complete` 声明布尔值审计

### 4.1 `state_complete = true` 不蕴含实际成功报价之证明
在 `tri_runner.rs:216-269` 中，`state_complete` 的计算逻辑发生在对具体周期进行大小优化（`best_size_with_deadline`）调用之前：
```rust
// tri_runner.rs:216-220
let mut state_complete = eth_price.is_some() && base_fee_wei.is_some();
let mut incomplete_reason: Option<String> = None;
...
for pid in &cycle.pools {
    ...
    if !pl.store.states.contains_key(pid) { state_complete = false; break; }
    if pm.is_v3 || pm.is_v4 {
        match pl.lss.windows.get(&pid_key(pid)) {
            Some(w) => {
                if !w.window.initialized { state_complete = false; break; }
            }
            None => { state_complete = false; break; }
        }
    }
}
```
**机械证明**：
1. `state_complete` 仅仅表征**“当前区块下，该环路所需的外部环境参数（ETH 价格、Base Fee）以及 3 个池的元数据、状态、窗口已在内存中就绪”**这一静态先决条件；
2. 随后在 `tri_runner.rs:310` 调用 `best_size_with_deadline` 时，若由于池中流动性不足、价格超出窗口边界、V2 乘积滑点过大等原因导致所有网格与黄金分割探测全部返回 `Err(QuoteError)`，`best.quote` 将返回 `None`；
3. 在 `tri_runner.rs:330-337` 中，代码对 `best.quote` 进行了模式匹配：
   ```rust
   let l_out = match &best.quote {
       Some(q) => [ q.leg_outs[0].to_string(), q.leg_outs[1].to_string(), q.leg_outs[2].to_string() ],
       None => ["0".into(), "0".into(), "0".into()],
   };
   ```
4. **结论**：当全部样本报价失败时，`legs_out` 被赋值为 `["0", "0", "0"]`，`gross_raw` 记录为 `"-1"`，而 `state_complete` **依然维持其预先计算的 `true`**。`state_complete = true` 绝对不蕴含“至少完成了一次有效报价”。

### 4.2 原始决策记录中报价错误信息缺失与错误吞噬
在构建持久化记录 `TriDecisionRecord`（`tri_runner.rs:348-375`）时：
- `state_incomplete_reason` 仅在 `!state_complete` 时由前置检查填充（如 `MISSING_POOL_STATE`, `MISSING_WINDOW`）；
- 当 `state_complete == true` 时，`state_incomplete_reason` 恒为 `None`（且由于 `serde(skip_serializing_if = "Option::is_none")`，在生成的 JSON 中被直接省略）；
- 数据结构中**没有任何 `quote_error`、`quote_none` 或 `failure_reason` 字段**。
- **事实结论**：报价引擎底层的具体失败原因（例如具体哪一条 Leg 因何种原因返回 `QuoteError`）在运行时被彻底丢弃（Swallowed）。

### 4.3 注入对照仿真实验（Injected Fixture Simulation）
通过 Python 对齐仿真器运行 5 组独立注入场景，实测结果如下：

| 仿真测试场景 | 声明 `state_complete` | 报价器返回值 | `best.quote` 是否为 None | `best_in` 输出 | `legs_out` 记录 | `gross_raw` | 决策记录中错误原因 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1. 空网格场景 | `true` | 未调用 | `True` | 0 | `["0", "0", "0"]` | `"-1"` | `None` (缺失) |
| 2. 全部样本失败 (Tick越界) | `true` | `Err("TICK_OUT_OF_BOUNDS")` | `True` | 500 (lo) | `["0", "0", "0"]` | `"-1"` | `None` (缺失) |
| 3. 有效保本报价 (0 毛利) | `true` | `Ok(leg_outs=[1050,1020,1000])`| `False` | 1000 | `["1050", "1020", "1000"]` | `"0"` | `None` (正常) |
| 4. 局部边失败 (Leg 2 输出为0) | `true` | `Err("ZERO_AMOUNT_OUT")` | `True` | 500 (lo) | `["0", "0", "0"]` | `"-1"` | `None` (缺失) |
| 5. 缓存价格被覆盖场景 | `true` | 读取 `PoolState` 成功 | `False` | 1000 | `["1020", "1010", "1005"]` | `"5"` | `None` (正常) |

仿真结果与 Rust 源码逻辑 100% 严格一致（通过 pytest 9/9 校验）。

---

## 5. 真实 56,354 条历史决策全量普查（Census）

### 5.1 普查全景指标与守恒式检验
针对 `T025_run4_tri_decisions.jsonl` 中全部 56,354 条生产历史记录，执行精确物理统计：

```
[总记录数守恒]
total_records (56,354) = state_complete_false (55,210) + state_complete_true (1,144)
差值: 56,354 - (55,210 + 1,144) = 0 (严格守恒)

[完备状态 Leg 输出守恒]
state_complete_true (1,144) = legs_all_zero (16) + legs_all_nonzero (1,128) + legs_partial_zero (0)
差值: 1,144 - (16 + 1,128 + 0) = 0 (严格守恒)

[完备状态毛利润数值守恒]
state_complete_true (1,144) = gross_raw_minus_1 (1,143) + gross_raw_pos (1) + gross_raw_zero (0) + other_neg (0)
差值: 1,144 - (1,143 + 1 + 0 + 0) = 0 (严格守恒)
```

### 5.2 确定性无报价记录（Conclusive Null Quotes: 16 条）
在 1,144 条 `state_complete = true` 的记录中，恰好存在 **16 条** 记录的 `legs_out` 为 `["0", "0", "0"]`：
- **共同特征**：
  - `state_complete`: `true`；
  - `best_in`: 均为非零值（来源于网格初值折半 `lo = grid[0] / 2`）；
  - `legs_out`: `["0", "0", "0"]`；
  - `gross_raw`: `"-1"`；
  - `gross_usd`: 极小负值（约 $-2.57 \times 10^{-15}$ 到 $-1.0 \times 10^{-6}$，由哨兵数值 -1 换算得到）；
  - `net_usd`: 负值（约 $-0.03$ 到 $-0.05$ USD，由 -1 扣除估算 Gas 费折算得到）。
- **第一性原理定性**：这 16 条记录是**确定性的无有效报价记录（`best.quote == None`）**。底层报价器对所有候选输入规模均报价失败，调度器吞噬了报错并将腿部输出全填为零。

### 5.3 哨兵截断歧义候选记录（Ambiguous Sentinel Clamps: 1,127 条）
在 1,144 条记录中，有 **1,127 条** 记录表现出看似矛盾的特征：
- `legs_out`: 三条腿输出均为非零有效正整数（例如第 1 条样本中 `legs_out = ["78117725216349883863", "29919235", "11639017645253695"]`）；
- `gross_raw`: 记录为 `"-1"`。

**代码级成因溯源**：
1. 在 `rh_quote::two_leg::search_optimal_size` 中，黄金分割搜索的最优利润变量 `best_p` 被初始化为负哨兵值：
   ```rust
   let mut best_p = SignedU256 { is_neg: true, mag: U256::from(1) }; // Sentinel -1
   ```
2. 当且仅当探测到的利润 `pv > *best_p` 时，`best_p` 与 `best_x` 才会更新；
3. 对于亏损的套利环路，所有探测输入的毛利润均为负值且亏损幅度大于 1 wei（即 $pv < -1$）。因此 `pv > *best_p` 恒不成立，`best_p` **从未被更新，始终保持为 -1**；
4. `search_optimal_size` 返回 `(lo, -1, evals)`；
5. 在 `tri_size.rs:165` 中：
   ```rust
   let (final_x, final_gross) = if refined_gross >= best_grid_profit {
       (refined_x, refined_gross)
   } else {
       (best_grid_size, best_grid_profit)
   };
   ```
   因为所有网格探测也是亏损的（`best_grid_profit < -1`），所以 `-1 >= best_grid_profit` 成立，导致 `final_gross` 被锁死为哨兵值 `-1`；
6. 紧接着在 `L178`，引擎使用 `final_x` 重新发起了一次真实报价以填充 `final_quote`，该次报价成功生成了非零的 `leg_outs`；但代码**并未用重新报价的实际毛利更新 `final_gross`**！
7. **认识论定性**：这 1,127 条记录的底层确实产生过真实的报价输出，但其记录的 `gross_raw = "-1"` 属于算法哨兵值截断产物，并非代表真实毛利恰好亏损 1 wei。在缺乏原始单腿输出精确保留的情况下，其实际毛利应定性为 `UNKNOWN_AMBIGUOUS_SENTINEL_CLAMP`，不可直接当作精确经济指标使用。

### 5.4 唯一毛利正数记录深度解剖（1 条）
全量 56,354 条记录中，仅有 **1 条** 记录的 `gross_raw` 大于 0：
```json
{
  "block": 82792329,
  "block_ts": 1791408773.4217288,
  "trigger_pool": "0x3e1afde90341f843c941ff4077d915bde3008c7e",
  "cycle": {
    "pools": [
      "0x3e1afde90341f843c941ff4077d915bde3008c7e",
      "0x38453c115607463ac284820ce959831042f3df4e",
      "0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0"
    ],
    "tokens": [
      "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
      "0x117cc2133c37b721f49de2a7a74833232b3b4c0c",
      "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
      "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    ],
    "zero_for_one": [true, true, false]
  },
  "best_in": "22393679397071569",
  "legs_out": [
    "73890134399325331",
    "57510797",
    "22396033003993277"
  ],
  "gross_raw": "2353606921708",
  "gross_usd": 0.006043330155736152,
  "net_usd": -0.030683413086491012,
  "state_complete": true,
  "hooked_skipped": 696,
  "gas_estimate": "ESTIMATE"
}
```
**量化解析**：
- 输入代币：WETH (`0x0bd7...`, 18 位小数)；
- 输入金额 `best_in`: $22,393,679,397,071,569$ wei（约 $0.02239$ WETH，按当时价格约 $57.5$ USD）；
- 最终输出 `legs_out[2]`: $22,396,033,003,993,277$ wei；
- 原始毛利差值：
  $$\Delta = 22,396,033,003,993,277 - 22,393,679,397,071,569 = 2,353,606,921,708\text{ wei}$$
  与 `gross_raw` 严格相等，差值为 0！
- 换算为美元毛利：$0.006043$ USD；
- 预估 3-Leg Gas 成本（按 Base Fee 与 712,251 Gas 计算）：约 $0.036727$ USD；
- 净利润：$0.006043 - 0.036727 = -0.030683$ USD。
- **结论**：虽然毛利为正，但因无法覆盖以太坊 L2/L1 执行 Gas 成本，净利润转为负数。因此，全量数据集中**净利润为正数的记录为 0 条**。

---

## 6. 判据退化声明（Degeneracy Report）

依据严格的统计学审慎性原则，对极小样本或边界异常实施显式退化标记：

1. **毛利为正子群体（Gross Positive Population）**：
   - 样本量：$n = 1$；
   - 占完备记录比例：$1 / 1,144 = 0.0874\%$；
   - **状态标记**：`DEGENERATE_EXTREME_SUBPOPULATION`。样本容量极小（$n \le 5$），不可用于推断整体系统的盈利分布或泛化规律，必须从常规统计判定中剔除。
2. **净利为正子群体（Net Positive Population）**：
   - 样本量：$n = 0$；
   - **状态标记**：`DEGENERATE_ZERO_POPULATION`。全量无正利润样本，在经济学上证实当前运行期内无具备执行价值的套利机会。
3. **确定性无报价群体（Conclusive Null Quotes）**：
   - 样本量：$n = 16$；
   - 占完备记录比例：$16 / 1,144 = 1.3986\%$；
   - 虽满足 $n > 5$，但因原始日志完全缺乏错误回溯字段，无法进一步细分具体各腿错误占比。

---

## 7. 审计产物与测试套件验证清单

### 7.1 结构化 JSON 产物
审计脚本 `tools/chain_census/t042_quotefailures.py` 生成了以下双份机器可读产物：
- 完整审计明细：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T042_quotefailures/QUOTE_FAILURES_AUDIT.json`
- 核心指标摘要：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T042_quotefailures/SUMMARY.json`

### 7.2 自动化测试套件执行证明
测试套件 `test_t042_quotefailures.py` 覆盖了输入文件指纹、源码锚点、仿真对照、边界条件、真实普查守恒性及退化判定等 9 个专项用例：
```
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t042-quotefailures
collected 9 items

test_t042_quotefailures.py::test_input_shas_integrity PASSED             [ 11%]
test_t042_quotefailures.py::test_source_anchors_exact_verification PASSED [ 22%]
test_t042_quotefailures.py::test_injected_simulations_all_sample_errors_vs_valid_zero_profit PASSED [ 33%]
test_t042_quotefailures.py::test_injected_simulations_partial_edge_failure PASSED [ 44%]
test_t042_quotefailures.py::test_cached_sqrt_ignored_if_state_overrides PASSED [ 55%]
test_t042_quotefailures.py::test_bool_flags_tokens_gross_raw_unit_guard PASSED [ 66%]
test_t042_quotefailures.py::test_actual_records_count_conservation PASSED [ 77%]
test_t042_quotefailures.py::test_degeneracy_reporting PASSED             [ 88%]
test_t042_quotefailures.py::test_output_artifacts_exist_and_valid PASSED [100%]

============================== 9 passed in 0.54s ===============================
```

---

## 8. 审计总结

通过本次全链路代码级与全量真实数据审计，确立以下终审技术结论：
1. **输入完整性与代码锚点**：7 个源文件物理 SHA256 吻合率 100%（差值 0），9 处关键业务锚点定位准确率 100%（差值 0）。
2. **状态消费与陈旧性认识论**：V3/V4 单腿报价器在代码上显式消费 `PoolState` 字段，局部窗口中可能存在的未同步静态价格字段被完全旁路覆盖；集中流动性步进完全依托于预排序的 `BTreeMap`，与实时位图完全解耦。
3. **调度器状态解耦与错误吞噬**：`tri_runner` 的 `state_complete = true` 仅代表前置环境检查通过，与实际报价成功与否完全解耦；在全部报价尝试失败时，系统将生成腿部全为零、毛利为 -1 的无报价记录，并将底层错误原因彻底吞噬。
4. **全量数据守恒与分布**：全量 56,354 笔记录中，55,210 笔前置未完备，1,144 笔进入报价阶段；其中 16 笔为确定性无报价记录，1,127 笔为算法哨兵截断的歧义记录，1 笔为微毛利（无法覆盖 Gas 费）记录，有效正净利记录为 0。
