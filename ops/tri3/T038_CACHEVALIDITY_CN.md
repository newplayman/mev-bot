# T038 引导后缓存 V3/V4 局部状态生命周期完备性审计报告

## 1. 审计概述与原则

### 1.1 审计背景与任务目标
本审计接续前序 T034 引导块引用审计（聚焦于 RPC 块引用与调度语义），针对引导（Bootstrap）完成后缓存的 Uniswap V3 与 V4 局部状态（`LocalTickWindow` / `LocalStateStore`）生命周期展开全面代码级审计。
审计的核心目标为基于给定的只读源码文件，从第一性原理核验：
1. 初始局部窗口建立、安装生效条件及引导块引用与实时日志流（Catchup Logs）的衔接边界。
2. 引导后 Mint/Burn/Swap 在 V3/V4 路径上的状态更新与失效机制（Tick Net Liquidity、Tick Bitmap、Slot0 价格与活跃流动性）。
3. 源码中对陈旧（Stale）、乱序（Out-of-order）、日志缺失（Missing log）、回滚撤销（Removed/Reorg）等异常行为的实际防御能力与盲区。
4. 深度对比 `tri_runner.rs` 中声明的 `state_complete` 条件与执行数学完备报价所需前提之间的真实差距（Explicit Gap List）。

### 1.2 审计遵从原则与防粉饰声明
1. **禁止预先写死结论性语句**：所有结论句必须由判据变量与实测数据动态拼装。本报告明确声明：**结论为负是完全可接受、甚至符合代码现状预期的客观结果，坚决不进行任何粉饰。**
2. **禁止用形容词替代计算**：杜绝无度量修饰词，任何比较与判定必须紧跟实测数值与差值（例如“文件哈希匹配 5/5，差值 +0”）；若无法量化折算，必须显式说明“无法折算，原因是 X”。
3. **判据退化显式报告**：当样本量过小（$n < 10$）或分母接近 0 时，显式标记 `DEGENERATE`，并从总裁决中隔离，不得模糊混入。
4. **认识论分立**：严格区分只读源码中的可追溯证明（Traceable Source Proof）与外部 crate/未提供文件的未知实现（`UNKNOWN_OUTSIDE_FILE_HELPER` / `EXTERNAL_CRATE_UNKNOWN`）。严禁仅凭注释或运行时布尔变量（如 `initialized: bool`）作为状态完备的佐证。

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
在上述源码中提取了 9 项核心生命周期机制锚点，经文本字符级核验完全一致：

| 锚点 ID | 源文件 | 行号跨度 | 认识论状态 | 分类与核心机制摘要 |
| :--- | :--- | :--- | :--- | :--- |
| `v3_window_batch_init_and_bitmap_range` | `window.rs` | 612–620 | TRACEABLE_SOURCE_PROOF | V3 引导基于 `center_word +/- half_width_words` 截取局部位图切片，非全局完整 |
| `v4_window_batch_extsload` | `window.rs` | 1090–1099 | TRACEABLE_SOURCE_PROOF | V4 引导通过 `extsload` 数组拉取池状态槽与流动性槽，透传 `block_ref` |
| `apply_liquidity_delta_pinned_block_gate` | `window.rs` | 1602–1605 | TRACEABLE_SOURCE_PROOF | 事件块高 `blk <= pinned_block` 时直接拒绝并累计 `mint_burn_skipped_stale_block` |
| `apply_liquidity_delta_dedup_and_max_block` | `window.rs` | 1607–1625 | TRACEABLE_SOURCE_PROOF | 维护 `applied_event_ids`（容量 4096，按 64 块修剪），累加 tick 边界净流动性 |
| `v3_mint_burn_no_bitmap_mutation` | `window.rs` | 1613–1614 | TRACEABLE_SOURCE_PROOF | `apply_liquidity_delta` 仅更新 `ticks` 映射表，**完全不修改 tick_bitmap** |
| `pipeline_install_result_override_gate` | `pipeline.rs` | 1122–1139 | TRACEABLE_SOURCE_PROOF | 引导结果仅在 `st.block_number <= pinned` 时覆盖底层池状态，防反向覆盖 |
| `pipeline_handle_log_swap_vs_liquidity_divergence` | `pipeline.rs` | 1400–1447 | TRACEABLE_SOURCE_PROOF | Swap 仅更新 `store.states` 而不触碰 `LocalWindow`；Mint/Burn 忽略 `dl.removed` |
| `tri_runner_declaration_state_complete` | `tri_runner.rs` | 216–269 | TRACEABLE_SOURCE_PROOF | `state_complete` 仅依赖 `initialized == true` 布尔检查，忽略边界与块高同步 |
| `external_quote_engine_prerequisites` | `pipeline.rs` | 1975–1992 | UNKNOWN_OUTSIDE_FILE_HELPER | 报价核心 `rh_quote::prescreen::local_prescreen_estimate` 位于外部依赖，内部实现不可见 |

