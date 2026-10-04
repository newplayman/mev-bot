# Aerodrome Slipstream Dynamic Fee Architecture & Fix Notes

## 1. 块时间来源与单一时间线 (F1)
- **问题根源**：原实现曾混用进程到达墙钟（`monotonic_ns` / `wall_utc`）作为块时间的回退来源，导致时间线受到网络抖动和处理延迟影响。
- **设计修复**：
  - 在 Ohio `--block-clock feed` 模式下，`seq_feed` 每帧携带 `header.timestamp`（已证明与链上 `block.timestamp` 完全一致）。
  - `header.timestamp` 通过 `on_block` 回调传递给 `on_new_head`，并由 `SignalPipeline` 按块号维护在 `_onchain_block_timestamps` 表中（按滑动窗口保留最近 40,000 块）。
  - 所有 Swap 日志严格根据其 `blockNumber` 检索链上时间戳；取不到链上时间戳的块（如非 feed 模式、日志晚到超出缓存等）直接 fail-closed，记录 `SLIPSTREAM_NO_TIMESTAMP`，严禁使用本地墙钟或到达时间顶替。
  - 同一池的 timeline 仅允许单一链上时间来源，避免因时间源混用导致的时间戳回退或扭曲。

## 2. 重连、回退与 Gap 可恢复机制 (F1, F2)
- **重置场景**：
  - 日志块号回退（reorg / backfill / 乱序推送）：检测到 `block_number < last_block_number` 时，重置 timeline。
  - 块时间缺失（`block_ts is None`）：重置 timeline，标记 `gap_detected`。
  - 时间戳回退（`ts < pts[-1][0]`）：重置 timeline，标记 `gap_detected`。
- **可恢复机制**：
  - 发生 gap 时，timeline 清空旧有观测点并记录当前点作为重置锚点 `_reset_ts`，设置 `gap_detected = True`。
  - 在随后的正常数据流中，持续通过 `feed(ts, tick)` 喂入有效单调递增的 Swap 观测。
  - 当观测时间跨度重新累积满 600 秒（`ts - _reset_ts >= WINDOW_SECONDS`）时，自动清除 `gap_detected`，恢复可信状态。

## 3. 引导锚点设计 (F3)
- **空闲池可信度**：针对交易稀疏的池子，引导时使用 pinned block 的 `slot0.tick` 以及该块的链上时间戳作为 timeline 的起始锚点（`tracker.set_anchor`）。
- **语义一致性**：在锚点建立后若无新的 Swap 产生，窗口期满 600 秒后积分计算为 `tick * 600`，`twapTick = tick`，与 Uniswap V3 / Slipstream 链上 observation 累加器语义完全一致。

## 4. Fallback getFee 与热路径保护 (F4)
- **热路径保护**：主事件循环与检测热路径上严禁裸调同步阻塞 RPC。
- **配置与报错**：`--slipstream-dynfee-fallback-getfee` 参数保持默认 `off`。若在 CLI 中显式指定启用（`on`），`validate_prescreen_args` 在启动参数校验阶段直接报错退出，防止在生产环境阻塞事件循环。

## 5. Module 链上参数校验 (F5)
- **链上核验**：引导池子时，通过 Multicall3 批量调用或单独 `eth_call` 查询对应 Slipstream Fee Module 的 `defaultFeeCap()`、`defaultScalingFactor()`、`secondsAgo()`。
- **Fail-Closed 保护**：核验链上参数与本地常量模型参数（如 5481 工厂的 cap=10000, scale=10000000, secondsAgo=600）是否一致。若不匹配，将该池标记为 `SLIPSTREAM_PARAMS_MISMATCH`，禁止初始化，累加 `slipstream_params_mismatch_count`，并退出报价流程。

## 6. 命令行模式互斥 (F6)
- **引导模式**：Slipstream 动态费模型依赖 Multicall3 的批量引导逻辑获取合约 module 与配置。
- **互斥校验**：`--slipstream-dynfee-factories` 与 `--local-bootstrap-mode legacy` 互斥。若同时指定，`validate_prescreen_args` 报错退出。

## 7. 统计记账与度量 (F7)
- 引导期间所有额外的 `eth_call`（读取 module、cfg、参数核验）均严格计入 `bootstrap_calls`。
- `last_untrusted_reason` 明确赋值至各个不可信原因枚举（`SLIPSTREAM_NOT_INITIALIZED`, `SLIPSTREAM_NO_TIMESTAMP`, `SLIPSTREAM_SEQUENCE_GAP`, `SLIPSTREAM_WINDOW_NOT_FULL`, `SLIPSTREAM_PARAMS_MISMATCH` 等）。
- `fee_computed_vs_registry_mismatch` 统计按照池地址进行去重（`_slipstream_mismatch_pools`），确保单个池子无论触发多少次 Swap 仅记录一次。
