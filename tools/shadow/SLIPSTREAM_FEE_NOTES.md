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

## 8. fix2（第二轮复审 M1–M5 + INFO）
所有新行为仅在 `--slipstream-dynfee-factories` 非空时生效；关闭时 `on_new_head` 不再存任何块时间戳（`_onchain_block_timestamps` 保持空），与 e430a2c 等价。
- **M2 参数校验 fail-closed + TTL**：`defaultFeeCap/defaultScalingFactor/secondsAgo` 三项**任一读取失败**（Multicall 子调用与 eth_call 回退都失败）即视为不可信：窗口 `initialized=False`，`init_reason="SLIPSTREAM_PARAMS_MISMATCH: READ_FAILED"`，计入 `slipstream_params_read_failures` 与 `slipstream_params_mismatch_count`；不缓存。校验通过结果在同一 `LocalStateStore` 内缓存 TTL = `--v3-onchain-fee-refresh-s`（默认 300 s，无新开关），到期重验。生产引导走的是每个 job 一个新 scratch store（缓存本来就不跨 job），即每次引导/刷新都会重验。刷新失败时 `_bootstrap` 会保留旧的好窗口，所以 pipeline 额外维护 `_slipstream_params_bad`（按工厂）：重验失败 → 该工厂所有池 `SLIPSTREAM_PARAMS_UNVERIFIED`（不报价），直到该工厂下一次引导校验通过才解除。（注：当时未核对 `factory.swapFeeModule()`，后续已在 fix3 N4 中完成链上核对与整工厂 fail-closed 熔断，见 §9 N4）。
- **M1 有界缓冲**：Swap 日志早于其块的 feed 帧（取不到链上时间戳）时，不再 `mark_gap` 清空时间线，而是进入每池 FIFO 缓冲（`PENDING_MAX_BLOCKS=3`、`PENDING_MAX_AGE_S=2.0`、`PENDING_MAX_ENTRIES=64`）；`on_new_head` 到帧后按序冲刷；最老一条等待超过 2 s、或 feed head 领先其块号 >3、或队列溢出才 `mark_gap` + `SLIPSTREAM_NO_TIMESTAMP`。缓冲非空期间该池 `get_effective_fee` 返回 `SLIPSTREAM_PENDING_TIMESTAMP`（不报价，因为时间线尚缺一笔 swap）。已有缓冲时新到的 swap（即使已有时间戳）也排在后面，保序。
- **M3**：pipeline 调用 `tracker.on_swap(b_ts, tick, block_number=...)`，块号回退检测在生产路径生效（同一整秒内的乱序块也会被抓到）。选择“接线”而非删代码。
- **INFO**：`seq_feed` 不再用 `except TypeError` 回退，改为按签名一次探测（`_callback_takes_header_ts`：≥3 个位置参数或 `*args` 才传 header 时间戳；回调对象被替换时重新探测）。下游回调内部抛 TypeError 只被调用一次并原样上抛。
- **M4**：新增端到端测试（真实录制帧 → SeqFeedClient → runner.main 构建的 on_block 闭包 →（可选 Engine hook）→ pipeline.on_new_head 存链上时间戳；pipeline 级锚点安装 `(pinned 块链上 ts, slot0 tick)`），变异 Y1/Y2/Y10/Y11/Y12/Y14/Y15/Y16/Y18 全部被杀（Y15 因 M1 重构对应到“缓冲超时不标 gap”与 Y15b“无 tick 的 swap 不标 gap”；Y6 拆成 Y6a/Y6b 两条路径；Y4/Y5/Y17 沿用复审原文），另有 Z*/A*/B*/C*/D*/E* 新变异，见 `mutation_check_slipstream_fee.py`。
- **M5（做了，与复审建议的方式不同）**：复审建议“空闲 gap 在 now−reset_ts≥600 s 时自动恢复”。我没有采用：乱序到达时 reset 点的 tick 可能不是真实最终 tick，空闲恢复会把一个可能错 1 tick 的状态当可信。改为：窗口刷新安装时若该池处于 gap，且没有比 pinned 块更新的 swap 被见到（`max_seen_block <= pinned_block`）、也没有缓冲中的 swap，则用 pinned 块链上时间戳 + slot0 tick 重新锚定（`reanchor_if_gap`），之后仍需满 600 s。gap 之后第一笔被喂入的 swap 以 `reset()` 重置 `_reset_ts`，因此 gap 清除总是需要从该点起满 600 s。