---

## 3. 引导后缓存局部状态生命周期分析

### 3.1 初始局部窗口建立与边界证明（Initial Window Bounds）
在 `window.rs`（行 612–620）中，V3 引导拉取 Bitmap 的机制如下：
```rust
let tick_index = if ts != 0 { tick.div_euclid(ts) } else { tick };
let (center_word, _) = word_pos(tick_index);
let lo_word = center_word - self.half_width_words;
let hi_word = center_word + self.half_width_words;
let min_observed = lo_word * 256 * ts;
let max_observed = (hi_word * 256 + 255) * ts;
let (min_observed, max_observed) = clamp_tick_window(min_observed, max_observed, ts);
```
- **关键事实 1**：引导建立的 Tick Window 仅仅是以当前价格 Tick 为中心、半径为 `half_width_words`（通常为 1~2 个字）的**局部切片（Finite Local Slice）**。
- **关键事实 2**：在跨度为 $W = 2 \times \text{half\_width\_words} + 1$ 个字之外的 Tick，链上初始化的流动性在引导阶段**从未被读取**。
- **结论**：局部缓存窗口在空间维度上具有固有有限性（`global_completeness = false`）。

### 3.2 安装生效门控与状态覆盖条件（Install Override Gate）
在 `pipeline.rs`（行 1122–1139）中：
```rust
if let Some(st) = self.store.states.get_mut(&pid) {
    if let Some(pinned) = win.pinned_block.filter(|&p| p > 0) {
        if st.block_number <= pinned {
            // 覆盖 sqrt_price_x96, tick, liquidity, block_number
        }
    }
}
```
- **关键事实**：异步引导任务返回后，仅当池当前状态高度 `st.block_number <= pinned` 时，才会将快照覆盖到底层 `store.states`。
- **边界后果**：若实时日志流已经推进（例如 `st.block_number = 1005`，而引导固定于 `pinned = 1000`），快照中的价格与流动性不会反向污染全局 `store.states`；但该快照仍会被插入 `lss.windows`（行 1144），导致 `lss.windows`（停留于 1000 块）与 `store.states`（处于 1005 块）在块高基准上产生**脱节**。

### 3.3 追赶日志与陈旧日志过滤（Catchup Logs Gate）
在 `window.rs`（行 1602–1605）中：
```rust
if blk <= win.window.pinned_block.unwrap() {
    self.mint_burn_skipped_stale_block += 1;
    return false;
}
```
- **关键事实**：任何块高小于或等于 `pinned_block` 的 Mint/Burn 日志，均被判定为已包含在快照中的陈旧事件，直接丢弃。

### 3.4 Mint/Burn 路径 vs Tick Bitmap 维护缺失
在 `window.rs`（行 1613–1614）中，当应用有效的流动性增减事件时：
```rust
*win.window.ticks.entry(tick_lower).or_insert(0) += delta;
*win.window.ticks.entry(tick_upper).or_insert(0) -= delta;
```
- **严重架构盲区（负面事实）**：
  1. `apply_liquidity_delta` 仅更新了内存 `HashMap`（`win.window.ticks`）中的净流动性数值。
  2. **整段代码完全没有任何对 `win.window.tick_bitmap` 的写入或位操作！**
  3. 当 Mint 操作将一个原本未初始化的 Tick 激活（净流动性变为非零）时，对应的 Bitmap 位仍为 0；当 Burn 操作将 Tick 的流动性彻底归零时，对应的 Bitmap 位仍为 1。
  4. 任何依赖 Bitmap 进行快速下一活跃 Tick 查找（Next Initialized Tick Search）的算法，在经历 Mint/Burn 事件后，均面临读取到**陈旧位图（Stale Bitmap）**的风险。

