# Rust 引擎影子模式（Live Shadow Mode）运行与确定性验证指南

本文档规定了 Rust 引擎（`rh-engine`）在自托管 Arbitrum Nitro 节点上以 **SHADOW 纯影子模式** 运行的标准操作规范、Watchlist 导出流程、配置参数对齐矩阵、20 分钟运行命令及确定性检验方法。

---

## 一、运行架构与零行为漂移保证

1. **热线程零阻塞（Zero-blocking Hot Thread）**：
   - 核心决策线程（Hotpath Pipeline Thread）专注处理来自 Nitro 节点的完整日志流（`CORPUS_TOPICS`）。
   - 禁止在热线程中发起任何同步网络 RPC（`hot_thread_rpc_calls == 0` 断言强校验）。
   - Initial Eager Bootstrap、窗口拉取、`eth_gasPrice` 刷新由 4 线程 HTTP Keep-Alive Worker Pool 异步并发处理。
2. **确定性时钟（Deterministic Clock Semantics）**：
   - 日志处理生命周期内，单调时钟与挂钟时间精准锁定在当前日志到达时刻（`_recv_ns` / `_recv_wall`）。
   - 生成的 `corpus.jsonl.gz` 记录每条日志的接收时间戳；
   - 录制式 RPC（`RecordingClient` + `SharedTapeRecorder`）保序记录所有 Worker 请求与响应至 `tape.jsonl.gz`。
3. **确定性无漂移重放（Recorded Replay Exact Reproduction）**：
   - 使用 `ClockMode::Recorded` 重放录制的 `corpus.jsonl.gz` 和 `tape.jsonl.gz`，可以 100% 精确复现 `decisions.jsonl` 中的所有决策、估算、订单和门禁结果。

---

## 二、Watchlist 导出指南

Rust 引擎运行依赖统一导出的 `watchlist.json`，确保包含所有池元数据（Tokens, Fee, TickSpacing, Factory, Hooks 等）与 Pair 索引。

### 导出命令

在代码库根目录下运行：

```bash
python3 rh_replay/tools/export_watchlist.py \
  --registry-file <PATH_TO_POOL_REGISTRY_JSON> \
  --liquidity-state-file <PATH_TO_LIQUIDITY_JSON> \
  --tax-cache-file <PATH_TO_TAX_CACHE_JSON> \
  --pair-persistence-file <PATH_TO_PAIR_PERSISTENCE_JSON> \
  --min-pool-usd-volume 1000.0 \
  --watchlist-mode arb-pairs \
  --v3-onchain-fee-venues ramses_v3,other_v3_factory_0x1ac9db4a \
  --out /tmp/live_watchlist.json
```

---

## 三、Config 参数对齐映射表

为保证 Rust 引擎与 Python Live Engine（`oracle_dump.py`）行为零漂移，以下配置参数必须严格一致：

| 参数项 | `rh-engine shadow` 参数 | Python `oracle_dump.py` 参数 | 默认值 / 线上要求值 | 语义说明 |
| :--- | :--- | :--- | :--- | :--- |
| **最低池交易量** | `--min-pool-usd-volume` | `--min-pool-usd-volume` | `1000.0` | 过滤流动性不足的低频池 |
| **最低净利润门槛** | `--min-net-profit-usd` | `--min-net-profit-usd` | `0.03` | 估算净利润下限（美元） |
| **最低有效超额利差**| `--min-effective-excess-bps` | `--min-effective-excess-bps` | `3.0` | 筛选套利利差下限（bps） |
| **有效费率门槛** | `--effective-fee-hurdle` | `--effective-fee-hurdle` | `on` | 启用包含动态费率的 Hurdle 校验 |
| **配对闭合率上限** | `--max-pair-close-le1-frac` | `--max-pair-close-le1-frac` | `0.10` | 过滤过度密集的套利环路 |
| **未知持久性策略** | `--pair-persist-unknown` | `--pair-persist-unknown` | `allow` | 未被历史持久性收录配对的处理策略 |
| **最大报价延迟块数**| `--max-quote-lag-blocks` | `--max-quote-lag-blocks` | `2` | 超过此区块差别的状态视为过时废弃 |
| **基础费率默认值** | `--base-fee-gwei` | `--base-fee-gwei` | `0.1` | 初始 Base Fee 预设（Gwei） |
| **市场参考刷新间隔**| `--market-refs-interval` | `_market_refs_interval` | `60.0` | 链上 `eth_gasPrice` 刷新周期（秒） |
| **跳过带 Hook 信号**| `--skip-hooked-signals` | `--skip-hooked-signals` | `true` (flag) | 跳过未认证 Hook 的 V4 池信号 |
| **Bootstrap 并发数**| `--bootstrap-concurrency` | 内部协程池限制 | `16` | 每次批量拉取 Window 的上限并发 |

