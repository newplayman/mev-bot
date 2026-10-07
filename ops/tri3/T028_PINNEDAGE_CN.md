# T028: 固定 Tick-Bootstrap 状态年龄源级别诊断与最小观测性埋点规范

## 1. 任务背景与核心结论

### 1.1 诊断目标与执行边界
本报告基于实际运行引擎（rh-engine）的物理源码签出文件：
- `live_rpc.rs`
- `worker_pool.rs`
- `tri_runner.rs`
- `main.rs`

以及 T018 Run 4 实际运行态度量数据（`T018_run4_final_metrics.json`），对固定区块/状态哈希引导（pinned tick-bootstrap）的老化失效机制开展机械化源级别审计。
执行严格遵循以下公理：
1. **禁止预先写死结论性语句**：所有结论均基于源码物理行号锚点、实测数值与差值动态拼装；结论为负（如大量 RPC 失败与状态缺失）为客观实测事实，不作粉饰。
2. **禁止形容词替代计算**：任何偏离或失效判定必须紧跟实测数值（如错误率 31.8934%、状态不完整率 78.4813%），无法折算处显式说明原因。
3. **认识论分立**：严格区分可从 4 个源文件中直接机械追溯证明的代码事实（Traceable Source Proof）与外部依赖未知项（UNKNOWN，因 `rh_replay::pipeline` 未包含在 4 个文件内），不将时间线假说妄称为源码证明。
4. **仅做源级别诊断与观测规范**：不对生产引擎进行破坏性修改，不依赖归档节点（no archive node），保留 Health file <= 1.0s 与 P4 暂停守卫。

---

## 2. 源码文件物理 SHA256 与机械锚点审计

### 2.1 源码文件指纹哈希
经对 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source/` 下 4 个签出文件计算，实测 SHA256 如下：

| 文件名 | 实测 SHA256 哈希值 | 代码行数 | 文件大小 (字节) | 核验状态 |
| :--- | :--- | :--- | :--- | :--- |
| `live_rpc.rs` | `9bea5f480b15022adce362179fb758ce34d7150205d4dc6826d4b2da1e879d7a` | 477 | 15,522 | 通过 (MATCH) |
| `main.rs` | `2ff1feb06d4e12a2b4c4fc2850f945d3688d8ec529073d321d4a05b46c575d1b` | 1,772 | 67,730 | 通过 (MATCH) |
| `tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | 444 | 17,535 | 通过 (MATCH) |
| `worker_pool.rs` | `83c84e10466aa804d20b5aff72c2dc71e33f24e6c8f24174790a323090aaca25` | 315 | 12,010 | 通过 (MATCH) |

### 2.2 机械源码行号锚点核验表

通过机械代码扫描与上下文语义分析，提取出 11 项关键逻辑锚点：

| 锚点 ID | 所在文件 | 行号范围 | 认识论类别 | 机制与功能审计结论 |
| :--- | :--- | :--- | :--- | :--- |
| `main_probe_uses_latest` | `main.rs` | 527–535 | 可追溯源码证明 | `probe_rpc_calls` 路径中对 `slot0()` 显式传入 `json!("latest")`，仅用于探针健康，不用于状态引导 |
| `main_initial_head_block` | `main.rs` | 967–974 | 可追溯源码证明 | 引擎启动时单次调用 `eth_blockNumber` 获取初始区块高度数值 `head_block: u64` |
| `main_eager_bootstrap_startup` | `main.rs` | 1026–1036 | 可追溯源码证明 | 调用 `pl.startup_eager_bootstrap_live(head_block)`，以启动时单个初始块高为参数启动 eager bootstrap |
| `main_head_feed_pumping` | `main.rs` | 841–849 | 可追溯源码证明 | 节点日志流 `IngestEvent::Head(b)` 更新 `pl.feed_head = Some(b)` 并调用 `pl.pump_bootstrap_results()` |
| `worker_pool_channel_capacity` | `worker_pool.rs` | 100–115 | 可追溯源码证明 | 队列采用容量为 65,536 的有界 crossbeam channel (`bounded::<WorkerJob>(65536)`) |
| `worker_pool_bootstrap_dequeue` | `worker_pool.rs` | 127–147 | 可追溯源码证明 | Worker 线程循环出队 `WorkerJob::Bootstrap`；结构体无入队时间戳，排队等待延迟完全缺失度量 |
| `worker_pool_external_bootstrap_call` | `worker_pool.rs` | 136–147 | 外部依赖未知 (UNKNOWN) | 调用 `execute_bootstrap_job_with_rpc(&mut client, &key, &meta, pinned, proxied, head, 0, cap_remaining)`，内部 RPC 参数组装位于外部 `rh_replay::pipeline` |
| `live_rpc_single_call_post` | `live_rpc.rs` | 365–395 | 可追溯源码证明 | `call_raw` 每次组装单条 JSON-RPC 请求，通过单个 HTTP/1.1 POST 发送，完全没有 Batching 接口 |
| `live_rpc_transport_retry_only` | `live_rpc.rs` | 340–355 | 可追溯源码证明 | 仅在底层 TCP 发送或断开时重连 1 次并重发相同请求字节；完全没有业务级重试或块高刷新机制 |
| `live_rpc_error_passthrough` | `live_rpc.rs` | 435–455 | 可追溯源码证明 | 节点返回 JSON-RPC `error` 时直接包装为 `Ok((None, Some(err_str)))` 返回，不做任何容错重试 |
| `tri_runner_uninitialized_state_check` | `tri_runner.rs` | 242–263 | 可追溯源码证明 | 块结束时三角套利查询 `pl.lss.windows`；若未初始化，直接阻断套利并记录 `LOCAL_STATE_NOT_INITIALIZED` |