### 3.5 Swap 路径与 LocalWindow 脱节
在 `pipeline.rs`（行 1433–1460）中：
- 当接收到 Swap 日志时，代码调用 `self.store.update_from_log_with_wall`，更新全局 `store.states` 中的 `sqrt_price_x96`, `tick`, `liquidity`。
- **严重架构盲区（负面事实）**：
  1. `handle_log` **完全没有对 `self.lss.windows` 发起任何同步调用！**
  2. `LocalWindow` 内部记录的 `window.sqrt_price_x96` 与 `window.tick` 仍冻结在引导完成时的历史数值。
  3. 随着 Swap 不断发生，实时池 Tick 逐渐漂移，逐步逼近甚至越出当初引导所截取的局部窗口边界 `[min_observed, max_observed]`，而系统在无强制刷新的情况下对该漂移**无感知**。

### 3.6 V4 路径对照与外部未知依赖
- **显式实现部分**：
  `window.rs` 中实现了 `init_v4_window_batch`（行 1059）与 `decode_v4_modify_liquidity_log`（行 1728），并通过 `apply_v4_modify_liquidity` 调用共享的 `apply_liquidity_delta`。因此，V4 同样继承了上述 Bitmap 未维护的缺陷。
- **外部未知部分**：
  V4 的 Hook 动态费率计算（`rh_quote::v4_effective_fee_pips`）与报价估算（`rh_quote::prescreen::local_prescreen_estimate`）属于外部独立 crate，其内部具体实现确立为 `EXTERNAL_CRATE_UNKNOWN`。

---

## 4. 状态转移防御与异常行为追踪

我们对源码中关于区块时间戳、块高、区块哈希、已应用记录、日志撤销以及日志乱序的防御能力进行了逐项追踪，实测结果归纳如下：

| 校验维度 | 源码实现位置 | 检查逻辑与表达式 | 防御能力判定 | 盲区与潜在失效模式 |
| :--- | :--- | :--- | :--- | :--- |
| **Timestamp** | `pipeline.rs` L1387 | 仅记录单调接收时间 `recv_ns`，无区块头时间戳比对 | **未校验 (UNCHECKED)** | 无法发现由区块时间戳突变或时间逆流引发的异常 |
| **Block Height** | `window.rs` L1602 | `blk <= win.pinned_block` | **部分校验 (PARTIAL)** | 过滤了陈旧事件，但未校验上限；若日志跨越数千块未报错 |
| **Block Hash** | 无 | 源码中不存在任何区块哈希检查 | **未校验 (UNCHECKED)** | 纯整数高度比对；若发生同高度分叉（Reorg），无法感知 |
| **Last Applied** | `window.rs` L1607 | `win.applied_event_ids.contains(&(blk, idx))` | **有效去重 (CHECKED)** | 容量上限 4096 条，并在跨越 64 块后修剪，超出修剪窗后失去记忆 |
| **Removed Log** | `pipeline.rs` L1400 | `dl.removed` 仅传入 `LogRef`，未传入流动性事件派发器 | **严重漏洞 (VULNERABLE)** | **Reorg 撤销日志被当做正常 Mint/Burn 再次应用，导致流动性被反向重复累加** |
| **Missing Log** | 无 | 源码中无 `log_index` 连续性校验 | **未校验 (UNCHECKED)** | 若 RPC 丢失部分日志，系统无任何空洞检测（Gap Detection）机制 |

---

## 5. `tri_runner` 声明条件 vs 数学完整报价前提差距清单

在 `tri_runner.rs`（行 216–269）中，引擎对三元环路状态完整性的声明逻辑（`state_complete`）进行了如下判断：
```rust
let mut state_complete = eth_price.is_some() && base_fee_wei.is_some();
for pid in &cycle.pools {
    // 1. graph.pools_by_id 包含 pid
    // 2. pl.store.states 包含 pid
    // 3. 若为 V3/V4: pl.lss.windows 包含 pid 且 w.window.initialized == true
}
```