---

## 四、20 分钟节点影子运行命令（Exact 20-minute Shadow Run）

> [!IMPORTANT]
> 纯影子模式说明：不包含私钥，不依赖 `rh_submit` / `rh_sender` / `rh_signer`，绝不向网络广播任何交易。

```bash
cargo run --manifest-path rh_engine/Cargo.toml --release -- shadow \
  --node-ws ws://127.0.0.1:8548 \
  --rpc-url http://127.0.0.1:8547 \
  --watchlist /tmp/live_watchlist.json \
  --tax-cache /path/to/rh_tax_probe_cache.engine.20261005a.json \
  --pair-persistence /path/to/pair_persistence_all3_f7976d5.json \
  --out-dir /path/to/shadow_output_20min \
  --duration-s 1200 \
  --num-workers 4 \
  --min-pool-usd-volume 1000.0 \
  --min-net-profit-usd 0.03 \
  --min-effective-excess-bps 3.0 \
  --effective-fee-hurdle on \
  --max-pair-close-le1-frac 0.10 \
  --pair-persist-unknown allow \
  --max-quote-lag-blocks 2 \
  --base-fee-gwei 0.1 \
  --skip-hooked-signals
```

### 产物输出目录结构

运行 20 分钟后，`/path/to/shadow_output_20min` 将生成：
- `decisions.jsonl`：逐日志判决明细（含 block, logIndex, recv_ns, applied, skip_reason, signals, gate_outcome, estimate, order）；
- `corpus.jsonl.gz`：包含真实网络接收挂钟时间（`_recv_wall`）与单调纳秒（`_recv_ns`）及 pinned block 元数据的语料包；
- `tape.jsonl.gz`：所有 Worker 发起的 RPC 调用按真实顺序录制的重放磁带；
- `metrics.json`：全链路纳秒级耗时指标（$T_{int}$ 分布：recv→parsed, parsed→pipeline-done, recv→gate, recv→order）、RPC 方法级延迟统计、Bootstrap 任务量统计，以及 `hot_thread_rpc_count == 0` 断言。

---

## 四-B、B2 插桩（feed 到达时间 / 门禁分段 / 订单对账 / 异常标记 / tape 轮转）

新增参数（均只读报告，不改变任何门禁或订单决策）：

| 参数 | 默认 | 含义 |
|---|---|---|
| `--feed-url ws://127.0.0.1:9642` | 无 | 独立线程跑 feed ingest（permessage-deflate），只把 `(seq, recv_ns)` 经 `try_send` 交给热线程；热线程从不等待 feed |
| `--feed-seq-offset N` | 0 | 区块号 = feed seq + N（默认假设 feed seq 即 L2 区块号；对不上时 `order_match_fraction` 会接近 0 并标 DEGENERATE） |
| `--tape-max-mb N` | 0 | tape 轮转：每个分片最多 N MiB（未压缩 JSONL），写成 `tape.0.jsonl.gz`、`tape.1.jsonl.gz`…；0 表示单文件 `tape.jsonl.gz` |
| `--sanity-max-gross-frac F` | 0.05 | 订单 `expected_gross / 闪电贷名义额` 超过 F 则标 `SANITY_high_gross_over_notional` |
| `--sanity-min-swaps N` | 5 | 订单任一池在本次运行中被应用的日志数少于 N 则标 `SANITY_low_swaps` |

轮转 tape 的读取：`check-determinism` / `rh-replay` 的 `--tape` 指向 `tape.0.jsonl.gz`，`TapeRpc::from_file` 会按序自动读取同目录下 `tape.1.jsonl.gz`…。

新增产物：`orders_timing.jsonl`（每个订单一行：feed 到达到订单构建 / 节点日志接收到订单构建 / feed 领先量 / 各阶段耗时 / 去重键 / sanity 行）。

