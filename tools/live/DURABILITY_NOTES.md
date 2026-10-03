# R20-DURABILITY: 发送前写盘精简与持久化规范

> 工作分支: `r20/durability`  
> 基线: `origin/r20/engine-final2` (`30fed25`)  
> 原则: 状态文件崩溃恢复必须读的绝对不动（发送前即时落盘）；恢复不读的辅助日志推迟到 `_send_raw` 之后批量冲刷。

---

## 1. Live 模式单笔订单 IO 清单（`process_order` 到结算）

下表列出 live 模式下一笔订单从 `process_order` 开始，经由 `_send_raw` 发送，直到链上回执结算完成为止的**每一次** `fsync` 与 `os.replace` 操作：

| 序号 | 阶段 | 操作类型 | 文件/目标路径 | 写入函数 (file:line) | 触发上下文 | 哪段恢复/启动代码会读它 (file:line) | 允许推迟? |
|---|---|---|---|---|---|---|---|
| 01 | 发送前 | `fsync` | `governor_audit.jsonl` | `tools/live/governor.py:966` (`_append_audit_log`) | `LiveRunner._process_order` 首次风控评估 (`governor.evaluate`) | **无** | **是** (辅助日志) |
| 02 | 发送前 | `fsync` | `simulate.jsonl` | `tools/live/live_runner.py:1236` (`_append`) | `LiveRunner._write_sim_record` 记录模拟结果与决策 | **无** | **是** (辅助日志) |
| 03 | 发送前 | `fsync` | `<state>/ledger/receipt_ledger.jsonl` | `tools/live/receipt_ledger.py:312` (`_append_line`) | `LiveRunner._submit` -> `ledger.register_order` (建立 order_id 预留登记) | `tools/live/receipt_ledger.py:375-408` (`_load`)<br>`tools/live/live_runner.py:1372-1390` (`_reconcile_in_flight`) | **否** (核心状态) |
| 04 | 发送前 | `fsync` | `<state>/governor/governor_state.json.tmp` | `tools/live/governor.py:173` (`_atomic_write_json`) | `LiveRunner._submit` -> `governor.reserve` 预留资金与计数 | `tools/live/governor.py:489-505` (`_load_state`)<br>`tools/live/live_runner.py:1348-1360` (`_check_state_and_stage`) | **否** (核心状态) |
| 05 | 发送前 | `os.replace` | `<state>/governor/governor_state.json` | `tools/live/governor.py:174` (`_atomic_write_json`) | `governor.reserve` 临时文件原子替换为正式状态 | 同上 | **否** (核心状态) |
| 06 | 发送前 | `fsync` | `<state>/governor` (目录) | `tools/live/governor.py:183` (`_atomic_write_json`) | `_atomic_write_json` 目录项刷盘保证 rename 持久化 | 同上 | **否** (核心状态) |
| 07 | 发送前 | `fsync` | `governor_audit.jsonl` | `tools/live/governor.py:966` (`_append_audit_log`) | `LiveSubmitter._submit_locked` 内部复评 (`governor.evaluate`) | **无** | **是** (辅助日志) |
| 08 | 发送前 | `fsync` | `<state>/governor/governor_state.json.tmp` | `tools/live/governor.py:173` (`_atomic_write_json`) | `LiveSubmitter._submit_locked` 内部 `governor.reserve` 更新 | `tools/live/governor.py:489-505` (`_load_state`)<br>`tools/live/live_runner.py:1348-1360` (`_check_state_and_stage`) | **否** (核心状态) |
| 09 | 发送前 | `os.replace` | `<state>/governor/governor_state.json` | `tools/live/governor.py:174` (`_atomic_write_json`) | `governor.reserve` 临时文件原子替换为正式状态 | 同上 | **否** (核心状态) |
| 10 | 发送前 | `fsync` | `<state>/governor` (目录) | `tools/live/governor.py:183` (`_atomic_write_json`) | `_atomic_write_json` 目录项刷盘 | 同上 | **否** (核心状态) |
| 11 | 发送前 | `fsync` | `<state>/submitter_state.json.tmp` | `tools/live/live_submitter.py:438` (`_write_private_file`) | `LiveSubmitter._check_caps_and_charge` 提交前扣费并标记预备 | `tools/live/live_submitter.py:587-619` (`_load_state`)<br>`tools/live/live_runner.py:1372-1390` (`_reconcile_in_flight`) | **否** (核心状态) |
| 12 | 发送前 | `os.replace` | `<state>/submitter_state.json` | `tools/live/live_submitter.py:638` (`_write_state`) | `LiveSubmitter._write_state` 原子更新提交器状态 | 同上 | **否** (核心状态) |
| -- | **发送时刻** | **RPC** | **`_send_raw`** | `tools/live/live_submitter.py` | **广播已签名交易至 Sequencer** | -- | -- |
| 13 | 发送后 | `fsync` | `<state>/submitter_state.json.tmp` | `tools/live/live_submitter.py:438` (`_write_private_file`) | `LiveSubmitter._handle_outcome` 广播成功后记录 tx_hash 与 in_flight 标记 | `tools/live/live_submitter.py:587-619` (`_load_state`) | 否 (核心状态) |
| 14 | 发送后 | `os.replace` | `<state>/submitter_state.json` | `tools/live/live_submitter.py:638` (`_write_state`) | 原子更新提交器状态为 in_flight | 同上 | 否 (核心状态) |
| 15 | 发送后 | `fsync` | `runner_orders.jsonl` | `tools/live/live_runner.py:1236` (`_append`) | `LiveRunner._journal("sent", ...)` 流水账记录 | **无** | **是** (辅助日志) |
| 16 | 发送后 | `fsync` | `<state>/ledger/receipt_ledger.jsonl` | `tools/live/receipt_ledger.py:312` (`_append_line`) | `LiveRunner._submit` -> `ledger.bind_tx` (绑定 order_id 与 tx_hash) | `tools/live/receipt_ledger.py:375-408`<br>`tools/live/live_runner.py:1371-1390` | 否 (核心状态) |
| 17 | 发送后 | `fsync` | `<state>/submitter_state.json.tmp` | `tools/live/live_submitter.py:438` (`_write_private_file`) | `LiveSubmitter._poll_receipt_locked` 轮询回执推进状态 | `tools/live/live_submitter.py:587-619` | 否 (核心状态) |
| 18 | 发送后 | `os.replace` | `<state>/submitter_state.json` | `tools/live/live_submitter.py:638` (`_write_state`) | 原子更新提交器回执状态 | 同上 | 否 (核心状态) |
| 19 | 发送后 | `fsync` | `<state>/governor/governor_state.json.tmp` | `tools/live/governor.py:173` (`_atomic_write_json`) | `LiveRunner.settle_order_receipt` -> `governor.record_outcome` 记录盈亏与释放预留 | `tools/live/governor.py:489-505` (`_load_state`) | 否 (核心状态) |
| 20 | 发送后 | `os.replace` | `<state>/governor/governor_state.json` | `tools/live/governor.py:174` (`_atomic_write_json`) | 原子写回 Governor 最终结算状态 | 同上 | 否 (核心状态) |
| 21 | 发送后 | `fsync` | `<state>/governor` (目录) | `tools/live/governor.py:183` (`_atomic_write_json`) | 目录项刷盘 | 同上 | 否 (核心状态) |
| 22 | 发送后 | `fsync` | `<state>/ledger/receipt_ledger.jsonl` | `tools/live/receipt_ledger.py:312` (`_append_line`) | `ledger.settle_from_receipt` 记录回执结算事件 | `tools/live/receipt_ledger.py:375-408` | 否 (核心状态) |
| 23 | 发送后 | `fsync` | `<state>/ledger/receipt_ledger_snapshot.json.tmp` | `tools/live/governor.py:173` (`_atomic_write_json`) | `ledger._write_snapshot` 周期快照持久化 | `tools/live/receipt_ledger.py:363-373` (`_load`) | 否 (核心状态) |
| 24 | 发送后 | `os.replace` | `<state>/ledger/receipt_ledger_snapshot.json` | `tools/live/governor.py:174` (`_atomic_write_json`) | 原子更新账本快照 | 同上 | 否 (核心状态) |
| 25 | 发送后 | `fsync` | `<state>/ledger` (目录) | `tools/live/governor.py:183` (`_atomic_write_json`) | 目录项刷盘 | 同上 | 否 (核心状态) |
| 26 | 发送后 | `fsync` | `runner_orders.jsonl` | `tools/live/live_runner.py:1236` (`_append`) | `LiveRunner._journal("settled", ...)` 记录最终成交状态 | **无** | **是** (辅助日志) |