## 9. fix3（第三轮复审 N1–N5）
- **N1 基础费 fail-closed (MAJOR)**：`cfg.base == 0` 的池的基础费取自 `factory.tickSpacingToFee(ts)`。若读取失败或返回 `base == 0`（Slipstream 真实基础费恒 >0），窗口标记 `initialized=False`，`init_reason="SLIPSTREAM_BASE_FEE_UNAVAILABLE"`，不报价，累加 `slipstream_base_fee_read_failures` 计数。
- **N2 首次安装前 Swap 有界缓冲 (MINOR)**：在首个窗口 bootstrap in flight 期间到达的 Swap 日志，按池缓冲在 `_slipstream_preinstall_swaps` 中；窗口与 tracker 首次安装时按块号折入（跳过 `blk <= win.pinned_block`，按序折入 `blk > win.pinned_block` 的日志），消除首个可用窗口内的 TWAP 误差。
- **N4 工厂 swapFeeModule 链上核验 (MINOR)**：引导时在步骤 1 的 aggregate3 multicall 中核验 `factory.swapFeeModule()`。若与本地常量 `DEFAULT_MODULE_FOR_FACTORY` 不一致或读取失败，窗口 fail-closed（`SLIPSTREAM_PARAMS_MISMATCH: MODULE_MISMATCH`），将工厂加入 `_slipstream_params_bad` 使该工厂所有池退出报价并记录告警，严禁静默改用新地址。
- **N3 测试缺口补齐**：补齐 N33（多工厂时 `params_bad` 成功时仅 discard 本工厂而不 clear 全局）与 Y6d（`eth_call` 回退路径 `defaultScalingFactor` 不匹配用例）。
- **INFO 生产路径 TTL 说明**：生产路径引导中每个后台 job 使用全新的临时 `scratch` `LocalStateStore`（无跨 job 共享状态），因此 `TTL=300 s` 在生产路径并不跨 job 生效；每次引导与刷新都对 module 参数及基础费进行严格的链上重新校验，属于更保守的安全设计。

## 10. fix4（第四轮复审 N5-r4 + 测试缺口 + INFO）
- **N5-r4 安装前缓冲溢出 fail-closed (MINOR)**：首次安装前缓冲上限固定为 256 笔。达到上限后不再“满了丢最新”，而是将该池明确标记为缓冲溢出（`_slipstream_preinstall_overflow_pools`，`slipstream_preinstall_buffer_overflow_count += 1`）。在首个窗口安装时直接标记为 gap 未就绪（`SLIPSTREAM_PREINSTALL_BUFFER_OVERFLOW`），拒绝报价，不静默丢弃任何一端；直到下一次成功刷新重锚后恢复就绪。复审 witness W3 丢 1 笔 / 丢 2 笔场景均被拒绝报价。
- **测试缺口补齐与 10 个存活变异全部杀灭**：
  - R1：`tickSpacingToFee` 短返回（`< 66` hex 字符）即使非 0 也严格 fail-closed。
  - R10：未知工厂通过链上 `swapFeeModule` 动态发现并成功读取参数。
  - R11：`swapFeeModule` 地址进行全 20 字节（42 字符）大小写无关精确核对，防前缀弱比较。
  - R13：`swapFeeModule` 调用 revert 或空返回严格 fail-closed。
  - R14/R15：折入边界 `blk <= pinned_block` 严格跳过，仅严格大于 pinned 块的 swap 被折入。
  - R18：折入时遇 `tick is None` 严格 fail-closed 标记 gap。
  - R19：折入时时间戳未知严格进入 pending 有界等待，绝不静默丢弃。
  - R20：pending 非空时后续已知 ts 的 swap 严格保序排入 pending。
  - R21/R22：精确校验 256 笔临界缓冲上限语义。
  - 上述 10 个变异均加入 `tools/shadow/mutation_check_slipstream_fee.py`（F9–F18）。
- **INFO 计数器导出与日志**：
  - `stats_summary()` / `run_summary.json` 在 slipstream 启用时导出 `slipstream_base_fee_read_failures`、`slipstream_params_mismatch_count`、`slipstream_params_read_failures` 以及新增的 `slipstream_preinstall_buffer_overflow_count`。
  - N1 基础费获取失败或为零首次触发时记录 `logger.warning`。
  - 统一 §8 和 §9 关于 `swapFeeModule` 链上核对的表述。