`metrics.json` 新增顶层键：
- `feed_timing`：`feed_arrival_to_order_built`、`node_recv_to_order_built`、`feed_arrival_to_node_recv_lead`（均为 n/p50/p90/p99/min/max，单位 µs，可为负；n < 30 标 `DEGENERATE`），以及 `logs_with_feed_arrival / log_match_fraction / order_match_fraction`；
- `gate_breakdown_us`：`ingest_channel_wait`、`corpus_write_convert_decode`、`pump_bootstrap_results_in_handle_log`、`judge_and_pre_gates`、`window_lookup_state_snapshot_dedup_fp`、`local_prescreen_estimate`、`post_gates_and_order_build`、`idle_pump_bootstrap_results`，以及 `top_20_slowest_signals_by_recv_to_gate`（带各阶段分解）。阶段值为 `null` 表示该信号在到达此阶段前已退出，与 0 不同；
- `order_accounting`：`gate_outcome_order`、`order_payload_present`、`gate_outcome_order_without_payload`、`local2_orders_emitted`、差值、`reconciliation`（由计数拼装的文字）、`decisions_jsonl_recount`（从磁盘 decisions.jsonl 独立重算）、`quote_key_duplicates`、`orders_that_would_actually_be_emitted`；
- `sanity`：被标记订单数及阈值；
- `disk`：运行目录各文件大小、tape 分片大小、60 分钟线性外推及其与 2 GiB 的比较；
- `feed_counters`：feed 帧/消息/解码错误/重连/丢弃计数。

run2 示例（20 分钟，含 feed 与 tape 轮转）：在上面的 20 分钟命令末尾追加
`--feed-url ws://127.0.0.1:9642 --tape-max-mb 512`，`--out-dir ~/hotpath/engb_run2/<ts>`。

---

## 五、确定性复现检验命令（Determinism Check）

影子运行结束后，使用以下命令对影子运行输出的 `corpus.jsonl.gz`、`tape.jsonl.gz` 与 `decisions.jsonl` 进行离线精确确定性校验：

### 方式 1：使用 `rh-engine check-determinism`

```bash
cargo run --manifest-path rh_engine/Cargo.toml --release -- check-determinism \
  --corpus /path/to/shadow_output_20min/corpus.jsonl.gz \
  --tape /path/to/shadow_output_20min/tape.jsonl.gz \
  --decisions /path/to/shadow_output_20min/decisions.jsonl \
  --watchlist /tmp/live_watchlist.json \
  --tax-cache /path/to/rh_tax_probe_cache.engine.20261005a.json \
  --pair-persistence /path/to/pair_persistence_all3_f7976d5.json \
  --clock recorded
```

### 方式 2：使用 `rh-replay`

```bash
cargo run --manifest-path rh_replay/Cargo.toml --release -- \
  --corpus /path/to/shadow_output_20min/corpus.jsonl.gz \
  --tape /path/to/shadow_output_20min/tape.jsonl.gz \
  --decisions /path/to/shadow_output_20min/decisions.jsonl \
  --watchlist /tmp/live_watchlist.json \
  --tax-cache /path/to/rh_tax_probe_cache.engine.20261005a.json \
  --pair-persistence /path/to/pair_persistence_all3_f7976d5.json \
  --clock recorded
```

校验判据：
- `tape_miss_count == 0`（零 Tape Miss）；
- `logs_matched == logs_total`（100% 逐行完全匹配）；
- `signals_matched == signals_total`（所有信号门禁结果、估算字段、订单结构完全精确吻合）。

---

## 六、开放风险与潜在语义差异分析（Open Risks）

1. **Eager Bootstrap 冷启动时序**：
   - Python Live 引擎在启动阶段同步阻塞拉取 Pinned Head 的 Eager Bootstrap，完成后才开始消费订阅队列。
   - Rust 引擎在 `startup_eager_bootstrap_live` 中利用 4 个 Worker 并发加速拉取，并在热线程启动 Log Ingest 之前执行 Drain 等待全部 Eager 任务完成。如果节点启动时积压了海量 WebSocket 消息，须确保 Ingest 缓冲区不会溢出（Rust 内部通道容量设为 65536，足以容纳突发）。
2. **WebSocket 网络背压（Backpressure）**：
   - 生产环境中如果网络断开，`rh_hotpath::node` 具备自动重连机制。在极少数日志重连间隙，应关注是否有日志跳号（可在 metrics 中观察日志序号连贯性）。
3. **Apple-libm 1-ULP 浮点差异**：
   - 对于极少数超高精度浮点价格（如 V3/V4 tick 换算），macOS/ARM 与 Linux/x86 存在已知的底层 libm 1-ULP 差异（在 `f2` 回归门禁中为固定的 10051/10063）。在 Linux 生产节点上运行，该部分会与 Python Linux 结果完全一致。
