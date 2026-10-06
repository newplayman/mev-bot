# rh-engine

`rh-engine` 是基于 Rust 构建的高性能链上执行与捕获引擎（P3-C3a）。

## 架构与主要功能

- **`capture` 模式**：
  - 连接 Nitro 节点 WebSocket 进行实时日志摄入与持久化。
  - 在 `full_logs=true` 模式下，订阅完整的 9 个核心主题哈希（`CORPUS_TOPICS`），包括流动性/费用变动事件（V3 Mint、V3 Burn、V4 ModifyLiquidity、Ramses V3 FeeAdjustment）以及核心 Swap/Sync 事件。
  - 导出压缩的语料文件 `corpus.jsonl.gz`，每行日志严格保留 `RawLog` 字段，并在 Serde 兼容模式下附加 `_recv_ns` 与 `_parsed_ns` 纳秒级时钟戳。
  - 支持可选的 RPC probe 模式并生成 `tape.jsonl.gz` 供确定性回放。

---

## 节点捕获与验证流程

### 1. 运行捕获

在节点上运行 `rh-engine capture`：

```bash
# 示例：捕获 600 秒日志
cargo run --release --bin rh-engine -- capture \
  --node-ws "ws://127.0.0.1:8548" \
  --rpc-url "http://127.0.0.1:8547" \
  --addresses "config/addresses.json" \
  --duration-s 600 \
  --out-dir "/tmp/capture_run"
```

捕获结束后会在输出目录生成：
- `corpus.jsonl.gz`: 捕获的日志流
- `metrics.json`: 摄入延迟分位数与 RPC 统计
- `tape.jsonl.gz` (若开启 `--probe-rpc`): RPC 录制磁带

---

### 2. 运行捕获校验工具 (`verify_capture.py`)

捕获完成后，在节点本地运行校验脚本，通过本地节点的只读接口 `eth_getLogs` 比对捕获语料的完整性与字段一致性：

```bash
# 基本运行（默认校验 CORPUS_TOPICS 的 9 个主题）
python3 rh_engine/tools/verify_capture.py /tmp/capture_run/corpus.jsonl.gz config/addresses.json

# 可选：指定自定义的 topic0 列表（逗号分隔）
python3 rh_engine/tools/verify_capture.py /tmp/capture_run/corpus.jsonl.gz config/addresses.json 0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1,0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822
```

#### 校验逻辑与判据

1. **窗口对齐**：自动跳过首个和末尾区块（`lo = blocks[0] + 1`, `hi = blocks[-1] - 1`），规避进程启动与退出时的半块缺失。
2. **基准拉取**：调用节点本地 `eth_getLogs`（分批 500 个块、500 个合约地址），以 `(blockNumber, logIndex)` 为唯一键索引。
3. **字段比对**：精确比对 `address`, `topics`, `data`, `transactionHash`。
4. **裁决（VERDICT）**：
   - `MATCH`：基准日志数 $n \ge 100$ 且 `missing == 0` 且 `extra == 0` 且 `field_diff == 0`。
   - `DEGENERATE`：基准日志数 $n < 100$ 或区块窗口不足 2 个区块（显式标退化，不伪造正向结论）。
   - `MISMATCH`：存在缺失、多余日志或字段差异，并输出 `missing_by_topic0` 分布与样本。

---

## 确定性回放机制与异步调度保障（Deterministic Replay）

在高并发与高机器负载（如 load average > 30）场景下，实时影子运行（live shadow run）与离线回放（replay）可能产生状态偏离。`rh-engine` 与 `rh-replay` 采用以下三层机制保障 100% 确定性回放：

### 1. 零网络与套接字隔离（Zero Network Sockets in Replay）
- 离线回放语义（`TapeRpc`）**严格禁止**发起任何实时网络通信，所有 RPC 应答仅从录制磁带文件（`tape.jsonl.gz`）中消费。
- 底层 HTTP/TCP 传输层集成原子套接字追踪器（`TOTAL_SOCKETS_OPENED` 与 `ACTIVE_SOCKETS`）。
- 确定性测试中通过严格断言（`assert_eq!(sockets_before, sockets_after)` 与 `assert_eq!(active_sockets, 0)`）确保回放期间没有任何套接字被打开或泄露。

### 2. 传输错误等价回放（Recorded Transport Errors）
- live 运行期间由网络闪断、套接字重置（`Connection reset by peer`）或超时引发的底层 IO 错误，均作为 `transport_error` 字段结构化记录进 `tape.jsonl.gz`。
- `TapeRpc` 回放时识别 `transport_error` 记录，并直接抛回等价的 `Err(RpcError)`，而不是伪装为 JSON-RPC 成功响应。
- 这避免了由于将 IO 错误解析为响应而引发的本地状态异常（例如错误的 tick window 初始化），使回放端错误短路分支与 live 运行完全同构。

### 3. 异步任务应用步点精准对齐（Exact Result-Apply Points）
- **异步调度解耦**：live 影子运行中，Bootstrap（如 Uniswap V3/V4 tick window 异步拉取）及 MarketRefs（如 gasPrice 定时刷新）由后台工作线程池（`RpcWorkerPool`）异步执行。
- **生效步点记录**：主热循环通过 `pump_bootstrap_results()` 获取就绪结果并更新本地状态（`lss.windows` 与 `base_fee_wei`）。系统在决策日志中记录每个任务实际落地的日志步点（log index）以及对应的 `AppliedJob` 序列。
- **回放模式精确安装**：回放器运行在 `scheduled_apply_mode` 下，在每个 log 处理前按记录严格应用对应的 `AppliedJob`；同时在该模式下禁用一切内联同步排空（inline eager drain）与即时网络刷新，杜绝因机器负载差异引起的异步竞态时差，确保 signals、estimates 与 orders 在所有步点绝对确定。

