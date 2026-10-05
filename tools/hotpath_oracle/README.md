# Hotpath Differential Testing: Real-Log Corpus Capture & Python Oracle Dump (P1-B)

## 概述

本项目为将 Python 信号管道（`a6ba740` 提交）完整移植到 Rust 的关键基础设施（P1-B），包含两个核心工具：
1. `capture_corpus.py`：从自有 Nitro 节点安全采集真实、严格排序的 EVM 日志语料库（`.jsonl.gz`）。
2. `oracle_dump.py`：通过完全对齐实盘 `runner.py` 的建仓/配置逻辑驱动真实的 `SignalPipeline`，重放语料库并按日志逐行 Dump 池状态更新与报价前门禁决策，末行输出统计摘要。供后续 Rust 端口进行 100% 字节级差分对照。

---

## 工具 1：`capture_corpus.py`

### 用法
```bash
python3 tools/hotpath_oracle/capture_corpus.py \
  --rpc-url http://127.0.0.1:8547 \
  --addresses-file /path/to/addresses.json \
  --from-block 1000000 \
  --to-block 1000200 \
  --chunk-blocks 200 \
  --out corpus_output.jsonl.gz
```
或使用相对块高：
```bash
python3 tools/hotpath_oracle/capture_corpus.py \
  --addresses-file /path/to/addresses.json \
  --last-n-blocks 500 \
  --out corpus_output.jsonl.gz
```

### 严格限制与安全
- **RPC 方法限制**：源码级别强制仅允许调用 `eth_blockNumber` 与 `eth_getLogs`。任何其他 `eth_*` 方法均被禁止（由 AST 静态源码测试 `test_capture_corpus_source_scan_allowed_methods` 严格断言）。
- **地址上限**：`--addresses-file` 包含的 0x 地址列表必须 $\le 1000$ 个。
- **输出格式**：
  - 第 1 行：元数据对象 `{"_corpus_meta": {"rpc_host": "...", "from_block": ..., "to_block": ..., "block_range": [...], "log_count": ..., "addresses_count": ..., "addresses_sha256": "...", "created_utc": "..."}}`
  - 第 2 行起：按 `(blockNumber, logIndex)` 数值升序严格排序的原始 RPC 日志。

### 过滤的 9 个 Topic0 清单及出处
`capture_corpus.py` 使用 topic0 的 OR 列表拉取所有与 AMM 状态更新、流动性变动及费率调整相关的事件：
1. **V2 Sync**: `0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1`（出处：`tools/shadow/amm_state.py:SYNC_TOPIC`）
2. **V2 Swap**: `0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822`（出处：`tools/shadow/amm_state.py:SWAP_TOPIC`）
3. **V3 Swap**: `0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67`（出处：`tools/shadow/amm_state.py:V3_SWAP_TOPIC`）
4. **V3 Swap variant**: `0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83`（出处：`tools/shadow/amm_state.py:V3_SWAP_VARIANT_TOPIC`）
5. **V4 Swap**: `0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f`（出处：`tools/shadow/amm_state.py:V4_SWAP_TOPIC`）
6. **V3 Mint**: `0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde`（出处：`tools/shadow/amm_state.py:V3_MINT_TOPIC`，由 `SignalPipeline._try_apply_liquidity_event` 消费）
7. **V3 Burn**: `0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c`（出处：`tools/shadow/amm_state.py:V3_BURN_TOPIC`，由 `SignalPipeline._try_apply_liquidity_event` 消费）
8. **V4 ModifyLiquidity**: `0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec`（出处：`tools/shadow/amm_state.py:V4_MODIFY_LIQUIDITY_TOPIC`，由 `SignalPipeline._try_apply_liquidity_event` 消费）
9. **Ramses V3 FeeAdjustment**: `0x0cba87189055d3b5ab05c96fbd641bc766576c9e7cf0d195bdfb58a0c6a6df24`（出处：`tools/shadow/pipeline.py:RAMSES_V3_FEE_ADJUSTMENT_TOPIC`，由 `SignalPipeline.handle_log` 在状态更新前解码并更新本地费率）

---

## 工具 2：`oracle_dump.py`

### 用法
```bash
python3 tools/hotpath_oracle/oracle_dump.py \
  --corpus corpus.jsonl.gz \
  --registry-file config/pool_registry.json \
  --liquidity-state-file state/liquidity_state.json \
  --tax-cache-file state/tax_cache.json \
  --pair-persistence-file config/pair_persistence.json \
  --out oracle_dump.jsonl.gz
```

### 拦截点清单及行号
本工具不重写任何管道内部门禁逻辑，而是在 `SignalPipeline` 的关键分支点通过动态猴子补丁（拦截器 `SignalInterceptor`）记录决策结果：
1. **`tools.shadow.pipeline.judge_pair`（~L4505）**
   - **拦截原因**：捕获每对池子计算出的初始 `MispriceSignal`（包括 `pool_cheap`, `pool_expensive`, `gap_bps`, `hurdle_bps`, `excess_bps` 等数值指标），将其记录为当前日志处理周期内的跟踪对象。
