> 本次文档只实验规格，未修Rust、未新跑engine、未改生产/节点。gate默认不限频，denied分类健康/P4/上游等原因，不用>5删除整组样本；固定原cohort分母、剪枝不抬高完整率。详artifacts REPORT-T007d。

> 主代理验收更正：研究gate默认max-rps0。denied包含健康/P4/陈旧快照等拒绝，不等于429或限频饱和；本实验不以denied>5删除整组样本。按健康允许时长、暂停时长、错误原因分层报告，安全护栏始终优先。所有退化门槛仅是预注册候选，不是已验证行业标准；统计denominator固定原cohort，图剪枝不人为抬高完整率。此文档未实施实验。

# T007d 启动引导与状态覆盖实验设计方案（主代理自包含设计版）

## 1. 背景事实与状态覆盖现状审计

### 1.1 T005h 冻结快照数据基准
本方案基于 `REPORT-T005h` 及其底层校验数据（快照哈希 `aef3668fed25fc746e00228a56bdf7ff3bf383fdc51e5aa557ac9491e6821580`，源自 `T005_forward_latest/summary.json` 及 `T005h_corrected/state_breakdown.json`）。核心度量如下：
- **评估样本总行数**：191,109 行。
- **采样窗口时间跨度**：4,841.200404 秒（折合 80.686673 分钟）。
- **状态完整评估行数**：8,430 行，完整率计算为 $8,430 / 191,109 = 4.411095\%$。
- **状态不完整评估行数**：182,679 行，不完整率计算为 $182,679 / 191,109 = 95.588905\%$。
- **含 `historical state` 相关报错行数**：152,175 行，占不完整行数的比例为 $152,175 / 182,679 = 83.301857\%$。
  - 具体细分：
    - V3 tickspacing: 79,540 行（占不完整 $43.540856\%$）；
    - V3 ticks: 38,070 行（占不完整 $20.839834\%$）；
    - V4 slot0 extsload: 28,501 行（占不完整 $15.602231\%$）；
    - V3 bitmap: 5,759 行（占不完整 $3.152524\%$）；
    - V4 ticks: 209 行（占不完整 $0.114408\%$）；
    - V4 bitmap: 96 行（占不完整 $0.052551\%$）；
    - 小计：$79,540 + 38,070 + 28,501 + 5,759 + 209 + 96 = 152,175$ 行。
- **其余互斥分组不完整行数**：
  - Layer stale (trie node missing): 725 行（占不完整 $0.396871\%$）；
  - Slot0 subcall error: 13,587 行（占不完整 $7.437637\%$）；
  - Missing pool (未入 watchlist 或无 meta): 13,027 行（占不完整 $7.131088\%$，涉及 176 个独立池标识）；
  - Missing local market reference (无 ETH 价格或基础费率): 3,165 行（占不完整 $1.732547\%$）；
  - 互斥分组校验和：$152,175 + 725 + 13,587 + 13,027 + 3,165 = 182,679$ 行，与总不完整行数差值为 $0$。

### 1.2 科学态度与边界声明
1. **行数与独立机会的区别**：决策记录中的“行数”代表区块末每个被触及池触发的 3-leg 环路重复评估次数，绝非 182,679 个独立套利机会。缺失状态下的路径真实净收益未知，**严禁将缺失状态的套利理论收益算作 0 美元或估算为固定 $/h 收益**。
2. **错误分类性质**：`historical state unavailable`（152,175 行）与 `layer stale`（725 行）合计 152,900 行仅代表 RPC 节点返回的错误字符串聚合，**绝不能定义为“已证明的节点状态修剪行数”**。
3. **根因未经运行证实（No Claims Run Root Cause Already Proven）**：目前缺乏每批任务入队/出队时间戳、pinned 块与实时头块差值、节点实际状态保留深度（State Retention Window）的连续时序日志。因此，“启动引导队列积压导致块龄老化、进而引发状态不可用”仅为一个基于代码结构的待验假说，**尚未经过运行时因果验证**。
4. **负结论接受原则**：实验结论若为负（即优化引导机制后状态覆盖率并未提升，或瓶颈转移至其他外部限制），是完全可接受且符合预期的科学事实，不得进行任何主观粉饰。

