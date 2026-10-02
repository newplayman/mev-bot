# Daily / session report: /home/ubuntu/shadow_runs/20261002_S5

- shutdown_reason: max_runtime
- tax_cache_missing_or_empty: False
- skipped_non_order_files: local_audit.jsonl, ru_meter.part1.jsonl, stats_snapshots.jsonl
- **最小净利阈值 (min_net_profit_usd)**: $0.03（来源: run_summary）。阈值 $0.03 为事先登记（run_summary.json 记录的会话运行阈值）。
- 阈值过滤: 仅 est_net >= $0.03 的订单计入"计划执行"；1067 单 -> 1067 单（排除 0 单）。G2-STRICT / 有效样本定义不变。

## Headline: valid samples (per dispatch §4 -- NOT raw order count)

- **Valid samples (level 0, healthy RU budget -- the GO/NO-GO number): 527 / 1067 (ratio 49.39%)**
- **Valid samples (level 0, EXCLUDING hook risk/unknown): 527 / 1067 (ratio 49.39%)**
- **Valid samples (level 0, EXCLUDING hook risk and grid saturation): 523 / 1061 (ratio 49.29%)**
- HOOK_RISK orders (touching V4 hooks!=0): 0 (level 0 valid: 0)
- HOOK_UNKNOWN orders (touching V4 unknown hooks): 0 (level 0 valid: 0)
- SIZE_GRID_SATURATED orders (chosen size = grid max 10,000 USDG): 6 (level 0 valid: 4, sum profit $4830.3875)
- SIZE_UNKNOWN orders (conversion impossible): 0 (level 0 valid: 0)
- Valid samples (degraded, ru_degrade_level_at_detection > 0 -- kept SEPARATE, never pooled above): 0 / 0 (ratio 0.00%)
- Valid samples (all, pooled -- total visibility only): 527 / 1067 (ratio 49.39%)
- Valid samples (warmup -- market refs unknown at detection, EXCLUDED from every ratio above): 0 / 0 (ratio 0.00%)
- raw-lag -1 orders (log arrived before newHeads; treated as lag 0, still eligible): 38 (run_summary lag_clamped_negative measurements: 7660)
- FEED_STALLED_LAG orders (raw lag <= -2, feed stalled; EXCLUDED from valid samples): 2 (run_summary lag_feed_stalled measurements: 160)
- tax_status != KNOWN: 539
- fee_status != VERIFIED (UNVERIFIED bucket): 0
- orders with no matching closing-verdict record: 0
- STILL_OPEN due to a logs-feed DATA_GAP (excluded from valid samples): 0

## Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms)

- **判定结果**: PASS
- **全部簇利润/成本比**: 21.4785x (阈值 >= 3.0x: PASS)
- **去Top5后利润/成本比**: 16.5292x (阈值 >= 3.0x: PASS) [去Top5时分子和分母同时剔除这 5 个簇]
- **WIN 触发簇数量**: 169 / 全部簇 332 (阈值 >= 30: PASS)
- **中位数检查**: WIN 簇净利中位数 $0.1525 vs 2x成本中位数 $0.0816 (PASS)

## Caveats

- tax_model breakdown: {'CONSERVATIVE_BOTH_LEGS': 1067}
- CONSERVATIVE_BOTH_LEGS sums BOTH pool legs' measured transfer-tax deficit_bps against tok_base against the trade's own USD notional -- an intentional OVER-count (only ever makes net profit look worse, never better), not a wei-exact simulation. See tools/shadow/pipeline.py's _finalize_quote_result for the full explanation.

## Signals

- signals_detected: 952992
- signals_skipped_unpriced: 0
- signals_skipped_fee_unresolved: 0
- signals_skipped_excess_threshold_degraded (RU-degradation ladder): 0
- signals_dropped_stale: 352282 (dropped_signals.jsonl count: 896447)
- signals_warmup (market refs unknown at detection -- excluded from valid samples): 0

## Closing verdicts

- per-order counts: {'WIN': 495, 'LOSE': 199, 'TIE': 56, 'STILL_OPEN': 317}
- STILL_OPEN by reason_code: {'NO_CLOSE_WITHIN_HORIZON': 317}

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
| 12.0 | 288 | 138 | 43 | 58 | 281 | 135 | 41 |
| 30.0 | 283 | 145 | 41 | 58 | 276 | 142 | 39 |
| 60.0 | 276 | 148 | 45 | 58 | 269 | 145 | 43 |
| 100.0 | 265 | 166 | 38 | 58 | 258 | 161 | 38 |
| 250.0 | 251 | 209 | 9 | 58 | 245 | 204 | 8 |