2. **`SignalPipeline._finalize_quote_result`（~L5812）**
   - **拦截原因**：该函数是信号通过所有门禁、成功完成报价估算（local2）并准备组装影子订单/实盘订单的唯一切入点。在此拦截记录 `gate_outcome: "to_quote"`，并返回 `None` 丢弃实际下单，避免产生网络及磁盘副作用。
3. **`SignalPipeline._count_pair_persistence_drop`（~L4567）**
   - **拦截原因**：精确捕获配对在持久性白名单/得分阈值检测失败时的丢弃决定，记录对应的 `gate_outcome`（如 `PAIR_PERSISTENCE_LOW` 或 `PAIR_PERSISTENCE_UNKNOWN`）。
4. **`SignalPipeline._count_stale_drop`（~L5581）**
   - **拦截原因**：精确捕获因日志区块落后（超过 `max_quote_lag_blocks`）而丢弃的信号，记录 `gate_outcome: "stale_lag"`。
5. **`SignalPipeline._execute_local2_estimate_and_order`（~L5564）**
   - **拦截原因**：围绕 local2 本地报价执行过程，比对调用前后的局部统计计数器，捕获因 tick window 缺失（`not_bootstrapped` / `NO_LOCAL_TICK_WINDOW`）、净利润未达标（`below_min_net_profit`）、状态未变化去重（`DEDUP_UNCHANGED_STATE`）、局部网格不完整（`PARTIAL_GRID`）等各种细分丢弃分支。
6. **`SignalPipeline._try_signal`（~L3785）**
   - **拦截原因**：监控进入 local2 之前的顶层信号门禁分支，捕获 `signals_skipped_hooked`、`signals_skipped_unpriced` 以及 `excess_threshold_degraded` 等丢弃情况。

### 线下 Stub 参数列表及 Stub 原因
为在离线重放中消除非确定性并发与外部依赖，以下实盘参数在 Oracle 运行时进行了 Stub 处理：
- `submit_latency_ms`: 设为常量（默认 20ms），离线无交易网络广播，仅用作配置占位。
- `stats_snapshot_interval_seconds`: 设为 0。禁用后台定时器线程写入快照，避免多线程写日志打乱重放输出。
- `market_refs_refresh_interval_seconds`: 保持实盘默认值 60.0（源自 `tools/shadow/pipeline.py:825` 与 `tools/shadow/runner.py:499`）。由管道内部的 `_maybe_refresh_market_refs` 原生执行，无需在 Oracle 外侧单独重写。
- `local_state_refresh_interval_seconds`: 设为 0。禁用后台 RPC 轮询刷新。
- `async_quoting`: 设为 `False`。强制所有信号估值在日志主循环内同步确定性串行执行。
- `async_side_http`: 设为 `False`。离线重放无异步 HTTP sidecar；`SignalPipeline._maybe_refresh_market_refs` 在 `_side_jobs` 为 None 时自动走同步执行路径。
- `fetch_closing_tx_sender`: 设为 `False`。离线无网络，不发起 RPC 拉取成交发送方。
- `cu_budget`: 设为 `None`。离线无 RPC 计算单元限制。
- `local_bootstrap_workers`: 启动后立即停止（`_stop_bootstrap_workers`），消除后台异步拉取 tick 线程导致的计数器竞态，保证确定性。

### 确定性保证（Deterministic Replay）
1. **合成时钟映射公式（Synthetic Clock Mapping）**：
   - Monotonic 纳秒：`synth_ns = int(block_number * 1_000_000_000 + logIndex * 1_000)`。
   - Monotonic 秒：`time.monotonic() = float(synth_ns) / 1e9 = float(block_number) + float(logIndex) * 1e-6`。
   - 挂钟时间：`synth_wall_utc = 1700000000.0 + float(block) + float(logIndex) * 0.001`。
   - **时间单位映射**：1 个区块（block）严格对应 1 个合成秒（synthetic second），每个 `logIndex` 递增 1 微秒。
2. **市场参考刷新节奏（Market Refs Refresh Cadence）**：
   - 刷新节奏以合成秒为单位由 `time.monotonic()` 驱动：`market_refs_refresh_interval_seconds` 默认 60.0 合成秒（即相隔 60 个区块触发一次刷新；本地二次报价失败退避时按 2.0、4.0... 个合成秒递增退避）。
   - `_maybe_refresh_market_refs` 原生更新 `eth_price_usd`（从最新跟踪的 WETH/USDG 或 WETH/USDC 池状态读取）与 `base_fee_wei`（调用 `eth_gasPrice`）。
   - 其 `eth_gasPrice` 调用通过固定参数的桩客户端 `OracleStubClient` 进行（在 `--follow` 模式下录入磁带，在 `--tape-in` 模式下回放）。
   - `--eth-price-usd` 仅作为显式初始种子（initial config seed，默认 `None` 同实盘），随后被刷新覆盖，并记录于 `_corpus_meta.eth_price_usd`。
