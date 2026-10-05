# R20-STALE-DEQUEUE: 出队报价滞后丢弃说明文档 (stale-dequeue)

> 分支：`r20/stale-dequeue`  
> 基线：`15dbb6e` (`r20/engine-final12`)  
> 现网证据依据：10/5 实盘证据窗口 `engwin_v2_20261005T180716Z`

---

## 1. 背景与目标

在 2026-10-05 实盘运行中观察到：同一报价块 `80992568` 的第二笔订单在邮箱/执行器排队 `762.66 ms` 后出队，导致实际在链上 `k=+9` 落块并产生 `skipped_onchain`，不仅浪费了链上 gas 费用，且在串行执行器等待回执期间阻塞了后续更新的订单。
而正常订单的 `order_built -> dequeued` 耗时中位数（p50）仅为 `4 ms`。

为了避免这种“注定 skipped_onchain”的过时订单被发送，引擎在出队阶段（执行线程从邮箱取到订单后、调用 `LiveRunner.process_order` 之前）增加了报价块滞后检查。

---

## 2. 新增开关与配置

- **开关参数**：`--max-dequeue-quote-lag-blocks N`（int）
- **默认值**：`None`（**默认关闭**）
- **建议生产配置值**：**`N = 1`**（即仅允许出队时链头领先报价块不超过 1 个块；若 `feed_head - quote_block > 1` 则丢弃）。
- **等价性原则**：
  - 开关默认关闭（`None`），关闭时代码执行路径、状态机序列、RPC 调用与写盘行为与基线 `15dbb6e` 绝对一致。
  - 关闭时不会在 `engine_summary.json` 中额外引入干扰字段，保证基线等价性 0 差异。

---

## 3. 核心设计与防护机制

1. **出队瞬时裁决（零 RPC 纯内存裁决）**：
   - 执行线程从 1 槽邮箱 `OneSlotMailbox` 取出订单后，在进入 `LiveRunner.process_order()` 之前执行检查。
   - 块时钟来源：从引擎已有的 feed 块时钟（`--block-clock feed`）获取当前最新块号（`current_feed_head()`）。
   - 订单报价块：优先读取 `quote_block_of(order)`（即 `quote_block_number_used` / `detected_at_block`），兼顾 `quote_block` 等兼容字段。
2. **Fail-Closed 闭环丢弃（head_unknown）**：
   - 当块时钟不可用、未初始化（`head is None` 或非正整数）或订单报价块号未知（`quote_block is None`）时，无法证明新鲜度，严格执行 fail-closed 丢弃。
   - 当块时钟落后于订单报价块（`head - quote_block <= -2`，即 feed stalled 时钟陈旧）时，同样判定为陈旧未知并丢弃。
   - 丢弃时记录 `outcome="dropped_stale_at_dequeue"` 且带有 `reason="head_unknown"`。
3. **超期丢弃（lag > N）**：
   - 当 `head - quote_block > N` 时触发丢弃。
   - 丢弃动作：
     - **不调用 `process_order`**；
     - **不做 Governor 预留**（资金池配额不受影响）；
     - **不占 nonce**（本地 nonce 计数器不递增）；
     - **不签名**、**不发送任何交易**、**不写 presend 意图**；
     - 在 `runner_orders.jsonl` 中记录一行：
       `{"outcome":"dropped_stale_at_dequeue", "order_id":..., "quote_block":..., "head":..., "lag_blocks":..., "queued_ms":...}`；
     - 在 `engine_summary` 中累加 `dropped_stale_at_dequeue` 计数；
     - 若启用了 `late_log_tracker`，调用 `mark_completed` 释放跟踪状态。
4. **边界与行为**：
   - `N = 0` 时：仅允许 `lag <= 0` 的订单出队执行，`lag > 0`（即链头哪怕走过 1 块）立即丢弃。
   - `lag <= N` 时：完全正常放行执行。