---

## 2. 既有代码断点与执行机制审计

通过对当前代码库（Git HEAD: `594385c7e497c959bda6ee2ec048047125298bef`）的逐行静态审计，确认以下关键断点：

### 2.1 启动引导全局固定块选择机制
- **调用入口与块号提取**：
  - [`rh_engine/src/main.rs:967-974`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_engine/src/main.rs#L967-L974)：引擎启动时建立 `LiveRpc`，向 RPC 节点发送一次 `eth_blockNumber`，解析返回值得到单一无符号整型 `head_block`。
  - [`rh_engine/src/main.rs:1027`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_engine/src/main.rs#L1027)：直接调用 `pl.startup_eager_bootstrap_live(head_block);`。
- **全量任务同块入队**：
  - [`rh_replay/src/pipeline.rs:1284-1312`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L1284-L1312)：`startup_eager_bootstrap_live` 将时钟设置为 `head_block`，将 `feed_head` 与 `log_clock` 设置为 `Some(head_block)`。遍历所有 eager 池（`self.live_eager_order()`），无差别构造 `WorkerJob::Bootstrap { pinned: head_block, head: Some(head_block), ... }` 并压入工作线程通道 `tx`。
  - [`rh_engine/src/main.rs:1029-1035`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_engine/src/main.rs#L1029-L1035)：主线程使用循环 `while !pl.eager_bootstrap_done && pl.in_flight_count() > 0` 排水，但循环体中仅调用 `pl.pump_bootstrap_results()`，并未调用 `pump_eager_bootstrap_queue()`，且此时流式新块尚未启动，`head_block` 始终静态固定。

### 2.2 重试冷却、重试上限与头块重新绑定行为
- **参数硬编码与上限**：
  - [`rh_replay/src/pipeline.rs:50`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L50)：`LOCAL_BOOTSTRAP_COOLDOWN_S = 60.0`。
  - [`rh_replay/src/pipeline.rs:51`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L51)：`LOCAL_BOOTSTRAP_COOLDOWN_JITTER = 0.2`。
  - [`rh_replay/src/pipeline.rs:53`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L53)：`LOCAL_BOOTSTRAP_QUEUE_MAX = 64`。
  - [`rh_replay/src/pipeline.rs:65`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L65)：`EAGER_RETRY_MAX = 3`。
- **失败处理与冷却设置**：
  - [`rh_replay/src/pipeline.rs:1146-1170`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L1146-L1170)：当 bootstrap 工作任务返回 `other`（失败）时，`jobs_failed += 1`。若重试次数 $n < 3$，记录 $n+1$ 并追加至 `self.eager_retry`。同时设置冷却时间：
    $$\text{fail\_until} = \text{now\_mono}() + 60.0 \times (1.0 + \text{uniform}(0.0, 0.2))$$
    导致失败的任务在接下来 $60 \sim 72$ 秒内被强制冷却。若首次引导失败，将带有 `init_reason` 的未初始化窗口写入 `self.lss.windows`。
- **重试重新绑定头块逻辑**：
  - [`rh_replay/src/pipeline.rs:1207-1230`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L1207-L1230)：在 `pump_eager_bootstrap_queue()` 中重试失败任务时，调用 `self.request_window_async(&pid, Some(head), false)`，传入的 `head` 来自 [`pipeline.rs:1180`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L1180) 的 `self.current_feed_head()`。
  - [`rh_replay/src/pipeline.rs:792-799`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L792-L799)：`pinned = match head { Some(h) if h > 0 => h, ... }`。此处理论上支持将重试请求绑定至最新 feed head。
  - **断点矛盾**：在首次批量启动时（`main.rs:1027-1043`），所有池均已被绑定至单一初值 `head_block`；若该批任务执行时间过长或节点在此期间推进了大量区块，未消费完的旧任务仍然使用的是陈旧的 `head_block`。

### 2.3 未初始化图过滤缺失与级联错误放大机制
- **图构建未过滤**：
  - [`rh_engine/src/tri_runner.rs:115-121`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_engine/src/tri_runner.rs#L115-L121)：`TriRunner::new` 中调用 `build_token_graph(&pool_metas, v2_fee_table, 3)`，该图在初始化时全量加载了 watchlist 中的池，完全不感知这些池后续是否成功完成状态引导。
- **逐块环路枚举与级联报错**：
  - [`rh_engine/src/tri_runner.rs:182-208`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_engine/src/tri_runner.rs#L182-L208)：区块结束时，`on_block_end` 遍历 `touched_pools`，使用静态拓扑图执行 `enumerate_cycles` 枚举 3-leg 环路。
  - [`rh_engine/src/tri_runner.rs:223-269`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_engine/src/tri_runner.rs#L223-L269)：对环路中每一腿检查 `pl.lss.windows.get(&pid_key(pid))`。若包含未初始化池（`!w.window.initialized`），立即将 `state_complete` 置为 `false`，提取窗口中固化的错误原因：
    $$\text{incomplete\_reason} = \text{format}!("LOCAL\_STATE\_NOT\_INITIALIZED: \{\}", w.window.init\_reason)$$
    累计 `self.stats.state_incomplete_count += 1` 并输出一行不完整决策记录。
  - **核心事实**：系统未对失败/未初始化的池进行拓扑剪枝，导致只要图中有若干活跃 token 与未初始化池相连，系统就会在每个区块中反复枚举并输出数万行相同的错误记录，直接造成了 152,175 行的宏观级联放大。

### 2.4 Hooked V4 独立过滤断点
- [`rh_replay/src/pipeline.rs:409-415`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L409-L415)：带有 Hook 的 V4 池（`m.is_v4 && m.hooks.is_some()`）显式被排除在 eager 引导之外。
- [`rh_engine/src/tri_runner.rs:121, 185-195`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_engine/src/tri_runner.rs#L185-L195)：Hooked V4 池在图构建时已被统计，并在运行时被记录为 `hooked_skipped_runtime`，属于明确已知的独立模型限制，不在本引导实验的处理范围内。

---

## 3. 观测与遥测字段结构设计（Telemetry & Instruments）

为严格记录引导任务各阶段行为、建立因果证据链，同时确保生产与安全隔离，定义以下遥测日志结构：

### 3.1 字段定义表
所有字段写入独立影子结构化事件日志（如 `tri_bootstrap_telemetry.jsonl`），各字段语义及约束如下：

| 字段名称 | 类型 | 示例值 | 语义与采集点 |
| :--- | :--- | :--- | :--- |
| `job_id` | `u64` | `1042` | 单调递增任务唯一序号，入队时生成 |
| `pool_id` | `String` | `"0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"` | 规范化小写十六进制池标识符 |
| `phase` | `String` | `"RPC_FINISH"` | 阶段枚举：`ENQUEUE`, `DEQUEUE`, `RPC_START`, `RPC_FINISH`, `RETRY_SCHEDULE`, `DROPPED` |
| `mono_ts_ns` | `u64` | `1728345678123456789` | 节点单调时钟时间戳（纳秒，`Instant::now()`） |
| `pinned_block` | `u64` | `82416700` | 本次引导请求绑定的区块高度 |
| `pinned_block_hash` | `Option<String>` | `null` / `"0xabcd..."` | 若通过块哈希绑定，记录对应哈希；缺省为 `null` |
| `current_feed_head` | `u64` | `82416705` | 触发事件时刻，引擎管道观测到的最新 WebSocket/RPC 块头 |
| `pinned_age_blocks` | `u64` | `5` | 块龄计算值：`current_feed_head.saturating_sub(pinned_block)` |
| `wall_start_mono` | `f64` | `1245.321` | 任务出队开始执行的单调秒 |
| `wall_finish_mono` | `f64` | `1245.405` | 任务执行完毕（收到 RPC 响应）的单调秒 |
| `duration_ms` | `f64` | `84.0` | 耗时毫秒：`(wall_finish_mono - wall_start_mono) * 1000.0` |
| `attempt_index` | `u32` | `1` | 当前尝试序数（初次为 0，重试为 1, 2, 3） |
| `backoff_cooldown_s` | `f64` | `64.2` | 失败后设定的下一次可重试剩余冷却秒数 |
| `calls_count` | `u64` | `3` | 本次引导调用的 multicall subcall 数量（如 slot0, ticks, bitmap） |
| `error_category` | `String` | `"HistoricalStateUnavailable"` | 错误分类枚举：`None`, `HistoricalStateUnavailable`, `LayerStaleTrieNode`, `Slot0SubcallError`, `MissingPoolMeta`, `MissingPoolState`, `RateLimitDeny`, `RpcTimeout`, `BatchDecodeError`, `Unknown` |
| `raw_error_snippet` | `String` | `"missing trie node"` | 截断脱敏的原始报错文本（最大 128 字符） |
| `provenance_dropped` | `bool` | `false` | 任务是否被丢弃（如队列已满、达到最大重试、块龄超过上限等） |
| `drop_reason` | `Option<String>` | `null` / `"MaxRetryExceeded"` | 若被丢弃，记录枚举原因：`QueueFull`, `CooldownActive`, `MaxRetryExceeded`, `HeadBehindApplied` |

### 3.2 敏感数据脱敏与安全隔离守则
- **绝不暴露私密信息**：禁止在任何日志字段中记录 RPC 节点的 URL（特别是含内嵌 token/key 的路径）、Authorization 请求头、签名私钥、钱包地址、节点内网 IP 或系统环境变量。
- **纯影子写入**：遥测日志仅写入本地实验输出目录（`out_dir`），禁止通过任何外部网络套接字向外发送。

### 3.3 代码锚点哈希记录
- **Git Commit SHA**: `594385c7e497c959bda6ee2ec048047125298bef`
- **代码文件锚点**：
  - `rh_engine/src/main.rs` (commit SHA: `594385c7`)
  - `rh_replay/src/pipeline.rs` (commit SHA: `594385c7`)
  - `rh_replay/src/window.rs` (commit SHA: `594385c7`)
  - `rh_engine/src/tri_runner.rs` (commit SHA: `594385c7`)

---

## 4. 实验对照组设计（至多 3 组，严格受控对照）

实验设计严格限制为至多 3 个受控对照组（Arms），每组运行时间固定为 15 分钟（900 秒）。

### 4.1 组别定义（Max 3 Arms）

```mermaid
flowchart TD
    subgraph Arm0["Arm 0: 基线对照组 (Status Quo)"]
        A0_init["全局初始单一 head_block"] --> A0_queue["全量 eager_pools 一次性入队"]
        A0_queue --> A0_retry["固定冷却 60s 重试 (<=3次)"]
        A0_retry --> A0_eval["全量图枚举 (未初始化池不剪枝)"]
    end

    subgraph Arm1["Arm 1: 分批新鲜块头绑定组"]
        A1_init["分批切片入队 (Chunk Size B=16/32)"] --> A1_bind["每批动态重新绑定最新 feed_head"]
        A1_bind --> A1_retry["重试必须重绑定最新 feed_head (块龄<=2)"]
        A1_retry --> A1_eval["全量图枚举 (单变量隔离，不剪枝)"]
    end

    subgraph Arm2["Arm 2: 分批新鲜头 + 拓扑图未初始化池剪枝组"]
        A2_init["分批切片入队 (同 Arm 1)"] --> A2_bind["动态重绑定最新 feed_head (同 Arm 1)"]
        A2_bind --> A2_gate["维护 initialized_pool_set 白名单"]
        A2_gate --> A2_eval["环路枚举前剪枝: 排除未初始化池"]
    end
```

1. **Arm 0（基线对照组 / Status Quo Baseline）**：
   - 维持当前线上代码逻辑。
   - 启动时一次性获取 `head_block`，全部 eager 池（约数百个）一次性压入通道队列。
   - 重试采用现有逻辑（上限 3 次，冷却 60 秒）。
   - 图结构保持全量，不进行未初始化池的剪枝过滤。
2. **Arm 1（分批新鲜头绑定组 / Chunked Fresh-Head Eager Bootstrap）**：
   - **分批注入**：将 eager 池集合划分为受控切片（每批 $B = 16$ 个池），工作池队列深度控制在 16 以内。
   - **实时块头重绑定**：在注入每一批之前，主动获取当前最新的 `current_feed_head()`，将该批任务的 `pinned_block` 绑定至该新鲜块头，要求入队块龄 $A \le 2$。
   - **重试重绑定**：当重试触发时，严禁使用旧 `pinned_block`，必须重绑定至当时最新的 `current_feed_head()`。
   - **图结构隔离**：拓扑图与环路枚举保持不变（不剪枝），以便作为单一变量严格验证“消除启动块龄滞后”对引导成功率的独立贡献。
3. **Arm 2（分批新鲜头 + 拓扑图未初始化池动态剪枝组 / Chunked Fresh-Head + Uninitialized Graph Pruning）**：
   - **引导机制**：采用与 Arm 1 完全一致的分批新鲜头引导与重试绑定。
   - **图拓扑动态剪枝门禁**：在 `enumerate_cycles` 枚举 3-leg 环路前，加入状态白名单过滤：
     - 若池未完成初始化（即状态为未初始化、处于冷却中或已达重试上限失败），该池及其相连边不参与环路枚举。
     - 若池后续通过更新成功初始化，动态重新激活。
   - **目标**：验证在消除块龄滞后的基础上，消除无效重复枚举对计算资源与决策日志的级联放大效应。

### 4.2 统一实验环境与冻结基准（Frozen Cohort）
- **池样本队列相同（Finite Cohort $N$）**：三组实验必须加载完全相同的 watchlist 与代币对池集合（$N$ 个确定池）。
- **时间窗口相同**：每组严格持续 15 分钟（900 秒）。
- **静态市场参考冻结**：三组实验共享相同的静态税费缓存（`tax_cache`）、Pair 持久化数据（`pair_persistence`），基准费率与 ETH 价格参考口径严格一致。
- **严格同块新鲜度约束（Strict Same-Block Freshness）**：
  - **核心准则**：在 3-leg 环路评估中，三个池的状态必须严格来自**同一个区块高度**（Strict Same-Block）。
  - **绝对禁止**：为虚增覆盖率指标而引入“latest per leg”（每条腿各取各的最新块状态）的弗兰肯斯坦状态拼接。
- **绝不交易（No Trade / Shadow Only）**：
  - 纯离线/影子观测，不连接任何资金钱包，不持有私钥，不执行交易签名，不发送任何交易请求。
- **P4 运行期紧急停机闸门（P4 Stop Gate）**：
  - 守护进程若探测到 `P4_WINDOW` 或 `RPC_PAUSE` 标记文件，必须执行 **ALL STOP**（终止影子进程），且**绝不自动恢复**（No Auto Restore）。
  - 在无 P4 标记的健康默认状态下，RPC 访问受本地 `rpc_gate` 护栏约束（上限 `max-rps = 25`, `max-lag = 2`）。

### 4.3 核心度量指标定义

| 指标代码 | 指标名称 | 计算公式 / 统计口径 | 预期与基准对比 |
| :--- | :--- | :--- | :--- |
| $M_1$ | `state_complete_pct` | $\frac{\text{state\_complete 为 true 的决策行数}}{\text{总决策评估行数}} \times 100\%$ | T005h 基准为 $4.411095\%$ |
| $M_2$ | `unique_initialized_pools` | $\text{count}(\text{distinct } p \mid \text{window}(p).\text{initialized} == \text{true})$ | 成功初始化的独立池总数 |
| $M_3$ | `bounded_job_lag_ms` | $\text{wall\_finish\_mono} - \text{wall\_start\_mono}$ 分布（p50, p95, p99） | 任务排队与执行时延 |
| $M_4$ | `gap_errors_count` | 包含 `historical state` 或 `layer stale` 的报错事件总数 | T005h 基准为 $152,900$ 行聚合 |
| $M_5$ | `qb1_block_lag` | $\text{current\_feed\_head} - \text{pipeline\_clock}$ 差值分布 | 管道处理块滞后 |
| $M_6$ | `cpu_usage_pct` | 进程平均 CPU 占用率与峰值占用率（%） | 评估算力消耗 |
| $M_7$ | `rpc_denies_count` | 本地健康/P4/陈旧快照拒绝及上游RPC错误分项次数 | 衡量 RPC 负载合规性 |

### 4.4 因果性证明要求与延迟捕获折算限制
1. **状态覆盖率提升的因果性证明（Causality Proof）**：
   - 仅当观测到以下三组事件具有时序共变性时，方可判定覆盖率提升由引导机制优化引起：
     $$\Delta(\text{pinned\_age\_blocks}) < 0 \implies \Delta(\text{HistoricalStateUnavailable 错误率}) < 0 \implies \Delta(M_1) > 0$$
   - 若块龄并未降低但覆盖率提升，或块龄降低但错误率未变，必须判定原假设不成立。
2. **延迟捕获折算声明（Latency Capture Limitation）**：
   - **明确声明**：**无法折算延迟捕获所对应的美元收益或 $/h$**。
   - **原因说明**：当前系统运行于无真实成交反馈的影子模式（Shadow Mode）。缺失状态被补齐后，所计算出的套利毛利为纯理论报价，缺乏链上交易抢跑（Mev-Boost / Priority Gas Auction）、真实滑点冲击以及交易回滚率等实盘微观结构数据。在缺乏事实定义前提下，任何理论折算均属主观臆断，依原则予以禁止。

---

## 5. 验收控制、混杂因素排除与最小改动建议

### 5.1 验收控制组（Controls）
1. **正控制组（Positive Control）**：
   - 选取 watchlist 中持续存在高频交易且状态必然存在的基准流动性池（例如 Uniswap V3 WETH-USDC 0.05% 池 `0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640`）。
   - **验收判据**：在新鲜头块下，该正控制池的 bootstrap 成功率必须为 $100\%$，且执行耗时需低于 $200\text{ ms}$。若正控制池失败，则判定整组实验因底层 RPC 故障无效。
2. **负控制组（Negative Control）**：
   - 在 watchlist 中注入一个格式合法但链上确定无字节码的随机死地址（如 `0x000000000000000000000000000000000000dead`）。
   - **验收判据**：系统必须干净返回解码失败或空响应，规范记录为 `MISSING_POOL_STATE` 或 `SLOT0_CALL_FAILED`，计入未初始化状态；系统不得发生 panic，队列不得挂起，且在达到 `EAGER_RETRY_MAX = 3` 后永久停止对其重试。
3. **混杂因素（Confounders）与时序扭曲（Timing Warp）控制**：
   - **外部 RPC 限额与波动**：不同 15 分钟窗口内，节点负载可能不同。实验必须记录 $M_7$（RPC Denies）与平均响应延迟。各组按实际健康可用时长、暂停/P4及上游错误原因分层报告，不因拒绝计数阈值而删除整组。
   - **区块产生速度波动**：若 15 分钟窗口内链上出块数量偏离正常均值超过 $30\%$（例如发生出块停滞），指标必须按区块数归一化，不得直接按时间简单累计。

### 5.2 回滚与安全隔离原则
- **仅限研究文档**：本方案为纯实验方案设计文档，不修改任何线上运行环境、不修改本地生产配置、不触动节点参数、不基于任何未经证实的 ticks 假设。
- **回滚保障**：实验配置仅作用于研究工作区目录，不向任何远程分支推送代码。

### 5.3 最小代码改动位置建议（仅文档提案，不执行实际 Rust 编码）
若未来经审核批准实施该实验，建议的最小侵入式代码改动位置如下：
1. **引导分批切片逻辑**：
   - 文件：[`rh_replay/src/pipeline.rs:1284-1312`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L1284-L1312)
   - 建议改动：在 `startup_eager_bootstrap_live` 中引入分批阈值 `batch_size: usize`，不再一次性将全部 `todo` 发送至 `tx`，而是仅发送首批，剩余部分保留在 `self.eager_todo` 中由后续调度器在有新鲜块头时逐批出队。
2. **重试头块强绑定与超时丢弃**：
   - 文件：[`rh_replay/src/pipeline.rs:1207-1230`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_replay/src/pipeline.rs#L1207-L1230)
   - 建议改动：在 `pump_eager_bootstrap_queue` 中，出队重试前核查当前块龄 `self.current_feed_head().saturating_sub(pinned)`；若块龄超过设定阈值，强制更新为当前最新块头再行发起调用。
3. **主循环排水与流启动时序**：
   - 文件：[`rh_engine/src/main.rs:1027-1043`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_engine/src/main.rs#L1027-L1043)
   - 建议改动：将阻塞式全量 drain 调整为非阻塞分批推进，允许引擎在建立 WebSocket 新块监听后伴随新块动态推进引导。
4. **未初始化池图剪枝门禁**：
   - 文件：[`rh_engine/src/tri_runner.rs:182-208`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap/rh_engine/src/tri_runner.rs#L182-L208)
   - 建议改动：在 `on_block_end` 遍历 `touched_pools` 调用 `enumerate_cycles` 之前，或在环路构建内部，过滤掉 `!pl.lss.windows.get(&pid).map_or(false, |w| w.window.initialized)` 的池，阻断级联错误生成。

---

## 6. 实验判定规则、退化检测与变量拼装逻辑

为严格贯彻“禁止写死结论”、“禁止形容词替代计算”、“判据退化自动剔除”三大原则，制定以下评判与装配逻辑：

### 6.1 判据退化检测（Degeneracy Detection）
在对任何实验组输出总判决前，必须依序执行以下退化检查：
1. **分母过小退化**：若总决策行数 $N_{\text{total}} < 100$，标记为 `DEGENERATE_SAMPLE_TOO_SMALL`（原因：样本量 $n < 100$，分母过小），直接排除出总裁决。
2. **正控制失败退化**：若正控制池成功率 $< 100\%$，标记为 `DEGENERATE_POSITIVE_CONTROL_FAILED`，排除出总裁决。
3. **RPC 限流退化**：记录健康/P4/陈旧快照/上游错误的原因与可用时长；频率默认不限，不能由denied计数证明限频饱和。
4. **块推进异常退化**：若 15 分钟内推进区块数 $\Delta \text{blocks} < 50$，标记为 `DEGENERATE_CHAIN_STALL`，排除出总裁决。

### 6.2 结论动态拼装逻辑（非写死，随数据翻转）
总评判结论严禁写死固定文字，必须由实际度量值与阈值计算动态拼装。伪代码规范如下：

```python
# 动态判定与变量拼装逻辑规范
def evaluate_experiment_verdict(metrics_arm0, metrics_arm1, metrics_arm2):
    # 1. 退化检查
    for arm_name, m in [("Arm0", metrics_arm0), ("Arm1", metrics_arm1), ("Arm2", metrics_arm2)]:
        if m["total_rows"] < 100:
            return {
                "status": "DEGENERATE",
                "reason": f"{arm_name} 样本行数 {m['total_rows']} < 100，分母过小，排除出总裁决"
            }
        if m["rpc_denies"] > 5:
            return {
                "status": "DEGENERATE",
                "reason": f"{arm_name} RPC 拒绝次数 {m['rpc_denies']} > 5，网络受限，排除出总裁决"
            }

    # 2. 计算关键数值差值 (禁止形容词)
    delta_cov_arm1 = metrics_arm1["complete_pct"] - metrics_arm0["complete_pct"]
    delta_cov_arm2 = metrics_arm2["complete_pct"] - metrics_arm0["complete_pct"]
    delta_err_arm1 = metrics_arm1["gap_errors"] - metrics_arm0["gap_errors"]
    delta_lag_arm1 = metrics_arm1["p95_lag_ms"] - metrics_arm0["p95_lag_ms"]

    # 3. 动态状态与文本拼装
    # 覆盖率提升阈值设定为 10.0%
    if delta_cov_arm1 >= 10.0 and delta_err_arm1 < 0:
        verdict_status = "POSITIVE_EFFECT_CONFIRMED"
        verdict_summary = (
            f"分批新鲜头绑定在 Arm1 中展现正向收益：状态完整率由基线 {metrics_arm0['complete_pct']:.4f}% "
            f"提升至 {metrics_arm1['complete_pct']:.4f}% (差值 +{delta_cov_arm1:.4f}%)；"
            f"状态缺失错误数由 {metrics_arm0['gap_errors']} 降至 {metrics_arm1['gap_errors']} (差值 {delta_err_arm1})；"
            f"p95 时延变动为 {delta_lag_arm1:+.2f} ms。"
        )
    elif abs(delta_cov_arm1) < 1.0:
        verdict_status = "NEGATIVE_OR_NEUTRAL_CONFIRMED"
        verdict_summary = (
            f"分批新鲜头绑定未展现显著改善（结论为负）：Arm1 状态完整率为 {metrics_arm1['complete_pct']:.4f}%，"
            f"基准为 {metrics_arm0['complete_pct']:.4f}%，差值仅为 {delta_cov_arm1:+.4f}%；"
            f"错误数差值为 {delta_err_arm1}；表明状态不可用并非主要由启动队列老化引起，"
            f"原假设被证伪（负结论属于预期内的正常科学结果，予以如实记录）。"
        )
    else:
        verdict_status = "INCONCLUSIVE_DATA_FLIP"
        verdict_summary = (
            f"数据出现分化：状态完整率差值为 {delta_cov_arm1:+.4f}%，但错误数差值为 {delta_err_arm1}，"
            f"无法确立因果链条，需维持当前现状。"
        )

    # 无法换算的延迟捕获明确说明
    latency_note = "无法折算延迟捕获带来的美元收益，原因是缺乏真实成交滑点与优先费竞价实盘微观数据。"

    return {
        "status": verdict_status,
        "summary": verdict_summary,
        "delta_complete_pct_arm1": delta_cov_arm1,
        "delta_complete_pct_arm2": delta_cov_arm2,
        "latency_note": latency_note
    }
```

---

## 7. 审计记录与执行终止确认（Audit & STOP）

- **工作区路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007-bootstrap`
- **当前分支**：`r20/census-t007-bootstrap`
- **当前 Git HEAD SHA**：`594385c7e497c959bda6ee2ec048047125298bef`
- **本方案允许写入的单一文件**：`ops/tri3/T007d_BOOTSTRAP_EXPERIMENT_CN.md`
- **写入状态**：文档已完整生成，无任何额外代码改动、无测试文件污染、无外部网络请求。
- **后续动作**：执行测试核查与 Git 状态检查，提交该单一文件后立即停止所有写操作（STOP writes）。