3. **时钟冻结**：通过 `DeterministicClock` 全局注入并接管 `time.time`、`time.monotonic`、`time.monotonic_ns`，确保 `PoolStateStore.update_from_log` 写入的 `updated_wall_utc` 严格可重现。
4. **GZIP 字节级一致性**：输出 `.jsonl.gz` 时指定 `mtime=0.0` 且不写入原始文件名，消除因执行时刻或输出路径差异造成的 GZIP 头部变化，实现两次独立重放的 SHA256 绝对一致。

---

### P1-B3 追头模式（--follow）与 RPC 磁带录制/回放（--tape-out / --tape-in）
在 Nitro 纯非归档全节点（in-memory diff layers 仅维护最新 ~128 块历史状态）环境中，离线历史语料若落后链头会导致状态调用报错。P1-B3 提供实时跟头模式与 RPC 磁带录制/回放系统：

1. **链头跟随模式（--follow）**：
   ```bash
   python3 tools/hotpath_oracle/oracle_dump.py \
     --follow \
     --rpc-url http://127.0.0.1:8547 \
     --minutes 10 \
     --addresses-file config/addresses.json \
     --corpus-out corpus.jsonl.gz \
     --tape-out rpc_tape.jsonl.gz \
     --out oracle_dump.jsonl.gz \
     --registry-file config/pool_registry.json \
     --liquidity-state-file state/liquidity_state.json \
     --tax-cache-file state/tax_cache.json \
     --pair-persistence-file config/pair_persistence.json
   ```
   - 轮询链头 `head = eth_blockNumber`（至多每 100 ms 轮询一次）；
   - 处理尚未处理且 `<= head - 2` 的块范围；
   - 采用与 `capture_corpus.py` 完全相同的地址与 topic 过滤条件采集日志，按序追加至 `--corpus-out`；
   - 将日志输入完全一致的 Oracle 管道链路，所有链上只读调用（`eth_call`, `eth_getStorageAt`, `eth_getBlockByNumber`）均精确钉在当前日志块（且首块钉住急切引导 Eager Bootstrap）；
   - 若处理进度落后链头超过 64 块，记录 `lag_overrun` 事件并持续处理不崩溃，在摘要中报告 overrun 计数；
   - 运行 M 分钟后优雅退出并写入末行统计摘要。

2. **RPC 磁带录制与离线确定性重放（--tape-out / --tape-in）**：
   - **录制（Record）**：Oracle 发起的每个 RPC 请求（方法名、钉住后参数、标准 JSON）及其真实响应按序列号 `seq` 写入 `--tape-out T.jsonl.gz`。
   - **离线回放（Replay）**：
     ```bash
     python3 tools/hotpath_oracle/oracle_dump.py \
       --corpus corpus.jsonl.gz \
       --tape-in rpc_tape.jsonl.gz \
       --out oracle_replay.jsonl.gz \
       --registry-file config/pool_registry.json \
       --liquidity-state-file state/liquidity_state.json \
       --tax-cache-file state/tax_cache.json \
       --pair-persistence-file config/pair_persistence.json
     ```
     - 离线 Stub 客户端 100% 仅由磁带回答（`key = method + canonical_json_params`，相同 key 按先入先出队列顺序提供）；
     - 若遇到任何未录制请求，立即显式报错崩溃（`TAPE_MISS`）；
     - 基于 `--corpus C --tape-in T` 重放产生的 `oracle_replay.jsonl.gz` 与追头实时产生的 `oracle_dump.jsonl.gz` 达到 100% 字节级一致（SHA256 绝对一致，无需任何松弛判定）；
     - 该磁带格式后续供 Rust 端口差分比对直接消费。

---

## 差分测试指引与验证
运行全套自动化测试：
```bash
python3 -m pytest tools/hotpath_oracle -q
```
包含的测试覆盖：
- 源码静态扫描断言仅允许指定 RPC 方法；
- 排序与元数据校验；
- 离线网络绝对隔离（0 网络调用）；
- 重放 SHA256 确定性；
- 浮点数字段 `float.hex()` 与大数格式验证；
- 节点后端白名单验证；
- 节点 ~128 块历史状态缺失报错模拟（FakeNitroNode）；
- 追头模式在 ~128 块安全窗口内运行并完成 local2 估算；
- 追头录制磁带与批处理磁带回放的 100% SHA256 字节级一致性验证；
- 未知请求显式抛出 `TapeMiss`（`TAPE_MISS`）验证；
- 超过 64 块落后时的 `lag_overrun` 统计与恢复验证；
- CLI `--help` 健全性验证。