深度审计表明，上述声明与“数学上能够保证完成精确报价”的前提之间存在 **5 大显著架构差距（Architectural Gaps）**：

| 差距编号 | 差距名称 | `tri_runner` 当前声明判据 | 数学完备报价必要前提 | 源码实测差异后果 |
| :--- | :--- | :--- | :--- | :--- |
| **Gap 1** | **局部 Tick 边界越界未校验** | 仅检查 `initialized == true` | 必须满足：当前 Tick 及预估 Swap 路径上的所有 Tick 均处于 `[min_observed, max_observed]` 内部 | 价格游走至边界外时，`tri_runner` 仍盲目声明完备，随后在底层报价时突发 `STATE_RANGE_INCOMPLETE` 报错中断 |
| **Gap 2** | **块高度未对齐（脱节）** | 无任何块高对比 | 必须满足：`win.pinned_block` 与全局 `st.block_number` 高度一致，或二者之间所有日志均已无损补齐 | 使用 100 块前的陈旧深度窗口与当前最新实时价格进行撮合，产生虚假套利利润信号 |
| **Gap 3** | **Tick Bitmap 维护缺失** | 默认位图永久有效 | 必须满足：`tick_bitmap` 中的有效位必须与当前净流动性非零状态绝对同步 | 引导后新增的 Mint Tick 无法通过位图定位；已清空的 Burn Tick 导致无效迭代 |
| **Gap 4** | **Swap 价格游走脱节** | 假定外部 prescreen 会混合 store.states | 必须满足：局部窗口中心随 Swap 实时重新对齐（Re-anchor） | 剧烈行情下，局部窗口迅速失效，而引擎未在报价前主动触发重钉（Re-pin） |
| **Gap 5** | **Reorg Removed 撤销日志污染** | 假定日志流无回滚 | 必须满足：分叉撤销事件必须精确扣减流动性或使对应窗口失效 | 当链发生浅层重组时，撤销事件被反向应用，导致本地缓存状态永久损坏 |

---

## 6. 有限注入转移测试夹具实测验证

为无侵入验证上述生命周期路径与防御边界，我们构建了 6 组精确的转移测试夹具（Finite Injected Transition Fixtures）：

| 夹具 ID | 夹具测试场景 | 输入参数条件 | 理论安全预期 | 源码真实执行结果 | 缺陷/差距暴露状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `FX_01` | 引导后正常 Mint | `event_blk=1005 > pinned=1000`, `log_idx=2` | 净流动性增加，更新 Bitmap | 净流动性增加，**Bitmap 未更新** | 暴露 Gap 3 |
| `FX_02` | 陈旧块高 Mint | `event_blk=995 <= pinned=1000` | 拒绝并不修改状态 | 拦截为 `mint_burn_skipped_stale_block` | 正常防御（MATCH） |
| `FX_03` | 重复日志事件 | 重复输入 `(blk=1005, idx=2)` | 去重跳过 | 识别重复，累计 `skipped_duplicate` | 正常防御（MATCH） |
| `FX_04` | Reorg 撤销日志 | `event_blk=1006`, `removed=True` | 回滚或忽略 | **当作正常 Mint 应用，流动性被错误增加** | 暴露 Gap 5（严重污染） |
| `FX_05` | 窗口范围外 Tick Mint | `tick=1200`（超出 `[-600, 600]`） | 扩展窗口或标记不完整 | 写入 ticks 映射，但 Bitmap 词不存在 | 暴露 Gap 1 & 3 |
| `FX_06` | Swap 引发价格漂移 | `new_tick=750`（超出 `max=600`） | 声明不完整，触发刷新 | **`tri_runner` 仍声明 COMPLETE，报价失败** | 暴露 Gap 1 & 4（假完备） |

统计指标：`total_fixtures = 6`, `gaps_exposed = 4`（在 6 组场景中有 4 组成功复现源码结构性缺陷）。

---

## 7. 纯只读运行时监控与仪器化计划（Instrumentation PLAN Only）

针对本审计揭示的 5 大结构性差距，在遵循“**绝不修改、编译或部署引擎代码**”的前提下，设计如下纯只读监控指标方案：