此外，运行器产生的事件日志 `runner_events.jsonl`（`LiveRunner._event`，`tools/live/live_runner.py:1236` (`_append`)），以及退出时的 summary 文件（`runner_summary.json` / `engine_summary.json`），启动/恢复代码均**无**读取逻辑。

---

## 2. 恢复与启动代码分析（依据与边界）

1. **核心状态文件（严格禁止推迟 fsync）**：
   - `receipt_ledger.jsonl`：启动时 `ReceiptLedger._load`（`tools/live/receipt_ledger.py:375-408` (`_load`)）逐行回放事件重构 `_entries`、`_by_tx`、`_by_nonce`；`LiveRunner._reconcile_in_flight`（`tools/live/live_runner.py:1372-1390` (`_reconcile_in_flight`)）据此对齐未决交易。
   - `governor_state.json`：启动时 `Governor._load_state`（`tools/live/governor.py:489-505` (`_load_state`)）加载日用气量、失败次数、预留单；`LiveRunner._check_state_and_stage`（`tools/live/live_runner.py:1349-1360` (`_check_state_and_stage`)）校验 `submitter.n_sent <= governor.orders_total`。若未落盘或回滚将导致状态撕裂与拒发。
   - `submitter_state.json`：启动时 `LiveSubmitter._load_state`（`tools/live/live_submitter.py:587-619` (`_load_state`)）加载 `in_flight`、`n_sent`、已充值信息；`_reconcile_in_flight` 依据其提取 tx_hash 追回链上回执。
   - `receipt_ledger_snapshot.json`：启动时 `ReceiptLedger._load` 先读取快照（`tools/live/receipt_ledger.py:363-373` (`_load`)）作为基底。
   - `runner_state.json` 与 first-run marker：启动时 `LiveRunner._check_state_and_stage`（`tools/live/live_runner.py:1349-1360` (`_check_state_and_stage`)，读取位于 `tools/live/live_runner.py:1136`）加载 runner 阶段信息，严格立即刷盘。

