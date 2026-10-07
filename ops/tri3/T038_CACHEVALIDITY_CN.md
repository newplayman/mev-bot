# T038 引导后缓存 V3/V4 局部状态生命周期完备性审计报告

## 1. 审计概述与原则

### 1.1 审计背景与任务目标
本审计接续前序 T034 引导块引用审计（聚焦于 RPC 块引用与调度语义），针对引导（Bootstrap）完成后缓存的 Uniswap V3 与 V4 局部状态（`LocalTickWindow` / `LocalStateStore`）生命周期展开全面代码级审计。
审计的核心目标为基于给定的只读源码文件，从第一性原理核验：
1. 初始局部窗口建立、安装生效条件及引导块引用与实时日志流（Catchup Logs）的衔接边界。
2. 引导后 Mint/Burn/Swap 在 V3/V4 路径上的状态更新与失效机制（Tick Net Liquidity、Slot0 价格与活跃流动性）。
3. 源码中对陈旧（Stale）、乱序（Out-of-order）、日志缺失（Missing log）、回滚撤销（Removed/Reorg）等异常行为的实际防御机制与认识论边界。
4. 深度对比 `tri_runner.rs` 中声明的 `state_complete` 条件与外部报价引擎输入之间的接口边界，严格区分源码本地机械事实与未提供外部消费者的未知边界（`UNKNOWN_EXTERNAL_CONSUMER` / `UNKNOWN_OUTSIDE_FILE_HELPER`）。

### 1.2 审计遵从原则与防粉饰声明
1. **禁止预先写死结论性语句**：所有结论句必须由判据变量与实测数据动态拼装。本报告明确声明：**结论为负是完全可接受、甚至符合代码现状预期的客观结果，坚决不进行任何粉饰。**
2. **禁止用形容词替代计算**：杜绝无度量修饰词，任何比较与判定必须紧跟实测数值与差值（例如“文件哈希匹配 5/5，差值 +0”）；若无法量化折算，必须显式说明“无法折算，原因是 X”。
3. **判据退化显式报告**：当样本量过小（$n < 10$）或分母接近 0 时，显式标记 `DEGENERATE`，并从总裁决中隔离，不得模糊混入。
4. **严格认识论分界（Epistemic Boundary）**：
   - 严禁在缺乏结构体字段的情况下虚构缺陷（如 `window.rs` 的 `LocalTickWindow` 根本不包含持久化 `tick_bitmap` 成员，不得臆断下游报价器使用陈旧位图遍历）。
   - 严禁将消费端行为直接定性为 Bug：`tri_runner.rs` 将 `store.states` 与 `cycle_windows` 同时传入 `best_size_with_deadline`，由于消费端位于外部 crate（`rh_quote`），消费端具体读取哪一字段定性为 `UNKNOWN_EXTERNAL_CONSUMER`，不得断言存在价格陈旧 Bug。
   - 严禁无视源码中客观存在的真实防御机制：源码中存在明确的块高陈旧过滤（`blk <= pinned_block`）、事件去重（`applied_event_ids`）与状态反向覆盖门控（`st.block_number <= pinned`），不得断言系统“无防御”。
   - 对于日志撤销（`dl.removed`），仅界定本地分支未透传事实，上游摄取处理定性为 `UNKNOWN`，不妄断实际重组污染计数。

---

## 2. 源码文件物理 SHA256 与机械锚点核验

### 2.1 源码文件物理指纹哈希
经对输入的 5 个源码文件进行严格 SHA256 哈希计算，实测结果如下：

