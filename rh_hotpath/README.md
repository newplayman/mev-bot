# rh-hotpath

`rh-hotpath` 是低延迟链上执行热路径的测量与数据摄入骨架（P0-T1，影子模式 / Shadow Only）。

## 核心设计与架构

根据 `ops/hotpath/RUST_HOTPATH_SPEC_CN.md` (§2.1, §2.2, §8 P0) 的设计规范：

1. **`node_ingest` 线程**：
   - 使用阻塞式 `tungstenite` 客户端连接本机 Nitro 节点 WebSocket (`ws://127.0.0.1:8548`，开启 `TCP_NODELAY`)。
   - 启动时发送单次 `eth_blockNumber` 获取初始区块高度并记录 `node_head0` 事件。
   - 发送 `eth_subscribe ["logs", {"address":[...],"topics":[[...5 topics...]]}]` 订阅 5 个核心池子事件（V2 Sync, V2 Swap, V3 Swap, V3 Swap variant, V4 Swap）。
   - 在 WebSocket 帧返回的第一瞬间（任何解析操作之前）通过 `libc::clock_gettime(CLOCK_MONOTONIC)` 获取纳秒级单调时钟戳 `t_recv`。
   - 零拷贝借用反序列化（`serde` zero-copy & borrowed fields），直接提取定长字段（block, tx_hash, tx_index, log_index, address, topic0, removed, data_len），完成解析记录 `t_parsed`。
   - 将定长结构体通过 `try_send` 推入容量 65536 的有界 `crossbeam_channel`；满队时不阻塞热线程，累加 `dropped` 计数器。
   - 断线指数退避重连（0.5s -> 最大 10s），记录 `reconnect` 事件并在重连后重新订阅。

2. **`feed_ingest` 线程**：
   - 同步阻塞式 WebSocket 客户端通过 Rustls (`rustls` 0.23 + `ring` 密码学提供商，杜绝 `aws-lc-rs`) 连接官方 Arbitrum / Robinhood sequencer feed (`wss://feed.mainnet.chain.robinhood.com`，开启 `TCP_NODELAY`)。
   - 官方 feed 强制要求 RFC 7692 `permessage-deflate` 压缩扩展（拒绝未提供压缩扩展的请求并返回 HTTP 400 Bad Request）。客户端在握手头中携带 `Sec-WebSocket-Extensions: permessage-deflate; client_max_window_bits` 与 `Arbitrum-Feed-Client-Version: 2`，完整支持上下文接管（context takeover）、窗口大小协商与分片压缩帧流式解压。
   - 对本地 Nitro 节点连接 (`node_ingest`)，同样支持协商 `permessage-deflate`，并透明兼容对端未压缩与已压缩传输。
   - **时延测量与 `t_recv` 语义**：读到消息帧的瞬间打点单调时钟戳 `t_recv`。对于压缩帧，底层在读取 frame 数据时完成 RFC 7692 流式 DEFLATE 解压，因此 `t_recv` 包含了线缆帧解压耗时。随后解析 `{"version":1,"messages":[{"sequenceNumber":N,...}]}` 并记录 `t_parsed`。
   - 提取 `sequenceNumber`（即 L2 区块高度），记录 `feed_msg` 事件；空消息/心跳帧记录为 `feed_other`。
   - 断线指数退避重连（0.5s -> 最大 10s），记录 `reconnect` 事件。

### 解压性能微基准测试 (Microbenchmark)

在 `tests/fixtures.rs` 中使用 Robinhood 真实捕获的 sequencer 帧（8,572 字节）进行微基准压力测试（Release 模式，迭代 2000 次），实测解码耗时分布如下：
- **原始未压缩体积**：8,572 bytes
- **压缩后线缆体积**：2,406 bytes（压缩率 0.281，节省 71.9% 线缆带宽）
- **解码延迟统计**：
  - Min: 8.50 µs
  - p50: 8.96 µs
  - p90: 16.33 µs
  - p99: 39.50 µs
  - Max: 75.08 µs
  - Mean: 11.71 µs

实测表明解压引入的中位耗时约为 8.96 µs，远小于毫秒级网络抖动。

3. **`writer` 线程**：
   - 消费 channel 事件流，通过 `BufWriter` 写入 `--out/events.jsonl`，最长每 200ms 执行一次 `flush()`。
   - 支持事件类型：
     - `node_log {recv_ns, parsed_ns, block, tx_hash, tx_index, log_index, address, topic0, removed, data_len}`
     - `feed_msg {recv_ns, parsed_ns, seq, n_msgs_in_frame, frame_compressed_bytes}`
     - `node_head0 {block}`
     - `reconnect {src, reason}`
     - `parse_error {src, recv_ns, snippet<=200 bytes}`

4. **度量与统计 (`summary.json`)**：
   - 计数：`node_logs`, `node_frames`, `feed_frames`, `feed_msgs`, `feed_other`, `parse_errors{node, feed}`, `dropped`, `reconnects{node, feed}`。
   - `feed_frame_compressed_bytes` 分布：统计 sequencer feed 压缩帧的线缆实际字节数分布（p50, p90, p99, p999, min, max, mean, count；若 $n < 30$ 则标记 `degenerate: true`）。
   - `parse_ns` 分布（`parsed_ns - recv_ns`）：分别统计 node 与 feed 的 p50, p90, p99, p999, max；样本数 $n < 30$ 时显式标记 `degenerate: true` 并不输出分位数。
   - 区块对齐比对 (`node_first_log_minus_feed_ms`）：对每个同时有 feed 到达与 $\ge 1$ 条 node log 的区块，计算 `(node_first_log_recv_ns - feed_recv_ns) / 1e6`，输出 p50, p90, p99, min, max, fraction_negative（$n < 30$ 标记退化）。
   - 区块连续性 (`block_continuity`)：检测 feed `sequenceNumber` 的间隙（gaps）、丢失区块数与乱序情况。
   - 运行元数据：UTC 起止时间、总耗时、初始区块号、核心绑定信息、crate 版本、Git commit sha。
   - 遵循反捏造（Anti-fabrication）准则，`summary.json` 仅包含纯数值计算与状态标志，严禁预设形容词或结论性陈述。

5. **硬性安全约束**：
   - 代码库中不包含任何交易签名、私钥导入或 `eth_sendRawTransaction`/`eth_sendTransaction`/`eth_sign*` 字符串。
   - 出站 JSON-RPC 方法严格限定为：`eth_subscribe`, `eth_unsubscribe`, `eth_blockNumber`。
   - 严禁向 `--out` 外部写入任何数据。`--out` 目录创建权限为 0700，生成文件权限为 0600；若 `--out` 已存在且非空，拒绝启动。
   - 测试套件内置静态扫描测试（`tests/safety.rs`）在每次 `cargo test` 时自动扫描 `src/**` 源码与 `Cargo.toml` 依赖。

## 编译与运行

### 编译
```bash
cargo build --release
```

### 运行 CLI
```bash
./target/release/rh-hotpath ingest \
    --node-ws ws://127.0.0.1:8548 \
    --feed-url wss://feed.mainnet.chain.robinhood.com \
    --out ./run_output \
    --minutes 60 \
    --stats-every-s 10
```

### 运行测试与检查
```bash
cargo test
cargo clippy --all-targets -- -D warnings
```