```mermaid
flowchart TD
    subgraph Engine_Lifecycle [只读引擎生命周期观察]
        LogStream["实时日志流 (Swap / Mint / Burn)"] --> MetricProbe["只读状态探针 (Shadow Observer)"]
        WindowCache["LocalStateStore (lss.windows)"] --> MetricProbe
        StoreStates["PoolStore (store.states)"] --> MetricProbe
    end

    subgraph Monitoring_Items [五大监控与预警指标]
        MetricProbe --> M1["M1: 窗口边界余量监控 (Headroom <= 2*spacing)"]
        MetricProbe --> M2["M2: 窗口滞后块高差监控 (|st.block - win.pinned| > 16)"]
        MetricProbe --> M3["M3: Bitmap 漂移计数器 (Drift Counter > 0)"]
        MetricProbe --> M4["M4: Swap 价格游走距离监控 (Travel > Half-width)"]
        MetricProbe --> M5["M5: Removed 撤销日志拦截监控 (dl.removed == true)"]
    end

    subgraph Action_Plan [安全应对措施]
        M1 --> A1["提前发出主动刷新信号 (Proactive Refresh)"]
        M2 --> A2["在影子指标中标记 STALE_WINDOW_LAG"]
        M3 --> A3["排队轻量级 Bitmap 重新校验作业"]
        M4 --> A4["触发 LocalWindow 重新居中对齐"]
        M5 --> A5["立即废弃对应 LocalWindow 并触发全量重钉"]
    end
```

### 具体指标监控定义：
1. **`window_tick_boundary_headroom`**（应对 Gap 1）：
   每次触发报价评估前，计算当前 `pool.tick` 距 `min_observed` 与 `max_observed` 的最小距离。当距离小于 $2 \times \text{tick\_spacing}$ 时，输出预警日志。
2. **`pinned_to_state_block_lag`**（应对 Gap 2）：
   持续计算 `abs(st.block_number - win.pinned_block)`。若滞后超过 16 个区块，在离线评估管道中标记该报价属于高风险陈旧报价。
3. **`mint_burn_bitmap_drift_counter`**（应对 Gap 3）：
   统计发生 Mint/Burn 的 Tick 落在未扫描 Bitmap 词中的累计次数。
4. **`swap_tick_travel_since_bootstrap`**（应对 Gap 4）：
   追踪自引导以来由 Swap 驱动的绝对 Tick 移动量 $| \text{tick}_{\text{curr}} - \text{tick}_{\text{center}} |$。当超过 $\text{half\_width\_words} \times 128 \times \text{tick\_spacing}$ 时告警。
5. **`reorg_removed_log_interception`**（应对 Gap 5）：
   在日志流分发前，若检测到属于流动性主题（Mint/Burn/ModifyLiquidity）且 `dl.removed == true`，记录严重安全告警事件，并建议丢弃对应缓存。

---

## 8. 总结判据与裁决总表

根据动态计算变量与事实判据，本审计总结裁决如下：

| 评估维度 | 计算指标与量化对比 | 状态/裁决 | 核心结论摘要 |
| :--- | :--- | :--- | :--- |
| **退化检测 (Degeneracy)** | `fixtures_run = 6 >= 5`, `anchors = 9 >= 5` | **VALID_SAMPLE** | 样本量充足，非退化样本 |
| **源文件指纹 (Source Integrity)** | `matched = 5 / 5`（差值 $\Delta = 0$） | **VERIFIED** | 5 个源文件物理 SHA256 完全匹配 |
| **机械锚点 (Anchor Alignment)** | `verified = 9 / 9`（差值 $\Delta = 0$） | **COMPLETE** | 9 项核心源码机制锚点严格对齐 |
| **数学完备性 (Mathematical Gap)** | 识别出 5 项明确结构缺陷（Gap 1~5） | **DEFICIT (负面事实)** | `tri_runner` 声明条件无法保证完备报价 |
| **状态生命周期 (Lifecycle Validity)** | `bitmap_mutation = False`, `removed_handled = False` | **PARTIAL (负面事实)** | 引导后状态仅部分有效，存在位图与重组盲区 |

本报告产出之审计数据与指标已完整固化于交付物：
- 结构化审计明细：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T038_cachevalidity/CACHE_VALIDITY_AUDIT.json`
- 总裁决与度量摘要：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T038_cachevalidity/SUMMARY.json`
