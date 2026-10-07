# T034: 固定 Tick-Bootstrap 引用解析与调度语义源级别审计报告

## 1. 任务背景与核心结论

### 1.1 审计目标与边界
在先前的 T028 审计中，`execute_bootstrap_job_with_rpc` 及其内部 RPC 构造逻辑由于位于 `rh_replay::pipeline`，被客观界定为外部依赖未知项（`UNKNOWN_EXTERNAL_DEPENDENCY`）。本任务获取了该实现的完整源码签出文件：
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T034_pipeline_source/pipeline.rs`（2,243 行，SHA256: `373ec49a764d410a202a49a7699de520af80eac4cf68f2b9f441d86dcfe6e95b`）

结合先前审计的 T028 引擎签出源文件（`live_rpc.rs`, `main.rs`, `tri_runner.rs`, `worker_pool.rs`），对固定区块引导（bootstrap block reference）的选择机制、多路径分流、重试/重钉语义、以及结果向最新管道状态的应用边界开展彻底的源级别机械审计。

### 1.2 审计遵从原则
1. **禁止预先写死结论性语句**：所有结论均基于源码物理行号锚点、数值占比与差值动态拼装；结论为负（如无自动重钉、无入队时间戳）为客观实测事实，不予粉饰。
2. **禁止形容词替代计算**：各项指标必须紧跟数值与差值（如数值十六进制引用占比 1.0000，哈希引用占比 0.0000，差值 +0.0000），无法折算处明确标明原因。
3. **退化独立报告**：样本量小于 10 或分母接近 0 时显式标记 `DEGENERATE` 并剥离总判。
4. **认识论分立**：严格区分在 `pipeline.rs` 与引擎文件中具备可追溯源码证明（Traceable Source Proof）的事实与外部依赖（如 `LocalStateStore::init_v3_window` 的外部实现函数体判定为 `UNKNOWN_OUTSIDE_FILE_HELPER`）；构建二进制与源码之一致性确立为 `UNVERIFIED`，队列排队延迟测量确立为 `UNKNOWN`。

---

## 2. 源码文件物理 SHA256 与机械锚点审计

### 2.1 源码文件物理指纹哈希
经对输入的 5 个源码文件进行哈希计算，实测 SHA256 如下：

| 文件名 | 物理路径 | 实测 SHA256 哈希值 | 代码行数 | 文件大小 (字节) | 核验状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `pipeline.rs` | `.../T034_pipeline_source/pipeline.rs` | `373ec49a764d410a202a49a7699de520af80eac4cf68f2b9f441d86dcfe6e95b` | 2,243 | 86,455 | 通过 (MATCH) |
| `live_rpc.rs` | `.../T028_engine_source/live_rpc.rs` | `9bea5f480b15022adce362179fb758ce34d7150205d4dc6826d4b2da1e879d7a` | 478 | 15,522 | 通过 (MATCH) |
| `main.rs` | `.../T028_engine_source/main.rs` | `2ff1feb06d4e12a2b4c4fc2850f945d3688d8ec529073d321d4a05b46c575d1b` | 1,772 | 67,730 | 通过 (MATCH) |
| `tri_runner.rs` | `.../T028_engine_source/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | 444 | 17,535 | 通过 (MATCH) |
| `worker_pool.rs` | `.../T028_engine_source/worker_pool.rs` | `83c84e10466aa804d20b5aff72c2dc71e33f24e6c8f24174790a323090aaca25` | 316 | 12,010 | 通过 (MATCH) |

### 2.2 机械源码行号锚点核验表
本审计在代码中确立了 17 项机械源码锚点，全部经字符级严格对齐核验：

