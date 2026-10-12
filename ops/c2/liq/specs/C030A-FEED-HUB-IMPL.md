unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C030A 实现 feed hub 离线组件（TeeRecorder + 单订阅者分流服务）+ 真实夹具测试

worktree / CWD：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-feedhub（分支 c2liq/feedhub）
设计（必读，照做）：同仓库 `ops/c2/liq/specs/C030-FEED-HUB-DESIGN.md`
只新增：`ops/c2/liq/feedhub/r046_hub.py`、`ops/c2/liq/feedhub/__init__.py`、`ops/c2/liq/tests/test_c030_feed_hub.py`。**不得修改** `ops/c2/liq/c020_approved_v2/` 下任何文件（尤其 r046_runtime.py、r046_recorder.py、feed_spill_queue.py）或 c020_controller.py；测试里要断言这些文件的 sha256 与 `ops/c2/liq/c020-stage-manifest.json` 中登记的一致。

实现要点：
1. 加载：按 SHA 加载已审的 r046_runtime 和 r046_recorder 模块（参考 `ops/c2/liq/c020_controller.py` 的 `load_approved_runtime()`，约 336–345 行），SHA 不符即抛异常退出。
2. `TeeRecorder(R046Recorder)`：覆盖 heartbeat / accept / record_gap / record_unknown / close。每个方法**先** `super()` 原样执行，再把消息 O(1) 非阻塞地放进 Hub。accept 转发的是录制白名单字段加上 `calldata`（若 row 中有），**不转发 raw_tx**。
3. `Hub`：在给定目录建 unix socket `hub.sock`（0600），同一时刻只接受 1 个订阅者，第二个连接立即发 `{"kind":"reject"}` 并关闭。每个订阅者一个 `collections.deque(maxlen=None)` 加一个计数上限 4096，再配一个发送线程。超过上限就关闭该订阅者，并在 hub 状态里计 `subscriber_overflow+=1`；**绝不阻塞、绝不抛异常回 accept()**。订阅者连接时先发 `hello`（hub 文件 sha256、run_id、last_seq）。消息格式见设计文档（JSON lines，kind ∈ hello/heartbeat/event/gap/bye）。close() 时发 `bye` 并关闭 socket。
4. 入口 `main(argv)`：解析与原 runtime `run(args)` 相同的参数，外加 `--hub-socket`；把 runtime 模块中的 `R046Recorder` 替换为 TeeRecorder，然后调用原 `run(args)`。本任务**不真正运行入口**（入口会连 feed），只做单元和集成测试。

测试（真实数据作正例；手写只作反例）：
- 夹具：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c024/batch1-0940-0942-sidecar-shaped.jsonl`（sha256 5d5a8b6a…，7,221 events + heartbeats）。按 runtime 的 `run()` 循环语义直接驱动 TeeRecorder（heartbeat 之后 accept；每行 event 先用已审的 `r028_feed_provider.signed_tx_fields` 从 raw_tx 解出 calldata，模拟 C024 runtime 行为），同时用一个测试订阅者连 hub.sock 接收。
- 断言：
  a. TeeRecorder 写出的录制文件与普通 R046Recorder 对同一输入写出的文件**逐字节相同**（解压后比较）；
  b. 订阅者收到的 event 中，按 `codex-t2/c2liq/c023/data/registry.json` 计 trusted router+selector 命中 = 831，且这些 event 都带 calldata、都不带 raw_tx；
  c. 慢订阅者（不读 socket）→ 被断开、overflow 计数 ≥1，录制文件仍完整（与 a 相同）；
  d. 第二个订阅者被 reject；
  e. close() 后订阅者收到 bye；
  f. 报告入队到订阅者收到的延迟 p50 / p99（µs）。
- 运行：`python3 -m pytest -q ops/c2/liq/tests/test_c030_feed_hub.py`，加上原有 `ops/c2/liq/tests/test_c020_controller.py` 全过。

约束：不连网、不 ssh、不连 feed、不启动 sidecar 二进制、不读 key。Do NOT use run_in_background / background shells; run everything in the foreground and finish. 不 push。提交：`git add` 上述新增文件，message `liq: C030A feed hub (TeeRecorder + single-subscriber fanout)`。
交付：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c030/REPORT-C030A.md`（≤25 行）：commit、r046_hub.py sha256、pytest 尾行、b 的命中数、f 的延迟、已审文件 SHA 不变的断言结果。
