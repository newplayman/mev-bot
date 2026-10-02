# Daily / session report: /home/ubuntu/r18_split/20261002/part2

- shutdown_reason: max_runtime
- tax_cache_missing_or_empty: False
- **最小净利阈值 (min_net_profit_usd)**: $0.03（来源: run_summary）。阈值 $0.03 为事先登记（run_summary.json 记录的会话运行阈值）。
- 阈值过滤: 仅 est_net >= $0.03 的订单计入"计划执行"；466 单 -> 466 单（排除 0 单）。G2-STRICT / 有效样本定义不变。

## Headline: valid samples (per dispatch §4 -- NOT raw order count)

- **Valid samples (level 0, healthy RU budget -- the GO/NO-GO number): 263 / 466 (ratio 56.44%)**
- **Valid samples (level 0, EXCLUDING hook risk/unknown): 263 / 466 (ratio 56.44%)**
- **Valid samples (level 0, EXCLUDING hook risk and grid saturation): 263 / 466 (ratio 56.44%)**
- HOOK_RISK orders (touching V4 hooks!=0): 0 (level 0 valid: 0)
- HOOK_UNKNOWN orders (touching V4 unknown hooks): 0 (level 0 valid: 0)
- SIZE_GRID_SATURATED orders (chosen size = grid max 10,000 USDG): 0 (level 0 valid: 0, sum profit $0.0000)
- SIZE_UNKNOWN orders (conversion impossible): 0 (level 0 valid: 0)
- Valid samples (degraded, ru_degrade_level_at_detection > 0 -- kept SEPARATE, never pooled above): 0 / 0 (ratio 0.00%)
- Valid samples (all, pooled -- total visibility only): 263 / 466 (ratio 56.44%)
- Valid samples (warmup -- market refs unknown at detection, EXCLUDED from every ratio above): 0 / 0 (ratio 0.00%)
- raw-lag -1 orders (log arrived before newHeads; treated as lag 0, still eligible): 11 (run_summary lag_clamped_negative measurements: 7660)
- FEED_STALLED_LAG orders (raw lag <= -2, feed stalled; EXCLUDED from valid samples): 0 (run_summary lag_feed_stalled measurements: 160)
- tax_status != KNOWN: 203
- fee_status != VERIFIED (UNVERIFIED bucket): 0
- orders with no matching closing-verdict record: 0
- STILL_OPEN due to a logs-feed DATA_GAP (excluded from valid samples): 0

## Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms)

- **判定结果**: PASS
- **全部簇利润/成本比**: 6.0612x (阈值 >= 3.0x: PASS)
- **去Top5后利润/成本比**: 4.2351x (阈值 >= 3.0x: PASS) [去Top5时分子和分母同时剔除这 5 个簇]
- **WIN 触发簇数量**: 79 / 全部簇 161 (阈值 >= 30: PASS)
- **中位数检查**: WIN 簇净利中位数 $0.1239 vs 2x成本中位数 $0.0813 (PASS)

## Caveats

- tax_model breakdown: {'CONSERVATIVE_BOTH_LEGS': 466}
- CONSERVATIVE_BOTH_LEGS sums BOTH pool legs' measured transfer-tax deficit_bps against tok_base against the trade's own USD notional -- an intentional OVER-count (only ever makes net profit look worse, never better), not a wei-exact simulation. See tools/shadow/pipeline.py's _finalize_quote_result for the full explanation.

## Signals

- signals_detected: 952992
- signals_skipped_unpriced: 0
- signals_skipped_fee_unresolved: 0
- signals_skipped_excess_threshold_degraded (RU-degradation ladder): 0
- signals_dropped_stale: 352282 (dropped_signals.jsonl count: 896447)
- signals_warmup (market refs unknown at detection -- excluded from valid samples): 0

## Closing verdicts

- per-order counts: {'WIN': 213, 'LOSE': 113, 'TIE': 24, 'STILL_OPEN': 116}
- STILL_OPEN by reason_code: {'NO_CLOSE_WITHIN_HORIZON': 116}

## quote_fail_reasons

{
  "ETH_CALL_FAILED:JSONRPC_-32000": 364,
  "QUOTER_REVERT_OR_ZERO_SIZE": 28287
}

## RU usage

- cumulative_ru_estimate: 381125
- degradation activation counts: {}
- % session time by degradation level: {'0': 100.0}

## Feed offset check (C6/M4)

{
  "alignment_rate": 1.0,
  "matched": 400570,
  "mismatched": 0,
  "total_checked": 400570
}

## Submit-latency sensitivity -- VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup: the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 134 | 78 | 15 | 36 | 129 | 75 | 14 |
| 30.0 | 132 | 83 | 12 | 36 | 127 | 80 | 11 |
| 60.0 | 130 | 84 | 13 | 36 | 125 | 81 | 12 |
| 100.0 | 125 | 94 | 8 | 36 | 120 | 90 | 8 |
| 250.0 | 121 | 103 | 3 | 36 | 117 | 99 | 2 |

## Submit-latency sensitivity -- ALL level-0 orders (includes tax UNKNOWN / fee UNVERIFIED / negative-lag orders: REFERENCE ONLY, NOT a decision basis)

**12ms->60ms WIN-direction stable (all level-0 orders, reference):** True

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 213 | 113 | 24 | 116 | 198 | 103 | 23 |
| 30.0 | 207 | 119 | 24 | 116 | 192 | 109 | 23 |
| 60.0 | 205 | 124 | 21 | 116 | 190 | 114 | 20 |
| 100.0 | 197 | 139 | 14 | 116 | 182 | 128 | 14 |
| 250.0 | 191 | 155 | 4 | 116 | 177 | 144 | 3 |

