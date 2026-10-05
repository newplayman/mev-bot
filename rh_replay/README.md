# rh_replay (P1-C: Rust Corpus Replay vs Python Oracle — Stage 1)

`rh_replay` 是一个用于 EVM 日志回放与比对验证的 Rust 二进制 crate。它通过直接调用 `rh_core` 中的核心逻辑（`PoolStateStore`、`judge_pair`、V2 数学库等），重放真实的以太坊/Arbitrum 日志语料（Corpus），并逐条记录与 Python `SignalPipeline` (commit `a6ba740`) 由 `tools/hotpath_oracle/oracle_dump.py` 产生的中立 Oracle 转储（Oracle Dump）进行字节级（bit-exact）对比。

Stage 1 范围覆盖：
1. 每条日志是否被应用（`applied`）及跳过原因（`skip_reason`）。
2. 更新后的 `PoolState` 全部 23 个字段的比对（浮点数字段通过 `float.hex()` 进行 64-bit IEEE 754 逐位校验）。
3. 每条日志产生的 `judge_pair` 信号列表比对（`pool_cheap`, `pool_expensive`, `pair`, `price_cheap`, `price_expensive`, `gap_bps`, `hurdle_bps`, `excess_bps`, `fee_cheap_bps`, `fee_expensive_bps`, `usd_volume_cheap`, `usd_volume_expensive`, `block_number`）。

后续阶段（Persistence gate、hooked skip、local2 预估等）不在 Stage 1 比对范围内。

---

## 工具链组成

### 1. `rh_replay/tools/export_watchlist.py`
调用与 `tools/hotpath_oracle/oracle_dump.py` 完全相同的函数库（`build_runtime_watchlist`, `load_v2_fee_table`, `build_pair_index`, `fee_bps_for`），构建并在单一 JSON 文件中序列化：
- Watchlist 元数据与 V4 PoolId 映射
- 精确的 Pair 索引及其遍历顺序（保持信号触发顺序与 Python 绝对一致）
- 每池的静态 Fee bps、USD Volume（同时提供 64 位十六进制浮点数字符串 `fee_bps_hex` 与 `usd_volume_hex`，消除十进制转换舍入损失）
- V3 动态费率 venues 列表（如 `ramses_v3`, `other_v3_factory_0x1ac9db4a`）

运行示例：
```bash
python3 rh_replay/tools/export_watchlist.py \
  --registry-file <pool_registry.json> \
  --liquidity-state-file <liquidity.json> \
  --tax-cache-file <tax_cache.json> \
  --watchlist-mode arb-pairs \
  --exclude-hooked-v4 \
  --require-tax-cache \
  --v3-onchain-fee-venues ramses_v3,other_v3_factory_0x1ac9db4a \
  --out /tmp/wl.json
```

### 2. `rh-replay` 二进制
参数：
- `--corpus`: 输入日志语料文件（支持 `.jsonl` 与 `.jsonl.gz`）。
- `--oracle`: Python Oracle dump 文件（支持 `.jsonl` 与 `.jsonl.gz`）。
- `--watchlist`: 由 `export_watchlist.py` 导出的 JSON。
- `--out`: 报告输出目录（输出 `summary.json` 与 `mismatches.jsonl`）。
- `--min-pool-usd-volume`: 最低池 USD 交易量（默认 1000.0）。
- `--max-mismatches`: 记录到 `mismatches.jsonl` 的最大条数（默认 200）。

运行示例：
```bash
cargo run --release -p rh_replay -- \
  --corpus r1.corpus.jsonl.gz \
  --oracle r1.oracle.jsonl.gz \
  --watchlist /tmp/wl.json \
  --out /tmp/replay_report
```

---

## 差异分类体系 (Mismatch Categorization)

比对引擎对任何与 Oracle 不同的记录进行严格的归因分类：
- `ULP_PLATFORM`：浮点数精确相差 1 ULP（Unit in the Last Place）。Oracle 在 Linux x86_64 环境生成，macOS 上由于底层 `libm` 的 `pow`/浮点实现差异，部分价格计算可能存在精确 1 ULP 差异。 authoritative 运行将在 Linux 节点上执行。
- `DYNAMIC_FEE`：由于动态链上费率（如 Ramses V3 在运行时通过 `FeeAdjustment` 事件更新费率、或 Python 端 LocalStateStore 未完成 window 初始化的动态跳过）导致的信号数量或字段差异。
- `STATE_FIELD_MISMATCH`：状态字段非 1-ULP 差异。
- `STATE_PRESENCE_MISMATCH`：单边缺失状态。
- `APPLIED_MISMATCH` / `SKIP_REASON_MISMATCH`：日志应用状态或跳过原因不匹配。
- `SIGNAL_COUNT_MISMATCH` / `SIGNAL_FIELD_MISMATCH`：非动态费率引起的信号数量或字段不匹配。

---

## 恢复说明 (Kept vs Changed from WIP)

前次中断的 WIP commit (`7c0a6c3`) 提供了基础框架：
- **保留 (Kept)**:
  - `rh_replay` 的 crate 骨架与依赖配置。
  - 流式 gzip / jsonl 解析器（`loader.rs`）。
  - 合成时间戳映射公式（`synth_mono_ns = blk * 1e9 + idx * 1e3`）。
  - 流式比对与 report 生成主管道（`replay.rs`, `report.rs`）。
  - hand-made fixture 单元测试（`test_corpus.jsonl`, `test_oracle.jsonl`, `test_watchlist.json`）。
- **修正与补全 (Changed/Fixed)**:
  - **修复 `parse_u64_flexible` 的十六进制误解析 bug**：WIP 中将未带 0x 前缀的十进制字符串（如 `updated_local_monotonic_ns`）直接用 `from_str_radix(..., 16)` 解析，导致 971 条正常状态更新被全部误判为 `STATE_FIELD_MISMATCH`。现修正为带 0x 走 16 进制，其余优先走 10 进制。
  - **消除 watchlist 导出的浮点数精度损耗**：在 `export_watchlist.py` 中导出 `fee_bps_hex` 与 `usd_volume_hex`，并在 `ExportedPool` 中优先解析 hex float，确保 Rust 与 Python 在输入端实现浮点数字节级等价，消除了 3 处由十进制序列化末位舍入引入的信号差异。
  - **严密化 `compare_signals` 分类逻辑**：确保多信号对比时，只有在全部差异均在 1 ULP 以内且无动态费率时才标记为 `ULP_PLATFORM`，涉及动态费率池的差异严格归为 `DYNAMIC_FEE`。
  - **添加 `.gitignore`**：忽略 `rh_replay/target/`，保持工作区干净。
