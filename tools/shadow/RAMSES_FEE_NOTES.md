# Ramses V3 Dynamic On-chain Fee & Refresh Policy Notes

## 1. 刷新间隔与 6000 req/h 预算上限分析

### 背景与机制
在 local2 模式下，针对配置了 `--v3-onchain-fee-venues`（如 `ramses_v3`）的池：
- **事件驱动为主**：通过订阅 Ramses V3 池合约发出的 `FeeAdjustment(uint24 oldFee, uint24 newFee)` 事件（topic0 `0x0cba87189055d3b5ab05c96fbd641bc766576c9e7cf0d195bdfb58a0c6a6df24`），当外部 keeper 调整费率时，pipeline 会在毫秒级按 `(block, logIndex)` 单调顺序直接更新有效费率（`window.onchain_fee_pips`、`fee_source="fee_event"`、更新确认时刻），该过程产生 **0 次 RPC 请求**，实现零延迟、零 RPC 开销的费率追踪。
- **轮询刷新为辅**：定期通过 `_request_window_async` 对池窗口进行刷新（包含 `fee()` 读数），作为 WebSocket 丢包、重连断线或未知异常的兜底防线。

### 请求量与 6000 req/h 上限核算
在 batch 引导模式（`local_bootstrap_mode="batch"`）下：
- 每个 V3 池单次刷新请求包含：
  1. Multicall3 批量调用（包含 `tickSpacing()`, `slot0()`, `liquidity()`, `fee()`）：1 次 JSON-RPC 请求；
  2. Bitmap 与 ticks 扫描：通常 1–2 次 Multicall3 请求；
  - **单次刷新总计约 3 次 HTTP RPC 请求/池**。

对比两种刷新间隔：
1. **60s 刷新（原设计）**：
   - 每池刷新频率：60 次/小时；
   - 每池请求消耗：60 × 3 = 180 req/h；
   - 触顶池数：`6000 req/h ÷ 180 req/h = 33.3`。
   - **风险**：只要有超过 33 个活跃池，1 小时内即吃满 6000 req/h 的 `local_bootstrap_request_cap` 上限。一旦触顶，所有池的 bootstrap 和刷新全部被拒绝（`REQUEST_CAP_REACHED`），危害极大。

2. **300s 刷新（当前默认值）**：
   - 每池刷新频率：12 次/小时；
   - 每池请求消耗：12 × 3 = 36 req/h；
   - 触顶池数：`6000 req/h ÷ 36 req/h ≈ 166.7` 个池。
   - **容量裕度提升 500%**！可轻松容纳白名单全部 89 个 Ramses 池同时刷新，且留有充裕余量。

结合 `--v3-onchain-fee-max-age-s`（默认 600s）的 fail-closed 保证，即使 300s 刷新偶然失败一次，窗口在 600s 内重试仍有保障；超过 600s 未能确认费率则立刻拒单（`V3_ONCHAIN_FEE_STALE`），彻底消除陈旧费率报价风险。

---

## 2. 变异 X6 说明（`_leg_fee_fraction`）

- 变异 X6 涉及 `tools/shadow/local_quote.py` 中的 `_leg_fee_fraction`：
  ```python
  onchain_fee = getattr(win, "onchain_fee_pips", None)
  return (int(meta.get("fee", 0) or 0) if onchain_fee is None else int(onchain_fee)) / PIPS_DENOMINATOR
  ```
- 该函数仅在 `--local-prescreen-prune-directions on` 时被 `_promising_directions` 调用，用于初步方向粗剪枝。
- 在当前生产运行中，`--local-prescreen-prune-directions` 默认关闭（`off`）。
- 尽管如此，当前代码已实现对 `onchain_fee_pips` 的优先读取，并在 `tools/shadow/test_onchain_fee.py` 中添加了针对 `_leg_fee_fraction` 的单测断言，确保变异 X6 被直接杀死（KILLED）。

---

## 3. 变异 X8 说明（第二处 fail-closed 冗余）

- 变异 X8 移除了 `_quote_local2` 中在估价之后对 `win.onchain_fee_pips is None` 的第二次检查。
- 因为在 `local_prescreen_estimate` 之前的第一道检查已拦截所有未读到费率或已超时的池，并立即发起刷新且返回 `None`，估价过程中 window 不会被替换为空费率，因此第二处检查在运行时属于防御性双重保障（纯等价变异）。
