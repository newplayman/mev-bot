# Daily / session report: /home/ubuntu/shadow_runs/20261001_S4r

- shutdown_reason: signal:SIGTERM
- tax_cache_missing_or_empty: False
- skipped_non_order_files: feed_frames.jsonl, stats_snapshots.jsonl

## Headline: valid samples (per dispatch §4 -- NOT raw order count)

- **Valid samples (level 0, healthy RU budget -- the GO/NO-GO number): 743 / 978 (ratio 75.97%)**
- **Valid samples (level 0, EXCLUDING hook risk/unknown): 186 / 421 (ratio 44.18%)**
- **Valid samples (level 0, EXCLUDING hook risk and grid saturation): 186 / 421 (ratio 44.18%)**
- HOOK_RISK orders (touching V4 hooks!=0): 557 (level 0 valid: 557)
- HOOK_UNKNOWN orders (touching V4 unknown hooks): 0 (level 0 valid: 0)
- SIZE_GRID_SATURATED orders (chosen size = grid max 10,000 USDG): 0 (level 0 valid: 0, sum profit $0.0000)
- SIZE_UNKNOWN orders (conversion impossible): 0 (level 0 valid: 0)
- Valid samples (degraded, ru_degrade_level_at_detection > 0 -- kept SEPARATE, never pooled above): 0 / 0 (ratio 0.00%)
- Valid samples (all, pooled -- total visibility only): 743 / 978 (ratio 75.97%)
- Valid samples (warmup -- market refs unknown at detection, EXCLUDED from every ratio above): 0 / 0 (ratio 0.00%)
- raw-lag -1 orders (log arrived before newHeads; treated as lag 0, still eligible): 40 (run_summary lag_clamped_negative measurements: 4288)
- FEED_STALLED_LAG orders (raw lag <= -2, feed stalled; EXCLUDED from valid samples): 1 (run_summary lag_feed_stalled measurements: 203)
- tax_status != KNOWN: 235
- fee_status != VERIFIED (UNVERIFIED bucket): 0
- orders with no matching closing-verdict record: 0
- STILL_OPEN due to a logs-feed DATA_GAP (excluded from valid samples): 0

## Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms)

- **判定结果**: FAIL
- **全部簇利润/成本比**: 6.4718x (阈值 >= 3.0x: PASS)
- **去Top5后利润/成本比**: 2.7525x (阈值 >= 3.0x: FAIL) [去Top5时分子和分母同时剔除这 5 个簇]
- **WIN 触发簇数量**: 71 / 全部簇 108 (阈值 >= 30: PASS)
- **中位数检查**: WIN 簇净利中位数 $0.0397 vs 2x成本中位数 $0.0519 (FAIL)

## Caveats

- tax_model breakdown: {'CONSERVATIVE_BOTH_LEGS': 978}
- CONSERVATIVE_BOTH_LEGS sums BOTH pool legs' measured transfer-tax deficit_bps against tok_base against the trade's own USD notional -- an intentional OVER-count (only ever makes net profit look worse, never better), not a wei-exact simulation. See tools/shadow/pipeline.py's _finalize_quote_result for the full explanation.

## Signals

- signals_detected: 478659
- signals_skipped_unpriced: 0
- signals_skipped_fee_unresolved: 0
- signals_skipped_excess_threshold_degraded (RU-degradation ladder): 0
- signals_dropped_stale: 264023 (dropped_signals.jsonl count: 264023)
- signals_warmup (market refs unknown at detection -- excluded from valid samples): 2371

## Closing verdicts

- per-order counts: {'WIN': 627, 'LOSE': 95, 'TIE': 28, 'STILL_OPEN': 228}
- STILL_OPEN by reason_code: {'NO_CLOSE_WITHIN_HORIZON': 228}

## quote_fail_reasons

{
  "ETH_CALL_FAILED:HTTP_503": 5,
  "ETH_CALL_FAILED:JSONRPC_-32000": 46,
  "MISSING_ETH_PRICE": 16,
  "QUOTER_REVERT_OR_ZERO_SIZE": 11650
}

## RU usage

- cumulative_ru_estimate: 147358
- degradation activation counts: {}
- % session time by degradation level: {'0': 100.0}

## Feed offset check (C6/M4)

{
  "alignment_rate": 1.0,
  "matched": 86655,
  "mismatched": 0,
  "total_checked": 86655
}

## Submit-latency sensitivity -- VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup: the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 502 | 34 | 14 | 193 | 494 | 33 | 14 |
| 30.0 | 501 | 34 | 15 | 193 | 493 | 33 | 15 |
| 60.0 | 498 | 40 | 12 | 193 | 490 | 39 | 12 |
| 100.0 | 495 | 44 | 11 | 193 | 487 | 43 | 11 |
| 250.0 | 479 | 59 | 12 | 193 | 471 | 58 | 12 |

## Submit-latency sensitivity -- ALL level-0 orders (includes tax UNKNOWN / fee UNVERIFIED / negative-lag orders: REFERENCE ONLY, NOT a decision basis)

**12ms->60ms WIN-direction stable (all level-0 orders, reference):** True

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 627 | 95 | 28 | 228 | 619 | 91 | 28 |
| 30.0 | 625 | 95 | 30 | 228 | 617 | 91 | 30 |
| 60.0 | 616 | 103 | 31 | 228 | 608 | 99 | 31 |
| 100.0 | 609 | 113 | 28 | 228 | 601 | 109 | 28 |
| 250.0 | 583 | 145 | 22 | 228 | 575 | 141 | 22 |

