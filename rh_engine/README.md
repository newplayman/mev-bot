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
