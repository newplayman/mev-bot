# C030 探针触发从 24 h 长录制分流（设计；一级称"C029"，与 L-B C029 撞号，改记 C030）

目标：全队只有一条 feed 连接 = 长录制。探针批次不再另开 feed，也不停录制；改为订阅录制进程内的事件流。
约束（一级 14:58Z）：录制只写元数据；calldata / raw_tx 只在内存里传给触发器；分流断开或落后 → fail-closed（停批 + 通知）；r046_runtime / r046_recorder / sidecar 的 SHA 不变；分流做成独立组件。

## 方案：TeeRecorder（进程内分流，零改动已审文件）
- 分流点：`r046_runtime.run()` 每条记录都经过 `recorder.heartbeat(seq)` / `recorder.accept(row)` / `recorder.record_gap(...)` / `recorder.record_unknown(...)`（runtime.py:352-365）。C024 之后 `row` 里带有内存中的 calldata，录制器只按白名单落盘（recorder.py:142-160）。
- 新组件 `ops/c2/liq/feedhub/r046_hub.py`（启动入口）：
  1. 按 SHA 加载已审的 r046_runtime / r046_recorder（同 controller 的 `load_approved_runtime` 方式）。
  2. 定义 `TeeRecorder(R046Recorder)`：每个方法先调用 `super()` 原样落盘，**之后**把消息非阻塞地放进分流队列。
  3. 把 runtime 模块里的 `R046Recorder` 名字替换成 TeeRecorder，然后调用原 `run(args)`。闸门、重连、24 h 分段、ban 处理全部沿用原逻辑。
- 分流服务：在录制目录下开 unix socket（`hub.sock`，0600），**同一时刻只允许 1 个订阅者**（第二个直接拒绝）。每个订阅者有一个有界 deque（4096）和独立的发送线程。deque 满了 → 断开订阅者并记 `subscriber_overflow`。**录制永远不被订阅者阻塞**，accept() 中的分流只做 O(1) 入队。
- 协议（JSON lines）：
  - `hello`：hub 与组件 SHA、run_id、当前 seq；
  - `heartbeat`：seq、recv_wall_ns；
  - `event`：录制白名单字段 + calldata；
  - `gap`：录制写缺口时转发；
  - `bye`：分段结束或重连时发出。
- 订阅端（controller 新增 `HubTriggerSource`，替换 `R046SharedTriggerSource.connect_once`，**归 codex**）：
  - 校验 hello 中的 SHA；
  - seq 单调；
  - 心跳间隔超过 2 s、收到 gap 或 bye、socket 关闭 → 一律 fail-closed（C020Blocked + 通知），不自动重连。
  - 触发判定沿用 `_dispatch`：trusted router/selector + `calldata[:10]==selector`。
  - 批次窗口结束只断开订阅，不影响录制。
- 锁：hub 持有 `liq-feed.lock`；批次只持 `probe-wallet.lock`。C020 激活前要先确认 hub 的 hello 和 seq 在推进，不再停或起录制。

## 发现的风险（报一级）
- `_spawn_segment` 的记录队列是 `SpillQueue`（feed_spill_queue.py:40-64）：内存满了会写盘到 `r046-reader-spool-*.bin`。C024 之后行里带有 calldata，所以**背压时 calldata 会进 spool 文件**，这违反"calldata 不落盘"。C030 的 hub 不改这一点；建议另开小修，在 read_sidecar 入队前不带 calldata、改为只带 raw_tx 的内存引用，或者在 spool 编码时剔除 calldata。归 codex。

## 分工与验收
- A（agy，离线）：`r046_hub.py` + TeeRecorder + 分流服务 + 测试。用 `codex-t2/c2liq/c024/batch1-0940-0942-sidecar-shaped.jsonl` 真实夹具驱动假 sidecar socket。断言：
  - 录制文件与不带 hub 时**逐字节相同**；
  - 订阅端收到 831 条路由命中事件且带 calldata；
  - 慢订阅者被断开而录制不丢；
  - 订阅端在断开、gap、心跳超时三种情况下都 fail-closed；
  - 入队到订阅端收到的延迟 p50 / p99 写进报告。
- B（codex，一级审）：controller `HubTriggerSource` + 激活流程改成"订阅 hub"；以及 spool 中 calldata 的小修。
- 部署：hub 替换现在的长录制启动入口，需要一级审核加用户授权，今晚 C027 不受影响。