---

## 3. 状态老化失效条件机制判定

根据上述机械源码分析与 Run 4 运行态实测数据，对各项机制做出确凿判定：

### 3.1 块引用选择：fixed N / shared hash vs "latest"
- **源码分析证明**：
  - 在 `main.rs` 行 527–535 中，仅探针路径使用了 `"latest"`。
  - 在 `main.rs` 行 1026–1036，启动期 eager bootstrap 传入的是初始静态 `head_block`。
  - 在 `worker_pool.rs` 行 127–147，任务参数名为 `pinned`。
  - `execute_bootstrap_job_with_rpc` 内部究竟使用了区块高度数字还是哈希，属于 4 文件之外的外部依赖（**UNKNOWN**）。
- **运行态数据印证**：
  - T018 Run 4 产生 3,566 次 `eth_call` 报错，且全部报错均为：
    `"historical state <32-byte-hash> is not available"`
  - 测得具体失效分布：
    - `TICKS_CALL_FAILED`: 1,021 次（涉及 12 个历史状态哈希）
    - `TICKSPACING_CALL_FAILED`: 69 次（涉及 9 个历史状态哈希）
    - `V4_SLOT0_EXTSLOAD_FAILED`: 104 次（涉及 9 个历史状态哈希）
    - `V4_TICKS_EXTSLOAD_FAILED`: 59 次（涉及 2 个历史状态哈希）
    - `V4_TICK_BITMAP_EXTSLOAD_FAILED`: 11 次（涉及 1 个历史状态哈希）
  - **因果结论**：若使用 `"latest"`，节点绝不会返回 `"historical state ... is not available"`。该错误证明调用传入了特定的历史状态哈希（或对应已被修剪历史区块的引用）。

### 3.2 队列创建时间 vs 调度时间（Queue creation vs Dispatch time）
- **源码分析证明**：
  - `worker_pool.rs` 中 `WorkerJob::Bootstrap` 结构体字段仅包含 `{ key, pid, meta, pinned, proxied, head, cap_remaining }`，**没有任何入队时间戳（enqueue_wall_ms / enqueue_head）**。
  - 调度通道为无界限的 65,536 容量 crossbeam channel。
  - **因果判定**：由于源码未对排队等待耗时进行埋点，当前引擎无法观测任务在通道内停顿了多少毫秒或跨越了多少区块。

### 3.3 单请求 vs 批请求（Individual vs Batch requests）
- **源码分析证明**：
  - `live_rpc.rs` 仅暴露 `call_raw(&mut self, method: &str, params: &[Value])`。
  - 每一个 RPC 请求均独占一次 HTTP/1.1 POST 往返（RTT），无 JSON-RPC 数组批处理（batching）。
  - Worker 线程每次仅从通道中取出 1 个任务处理。
  - **因果判定**：在大规模池并发初始化时，每个池的多轮 RPC 依次排队发送，导致网络累积时延随池数量线性增加。