| 锚点 ID | 文件 | 行号范围 | 认识论类别 | 分类与核心机制结论 |
| :--- | :--- | :--- | :--- | :--- |
| `execute_bootstrap_signature_and_job_rpc` | `pipeline.rs` | 170–185 | 可追溯源码证明 | `execute_bootstrap_job_with_rpc` 接收 `pinned: u64` 与 `head: Option<u64>`，包装为 `JobRpc` 计数代理 |
| `execute_bootstrap_block_ref_hex_format` | `pipeline.rs` | 193–193 | 可追溯源码证明 | 块引用格式机械写死为 `format!("0x{:x}", pinned)`（纯数值十六进制字符串），无区块哈希调用 |
| `execute_bootstrap_v4_path` | `pipeline.rs` | 194–207 | 可追溯源码证明 | V4 分支校验 `fee` 与 `tick_spacing`，将 `&block_ref` 传入 `scratch.init_v4_window`，缺失则返 `TypeError` |
| `execute_bootstrap_v3_path` | `pipeline.rs` | 208–222 | 可追溯源码证明 | V3 分支校验 `fee`，将 `&block_ref` 传入 `scratch.init_v3_window`，缺失则返 `TypeError` |
| `job_rpc_pin_expired_guard` | `pipeline.rs` | 151–155 | 可追溯源码证明 | `JobRpc` 拦截器校验 `head - pinned > LOCAL_BOOTSTRAP_MAX_PIN_AGE_BLOCKS` (200)，超龄直接拒止 `PIN_EXPIRED` |
| `job_rpc_cap_remaining_guard` | `pipeline.rs` | 156–160 | 可追溯源码证明 | `JobRpc` 拦截器校验 `self.calls >= rem`，达到小时请求上限则直接拒止 `REQUEST_CAP_REACHED` |
| `request_window_async_inner_pinned_selection` | `pipeline.rs` | 792–799 | 可追溯源码证明 | 入队逻辑优先提取 `current_feed_head()` 为 `pinned`，回退至 `current_block`，无则拒止 `NoPinnedBlock` |
| `request_window_async_inner_applied_event_guard` | `pipeline.rs` | 800–804 | 可追溯源码证明 | 若旧窗口已有 `applied_event_max_block >= pinned`，直接拒止并标记 `HeadBehindAppliedEvents` |
| `drain_and_execute_sync_repin_check` | `pipeline.rs` | 927–936 | 可追溯源码证明 | 同步出队循环重新提取 `current_feed_head()`，若有效则刷新 `pinned = head_now`，否则保留 `pinned_hint` |
| `install_result_state_override_gate` | `pipeline.rs` | 1121–1139 | 可追溯源码证明 | 结果应用仅在 `st.block_number <= pinned` 时覆盖底层池状态；已前进至更新区块的状态绝不被反向覆盖 |
| `install_result_lss_window_insert` | `pipeline.rs` | 1141–1144 | 可追溯源码证明 | 只要引导结果包含有效初始化窗口，无条件向 `lss.windows` 插入最新 `LocalWindow`，并计算抖动时间 |
| `apply_recorded_jobs_bootstrap` | `pipeline.rs` | 969–987 | 可追溯源码证明 | 回放模式下提取记录作业中的 `pinned` 块高，直接重放 `execute_bootstrap_job_with_rpc` 并安装结果 |
| `eager_bootstrap_first_block_pin` | `pipeline.rs` | 1264–1264 | 可追溯源码证明 | 重放 eager bootstrap 将 `first_block` 作为 `pinned` 块高传入，`proxied = false` |
| `eager_live_startup_head_block_pin` | `pipeline.rs` | 1298–1306 | 可追溯源码证明 | 实时引擎启动 eager bootstrap 将当前 `head_block` 作为 `pinned` 块高发送至 Worker 线程 |
| `window_init_helpers_outside_pipeline_file` | `pipeline.rs` | 32–32 | 外部依赖未知 (UNKNOWN) | `init_v3_window` 与 `init_v4_window` 系 `crate::window::LocalStateStore` 外部方法，其实现不在 `pipeline.rs` |
| `live_rpc_transport_retry_no_repin` | `live_rpc.rs` | 342–358 | 可追溯源码证明 | 传输层重试仅在 TCP 断线时重连并重传原 `request_bytes`，绝不修改块引用，绝不重新钉住块高 |
| `worker_pool_bootstrap_delegation` | `worker_pool.rs` | 46–58 | 可追溯源码证明 | 工作线程直接解构 `WorkerJob::Bootstrap` 并将参数原样传入 `execute_bootstrap_job_with_rpc` |

---

## 3. 区块引用与调度语义深度审计

