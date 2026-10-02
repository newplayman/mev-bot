# Daily / session report: /home/u00/r14_artifacts/r18/rerun_c5836be_20260929/clean/S2

- shutdown_reason: signal:SIGTERM
- tax_cache_missing_or_empty: False

## Headline: valid samples (per dispatch §4 -- NOT raw order count)

- **Valid samples (level 0, healthy RU budget -- the GO/NO-GO number): 5 / 21 (ratio 23.81%)**
- **Valid samples (level 0, EXCLUDING hook risk/unknown): 5 / 21 (ratio 23.81%)**
- **Valid samples (level 0, EXCLUDING hook risk and grid saturation): 5 / 21 (ratio 23.81%)**
- HOOK_RISK orders (touching V4 hooks!=0): 0 (level 0 valid: 0)
- HOOK_UNKNOWN orders (touching V4 unknown hooks): 0 (level 0 valid: 0)
- SIZE_GRID_SATURATED orders (chosen size = grid max 10,000 USDG): 0 (level 0 valid: 0, sum profit $0.0000)
- SIZE_UNKNOWN orders (conversion impossible): 0 (level 0 valid: 0)
- Valid samples (degraded, ru_degrade_level_at_detection > 0 -- kept SEPARATE, never pooled above): 0 / 0 (ratio 0.00%)
- Valid samples (all, pooled -- total visibility only): 5 / 21 (ratio 23.81%)
- Valid samples (warmup -- market refs unknown at detection, EXCLUDED from every ratio above): 0 / 0 (ratio 0.00%)
- raw-lag -1 orders (log arrived before newHeads; treated as lag 0, still eligible): 0 (run_summary lag_clamped_negative measurements: None)
- FEED_STALLED_LAG orders (raw lag <= -2, feed stalled; EXCLUDED from valid samples): 0 (run_summary lag_feed_stalled measurements: None)
- tax_status != KNOWN: 16
- fee_status != VERIFIED (UNVERIFIED bucket): 0
- orders with no matching closing-verdict record: 0
- STILL_OPEN due to a logs-feed DATA_GAP (excluded from valid samples): 0

## Caveats

- tax_model breakdown: {'CONSERVATIVE_BOTH_LEGS': 21}
- CONSERVATIVE_BOTH_LEGS sums BOTH pool legs' measured transfer-tax deficit_bps against tok_base against the trade's own USD notional -- an intentional OVER-count (only ever makes net profit look worse, never better), not a wei-exact simulation. See tools/shadow/pipeline.py's _finalize_quote_result for the full explanation.

## Signals

- signals_detected: 47450
- signals_skipped_unpriced: 0
- signals_skipped_fee_unresolved: 0
- signals_skipped_excess_threshold_degraded (RU-degradation ladder): 0
- signals_dropped_stale: 40451 (dropped_signals.jsonl count: 40451)
- signals_warmup (market refs unknown at detection -- excluded from valid samples): 292

## Closing verdicts

- per-order counts: {'WIN': 9, 'LOSE': 9, 'TIE': 2, 'STILL_OPEN': 1}
- STILL_OPEN by reason_code: {'NO_CLOSE_WITHIN_HORIZON': 1}

## quote_fail_reasons

{
  "ETH_CALL_FAILED:JSONRPC_-32000": 9,
  "MISSING_ETH_PRICE": 3,
  "QUOTER_REVERT_OR_ZERO_SIZE": 619
}

## RU usage

- cumulative_ru_estimate: 18938
- degradation activation counts: {}
- % session time by degradation level: {'0': 100.0}

## Feed offset check (C6/M4)

{
  "alignment_rate": 1.0,
  "matched": 11728,
  "mismatched": 0,
  "total_checked": 11728
}

## Submit-latency sensitivity -- VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup: the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 1 | 2 | 2 | 0 | 1 | 2 | 2 |
| 30.0 | 1 | 3 | 1 | 0 | 1 | 3 | 1 |
| 60.0 | 1 | 3 | 1 | 0 | 1 | 3 | 1 |
| 100.0 | 1 | 3 | 1 | 0 | 1 | 3 | 1 |
| 250.0 | 1 | 4 | 0 | 0 | 1 | 4 | 0 |

## Submit-latency sensitivity -- ALL level-0 orders (includes tax UNKNOWN / fee UNVERIFIED / negative-lag orders: REFERENCE ONLY, NOT a decision basis)

**12ms->60ms WIN-direction stable (all level-0 orders, reference):** True

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 9 | 9 | 2 | 1 | 8 | 9 | 2 |
| 30.0 | 9 | 10 | 1 | 1 | 8 | 10 | 1 |
| 60.0 | 9 | 10 | 1 | 1 | 8 | 10 | 1 |
| 100.0 | 8 | 10 | 2 | 1 | 7 | 10 | 2 |
| 250.0 | 8 | 11 | 1 | 1 | 7 | 11 | 1 |

### Degraded (ru_degrade_level_at_detection > 0 -- kept separate, never pooled above)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 60.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 250.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## 丢弃选择偏差

- 暂无分桶丢弃数据 (no drop counter data available)
