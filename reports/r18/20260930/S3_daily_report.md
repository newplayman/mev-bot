# Daily / session report: /home/u00/r14_artifacts/r18/shadow_runs/20260930_S3

- shutdown_reason: signal:SIGTERM
- tax_cache_missing_or_empty: False
- skipped_non_order_files: stats_snapshots.jsonl

## Headline: valid samples (per dispatch §4 -- NOT raw order count)

- **Valid samples (level 0, healthy RU budget -- the GO/NO-GO number): 264 / 436 (ratio 60.55%)**
- **Valid samples (level 0, EXCLUDING hook risk/unknown): 240 / 412 (ratio 58.25%)**
- **Valid samples (level 0, EXCLUDING hook risk and grid saturation): 240 / 412 (ratio 58.25%)**
- HOOK_RISK orders (touching V4 hooks!=0): 24 (level 0 valid: 24)
- HOOK_UNKNOWN orders (touching V4 unknown hooks): 0 (level 0 valid: 0)
- SIZE_GRID_SATURATED orders (chosen size = grid max 10,000 USDG): 0 (level 0 valid: 0, sum profit $0.0000)
- SIZE_UNKNOWN orders (conversion impossible): 0 (level 0 valid: 0)
- Valid samples (degraded, ru_degrade_level_at_detection > 0 -- kept SEPARATE, never pooled above): 0 / 0 (ratio 0.00%)
- Valid samples (all, pooled -- total visibility only): 264 / 436 (ratio 60.55%)
- Valid samples (warmup -- market refs unknown at detection, EXCLUDED from every ratio above): 0 / 0 (ratio 0.00%)
- raw-lag -1 orders (log arrived before newHeads; treated as lag 0, still eligible): 64 (run_summary lag_clamped_negative measurements: 7482)
- FEED_STALLED_LAG orders (raw lag <= -2, feed stalled; EXCLUDED from valid samples): 23 (run_summary lag_feed_stalled measurements: 656)
- tax_status != KNOWN: 163
- fee_status != VERIFIED (UNVERIFIED bucket): 0
- orders with no matching closing-verdict record: 0
- STILL_OPEN due to a logs-feed DATA_GAP (excluded from valid samples): 0

## Caveats

- tax_model breakdown: {'CONSERVATIVE_BOTH_LEGS': 436}
- CONSERVATIVE_BOTH_LEGS sums BOTH pool legs' measured transfer-tax deficit_bps against tok_base against the trade's own USD notional -- an intentional OVER-count (only ever makes net profit look worse, never better), not a wei-exact simulation. See tools/shadow/pipeline.py's _finalize_quote_result for the full explanation.

## Signals

- signals_detected: 882372
- signals_skipped_unpriced: 0
- signals_skipped_fee_unresolved: 0
- signals_skipped_excess_threshold_degraded (RU-degradation ladder): 0
- signals_dropped_stale: 575597 (dropped_signals.jsonl count: 575597)
- signals_warmup (market refs unknown at detection -- excluded from valid samples): 1818

## Closing verdicts

- per-order counts: {'WIN': 295, 'LOSE': 80, 'TIE': 40, 'STILL_OPEN': 21}
- STILL_OPEN by reason_code: {'NO_CLOSE_WITHIN_HORIZON': 21}

## quote_fail_reasons

{
  "ETH_CALL_FAILED:CONNECTION_ERROR": 13,
  "MISSING_ETH_PRICE": 26,
  "QUOTER_REVERT_OR_ZERO_SIZE": 9291
}

## RU usage

- cumulative_ru_estimate: 216662
- degradation activation counts: {}
- % session time by degradation level: {'0': 100.0}

## Feed offset check (C6/M4)

{
  "alignment_rate": 1.0,
  "matched": 128904,
  "mismatched": 0,
  "total_checked": 128904
}

## Submit-latency sensitivity -- VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup: the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 184 | 41 | 27 | 12 | 183 | 40 | 27 |
| 30.0 | 181 | 48 | 23 | 12 | 180 | 47 | 23 |
| 60.0 | 179 | 50 | 23 | 12 | 178 | 49 | 23 |
| 100.0 | 176 | 58 | 18 | 12 | 176 | 57 | 17 |
| 250.0 | 164 | 81 | 7 | 12 | 164 | 79 | 7 |

## Submit-latency sensitivity -- ALL level-0 orders (includes tax UNKNOWN / fee UNVERIFIED / negative-lag orders: REFERENCE ONLY, NOT a decision basis)

**12ms->60ms WIN-direction stable (all level-0 orders, reference):** True

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 295 | 80 | 40 | 21 | 286 | 74 | 39 |
| 30.0 | 291 | 89 | 35 | 21 | 283 | 83 | 33 |
| 60.0 | 288 | 93 | 34 | 21 | 280 | 87 | 32 |
| 100.0 | 277 | 106 | 32 | 21 | 270 | 99 | 30 |
| 250.0 | 262 | 143 | 10 | 21 | 255 | 134 | 10 |

### Degraded (ru_degrade_level_at_detection > 0 -- kept separate, never pooled above)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 60.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 250.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## 丢弃选择偏差

- **最大绝对份额偏差 (orders vs signals): 16.30 pp**

| 类别 (bucket) | 信号 (signals) | 信号份额 | 过期丢弃 (stale) | 过期丢弃份额 | 队列满丢弃 (queue_full) | 队列满丢弃份额 | 订单 (orders) | 订单份额 | 偏差 (pp) |
|---|---|---|---|---|---|---|---|---|---|
| v2/v2 | 161 | 0.02% | 99 | 0.02% | 24 | 0.01% | 0 | 0.00% | 0.02 |
| v2/v3 | 80140 | 9.08% | 54078 | 9.40% | 19044 | 7.99% | 0 | 0.00% | 9.08 |
| v2/v4 | 14271 | 1.62% | 8686 | 1.51% | 3280 | 1.38% | 0 | 0.00% | 1.62 |
| v2/v4h | 533 | 0.06% | 404 | 0.07% | 43 | 0.02% | 0 | 0.00% | 0.06 |
| v3/v3 | 259269 | 29.38% | 154964 | 26.92% | 74930 | 31.45% | 157 | 36.01% | 6.63 |
| v3/v4 | 356067 | 40.35% | 237133 | 41.20% | 96744 | 40.60% | 247 | 56.65% | 16.30 |
| v3/v4h | 103435 | 11.72% | 72965 | 12.68% | 27213 | 11.42% | 16 | 3.67% | 8.05 |
| v4/v4 | 49886 | 5.65% | 33916 | 5.89% | 12451 | 5.23% | 8 | 1.83% | 3.82 |
| v4/v4h | 18291 | 2.07% | 13064 | 2.27% | 4524 | 1.90% | 8 | 1.83% | 0.24 |
| v4h/v4h | 319 | 0.04% | 288 | 0.05% | 20 | 0.01% | 0 | 0.00% | 0.04 |

### 按小时丢弃统计

| UTC 小时 | 过期丢弃 (stale) | 队列满丢弃 (queue_full) |
|---|---|---|
| 2026-09-30T13 | 405078 | 185441 |
| 2026-09-30T14 | 170519 | 52832 |