### 3.1 区块引用选择机制：数值十六进制 vs 区块哈希
在 `pipeline.rs` 行 193 中，代码明确执行：
```rust
let block_ref = format!("0x{:x}", pinned);
```
- **关键审计结论**：
  1. `block_ref` **100% 为整数高度的十六进制格式**（例如 `0x1e3a4b`）。
  2. 源码中没有任何提取、格式化或传入 32 字节区块哈希（例如 `0x` + 64 个十六进制字符）的逻辑。
  3. **关于 Run 4 中 `"historical state <hash> is not available"` 的因果闭环解构**：
     - 在以太坊/BSC/Arbitrum 节点规范中，当调用者发起 `eth_call(tx, "0x<block_num>")` 时，全节点首先通过高度查找对应的区块头（Block Header），进而提取出其状态根哈希（State Trie Root `<32-byte-hash>`）。
     - 若该区块已超出全节点的非归档状态修剪窗口（Pruning Window，通常保留最近 128~256 块的历史状态），节点在尝试从数据库加载该状态根对应的数据时失败，抛出错误：`"historical state <hash> is not available"`。
     - **因此，此前 T028 观察到的哈希报错并非客户端发起了哈希引用调用，而是全节点在解析数值块高时因历史状态修剪而抛出的原生内部状态根哈希报错。**

### 3.2 便宜/昂贵池与 V3/V4 路径分流
在 `execute_bootstrap_job_with_rpc`（行 194–222）中：
- **V4 分支**：
  必须具备 `meta.fee` 与 `meta.tick_spacing`。调用 `scratch.init_v4_window(&mut job, key, &format_address(&V4_POOL_MANAGER_ADDRESS), ts, fee, &block_ref, Some(pinned), now_ns)`。若任一配置缺失，返回 `TypeError`。
- **V3 分支**：
  必须具备 `meta.fee`。调用 `scratch.init_v3_window(&mut job, key, None, fee, &block_ref, Some(pinned), Some(true), now_ns)`。若无 fee 则返回 `TypeError`。
- **引用共享特征**：
  单一的 `&block_ref` 字符串引用被一次性传入 `init_v3_window` 或 `init_v4_window`。所有在其内部发起的底层 RPC 调用（无论是批处理 Multicall 还是离散调用），均共享同一块引用。

### 3.3 外部 Helper 边界与认识论判定（`UNKNOWN_OUTSIDE_FILE_HELPER`）
- 依据严格认识论规则，“禁止根据标识符名称推断函数体”。
- 在 `pipeline.rs` 中，`init_v3_window`、`init_v4_window`、`tickBitmap` 与 `ticks` getter 的具体调用体均**不在本文件内**，它们来自于外部依赖 `crate::window::LocalStateStore`。
- 因此，`pipeline.rs` 内部并不包含任何 `tickBitmap` 或 `ticks` getter 源码声明；其底层是采用单次 Multicall 还是多次顺序请求，在 `pipeline.rs` 视角下必须客观标记为 **`UNKNOWN_OUTSIDE_FILE_HELPER`**。

### 3.4 传输重试与历史状态重钉语义
- **传输重试不改变块引用**：
  `live_rpc.rs` 行 342–358 证实，底层传输重试属于 TCP Socket 级别的重连，重连后直接调用 `tcp.write_all(request_bytes)` 重发完全相同的 HTTP 报文字节。**传输重试完全不涉及重新计算块引用或重新格式化请求参数。**
- **历史状态缺失不触发动态重钉**：
  在 `pipeline.rs` 与 `worker_pool.rs` 中，当 RPC 遭遇 `"historical state ... is not available"` 错误时，`JobRpc` 直接返回 `RpcError`，随后包装为 `BootstrapResult { err: Some(e), win: None, .. }`。在 `install_result` 中，该结果直接进入失败分支，累加 `jobs_failed`，并在 `fail_until` 中设置冷却时间（`60.0 * (1.0 + jitter)` 秒）。**整个调用链路不存在任何“遇到历史状态失效即重新以最新链头发起重钉（re-pin）”的自动机制。**