2. **辅助日志文件（允许推迟 fsync）**：
   - `governor_audit.jsonl`：仅供离线审计、测试与对账，启动/恢复代码**无**任何引用。
   - `simulate.jsonl`：仅供模拟质量评估与离线分析，启动/恢复代码**无**任何引用。
   - `runner_orders.jsonl`：仅供离线对账与运行记录，启动恢复完全依赖 `ReceiptLedger`，启动/恢复代码**无**任何引用。
   - `runner_events.jsonl`：运行期事件排查日志，启动/恢复代码**无**任何引用。

---

## 3. `--durability-mode` 设计与行为规范

- **开关定义**：`--durability-mode {strict,deferred_aux}`（默认 `strict`）。
- **`strict` 模式（默认）**：
  - 行为与基线 `30fed25` 完全一致。
  - 所有写盘调用（包括辅助日志）每次写入均立即执行 `write + flush + os.fsync`。
- **`deferred_aux` 模式**：
  - **写入立即发生且顺序不变**：所有辅助日志的 `write` 和 `flush` 照常立即发生（数据立刻进入内核 Page Cache，文件内容随时可被读出），不推迟写入内容。
  - **fsync 推迟**：跳过写入时的 `os.fsync`，将其登记在待冲刷集合中。
  - **注意（审计先于状态不再成立）**：在 `deferred_aux` 模式下，"审计先于状态"的落盘顺序不再成立（用户已批准推迟审计日志，因为恢复代码从不读取审计文件；在发送前时刻核心状态已持久化，而审计日志仍留在 Page Cache 中等待发送后冲刷）。
  - **冲刷时机**：
    1. **本单发送返回并绑定账本后**：在 `_send_raw` 成功返回且 `ledger.bind_tx` 完成后，立即对累积的辅助日志执行一次批量 fsync 冲刷（先完成核心状态绑定，再补辅助 fsync）。
    2. **本单结束收尾（`finally` 块）**：在 `process_order` 的 `finally` 块中补做冲刷，确保异常传播时已写入的辅助日志落盘。
    3. **进程退出收尾**：在 `runner.finish()` 结束处、以及 `Engine.on_shutdown_begin()` 退出路径末尾，统一进行最终 flush。
  - **发送前效果**：发送前关键路径上辅助文件的 3 次 fsync（2 次 audit + 1 次 simulate）全部消除，仅保留 6 次状态文件 fsync，显著减少发单前的磁盘 I/O 抖动。
  - **Flush 错误传播语义与失败关闭（Fail-Closed）**：
    - 任何辅助日志 flush 错误（I/O 错误、文件缺失、inode 轮转冲突）均会标记 `_durability_error`，并通过 `_apply_durability_error()` 无条件置退出码为 `EXIT_FAULT` (4)。
    - 若停机已在进行中（如 kill file / SIGTERM / 预算耗尽 / max_orders），退出码同样无条件置为 4，并保留首个停机原因（N9）。
    - 进程或空闲期已记录 durability 错误时，`process_order` 入口立即拦截并停机返回，绝不再评估、预留或发送任何新单（N10）。
    - 进程收尾（`runner.finish()`）与引擎退出（`Engine.on_shutdown_begin()`）末尾 flush 产生错误时同样触发 apply，且独立 runner `main()` 统一取 `runner.exit_code`，保证退出码绝不被 exit 0 掩盖（N11）。
    - 审查通过前不在实盘启用。