### Degraded (ru_degrade_level_at_detection > 0 -- kept separate, never pooled above)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 60.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 250.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## 报价调度器 (quote_scheduler, R20-QSCHED)

- 本报告订单的 quote_scheduler: {'priority': 978}（run_summary: priority；缺字段的历史订单按 fifo 计）
- **口径说明：** priority 模式下同键（pool_cheap, pool_expensive, 触发块）信号只保留 excess_bps 最大的一个去报价，订单的 excess 分布因此系统性高于 fifo；两种模式的 WIN 率与利润不能直接比较或合并，本工具从不跨模式合并统计。
- 每个订单的 coalesced_count = 该订单的任务合并了多少个同键信号（fifo 恒为 0）。

## 触发簇口径 (R20-QSCHED, 仅参考 -- 不参与任何门槛判定)

本报告有两种统计口径并列：**订单口径**（每个 ShadowOrder 算一次，上文所有表格与门槛判定沿用它）与 **触发簇口径**（同 target_block + 同一触发池 + 同方向 的订单合并为一个簇；同一笔触发日志会对每个对手池各派生一个订单，实为同一个机会）。下表只新增参考，不改变任何既有数字。

| 口径 | level0 订单/簇 | 有效样本(§4) 订单/簇 |
|---|---|---|
| 订单口径 | 978 | 743 |
| 触发簇口径 | 813 | 655 |

- level0 每簇平均订单数: 1.203
- quote_queue_wait_ms (订单自身出队-入队, 有值订单 978): p50=81.95829391479492, p90=229.89678382873535
- 调度器计数: signals_coalesced=160018, queue_evicted_low_priority=6238, signals_dropped_queue_full=8232, signals_dropped_stale=264023
- 合并信号总数 (订单 coalesced_count 之和): 410，涉及订单 218
- 被自己丢弃的大信号 (gap_bps >= --dropped-big-signal-bps) 按原因: {'coalesced': 7900, 'queue_full': 3, 'stale': 5858}；抽样写入 dropped_big_signals.jsonl 行数: 3704
  - 口径：stats 按**信号**计数（每个达标丢弃算一次）；文件按 (pair, 触发块) 去重、每组只写第一条，所以行数 <= 计数。
  - coalesced 另列：同键胜者（excess 更大者）替它报价，**不算信息丢失**；真正的丢失看 stale / queue_full。

| submit_latency_ms | WIN (order) | WIN (cluster) | LOSE (order) | LOSE (cluster) | TIE (order) | TIE (cluster) | trigger_clusters (valid) |
|---|---|---|---|---|---|---|---|
| 12.0 | 502 | 454 | 34 | 11 | 14 | 5 | 655 |
| 30.0 | 501 | 453 | 34 | 11 | 15 | 6 | 655 |
| 60.0 | 498 | 452 | 40 | 12 | 12 | 6 | 655 |
| 100.0 | 495 | 449 | 44 | 14 | 11 | 7 | 655 |
| 250.0 | 479 | 443 | 59 | 24 | 12 | 3 | 655 |

## 丢弃选择偏差

- **最大绝对份额偏差 (orders vs signals): 40.86 pp**

| 类别 (bucket) | 信号 (signals) | 信号份额 | 过期丢弃 (stale) | 过期丢弃份额 | 队列满丢弃 (queue_full) | 队列满丢弃份额 | 订单 (orders) | 订单份额 | 偏差 (pp) |
|---|---|---|---|---|---|---|---|---|---|
| v2/v2 | 62 | 0.01% | 31 | 0.01% | 0 | 0.00% | 0 | 0.00% | 0.01 |
| v2/v3 | 56757 | 11.86% | 19757 | 7.48% | 216 | 2.62% | 1 | 0.10% | 11.76 |
| v2/v4 | 8330 | 1.74% | 3877 | 1.47% | 91 | 1.11% | 0 | 0.00% | 1.74 |
| v2/v4h | 444 | 0.09% | 211 | 0.08% | 2 | 0.02% | 0 | 0.00% | 0.09 |
| v3/v3 | 141748 | 29.61% | 81911 | 31.02% | 3179 | 38.62% | 184 | 18.81% | 10.80 |
| v3/v4 | 186333 | 38.93% | 107702 | 40.79% | 3580 | 43.49% | 204 | 20.86% | 18.07 |
| v3/v4h | 55502 | 11.60% | 31889 | 12.08% | 389 | 4.73% | 513 | 52.45% | 40.86 |
| v4/v4 | 21190 | 4.43% | 13113 | 4.97% | 599 | 7.28% | 32 | 3.27% | 1.16 |
| v4/v4h | 8091 | 1.69% | 5368 | 2.03% | 176 | 2.14% | 44 | 4.50% | 2.81 |
| v4h/v4h | 202 | 0.04% | 164 | 0.06% | 0 | 0.00% | 0 | 0.00% | 0.04 |

### 按小时丢弃统计

| UTC 小时 | 过期丢弃 (stale) | 队列满丢弃 (queue_full) |
|---|---|---|
| 2026-10-01T13 | 201986 | 4747 |
| 2026-10-01T14 | 62037 | 3485 |