### 3.5 结果应用向最新管道状态的门控语义
在 `install_result`（行 1121–1145）中：
1. **底层状态覆盖门控**：
   ```rust
   if let Some(st) = self.store.states.get_mut(&pid) {
       if let Some(pinned) = win.pinned_block.filter(|&p| p > 0) {
           if st.block_number <= pinned {
               // 执行覆盖：st.sqrt_price_x96, st.tick, st.liquidity, st.block_number = pinned;
               self.scheduler_stats.window_state_overrides += 1;
           }
       }
   }
   ```
   **关键结论**：若当前管道已接收到更新的日志并推进到 `st.block_number > pinned`，则**严禁覆盖底层池状态**，防止陈旧的历史引导快照倒退实时状态。
2. **窗口缓存插入**：
   `self.lss.windows.insert(key, lw)` 在 `win.initialized` 为真时无条件执行。
3. **最新块高引导与历史回放有效性的本质区别**：
   在实时管道中，以最新块高（latest / head）引导成功的状态只能保证当前时刻本地状态与节点链头对齐；其覆盖操作**绝不能**反向证明历史回放中特定交易或历史区块状态的确定性与有效性。

---

## 4. 调度与调用引用总账（Call/Ref Ledger）与失败枚举

### 4.1 调用与引用站点总账
审计提取的核心调用与引用流水账如下：

| 调度/分发站点 | 文件及行号 | 引用类型 | 引用表达式 | 共享/代理方式 | 失败原因枚举 | 目标应用状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `execute_bootstrap_job_with_rpc` | `pipeline.rs`: 170–241 | `NUMERIC_HEX` | `format!("0x{:x}", pinned)` | 在单次窗口初始化所有子调用间共享 | `TypeError`, `PIN_EXPIRED`, `REQUEST_CAP_REACHED` | 返回 `BootstrapResult` 中的 `LocalTickWindow` |
| `Pipeline::exec_bootstrap_job` | `pipeline.rs`: 860–922 | `NUMERIC_HEX` | `pinned` (调用者传入或当前链头) | 创建单任务代理 `JobRpc`，统计 calls | `KeyError`, `OracleNoNetwork` | 压入 `results.push_back` |
| `Pipeline::drain_and_execute_bootstrap_sync` | `pipeline.rs`: 925–956 | `NUMERIC_HEX` | `head_now.unwrap_or(item.pinned_hint)` | 出队时动态尝试获取最新链头 | `REQUEST_CAP_REACHED` | 触发 `pump_bootstrap_results` |
| `Pipeline::apply_recorded_jobs` | `pipeline.rs`: 962–1021 | `NUMERIC_HEX` | `*pinned` (录制作业中的固定值) | 精确回放历史录制作业 | RPC 底层错误原样透传 | 调用 `install_result(res)` |
| `Pipeline::install_result` | `pipeline.rs`: 1086–1171 | `RESULT_APPLICATION` | `win.pinned_block` | 作用于本地窗口缓存与底层状态库 | 失败进入 `fail_until` 冷却 | `store.states` (仅当 `<= pinned`) 与 `lss.windows` |
| `RpcWorkerPool` (并发工作线程) | `worker_pool.rs`: 46–58 | `NUMERIC_HEX` | `pinned` (来自 `WorkerJob`) | 工作线程独立 RPC 客户端并发调用 | 通道关闭或退出 | `WorkerResult::Bootstrap` 发送至主线程 |

### 4.2 调度状态与失败原因枚举全集
- **请求队列状态（`ReqStatus`）**：
  `Disabled`, `NotTickPool`, `HookedV4`, `NoKey`, `InFlight`, `Fresh`, `NoFeeOrTickSpacing`, `Cooldown`, `Cap`, `QueueFull`, `NoPinnedBlock`, `HeadBehindAppliedEvents`, `Queued`。
- **任务执行与 RPC 失败枚举**：
  - `TypeError`：池元数据缺少手续费率（V3/V4）或 TickSpacing（V4）。
  - `KeyError`：Watchlist 中缺少池元数据。
  - `OracleNoNetwork`：未挂载有效的 RPC 客户端。
  - `PIN_EXPIRED`：链头落后超过 200 个区块（`head - pinned > 200`）。
  - `REQUEST_CAP_REACHED`：小时请求预算耗尽。
  - `historical state <hash> is not available`：节点状态修剪导致特定区块高度的数据缺失。

---

## 5. 最小只读观测性埋点规划方案（PLAN DOCUMENTATION ONLY）

