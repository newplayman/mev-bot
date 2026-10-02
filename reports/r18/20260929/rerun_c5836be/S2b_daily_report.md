# Daily / session report: /home/u00/r14_artifacts/r18/rerun_c5836be_20260929/clean/S2b

- shutdown_reason: signal:SIGTERM
- tax_cache_missing_or_empty: False

## Headline: valid samples (per dispatch §4 -- NOT raw order count)

- **Valid samples (level 0, healthy RU budget -- the GO/NO-GO number): 351 / 749 (ratio 46.86%)**
- **Valid samples (level 0, EXCLUDING hook risk/unknown): 351 / 749 (ratio 46.86%)**
- **Valid samples (level 0, EXCLUDING hook risk and grid saturation): 329 / 727 (ratio 45.25%)**
- HOOK_RISK orders (touching V4 hooks!=0): 0 (level 0 valid: 0)
- HOOK_UNKNOWN orders (touching V4 unknown hooks): 0 (level 0 valid: 0)
- SIZE_GRID_SATURATED orders (chosen size = grid max 10,000 USDG): 22 (level 0 valid: 22, sum profit $167.9449)
- SIZE_UNKNOWN orders (conversion impossible): 0 (level 0 valid: 0)
- Valid samples (degraded, ru_degrade_level_at_detection > 0 -- kept SEPARATE, never pooled above): 0 / 0 (ratio 0.00%)
- Valid samples (all, pooled -- total visibility only): 351 / 749 (ratio 46.86%)
- Valid samples (warmup -- market refs unknown at detection, EXCLUDED from every ratio above): 0 / 0 (ratio 0.00%)
- raw-lag -1 orders (log arrived before newHeads; treated as lag 0, still eligible): 50 (run_summary lag_clamped_negative measurements: None)
- FEED_STALLED_LAG orders (raw lag <= -2, feed stalled; EXCLUDED from valid samples): 22 (run_summary lag_feed_stalled measurements: None)
- tax_status != KNOWN: 389
- fee_status != VERIFIED (UNVERIFIED bucket): 0
- orders with no matching closing-verdict record: 0
- STILL_OPEN due to a logs-feed DATA_GAP (excluded from valid samples): 0

## Caveats

- tax_model breakdown: {'CONSERVATIVE_BOTH_LEGS': 749}
- CONSERVATIVE_BOTH_LEGS sums BOTH pool legs' measured transfer-tax deficit_bps against tok_base against the trade's own USD notional -- an intentional OVER-count (only ever makes net profit look worse, never better), not a wei-exact simulation. See tools/shadow/pipeline.py's _finalize_quote_result for the full explanation.

## Signals

- signals_detected: 328166
- signals_skipped_unpriced: 0
- signals_skipped_fee_unresolved: 0
- signals_skipped_excess_threshold_degraded (RU-degradation ladder): 0
- signals_dropped_stale: 229121 (dropped_signals.jsonl count: 229121)
- signals_warmup (market refs unknown at detection -- excluded from valid samples): 3031

## Closing verdicts

- per-order counts: {'WIN': 364, 'LOSE': 283, 'TIE': 96, 'STILL_OPEN': 6}
- STILL_OPEN by reason_code: {'NO_CLOSE_WITHIN_HORIZON': 6}

## quote_fail_reasons

{
  "ETH_CALL_FAILED:CONNECTION_ERROR": 8,
  "ETH_CALL_FAILED:HTTP_403": 333,
  "ETH_CALL_FAILED:HTTP_429": 12,
  "ETH_CALL_FAILED:JSONRPC_-32000": 14520,
  "MISSING_ETH_PRICE": 12,
  "QUOTER_REVERT_OR_ZERO_SIZE": 11837
}

## RU usage

- cumulative_ru_estimate: 201710
- degradation activation counts: {}
- % session time by degradation level: {'0': 100.0}

## Feed offset check (C6/M4)

{
  "alignment_rate": 1.0,
  "matched": 95578,
  "mismatched": 0,
  "total_checked": 95578
}

## Submit-latency sensitivity -- VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup: the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 150 | 148 | 53 | 0 | 108 | 48 | 30 |
| 30.0 | 149 | 156 | 46 | 0 | 108 | 52 | 26 |
| 60.0 | 146 | 162 | 43 | 0 | 106 | 57 | 23 |
| 100.0 | 138 | 172 | 41 | 0 | 100 | 65 | 21 |
| 250.0 | 133 | 185 | 33 | 0 | 96 | 74 | 16 |

## Submit-latency sensitivity -- ALL level-0 orders (includes tax UNKNOWN / fee UNVERIFIED / negative-lag orders: REFERENCE ONLY, NOT a decision basis)

**12ms->60ms WIN-direction stable (all level-0 orders, reference):** True

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 364 | 283 | 96 | 6 | 256 | 110 | 60 |
| 30.0 | 362 | 296 | 85 | 6 | 255 | 116 | 55 |
| 60.0 | 357 | 306 | 80 | 6 | 251 | 125 | 50 |
| 100.0 | 346 | 326 | 71 | 6 | 243 | 142 | 41 |
| 250.0 | 335 | 358 | 50 | 6 | 235 | 162 | 29 |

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