### Degraded (ru_degrade_level_at_detection > 0 -- kept separate, never pooled above)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 60.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 250.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## 报价调度器 (quote_scheduler, R20-QSCHED)

- 本报告订单的 quote_scheduler: {'priority': 466}（run_summary: priority；缺字段的历史订单按 fifo 计）
- **口径说明：** priority 模式下同键（pool_cheap, pool_expensive, 触发块）信号只保留 excess_bps 最大的一个去报价，订单的 excess 分布因此系统性高于 fifo；两种模式的 WIN 率与利润不能直接比较或合并，本工具从不跨模式合并统计。
- 每个订单的 coalesced_count = 该订单的任务合并了多少个同键信号（fifo 恒为 0）。

## 本地预筛 (local_prescreen, R20-LPON)

- 本报告订单的 local_prescreen: {'audit': 466}（run_summary: audit；缺字段的历史订单按 off 计）
- **口径说明：** on 模式改变了被送去 eth_call 报价的信号总体，on 与其它模式（off, audit）的数据不能直接比较或合并；audit 不改变送 eth_call 的信号，off 与 audit 视为同一信号总体 (R20-LPON-FIX，可合并判定)。本工具从不把 on 与其它模式合并统计。

## 触发簇口径 (R20-QSCHED, 仅参考 -- 不参与任何门槛判定)

本报告有两种统计口径并列：**订单口径**（每个 ShadowOrder 算一次，上文所有表格与门槛判定沿用它）与 **触发簇口径**（同 target_block + 同一触发池 + 同方向 的订单合并为一个簇；同一笔触发日志会对每个对手池各派生一个订单，实为同一个机会）。下表只新增参考，不改变任何既有数字。

| 口径 | level0 订单/簇 | 有效样本(§4) 订单/簇 |
|---|---|---|
| 订单口径 | 466 | 263 |
| 触发簇口径 | 302 | 161 |

- level0 每簇平均订单数: 1.543
- quote_queue_wait_ms (订单自身出队-入队, 有值订单 466): p50=50.32920837402344, p90=177.26778984069824
- 调度器计数: signals_coalesced=224361, queue_evicted_low_priority=9671, signals_dropped_queue_full=18794, signals_dropped_stale=352282
- 合并信号总数 (订单 coalesced_count 之和): 182，涉及订单 105
- 被自己丢弃的大信号 (gap_bps >= --dropped-big-signal-bps) 按原因: {'coalesced': 16243, 'queue_full': 585, 'stale': 17638}；抽样写入 dropped_big_signals.jsonl 行数: 7870
  - 口径：stats 按**信号**计数（每个达标丢弃算一次）；文件按 (pair, 触发块) 去重、每组只写第一条，所以行数 <= 计数。
  - coalesced 另列：同键胜者（excess 更大者）替它报价，**不算信息丢失**；真正的丢失看 stale / queue_full。

| submit_latency_ms | WIN (order) | WIN (cluster) | LOSE (order) | LOSE (cluster) | TIE (order) | TIE (cluster) | trigger_clusters (valid) |
|---|---|---|---|---|---|---|---|
| 12.0 | 134 | 88 | 78 | 42 | 15 | 13 | 161 |
| 30.0 | 132 | 86 | 83 | 46 | 12 | 11 | 161 |
| 60.0 | 130 | 86 | 84 | 47 | 13 | 10 | 161 |
| 100.0 | 125 | 83 | 94 | 56 | 8 | 4 | 161 |
| 250.0 | 121 | 81 | 103 | 61 | 3 | 1 | 161 |

## 丢弃选择偏差

- **最大绝对份额偏差 (orders vs signals): 4.81 pp**

| 类别 (bucket) | 信号 (signals) | 信号份额 | 过期丢弃 (stale) | 过期丢弃份额 | 队列满丢弃 (queue_full) | 队列满丢弃份额 | 订单 (orders) | 订单份额 | 偏差 (pp) |
|---|---|---|---|---|---|---|---|---|---|
| v2/v2 | 612 | 0.06% | 128 | 0.04% | 3 | 0.02% | 0 | 0.00% | 0.06 |
| v2/v3 | 125710 | 13.19% | 25837 | 7.33% | 78 | 0.42% | 73 | 15.67% | 2.47 |
| v2/v4 | 22374 | 2.35% | 6986 | 1.98% | 44 | 0.23% | 0 | 0.00% | 2.35 |
| v3/v3 | 312877 | 32.83% | 128616 | 36.51% | 7412 | 39.44% | 134 | 28.76% | 4.08 |
| v3/v4 | 436808 | 45.84% | 166563 | 47.28% | 9456 | 50.31% | 236 | 50.64% | 4.81 |
| v4/v4 | 54611 | 5.73% | 24152 | 6.86% | 1801 | 9.58% | 23 | 4.94% | 0.79 |

### 按小时丢弃统计

| UTC 小时 | 过期丢弃 (stale) | 队列满丢弃 (queue_full) |
|---|---|---|
| 2026-10-02T16 | 42300 | 0 |
| 2026-10-02T17 | 124565 | 946 |
| 2026-10-02T18 | 175814 | 17848 |
| 2026-10-02T19 | 9603 | 0 |