为在不影响实时引擎纳秒级热路径的前提下，完整捕获排队延迟与块引用失效，规划以下最小只读观测性埋点（仅作规范文档记录，不修改运行态代码）：

```
[入队点: request_window_async_inner]
  + ts_enqueue_ns: u64             (入队单调时间戳)
  + key: String                    (池唯一标识)
  + pinned_hint: u64               (入队时建议块高)
  + current_feed_head: Option<u64> (入队时实时链头)

[出队点: drain_sync / worker dequeue]
  + ts_dequeue_ns: u64             (出队单调时间戳)
  + queue_delay_ns: u64            (计算: ts_dequeue_ns - ts_enqueue_ns)
  + head_at_dequeue: Option<u64>   (出队时实时链头)

[请求执行点: execute_bootstrap_job_with_rpc]
  + ts_request_start_ns: u64       (RPC 调用发起前时间戳)
  + ts_request_finish_ns: u64      (RPC 调用结束时间戳)
  + duration_ns: u64               (单次引导总耗时)
  + pinned_block_num: u64          (实际使用的 pinned 块高)
  + block_ref_str: String          (实际传入的引用字符串，如 "0x1e3a4b")
  + is_numeric_hex: bool           (始终为 true)
  + is_block_hash: bool            (始终为 false)
  + head_minus_pinned_delta: i64   (当前链头与 pinned 块高之差)
  + rpc_calls_count: u64           (该作业消耗的 RPC 子调用数)
  + result_ok: bool                (是否成功返回有效窗口)
  + err_reason: Option<String>     (若失败，具体错误字符串)
  + ticks_loaded_count: usize      (加载的有效 tick 数量)

[状态应用点: install_result]
  + store_block_before: u64        (覆盖前底层状态库块高)
  + override_applied: bool         (是否执行了底层状态覆盖: st.block_number <= pinned)
  + override_rejected_stale: bool  (是否因状态过新而拒止覆盖: st.block_number > pinned)
```

**认识论边界澄清**：
- **构建二进制一致性**：目前仅验证了签出源码的 exact SHA256，尚未通过物理二进制哈希校验构建产物的一致性，状态为 **`UNVERIFIED`**。
- **队列排队延迟测量**：由于当前 `WorkerJob` 与 `QueueItem` 均未包含入队时间戳，当前运行态的实际排队延迟状态为 **`UNKNOWN`**。

---

## 6. 测试套件验证与结论总结

### 6.1 单元与回归测试验证结果
由 `test_t034_bootstraprefs.py` 驱动的 9 项自动化测试全部通过（耗时 0.02s）：
1. `test_sha256_verification_and_mismatch`：物理 SHA256 吻合，单字节变异即告失配。
2. `test_meaningful_anchor_mutation`：锚点文本变异检测率 100%。
3. `test_missing_body_unknown`：严格核验证明 `init_v3/v4_window` 体在 `pipeline.rs` 外部，正确归类为 `UNKNOWN_OUTSIDE_FILE_HELPER`。
4. `test_blockref_numeric_vs_hash_and_mixed_refs_detected`：实测数值引用计数 1，哈希计数 0；注入夹杂哈希测试用例时成功报警。
5. `test_comments_not_code_semantic_proof`：有效剥离代码注释，确保注释中的描述不混入语义判定。
6. `test_transport_retry_and_repin_semantics`：证实传输重试不改引用，历史状态缺失不触发重钉。
7. `test_dynamic_sentence_assembly`：证实变量翻转时结论语句实时同步翻转，绝无硬编码死句。
8. `test_degeneracy_guard`：样本量 n=5 < 10 时显式抛出 `DEGENERATE` 标记。
9. `test_end_to_end_audit_execution`：端到端工件生成无缝衔接。

### 6.2 审计工件交付物
- 审计工具：`tools/chain_census/t034_bootstraprefs.py`
- 测试套件：`test_t034_bootstraprefs.py`
- 审计报告：`ops/tri3/T034_BOOTSTRAPREFS_CN.md`
- 运行产物：
  - `.../T034_bootstraprefs/t034_bootstraprefs_audit.json`
  - `.../T034_bootstraprefs/t034_bootstraprefs_summary.json`