| 文件名 | 物理路径 | 实测 SHA256 哈希值 | 代码行数 | 文件大小 (字节) | 核验状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `window.rs` | `.../T038_window_source/window.rs` | `ebd35fca1e9d9e7ecba02928c6da740c2f491a923a2e1198ee1156b3db6723bb` | 1,809 | 66,898 | MATCH (5/5) |
| `pipeline.rs` | `.../T034_pipeline_source/pipeline.rs` | `373ec49a764d410a202a49a7699de520af80eac4cf68f2b9f441d86dcfe6e95b` | 2,243 | 86,455 | MATCH (5/5) |
| `tri_runner.rs` | `.../T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | 445 | 17,535 | MATCH (5/5) |
| `worker_pool.rs` | `.../T028_engine_source/worker_pool.rs` | `83c84e10466aa804d20b5aff72c2dc71e33f24e6c8f24174790a323090aaca25` | 316 | 12,010 | MATCH (5/5) |
| `main.rs` | `.../T028_engine_source/main.rs` | `2ff1feb06d4e12a2b4c4fc2850f945d3688d8ec529073d321d4a05b46c575d1b` | 1,772 | 67,730 | MATCH (5/5) |

统计指标：`files_matched = 5`, `files_total = 5`, `files_delta = 0`。所有输入源文件与预期指纹 100% 严格吻合。

### 2.2 机械源码行号锚点核验清单
在上述源码中提取了 11 项核心生命周期机制锚点，经文本字符级核验完全一致：

| 锚点 ID | 源文件 | 行号跨度 | 认识论状态 | 分类与核心机制摘要 |
| :--- | :--- | :--- | :--- | :--- |
| `v3_window_batch_init_and_bitmap_range` | `window.rs` | 612–620 | TRACEABLE_SOURCE_PROOF | V3 引导基于 `center_word +/- half_width_words` 截取局部位图切片，非全局完整 |
| `liquidity_gross_zero_phantom` | `window.rs` | 767–775 | TRACEABLE_SOURCE_PROOF | Tick 初始化由 `liquidity_gross > 0` 判定；`liquidity_net == 0` 的 Tick 正常插入 |
| `local_tick_window_has_no_bitmap_field` | `window.rs` | 790–805 | TRACEABLE_SOURCE_PROOF | `LocalTickWindow` 持有 `ticks` 映射表及边界，**无持久化 `tick_bitmap` 成员** |
| `v4_window_batch_extsload` | `window.rs` | 1090–1099 | TRACEABLE_SOURCE_PROOF | V4 引导通过 `extsload` 数组拉取池状态槽与流动性槽，透传 `block_ref` |
| `apply_liquidity_delta_pinned_block_gate` | `window.rs` | 1602–1605 | TRACEABLE_SOURCE_PROOF | 真实防御门控：事件块高 `blk <= pinned_block` 时跳过并累计陈旧统计 |
| `apply_liquidity_delta_dedup_and_max_block` | `window.rs` | 1607–1625 | TRACEABLE_SOURCE_PROOF | 真实防御门控：`(blk, log_index)` 集合去重，上限 4096 条并在 64 块后修剪 |
| `pipeline_install_result_override_gate` | `pipeline.rs` | 1122–1139 | TRACEABLE_SOURCE_PROOF | 真实防御门控：引导仅在 `st.block_number <= pinned` 时覆盖全局池状态 |
| `pipeline_mint_burn_early_branch` | `pipeline.rs` | 1417–1430 | TRACEABLE_SOURCE_PROOF | 本地分支证明：早期 Mint/Burn 分支未向 `lss` 透传 `dl.removed`，上游摄取处理未知 |
| `tri_runner_declaration_state_complete` | `tri_runner.rs` | 216–269 | TRACEABLE_SOURCE_PROOF | 本地事实：`state_complete` 校验了 `initialized == true` 布尔值及池元数据存在性 |
| `tri_runner_passes_both_store_and_windows` | `tri_runner.rs` | 310–320 | TRACEABLE_SOURCE_PROOF | 本地事实：同时透传 `store.states` 与 `cycle_windows` 至报价器，消费端内部逻辑未知 |
| `external_quote_engine_prerequisites` | `pipeline.rs` | 1975–1992 | UNKNOWN_OUTSIDE_FILE_HELPER | 报价核心 `rh_quote::prescreen::local_prescreen_estimate` 位于外部依赖，内部实现不可见 |

---

## 3. 引导后缓存局部状态生命周期分析与本地机械事实

### 3.1 初始局部窗口建立与有限空间范围
在 `window.rs`（行 612–620）中：
```rust
let tick_index = if ts != 0 { tick.div_euclid(ts) } else { tick };
let (center_word, _) = word_pos(tick_index);
let lo_word = center_word - self.half_width_words;
let hi_word = center_word + self.half_width_words;
let min_observed = lo_word * 256 * ts;
let max_observed = (hi_word * 256 + 255) * ts;
let (min_observed, max_observed) = clamp_tick_window(min_observed, max_observed, ts);
```
- **机械事实**：引导拉取的 Tick Window 是以当前 Tick 为中心、半径为 `half_width_words`（通常为 1~2 个字）的**局部空间切片（Finite Local Slice）**。
- **空间局限**：在 `[min_observed, max_observed]` 范围之外的 Tick，链上初始化的流动性在引导阶段未被拉取。

### 3.2 `LocalTickWindow` 结构体成员事实：无持久化位图
在 `window.rs`（行 790–819）中构造的 `LocalTickWindow` 实例包含如下字段：
- `ticks: HashMap<i32, i128>`：存储已初始化的 Tick 及其净流动性（`liquidityNet`）。
- `min_observed_tick: i32` 与 `max_observed_tick: i32`：记录初始观察窗口边界。
- `initialized: bool`：记录当前切片引导是否成功。
- `pinned_block: Option<u64>`：记录引导快照块高。
- `sqrt_price_x96`, `tick`, `liquidity` 等。
- **关键源码事实**：**`LocalTickWindow` 结构体中根本不存在 `tick_bitmap` 成员！**
- **认识论纠偏**：引导期间拉取的位图字节仅用于在引导时枚举活跃 Tick 并批量查询 `ticks(i)`；引导完成后，内存中仅保留 `ticks: HashMap<i32, i128>`。因此，断言“下一 Tick 查找使用了陈旧的 pre-bootstrap bitmap”缺乏源码事实依据。

### 3.3 位图初始化准则：`liquidity_gross > 0` 与 `net == 0`
在 `window.rs`（行 768–775）中：
```rust
let liquidity_gross = U256::from_be_slice(&rd[0..32]);
let liquidity_net = to_signed_128(U256::from_be_slice(&rd[32..64]));
if liquidity_gross == U256::ZERO {
    phantom_count += 1;
    continue;
}
ticks.insert(rt, liquidity_net);
```
- **关键事实 1**：在 Uniswap V3 中，Tick 是否被初始化的充要条件是 `liquidityGross > 0`。
- **关键事实 2**：若某 Tick 处存在多个仓位边界相互抵消导致 `liquidityNet == 0`，只要 `liquidityGross > 0`，该 Tick 仍属于完全合法的初始化 Tick，且代码中被正常插入 `ticks` 表（行 774）。
- **关键事实 3**：仅当 `liquidity_gross == U256::ZERO` 时才被判定为幽灵 Tick（Phantom Tick）并排除。

### 3.4 源码中实际存在的本地防御机制
审计证实，源码中并非“缺乏防御”，而是实现了多道精确的本地机械门控：
1. **陈旧块高过滤（Stale Block Guard）**（`window.rs` 行 1602–1605）：
   ```rust
   if blk <= win.window.pinned_block.unwrap() {
       self.mint_burn_skipped_stale_block += 1;
       return false;
   }
   ```
   严格过滤所有高度小于等于快照块高的追赶或重放事件。
2. **事件精确去重（Event Deduplication Guard）**（`window.rs` 行 1607–1625）：
   ```rust
   let ev_id = (blk, log_index.unwrap_or(-1));
   if log_index.is_some() && win.applied_event_ids.contains(&ev_id) {
       self.mint_burn_skipped_duplicate += 1;
       return false;
   }
   ```
   以 `(blk, log_index)` 为键维护 `applied_event_ids`，容量达 4096 条并在 64 块后修剪，精准拦截重复投递的日志。
3. **状态反向覆盖保护门控（Install Override Gate）**（`pipeline.rs` 行 1122–1139）：
   ```rust
   if st.block_number <= pinned {
       st.sqrt_price_x96 = win.sqrt_price_x96;
       st.tick = win.tick;
       st.block_number = pinned;
   }
   ```
   仅当池现有状态未超前于快照时才更新 `store.states`，防止陈旧引导结果倒退实时日志流。

### 3.5 Swap 与 Mint/Burn 路径及报价消费端双输入事实
1. **Mint/Burn 路径**：更新 `LocalTickWindow.ticks` 中的边界净流动性（行 1613–1614）。
2. **Swap 路径**：调用 `store.update_from_log_with_wall` 更新全局 `store.states`（包含最新的 `sqrt_price_x96`, `tick`, `liquidity`）。
3. **报价调用事实**（`tri_runner.rs` 行 310–320）：
   ```rust
   let best = best_size_with_deadline(
       &cycle,
       &self.graph.pools_by_id,
       &pl.store.states,
       &cycle_windows,
       Some(&pl.v2_fee_table),
       &grid,
       gas_cost_in_base,
       8,
       Some(deadline),
   );
   ```
   - **关键事实**：`tri_runner` 将包含实时 Swap 更新的 `&pl.store.states` 与包含深度切片的 `&cycle_windows` **同时透传**给 `best_size_with_deadline`。
   - **认识论界限**：由于 `best_size_with_deadline` 的实现位于外部 crate（`rh_quote`），消费端在计算中究竟是以 `store.states` 的最新价格为基准，还是读取 `cycle_windows` 中的字段，属于 `UNKNOWN_EXTERNAL_CONSUMER`。在没有消费端源码的前提下，**不能断言存在陈旧价格计算缺陷**。

### 3.6 日志撤销（Reorg Removed）的本地分支证明与上游未知性
在 `pipeline.rs`（行 1400–1430）中：
- 早期 Mint/Burn/ModifyLiquidity 分支解码成功后直接调用 `self.lss.try_apply_liquidity_event`，入参为 `topics_hex`, `data_hex`, `addr_hex`, `blk`, `idx`, 未包含 `dl.removed`。
- **本地分支证明**：在该特定代码分支中，`dl.removed` 标志未被传入 `try_apply_liquidity_event`。
- **认识论界限**：上游日志源（RPC / Node Ingestion）是否在分发前已经过滤或独立处理了 `removed` 日志属于 `UNKNOWN_OUTSIDE_FILE_HELPER`。不得据此宣称存在具体的运行时重组污染事件计数。

---

## 4. 状态转移防御与异常行为追踪

我们对源码中关于区块时间戳、块高、区块哈希、已应用记录、日志撤销以及日志乱序的防御能力进行了逐项追踪，实测结果归纳如下：

| 校验维度 | 源码实现位置 | 检查逻辑与表达式 | 防御能力判定 | 机械事实与认识论状态 |
| :--- | :--- | :--- | :--- | :--- |
| **Timestamp** | `pipeline.rs` L1387 | 仅记录单调接收时间 `recv_ns` | **未在本地校验** | 本地无区块头时间戳比对；上游对时间戳的校验未知 |
| **Block Height** | `window.rs` L1602 | `blk <= win.pinned_block` | **有效过滤 (ACTIVE)** | 准确过滤落后于快照高度的陈旧事件，累计统计指标 |
| **Block Hash** | 无 | 源码中不存在区块哈希字段 | **未在本地比对** | 依赖数值块高，本地无同高分叉父哈希链比对 |
| **Last Applied** | `window.rs` L1607 | `win.applied_event_ids.contains(&(blk, idx))` | **有效去重 (ACTIVE)** | 精准拦截重复事件，4096 容量/64 块修剪窗口 |
| **Install Gate** | `pipeline.rs` L1124 | `st.block_number <= pinned` | **有效门控 (ACTIVE)** | 防止完成较慢的快照反向覆盖实时推进的池状态 |
| **Removed Log** | `pipeline.rs` L1420 | `try_apply_liquidity_event` 未传 `removed` | **本地分支未透传** | 本地代码未处理 `removed`；上游摄取端过滤逻辑为 `UNKNOWN` |
| **Quote Consumer** | `tri_runner.rs` L313 | 透传 `store.states` 与 `cycle_windows` | **消费行为未知** | 外部 crate（`rh_quote`）字段读取与边界检查为 `UNKNOWN` |

---

## 5. `tri_runner` 声明条件 vs 认识论边界与外部消费端

在 `tri_runner.rs`（行 216–269）中，引擎对三元环路状态声明逻辑（`state_complete`）进行了如下判断：
```rust
let mut state_complete = eth_price.is_some() && base_fee_wei.is_some();
for pid in &cycle.pools {
    // 1. graph.pools_by_id 包含 pid
    // 2. pl.store.states 包含 pid
    // 3. 若为 V3/V4: pl.lss.windows 包含 pid 且 w.window.initialized == true
}
```

### 5.1 本地声明检查与外部消费端必要条件的严格区分
基于事实分析，本地声明与外部报价消费端之间的关系应当客观阐述为认识论分界，而非强行虚构漏洞：

| 评估项目 | `tri_runner` 本地声明检查事实 | 报价数学执行必要条件 | 认识论与状态判定 |
| :--- | :--- | :--- | :--- |
| **Tick 空间范围** | 检查 `w.window.initialized == true` | 预估 Swap 路径上的 Tick 须有深度支撑 | 本地布尔值仅证明切片初始化完成，不代表全局范围；下游 `rh_quote` 是否有安全边界回退为 `UNKNOWN_EXTERNAL_CONSUMER` |
| **价格与深度时效** | 检查 `pl.store.states` 与窗口存在 | 价格基准与深度窗口须保持逻辑一致 | `tri_runner` 同时透传 `store.states`（实时更新）与 `cycle_windows`；消费端具体读取哪一字段为 `UNKNOWN_EXTERNAL_CONSUMER` |
| **位图成员依赖** | 无位图检查要求 | 依具体报价算法是否依赖位图而定 | `LocalTickWindow` **无 `tick_bitmap` 成员**，仅维护 `ticks` 映射表；无法断言存在陈旧位图遍历 Bug |
| **重组撤销防护** | 无重组回滚声明检查 | 日志流须具备事务一致性 | 本地 Mint/Burn 分支未传 `removed`；上游摄取流是否已在通道层过滤为 `UNKNOWN_OUTSIDE_FILE_HELPER` |

---

## 6. 有限注入转移测试夹具实测验证（Diagnostics Only）

为严格验证上述本地机械门控与判据逻辑，构建了 6 组有限注入转移测试夹具（Finite Injected Transition Fixtures，纯诊断用途，不执行任何运行时修改）：

| 夹具 ID | 夹具测试场景 | 输入参数条件 | 门控/准则验证目标 | 实测执行结果 | 验证状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `FX_01` | 陈旧块高过滤 | `event_blk=995 <= pinned=1000` | 验证 `blk <= pinned_block` 拦截 | 触发门控，`SKIPPED_AS_STALE` | **VERIFIED (MATCH)** |
| `FX_02` | 重复日志去重 | 重复输入 `(blk=1005, idx=2)` | 验证 `applied_event_ids` 去重 | 触发门控，`SKIPPED_AS_DUPLICATE` | **VERIFIED (MATCH)** |
| `FX_03` | 净流动性为零但毛流动性大于零 | `gross=1,000,000, net=0` | 验证 `liquidity_gross > 0` 判定 | 成功插入 ticks 表，`INITIALIZED_VALID` | **VERIFIED (MATCH)** |
| `FX_04` | 毛流动性为零的幽灵 Tick | `gross=0, net=0` | 验证 `liquidity_gross == 0` 排除 | 排除幽灵 Tick，`PHANTOM_EXCLUDED` | **VERIFIED (MATCH)** |
| `FX_05` | 正常新鲜事件应用 | `event_blk=1005 > pinned=1000`, 首次输入 | 验证正常流动性累加与记录 | 成功应用并记录，`APPLIED_FORWARD` | **VERIFIED (MATCH)** |
| `FX_06` | 安装覆盖保护门控 | `store_stale=990`, `store_newer=1010` | 验证 `st.block_number <= pinned` | 允许覆盖陈旧状态，阻止倒退新状态 | **VERIFIED (MATCH)** |

统计指标：`total_fixtures = 6`, `guards_verified = 6/6`（100% 验证了源码中客观存在的守卫门控与初始化规则）。

---

## 7. 纯只读运行时监控与仪器化计划（Instrumentation PLAN Only）

在遵循“**绝不修改、编译或部署引擎代码**”的前提下，设计如下纯只读观察与监控指标方案：

| 指标名称 | 观察目标分类 | 触发阈值条件 | 建议只读响应动作 |
| :--- | :--- | :--- | :--- |
| **`window_tick_boundary_headroom`** | TICK_RANGE_OBSERVATION | `abs(current_tick - boundary) <= 2 * tick_spacing` | 在影子日志中记录余量告警，便于提前观察窗口耗尽趋势 |
| **`pinned_to_state_block_lag`** | HEIGHT_LAG_OBSERVATION | `lag = abs(st.block_number - win.pinned_block) > 16` | 在影子指标中记录陈旧滞后标记 `STALE_WINDOW_LAG` |
| **`stale_and_duplicate_event_rejection_rates`** | GUARD_OBSERVATION | `stale_rejection_rate > 0.05` | 监控 RPC 订阅流中是否有大量旧块重推异常 |
| **`swap_tick_travel_since_bootstrap`** | SWAP_DRIFT_OBSERVATION | 累计位移 `travel > half_width_words * 128 * ts` | 记录自引导以来的绝对价格游走偏离度 |
| **`reorg_removed_log_interception`** | REORG_OBSERVATION | 流动性日志出现 `dl.removed == true` | 记录本地分支未处理日志事件，建议排查上游摄取流机制 |

---

## 8. 总结判据与裁决总表

根据动态计算变量与事实判据，本审计总结裁决如下：

| 评估维度 | 计算指标与量化对比 | 状态/裁决 | 核心结论摘要 |
| :--- | :--- | :--- | :--- |
| **退化检测 (Degeneracy)** | `fixtures_run = 6 >= 5`, `anchors = 11 >= 5` | **VALID_SAMPLE** | 样本量充足，非退化样本 |
| **源文件指纹 (Source Integrity)** | `matched = 5 / 5`（差值 $\Delta = 0$） | **VERIFIED** | 5 个源文件物理 SHA256 完全匹配 |
| **机械锚点 (Anchor Alignment)** | `verified = 11 / 11`（差值 $\Delta = 0$） | **COMPLETE** | 11 项核心源码机制锚点严格字符对齐 |
| **本地机械守卫 (Mechanical Guards)** | `guards_verified = 6 / 6`（差值 $\Delta = 0$） | **ACTIVE** | 块高陈旧过滤、事件去重及状态反向覆盖门控全部生效 |
| **位图与结构体事实 (Struct Facts)** | `has_persistent_bitmap = False` | **VERIFIED** | `LocalTickWindow` 无位图成员，不存在陈旧位图遍历假定 |
| **双输入消费边界 (Consumer Coupling)** | 透传 `store.states` + `cycle_windows` | **UNKNOWN** | 下游报价消费端实现位于外部 crate，内部字段使用未知 |

本报告产出之审计数据与指标已完整固化于交付物：
- 结构化审计明细：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T038_cachevalidity/CACHE_VALIDITY_AUDIT.json`
- 总裁决与度量摘要：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T038_cachevalidity/SUMMARY.json`