### 3.4 重试机制：Re-pin 还是 Sticky Old Hash
- **源码分析证明**：
  - `live_rpc.rs` 的重试仅为 TCP 断线后的单次原样字节重发（L340–355）。
  - `worker_pool.rs` 在工作线程遇到 RPC 错误时直接返回结果，自身不含重试循环。
  - 管道内部重试是否沿用旧哈希属于外部依赖（**UNKNOWN**）。
  - **老化失效精确条件**：若管道重试时未刷新块哈希（即 sticky old hash），随着时间推移与新区块产生，旧哈希距离链头的距离愈发拉大，在全节点非归档修剪窗口（Pruning Window，通常 128~256 块）之外必然遭遇永久性拒绝（Error -32000）。

### 3.5 对下游 Triangular Arbitrage 的级联阻断
- **源码分析证明**：
  - `tri_runner.rs` 行 242–263：每个区块边界触发 `on_block_end`，遍历候选环路池。若任何一个池的局部窗口未初始化（`!w.window.initialized`），则直接标记 `state_complete = false`，记录 `LOCAL_STATE_NOT_INITIALIZED`，并将决策评估中止。
- **运行态数据度量**：
  - 运行 7,199 个区块中，枚举了 70,348 个三角套利环路。
  - 其中 **55,210 个环路**因状态未初始化而失效，**状态不完整率高达 78.4813%**（差值比理想完整状态偏离 +78.4813%）。

---

## 4. 最小可观测性埋点规范（Instrumentation Specification）

为在不修改业务逻辑、不引入破坏性升级的前提下解决“状态年龄不可知”的问题，定义如下轻量级 Telemetry 数据规范：

### 4.1 数据结构规范（JSON / Struct）
每次发起 Bootstrap Job 时，随任务生命周期记录如下字段：

```json
{
  "job_id": "bootstrap_0x52e6..._1000000",
  "pool_key": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
  "queued_block": 1000000,
  "queued_hash": "0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef",
  "queued_wall_ms": 1700000000100.5,
  "dispatch_head": 1000025,
  "dispatch_wall_ms": 1700000005600.5,
  "block_age": 25,
  "wall_age_ms": 5500.0,
  "retry_orig_hash": null,
  "retry_new_hash": null,
  "cache_policy": "FETCH_FRESH"
}
```

### 4.2 字段校验公理与约束
1. **严格类型防宽泛**：
   - `block_age`, `queued_block`, `dispatch_head`: 必须为非负整数，严禁 `bool`（Python 中 `bool` 是 `int` 子类，校验器显式拒绝）。
   - `wall_age_ms`, `queued_wall_ms`, `dispatch_wall_ms`: 必须为有限数值，严禁 `NaN`、`Inf`、`bool`。
2. **算术自洽校验**：
   - `block_age == dispatch_head - queued_block`（不符合则判定为 DELTA_MISMATCH）。
   - `abs(wall_age_ms - (dispatch_wall_ms - queued_wall_ms)) <= 0.1` 毫秒。
3. **哈希格式**：
   - 必须为合法的 64 字符十六进制串（可带 `0x` 前缀）。
4. **策略枚举约束**：
   - `cache_policy` 仅限 `FETCH_FRESH`, `CACHE_HIT`, `CACHE_MISS`, `CACHE_EXPIRED`, `REFRESH_REPIN`。

### 4.3 离线验证工具
在 `tools/chain_census/t028_pinnedage.py` 中实现了 `validate_telemetry_event(event)` 函数，并在 `test_t028_pinnedage.py` 中完成了包含浮点违规、布尔伪装、时间未来、哈希损坏、差值不符等情况的完整单元测试。

---

## 5. 诊断总结与后续优化建议

1. **不可归咎于全节点故障**：
   Run 4 中 3,566 次 RPC 错误并非全节点网络中断，而是节点按其修剪设计正常拒绝已过期的历史状态查询。
2. **根因定位**：
   - 缺乏入队到执行的年龄度量；
   - 缺乏在 `eth_call` 失败且检测到 `historical state ... is not available` 时向当前链头（或较新有效块）自动刷新重锚定（Re-pinning）的补偿机制。
3. **工程建议（非本次写操作）**：
   - 在 `rh_replay::pipeline` 中引入 Telemetry 埋点。
   - 当遇到 -32000 时，触发单次 `REFRESH_REPIN` 策略，以最新可用区块哈希重新拉取状态，避免级联造成 78.48% 的三角套利环路永久瘫痪。
