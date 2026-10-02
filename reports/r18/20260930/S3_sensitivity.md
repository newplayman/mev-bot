# Sensitivity report: /home/u00/r14_artifacts/r18/shadow_runs/20260930_S3

- Orders loaded: 436
- Closing-verdict records loaded: 436
- Orders with no matching closing-verdict record (UNMATCHED): 0
- Skipped non-order files: stats_snapshots.jsonl

## VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup -- the decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 184 | 41 | 27 | 12 | 183 | 40 | 27 | 261 |
| 30.0 | 181 | 48 | 23 | 12 | 180 | 47 | 23 | 261 |
| 60.0 | 179 | 50 | 23 | 12 | 178 | 49 | 23 | 261 |
| 100.0 | 176 | 58 | 18 | 12 | 176 | 57 | 17 | 261 |
| 250.0 | 164 | 81 | 7 | 12 | 164 | 79 | 7 | 261 |

## Headline, ALL level-0 orders (ru_degrade_level_at_detection == 0; includes tax UNKNOWN -- REFERENCE ONLY, NOT a decision basis)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 295 | 80 | 40 | 21 | 286 | 74 | 39 | 419 |
| 30.0 | 291 | 89 | 35 | 21 | 283 | 83 | 33 | 419 |
| 60.0 | 288 | 93 | 34 | 21 | 280 | 87 | 32 | 419 |
| 100.0 | 277 | 106 | 32 | 21 | 270 | 99 | 30 | 419 |
| 250.0 | 262 | 143 | 10 | 21 | 255 | 134 | 10 | 419 |

**12ms->60ms WIN-direction stable (headline, level 0 only):** True

## Degraded (ru_degrade_level_at_detection > 0 -- kept separate, NEVER pooled into the headline above)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |
|---|---|---|---|---|---|---|---|---|
| 12.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 30.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 60.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 100.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 250.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## All (headline + degraded pooled -- total visibility only, NOT a GO/NO-GO input)

| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN |
|---|---|---|---|---|
| 12.0 | 295 | 80 | 40 | 21 |
| 30.0 | 291 | 89 | 35 | 21 |
| 60.0 | 288 | 93 | 34 | 21 |
| 100.0 | 277 | 106 | 32 | 21 |
| 250.0 | 262 | 143 | 10 | 21 |

## Buckets (per submit_latency_ms, over ALL orders regardless of ru_degrade_level)

### submit_latency_ms=12.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 34 | 31 | 7 | 2 |
| 1-2 | 261 | 49 | 33 | 19 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 191 | 43 | 27 | 12 |
| UNKNOWN | 104 | 37 | 13 | 9 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 295 | 80 | 40 | 21 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v3-v3 | 113 | 22 | 16 | 6 |
| v3-v4 | 168 | 56 | 24 | 15 |
| v4-v4 | 14 | 2 | 0 | 0 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 295 | 80 | 40 | 21 |

### submit_latency_ms=30.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 33 | 31 | 8 | 2 |
| 1-2 | 258 | 58 | 27 | 19 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 188 | 50 | 23 | 12 |
| UNKNOWN | 103 | 39 | 12 | 9 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 291 | 89 | 35 | 21 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v3-v3 | 111 | 24 | 16 | 6 |
| v3-v4 | 166 | 63 | 19 | 15 |
| v4-v4 | 14 | 2 | 0 | 0 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 291 | 89 | 35 | 21 |

### submit_latency_ms=60.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 33 | 31 | 8 | 2 |
| 1-2 | 255 | 62 | 26 | 19 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 186 | 52 | 23 | 12 |
| UNKNOWN | 102 | 41 | 11 | 9 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 288 | 93 | 34 | 21 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v3-v3 | 111 | 26 | 14 | 6 |
| v3-v4 | 163 | 65 | 20 | 15 |
| v4-v4 | 14 | 2 | 0 | 0 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 288 | 93 | 34 | 21 |

### submit_latency_ms=100.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 30 | 33 | 9 | 2 |
| 1-2 | 247 | 73 | 23 | 19 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 181 | 60 | 20 | 12 |
| UNKNOWN | 96 | 46 | 12 | 9 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 277 | 106 | 32 | 21 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v3-v3 | 107 | 29 | 15 | 6 |
| v3-v4 | 157 | 74 | 17 | 15 |
| v4-v4 | 13 | 3 | 0 | 0 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 277 | 106 | 32 | 21 |

### submit_latency_ms=250.0

**lag_blocks**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 30 | 42 | 0 | 2 |
| 1-2 | 232 | 101 | 10 | 19 |

**tax_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| KNOWN | 169 | 85 | 7 | 12 |
| UNKNOWN | 93 | 58 | 3 | 9 |

**fee_status**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| VERIFIED | 262 | 143 | 10 | 21 |

**pool_type**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| v3-v3 | 102 | 46 | 3 | 6 |
| v3-v4 | 147 | 94 | 7 | 15 |
| v4-v4 | 13 | 3 | 0 | 0 |

**ru_degrade_level**
| value | WIN | LOSE | TIE | STILL_OPEN |
|---|---|---|---|---|
| 0 | 262 | 143 | 10 | 21 |