## Submit-latency sensitivity -- ALL level-0 orders (includes tax UNKNOWN / fee UNVERIFIED / negative-lag orders: REFERENCE ONLY, NOT a decision basis)

**12ms->60ms WIN-direction stable (all level-0 orders, reference):** True

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 495 | 199 | 56 | 317 | 475 | 188 | 54 |
| 30.0 | 485 | 207 | 58 | 317 | 465 | 196 | 56 |
| 60.0 | 477 | 215 | 58 | 317 | 457 | 204 | 56 |
| 100.0 | 462 | 239 | 49 | 317 | 442 | 226 | 49 |
| 250.0 | 441 | 294 | 15 | 317 | 422 | 281 | 14 |

### Degraded (ru_degrade_level_at_detection > 0 -- kept separate, never pooled above)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 60.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 250.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## 报价调度器 (quote_scheduler, R20-QSCHED)

- 本报告订单的 quote_scheduler: {'priority': 1067}（run_summary: priority；缺字段的历史订单按 fifo 计）
- **口径说明：** priority 模式下同键（pool_cheap, pool_expensive, 触发块）信号只保留 excess_bps 最大的一个去报价，订单的 excess 分布因此系统性高于 fifo；两种模式的 WIN 率与利润不能直接比较或合并，本工具从不跨模式合并统计。
- 每个订单的 coalesced_count = 该订单的任务合并了多少个同键信号（fifo 恒为 0）。

## 本地预筛 (local_prescreen, R20-LPON)

- 本报告订单的 local_prescreen: {'audit': 1067}（run_summary: audit；缺字段的历史订单按 off 计）
- **口径说明：** on 模式改变了被送去 eth_call 报价的信号总体，on 与其它模式（off, audit）的数据不能直接比较或合并；audit 不改变送 eth_call 的信号，off 与 audit 视为同一信号总体 (R20-LPON-FIX，可合并判定)。本工具从不把 on 与其它模式合并统计。

## 触发簇口径 (R20-QSCHED, 仅参考 -- 不参与任何门槛判定)

本报告有两种统计口径并列：**订单口径**（每个 ShadowOrder 算一次，上文所有表格与门槛判定沿用它）与 **触发簇口径**（同 target_block + 同一触发池 + 同方向 的订单合并为一个簇；同一笔触发日志会对每个对手池各派生一个订单，实为同一个机会）。下表只新增参考，不改变任何既有数字。

| 口径 | level0 订单/簇 | 有效样本(§4) 订单/簇 |
|---|---|---|
| 订单口径 | 1067 | 527 |
| 触发簇口径 | 690 | 335 |

- level0 每簇平均订单数: 1.5464
- quote_queue_wait_ms (订单自身出队-入队, 有值订单 1067): p50=65.43803215026855, p90=203.83334159851074
- 调度器计数: signals_coalesced=224361, queue_evicted_low_priority=9671, signals_dropped_queue_full=18794, signals_dropped_stale=352282
- 合并信号总数 (订单 coalesced_count 之和): 507，涉及订单 325
- 被自己丢弃的大信号 (gap_bps >= --dropped-big-signal-bps) 按原因: {'coalesced': 16243, 'queue_full': 585, 'stale': 17638}；抽样写入 dropped_big_signals.jsonl 行数: 7870
  - 口径：stats 按**信号**计数（每个达标丢弃算一次）；文件按 (pair, 触发块) 去重、每组只写第一条，所以行数 <= 计数。
  - coalesced 另列：同键胜者（excess 更大者）替它报价，**不算信息丢失**；真正的丢失看 stale / queue_full。

| submit_latency_ms | WIN (order) | WIN (cluster) | LOSE (order) | LOSE (cluster) | TIE (order) | TIE (cluster) | trigger_clusters (valid) |
|---|---|---|---|---|---|---|---|
| 12.0 | 288 | 196 | 138 | 71 | 43 | 30 | 335 |
| 30.0 | 283 | 192 | 145 | 77 | 41 | 28 | 335 |
| 60.0 | 276 | 189 | 148 | 79 | 45 | 29 | 335 |
| 100.0 | 265 | 182 | 166 | 93 | 38 | 22 | 335 |
| 250.0 | 251 | 172 | 209 | 120 | 9 | 5 | 335 |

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
