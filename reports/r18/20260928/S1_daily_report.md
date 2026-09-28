# Daily / session report: /home/u00/r14_artifacts/r18/shadow_runs/20260928_S1

- shutdown_reason: None
- tax_cache_missing_or_empty: None

## Headline: valid samples (per dispatch §4 -- NOT raw order count)

- **Valid samples (level 0, healthy RU budget -- the GO/NO-GO number): 0 / 890 (ratio 0.00%)**
- **Valid samples (level 0, EXCLUDING hook risk/unknown): 0 / 490 (ratio 0.00%)**
- **Valid samples (level 0, EXCLUDING hook risk and grid saturation): 0 / 490 (ratio 0.00%)**
- HOOK_RISK orders (touching V4 hooks!=0): 400 (level 0 valid: 0)
- HOOK_UNKNOWN orders (touching V4 unknown hooks): 0 (level 0 valid: 0)
- SIZE_GRID_SATURATED orders (chosen size = grid max 10,000 USDG): 0 (level 0 valid: 0, sum profit $0.0000)
- SIZE_UNKNOWN orders (conversion impossible): 16 (level 0 valid: 0)
- Valid samples (degraded, ru_degrade_level_at_detection > 0 -- kept SEPARATE, never pooled above): 0 / 0 (ratio 0.00%)
- Valid samples (all, pooled -- total visibility only): 0 / 890 (ratio 0.00%)
- Valid samples (warmup -- market refs unknown at detection, EXCLUDED from every ratio above): 0 / 0 (ratio 0.00%)
- tax_status != KNOWN: 890
- fee_status != VERIFIED (UNVERIFIED bucket): 16
- orders with no matching closing-verdict record: 23
- STILL_OPEN due to a logs-feed DATA_GAP (excluded from valid samples): 0

## Caveats

- tax_model breakdown: {'CONSERVATIVE_BOTH_LEGS': 874, 'UNKNOWN': 16}
- CONSERVATIVE_BOTH_LEGS sums BOTH pool legs' measured transfer-tax deficit_bps against tok_base against the trade's own USD notional -- an intentional OVER-count (only ever makes net profit look worse, never better), not a wei-exact simulation. See tools/shadow/pipeline.py's _finalize_quote_result for the full explanation.

## Signals

- signals_detected: None
- signals_skipped_unpriced: None
- signals_skipped_fee_unresolved: None
- signals_skipped_excess_threshold_degraded (RU-degradation ladder): None
- signals_dropped_stale: None (dropped_signals.jsonl count: 836930)
- signals_warmup (market refs unknown at detection -- excluded from valid samples): None

## Closing verdicts

- per-order counts: {'WIN': 358, 'LOSE': 71, 'TIE': 24, 'STILL_OPEN': 414}
- STILL_OPEN by reason_code: {'NO_CLOSE_WITHIN_HORIZON': 414}

## quote_fail_reasons

{}

## RU usage

- cumulative_ru_estimate: 263505
- degradation activation counts: {}
- % session time by degradation level: {'0': 100.0}

## Feed offset check (C6/M4)

{
  "alignment_rate": 1.0,
  "matched": 128535,
  "mismatched": 0,
  "total_checked": 128535
}

## Submit-latency sensitivity (headline: ru_degrade_level_at_detection == 0 only)

**12ms->60ms WIN-direction stable (headline, level 0 only):** True

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 358 | 71 | 24 | 414 | 344 | 69 | 23 |
| 30.0 | 354 | 75 | 24 | 414 | 340 | 73 | 23 |
| 60.0 | 354 | 76 | 23 | 414 | 340 | 74 | 22 |
| 100.0 | 347 | 85 | 21 | 414 | 333 | 82 | 21 |
| 250.0 | 330 | 111 | 12 | 414 | 317 | 108 | 11 |

### Degraded (ru_degrade_level_at_detection > 0 -- kept separate, never pooled above)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |
|---|---|---|---|---|---|---|---|
| 12.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 60.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 250.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
